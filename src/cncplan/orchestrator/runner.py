"""Оркестратор прогона: параллельный старт A1/A2/A6, согласование A3 ⇄ A4 и выпуск документов A5.

Каждый прогон — самостоятельная папка: снимки входов с хешами, результаты агентов по контрактам,
журнал событий, проверки инвариантов и паспорт manifest.json. При пересчёте (rerun) результаты A2/A6
берутся из базового прогона, если их входы и версия кода не изменились.
"""

import json
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from time import perf_counter_ns
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from cncplan.agents import a1_norms, a3_route
from cncplan.contracts.common import Envelope, Question, SourceRef
from cncplan.contracts.forecast import ForecastReport, format_risk
from cncplan.contracts.geometry import GeometryReport
from cncplan.contracts.norms import NormsReport
from cncplan.contracts.route import DocsReport, Infeasibility, ProcessPlan, RoutePlan
from cncplan.io.change_applier import AppliedChange
from cncplan.io.kit_loader import Kit, build_kit, participant_path, source_ref
from cncplan.llm.facts import forecast_facts, local_forecast_explanation, norms_facts, route_facts
from cncplan.llm.provider import (
    API_KEYS,
    API_PROVIDERS,
    LLMResult,
    LLMSettings,
    explain,
    explain_qwen,
    explanation_prompt,
    read_llm_environment,
)

from .checks import (
    Readiness,
    assess_readiness,
    check_documents,
    check_forecast,
    check_geometry,
    check_inspection_coverage,
    check_kit,
    check_route,
)
from .timing import RunTiming, milliseconds

FILES = {
    "A1": "01_norms.json",
    "A2": "02_geometry.json",
    "A6": "06_forecast.json",
    "A3": "03_route.json",
    "A4": "04_process.json",
    "A5": "05_docs.json",
}
MODELS = {"A2": GeometryReport, "A4": ProcessPlan, "A5": DocsReport, "A6": ForecastReport}
SAVED_MODELS = MODELS | {"A1": NormsReport, "A3": RoutePlan}
# Встроенные адаптеры: `cncplan run --kit X` без флагов запускает все шесть агентов.
DEFAULT_PLUGINS = {
    "A2": "cncplan.agents.a2_geometry.agent:run",
    "A4": "cncplan.agents.a4_process.agent:run",
    "A5": "cncplan.agents.a5_docs.agent:run",
    "A6": "cncplan.agents.a6_forecast.agent:run",
}
AGENT_NAMES = {
    "A1": "Нормативы",
    "A2": "Геометрия",
    "A6": "Прогноз ML",
    "A3": "Маршрут",
    "A4": "Переходы",
    "A5": "Документы",
}
# Входные файлы, от которых зависит результат агента. При rerun совпадение отпечатка → результат из базы.
# A1 не кэшируется: его причины зависят от задания и таблиц комплекта, а разбор A04 занимает миллисекунды.
AGENT_INPUTS = {"A2": ("step", "A02"), "A6": ("A08", "A09", "telemetry")}
MAX_ITERATIONS = 5


@dataclass(frozen=True)
class RunContext:
    """Данные, которые получает подключаемый агент."""

    kit: Kit
    as_of: datetime
    run_dir: Path
    results: dict[str, Envelope] = field(default_factory=dict)


class Manifest(BaseModel):
    """Паспорт прогона: входы с хешами, версия кода, адаптеры, изменения и итоговый статус."""

    kit: Path
    common: Path
    as_of: AwareDatetime
    as_of_source: Literal["order", "cli"] = "order"
    telemetry: Path | None = None
    telemetry_snapshot: str | None = None
    source_inputs: dict[str, SourceRef] = Field(default_factory=dict)
    input_snapshots: dict[str, str] = Field(default_factory=dict)
    input_hashes: dict[str, str]
    reports: dict[str, SourceRef] = Field(default_factory=dict)
    fingerprints: dict[str, str] = Field(default_factory=dict)
    code_sha256: str
    plugins: dict[str, str]
    changes: list[AppliedChange]
    reused_from: Path | None = None
    control_kit_allowed: bool = False
    status: str
    readiness: Readiness | None = None
    agents: dict[str, str] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)
    outputs: dict[str, str] = Field(default_factory=dict)
    output_hashes: dict[str, str] = Field(default_factory=dict)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    llm_status: dict[str, str] = Field(default_factory=dict)
    sketch: str = "finish"
    sketch_target: dict | None = None
    sketch_result: dict | None = None
    documents_from: Path | None = None


def save(path: Path, value: BaseModel | dict | list) -> None:
    """Сохраняет модель или JSON-значение с отступами (UTF-8)."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def snapshot_inputs(
    originals: dict[str, SourceRef],
    run_dir: Path,
    source_paths: dict[str, Path] | None,
) -> dict[str, SourceRef]:
    """Копирует исходный комплект по кодам файлов и проверяет его хеши."""
    snapshots = {}
    for index, (key, original) in enumerate(sorted(originals.items()), start=1):
        source = source_paths[key] if source_paths is not None else participant_path(Path(original.file))
        target = run_dir / "inputs" / "original" / f"{index:02d}" / Path(original.file).name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        snapshot = source_ref(target)
        if snapshot.sha256 != original.sha256:
            raise ValueError(f"{key}: исходный файл изменился при копировании. Запустите расчёт повторно.")
        snapshots[key] = snapshot
    return snapshots


def snapshot_telemetry(kit: Kit, run_dir: Path) -> Kit:
    """Сохраняет полученную телеметрию в составе прогона и сверяет исходный хеш."""
    original = kit.files.get("telemetry")
    if original is None:
        return kit
    path = kit.path("telemetry")
    target = run_dir / "inputs" / "telemetry" / path.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, target)
    snapshot = source_ref(target)
    if snapshot.sha256 != original.sha256:
        raise ValueError(f"Файл телеметрии {path.name} изменился при копировании. Запустите расчёт повторно.")
    return kit.model_copy(update={"files": kit.files | {"telemetry": snapshot}})


def code_hash() -> str:
    """Хеш кода, ресурсов КЭ и uv.lock: rerun разрешён только той же версией."""
    root = Path(__file__).resolve().parents[1]
    digest = sha256()
    resources = (root / "agents" / "a5_docs" / "fonts").glob("*.ttf")
    for path in sorted([*root.rglob("*.py"), *resources]):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    lock = root.parents[1] / "uv.lock"
    if lock.is_file():
        digest.update(b"uv.lock\0" + sha256(lock.read_bytes()).digest())
    return digest.hexdigest()


def fingerprint(agent: str, kit: Kit, as_of: datetime) -> str:
    """Отпечаток входов агента A2/A6: хеши его файлов, для A6 ещё момент прогноза и список станков."""
    data: dict = {key: kit.files[key].sha256 for key in AGENT_INPUTS[agent] if key in kit.files}
    if agent == "A6":
        # Импорт по месту: модуль A6 тянет numpy/sklearn.
        from cncplan.agents.a6_forecast.agent import forecast_machines

        data["as_of"] = as_of.isoformat()
        data["machines"] = forecast_machines(kit)
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def load_envelope(path: Path, agent: str) -> Envelope:
    """Читает сохранённый результат агента и проверяет его по контракту."""
    path = participant_path(path)
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    try:
        return validated_result(agent, payload)
    except ValidationError as error:
        raise ValueError(f"{agent} ({path}): результат не соответствует контракту: {error}") from error


def rebase_cached_sources(result: Envelope, kit: Kit) -> Envelope:
    """Источники переиспользованного результата указывают на снимки текущего прогона."""
    paths = {(ref.sha256, Path(ref.file).name): ref.file for ref in kit.files.values()}

    def rebase(value: object) -> None:
        """Заменяет пути источников на месте во вложенных списках и словарях."""
        if isinstance(value, list):
            for entry in value:
                rebase(entry)
        elif isinstance(value, dict):
            file, digest = value.get("file"), value.get("sha256")
            if isinstance(file, str) and isinstance(digest, str):
                value["file"] = paths.get((digest, Path(file).name), file)
            for entry in value.values():
                rebase(entry)

    payload = result.model_dump(mode="json")
    rebase(payload)
    return validated_result(result.agent, payload)


def validated_result(agent: str, value: BaseModel | dict) -> Envelope:
    """Приводит результат агента к Envelope и проверяет, что он от нужного агента."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="python")
    if not isinstance(value, dict):
        raise ValueError(f"{agent}: ожидается JSON-объект результата")
    if "payload" not in value:
        value = {"agent": agent, "version": "external", "payload": value}
    result = Envelope[SAVED_MODELS[agent]].model_validate(value)
    if result.agent != agent:
        raise ValueError(f"{agent}: получен результат другого агента ({result.agent})")
    return result


def plugin_result(agent: str, spec: str, ctx: RunContext) -> Envelope:
    """Вызывает адаптер «пакет.модуль:функция» (импорт ленивый) на копии контекста."""
    module, delimiter, function = spec.partition(":")
    if not delimiter or not module or not function:
        raise ValueError("Адаптер задаётся в формате пакет.модуль:функция")
    handler = getattr(import_module(module), function)
    isolated = RunContext(
        ctx.kit.model_copy(deep=True),
        ctx.as_of,
        ctx.run_dir,
        {key: result.model_copy(deep=True) for key, result in ctx.results.items()},
    )
    try:
        result = handler(isolated)
    except Exception as error:
        # Сообщение называет агента и адаптер; исходная трассировка сохраняется в __cause__.
        raise ValueError(f"{agent} ({spec}): {type(error).__name__}: {error}") from error
    try:
        return validated_result(agent, result)
    except ValidationError as error:
        raise ValueError(f"{agent} ({spec}): результат не соответствует контракту: {error}") from error


def new_run_dir(root: Path) -> Path:
    """Создаёт папку нового прогона <время UTC>-<случайный суффикс>."""
    now = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    run_dir = participant_path(root) / f"{now}-{uuid4().hex[:8]}"
    run_dir.mkdir(parents=True)
    return run_dir


def validate_refusals(plan: RoutePlan, refusals: list[Infeasibility]) -> list[Infeasibility]:
    """Привязывает отказ к назначенной позиции и сохраняет область действия после разделения."""
    verified = []
    for refusal in refusals:
        features = set(refusal.features)
        matches = [
            op
            for op in plan.ops
            if op.op_code == refusal.op_code
            and op.machine_id == refusal.machine_id
            and (refusal.operation_key is None or refusal.operation_key == op.key)
            and features <= set(op.features)
        ]
        if len(matches) != 1:
            raise ValueError(
                f"A4: отказ {refusal.op_code}@{refusal.machine_id} не соответствует одной позиции маршрута"
            )
        (op,) = matches
        verified.append(
            refusal.model_copy(
                update={
                    "operation_key": op.key,
                    "features": refusal.features or (op.features if op.key != op.op_code else []),
                }
            )
        )
    return verified


def block_refused(route: Envelope[RoutePlan], refusals: list[Infeasibility]) -> Envelope[RoutePlan]:
    """После исчерпания итераций A3↔A4 блокирует операции, от которых A4 всё ещё отказывается."""
    reasons = {item.operation_key: item for item in validate_refusals(route.payload, refusals)}
    plan = route.payload.model_copy(deep=True)
    questions = []
    for op in plan.ops:
        refusal = reasons.get(op.key)
        if refusal is None:
            continue
        machine = op.machine_id
        for candidate in op.candidates:
            if candidate.machine == machine:
                candidate.verdict = "rejected"
                candidate.reason_code = refusal.reason_code
                candidate.detail = refusal.text
        op.status, op.reason_code = "blocked", "REPLAN_LIMIT"
        op.machine_id = op.workplace = op.setup_id = None
        op.t_pz = op.t_sht = op.t_batch = None
        elements = ", ".join(refusal.features or op.features) or "—"
        untried = [c.machine for c in op.candidates if c.verdict == "feasible"]
        questions.append(
            Question(
                qid=f"runner-{op.key}",
                origin_agent="runner",
                severity="blocker",
                text=(
                    f"Операция {op.seq} {op.op_code} «{op.name}» (элементы {elements}; требования "
                    f"{', '.join(op.requirement_ids) or '—'}): после {MAX_ITERATIONS} итераций согласования "
                    f"A3↔A4 станок не назначен. Последний отказ A4 на {machine}: "
                    f"{refusal.reason_code}{'. ' + refusal.text if refusal.text else ''}"
                    + (f". Допустимы по A05/A06, но не проверены A4: {', '.join(untried)}" if untried else "")
                ),
                affected_ops=[op.seq],
                what_to_clarify=f"Какой станок, инструмент или режим допустить для {op.op_code}",
                default_assumed="Операция заблокирована, вместо ОК выпускается лист-заглушка с причиной отказа A4",
            )
        )
    plan.questions.extend(questions)
    plan.total_planned_minutes = round(sum(op.t_batch or 0 for op in plan.ops), 6)
    return route.model_copy(update={"payload": plan, "questions": [*route.questions, *questions]})


def execute(
    kit: Kit,
    as_of: datetime,
    root: Path,
    *,
    plugins: dict[str, str],
    reports: dict[str, Path],
    changes: list[AppliedChange] | None = None,
    base: Path | None = None,
    llm: LLMSettings | None = None,
    api_key: str | None = None,
    run_dir: Path | None = None,
    source_inputs: dict[str, SourceRef] | None = None,
    source_paths: dict[str, Path] | None = None,
    as_of_source: Literal["order", "cli"] = "order",
    control_kit_allowed: bool = False,
    timing: RunTiming | None = None,
    refresh_forecast_explanation: bool = False,
    sketch: str | None = None,
    qwen_api_key: str | None = None,
) -> tuple[Path, Manifest]:
    """Сохраняет самостоятельный прогон с валидированными результатами.

    При `base` агенты A2/A6 берутся из базового прогона, только если отпечаток их входов
    не изменился; иначе они пересчитываются адаптером. A1, A3, A4 и A5 считаются всегда.
    """
    timing = timing or RunTiming()
    llm = llm or LLMSettings()
    env = read_llm_environment() if api_key is None or qwen_api_key is None else {}
    keys = {
        provider: env[API_KEYS[provider]] if key is None else key
        for provider, key in (("anthropic", api_key), ("qwen", qwen_api_key))
    }
    active_provider = llm.effective_provider(keys["anthropic"], keys["qwen"])
    forecast_provider = llm.forecast_provider or ("qwen" if active_provider == "qwen" else "anthropic")
    if reports.keys() & plugins.keys():
        raise ValueError("Для каждой роли укажите JSON-результат или адаптер")
    if "A5" in plugins and "A4" not in plugins:
        raise ValueError("Для подключения A5 требуется адаптер A4")
    previous = read_manifest(base) if base is not None else None
    sketch_target = None
    if sketch is None and previous is not None:
        sketch = previous.sketch
        if sketch not in ("finish", "auto", "none"):
            sketch, sketch_target = "previous", previous.sketch_target
    if sketch not in (None, "finish", "none") and "A5" not in plugins:
        raise ValueError("Для выпуска КЭ требуется агент A5")
    if sketch is None:
        sketch = "finish" if plugins.get("A5") == DEFAULT_PLUGINS["A5"] else "none"

    run_dir = run_dir or new_run_dir(root)
    original_files = source_inputs or kit.files
    snapshots = snapshot_inputs(original_files, run_dir, source_paths)
    kit = kit.model_copy(
        update={
            "files": {
                key: snapshots[key] if key in snapshots and snapshots[key].sha256 == ref.sha256 else ref
                for key, ref in kit.files.items()
            }
        }
    )
    kit = snapshot_telemetry(kit, run_dir)
    telemetry = kit.path("telemetry") if "telemetry" in kit.files else None
    manifest = Manifest(
        kit=kit.folder,
        common=kit.common,
        as_of=as_of,
        as_of_source=as_of_source,
        code_sha256=code_hash(),
        telemetry=telemetry,
        telemetry_snapshot=telemetry.relative_to(run_dir.resolve()).as_posix() if telemetry is not None else None,
        source_inputs=original_files,
        input_snapshots={
            key: Path(ref.file).relative_to(run_dir.resolve()).as_posix() for key, ref in snapshots.items()
        },
        input_hashes={name: ref.sha256 for name, ref in kit.files.items()},
        reports={agent: source_ref(path) for agent, path in reports.items()},
        fingerprints={agent: fingerprint(agent, kit, as_of) for agent in AGENT_INPUTS},
        plugins=plugins,
        changes=changes or [],
        reused_from=base,
        status="running",
        llm=llm,
        control_kit_allowed=control_kit_allowed,
        issues=check_kit(kit),
        sketch=sketch,
        sketch_target=sketch_target,
    )
    results = {}

    def event(agent: str, kind: str, **fields) -> None:
        """Дописывает событие в events.jsonl."""
        record = {"ts": datetime.now(UTC).isoformat(), "agent": agent, "kind": kind, **fields}
        with (run_dir / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def record_result(agent: str, envelope: Envelope, kind: str = "output") -> None:
        """Сохраняет результат агента в файл прогона и пишет событие с sha256."""
        results[agent] = envelope
        save(run_dir / FILES[agent], envelope)
        manifest.outputs[agent] = FILES[agent]
        digest = sha256((run_dir / FILES[agent]).read_bytes()).hexdigest()
        manifest.output_hashes[agent] = digest
        event(agent, kind, file=FILES[agent], sha256=digest)

    def get_explanation(
        agent: str, task: str, facts: dict, provider: str, reuse: bool = False
    ) -> tuple[LLMResult | None, bool, float, float | None]:
        """Получает пояснение из API, заглушки или совпадающего базового прогона."""
        started = perf_counter_ns()
        model = llm.model_for(agent, provider)
        result = None
        if (
            provider in API_PROVIDERS
            and reuse
            and previous is not None
            and (provider != "qwen" or previous.llm.qwen_base_url == llm.qwen_base_url)
        ):
            filename = Path(FILES[agent]).with_suffix(f".{provider}.json").name
            previous_file = participant_path(base / filename)
            try:
                cached = LLMResult.model_validate_json(previous_file.read_text(encoding="utf-8"))
            except (OSError, ValidationError, UnicodeError):
                cached = None
            if (
                cached
                and cached.provider == provider
                and cached.status == "ok"
                and cached.model == model
                and cached.text
            ):
                _, _, prompt_hash = explanation_prompt(task, facts)
                if cached.prompt_sha256 == prompt_hash:
                    result = cached
        reused = result is not None
        requested = provider in API_PROVIDERS and not reused
        key = keys.get(provider)
        if requested and not key:
            return None, False, milliseconds(started, perf_counter_ns()), None
        api_started = perf_counter_ns()
        if result is None:
            result = (
                explain_qwen(model, task, facts, api_key=key, base_url=llm.qwen_base_url)
                if provider == "qwen"
                else explain(model, task, facts, api_key=key)
            )
        finished = perf_counter_ns()
        return (
            result,
            reused,
            milliseconds(started, finished),
            milliseconds(api_started, finished) if requested else None,
        )

    def record_explanation(
        agent: str, result: LLMResult | None, reused: bool, duration_ms: float, api_ms: float | None
    ) -> None:
        """Сохраняет пояснение и длительность его получения в общем журнале."""
        if result is None:
            manifest.llm_status[agent] = "missing_api_key"
            event(agent, "llm", status="missing_api_key", api_requested=False, model=llm.model_for(agent))
            return
        suffix = ".qwen.json" if result.provider == "qwen" else ".anthropic.json"
        filename = Path(FILES[agent]).with_suffix(suffix).name
        save(run_dir / filename, result)
        label = "qwen" if result.provider == "qwen" else "claude"
        manifest.outputs[f"{agent}_{label}"] = filename
        manifest.llm_status[agent] = result.status
        event(
            agent,
            "llm_cache_hit" if reused else "llm",
            provider=result.provider,
            model=result.model,
            status=result.status,
            reason=result.reason,
            duration_ms=duration_ms,
            api_requested=api_ms is not None,
            api_ms=api_ms,
            response_model=result.response_model,
            usage=result.usage if api_ms is not None else None,
        )

    def initial(agent: str) -> tuple[Envelope, str]:
        """Результат A1/A2/A6 и способ его получения (вид события)."""
        if agent in reports:
            manifest.agents[agent] = f"внешний JSON {reports[agent].name}"
            return load_envelope(reports[agent], agent), "external"
        if agent == "A1":
            # A1 считается всегда: правила и причины применимости строятся по данным комплекта.
            manifest.agents[agent] = "пересчёт" if previous is not None else "расчёт"
            return a1_norms.run(kit, sketch=manifest.sketch != "none" and "A5" in plugins), (
                "recomputed" if previous is not None else "output"
            )
        # Кэш из базового прогона только при той же версии кода: иначе агент пересчитывается новым кодом.
        same_inputs = (
            previous is not None
            and previous.code_sha256 == manifest.code_sha256
            and previous.fingerprints.get(agent) == manifest.fingerprints[agent]
        )
        if same_inputs and base is not None:
            path = base / FILES[agent]
            expected = previous.output_hashes.get(agent)
            if expected and path.is_file() and sha256(path.read_bytes()).hexdigest() == expected:
                cached = load_envelope(path, agent)
                if agent != "A6" or not cached.payload.data_quality.get("forecast_unavailable"):
                    manifest.agents[agent] = "из базового прогона (входы не изменились)"
                    return rebase_cached_sources(cached, kit), "cache_hit"
        kind = "recomputed" if previous is not None else "output"
        if same_inputs:
            manifest.agents[agent] = "пересчёт (базовый результат непригоден для кэша)"
        elif previous is not None and previous.code_sha256 != manifest.code_sha256:
            manifest.agents[agent] = "пересчёт (изменилась версия кода)"
        else:
            manifest.agents[agent] = "пересчёт (изменились входы)" if previous is not None else "расчёт"
        spec = plugins.get(agent, DEFAULT_PLUGINS[agent])
        return plugin_result(agent, spec, RunContext(kit, as_of, run_dir)), kind

    def timed_initial(agent: str) -> tuple[Envelope, str]:
        """initial() с замером длительности этапа."""
        with timing.stage(agent):
            return initial(agent)

    save(run_dir / "manifest.json", manifest)
    save(
        run_dir / "00_kit.json",
        {
            "order": kit.order.model_dump(mode="json"),
            "files": {name: ref.model_dump(mode="json") for name, ref in kit.files.items()},
            "relative_files": {
                name: path.relative_to(run_dir.resolve()).as_posix()
                for name in kit.files
                if (path := kit.path(name)).is_relative_to(run_dir.resolve())
            },
            "machines": {key: machine.model_dump(mode="json") for key, machine in kit.machines.items()},
        },
    )
    save(run_dir / "changeset.json", [item.model_dump(mode="json") for item in manifest.changes])
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            pending = {}
            for agent in ("A1", "A2", "A6"):
                event(agent, "started")
                pending[pool.submit(timed_initial, agent)] = agent
            for future in as_completed(pending):
                agent = pending[future]
                try:
                    envelope, kind = future.result()
                    if agent == "A6":
                        manifest.issues.extend(check_forecast(kit, as_of, envelope.payload))
                except Exception as error:
                    event(agent, "failed", message=str(error))
                    if agent != "A6" or agent in reports:
                        raise
                    from cncplan.agents.a6_forecast.agent import unavailable_forecast

                    envelope = unavailable_forecast(kit, as_of, str(error))
                    kind = "recomputed" if previous is not None else "output"
                if agent == "A6" and (reason := envelope.payload.data_quality.get("forecast_unavailable")):
                    manifest.agents[agent] = "резервный отчёт (прогноз недоступен)"
                    manifest.issues.append(f"A6: {reason}")
                    event(agent, "forecast_degraded", reason=reason)
                record_result(agent, envelope, kind)

        if any(question.severity == "blocker" for question in results["A1"].questions):
            raise ValueError("A1: отсутствуют обязательные правила A04")
        geometry = results["A2"].payload
        forecast = results["A6"].payload
        check_geometry(kit, geometry)

        rejected: list[Infeasibility] = []
        process = None
        for iteration in range(1, MAX_ITERATIONS + 1):
            event("A3", "started", iteration=iteration)
            with timing.stage("A3"):
                route = a3_route.run(kit, results["A1"].payload, geometry, forecast, rejected, iteration)
            record_result("A3", route)
            save(run_dir / f"03_route.iter{iteration}.json", route)
            if "A4" not in plugins:
                break
            event("A4", "started", iteration=iteration)
            with timing.stage("A4"):
                process = plugin_result("A4", plugins["A4"], RunContext(kit, as_of, run_dir, results.copy()))
            record_result("A4", process)
            save(run_dir / f"04_process.iter{iteration}.json", process)
            refusals = validate_refusals(route.payload, process.payload.infeasible)
            if not refusals:
                break
            newly_banned = {(item.op_code, item.machine_id) for item in refusals}
            rejected.extend(refusals)
            event("A4", "replan", iteration=iteration, refusals=[item.model_dump() for item in refusals])
            if iteration == MAX_ITERATIONS:
                # Поиск остановлен по лимиту: спорные операции блокируются с причиной и вопросом.
                route = block_refused(route, refusals)
                record_result("A3", route, "replan_limit")
                manifest.issues.append(
                    f"Согласование A3↔A4 остановлено после {MAX_ITERATIONS} итераций; "
                    f"заблокированы: {', '.join(sorted(f'{a}@{b}' for a, b in newly_banned))}"
                )
                # A4 ещё раз на заблокированном маршруте: вместо ОК спорных операций — заглушки
                # с причиной отказа, чтобы 03_route, 04_process и документы совпадали.
                event("A4", "started", iteration=iteration, after="replan_limit")
                with timing.stage("A4"):
                    process = plugin_result("A4", plugins["A4"], RunContext(kit, as_of, run_dir, results.copy()))
                record_result("A4", process, "replan_limit")
                if process.payload.infeasible:
                    manifest.issues.append(
                        "A4 после блокировки по лимиту итераций сообщает отказы: "
                        + ", ".join(sorted(f"{item.op_code}@{item.machine_id}" for item in process.payload.infeasible))
                    )

        checks = check_route(kit, route.payload, process.payload if process else None)
        save(run_dir / "invariants.json", [check.model_dump() for check in checks])
        if any(not check.ok for check in checks):
            manifest.status = "invalid"
        elif any(op.status == "blocked" for op in route.payload.ops):
            manifest.status = "blocked"
        elif "A5" in plugins:
            manifest.status = "complete"
        else:
            manifest.status = "process_only" if process is not None else "route_only"

        if manifest.status != "invalid":
            timing.mark("verified_route")

        if active_provider != "none" and manifest.status != "invalid":
            # Параллельные запросы с одним ключом Qwen могут вызвать HTTP 429 на сервере МАИ.
            with ThreadPoolExecutor(max_workers=1 if active_provider == "qwen" else 2) as pool:
                a1_text = pool.submit(
                    get_explanation,
                    "A1",
                    "Объясни, какие группы нормативных правил использованы и зачем.",
                    norms_facts(results["A1"].payload),
                    active_provider,
                    reuse=same_norms(base, results["A1"]),
                )
                a3_text = pool.submit(
                    get_explanation,
                    "A3",
                    "Объясни выбор оборудования, влияние риска и причины блокировок маршрута.",
                    route_facts(route.payload),
                    active_provider,
                )
                record_explanation("A1", *a1_text.result())
                record_explanation("A3", *a3_text.result())
        if llm.forecast_enabled:
            note, reused, duration_ms, api_ms = get_explanation(
                "A6",
                "Кратко опиши готовые оценки риска и ключевые факторы. Если оценки нет, укажи статус. "
                "Не называй причины отказа и не рекомендуй выбор станка.",
                forecast_facts(forecast),
                forecast_provider,
                reuse=not refresh_forecast_explanation,
            )
            if note is not None and note.status == "fallback":
                note = note.model_copy(update={"text": local_forecast_explanation(forecast)})
            record_explanation("A6", note, reused, duration_ms, api_ms)
        if any(status != "missing_api_key" for status in manifest.llm_status.values()):
            timing.mark("explanations_finished")

        if "A5" in plugins and manifest.status != "invalid":
            assert process is not None  # A5 подключается только при наличии A4.
            event("A5", "started")
            (run_dir / "out").mkdir()
            # A5 читает manifest.json из папки прогона: сохраняем актуальное состояние до выпуска.
            save(run_dir / "manifest.json", manifest)
            with timing.stage("A5"):
                docs = plugin_result("A5", plugins["A5"], RunContext(kit, as_of, run_dir, results.copy()))
            record_result("A5", docs)
            timing.mark("documents_saved")
            manifest.sketch_result = getattr(docs.payload, "sketch", None)
            if manifest.sketch_result and manifest.sketch_result.get("target"):
                manifest.sketch_target = manifest.sketch_result["target"]
            checks.extend((check_inspection_coverage(kit, process.payload), check_documents(run_dir, docs.payload)))
            save(run_dir / "invariants.json", [check.model_dump() for check in checks])
            if any(not check.ok for check in checks):
                manifest.status = "invalid"
        elif manifest.sketch != "none" and manifest.status == "invalid":
            manifest.sketch_result = {"status": "unavailable", "reason": "Проверка итогового маршрута не пройдена."}
        for agent in ("A3", "A4", "A5"):
            if agent in results:
                manifest.agents[agent] = "расчёт"
        questions = [question for result in results.values() for question in result.questions]
        manifest.readiness = assess_readiness(
            kit,
            route.payload,
            process.payload if process else None,
            questions,
            checks,
            docs_generated="A5" in results,
        )
        save(run_dir / "questions.json", [question.model_dump() for question in questions])
    except Exception as error:
        manifest.status = "failed"
        event("runner", "failed", message=str(error))
        raise
    finally:
        save(run_dir / "issues.json", manifest.issues)
        save(run_dir / "manifest.json", manifest)
        save(run_dir / "timing.json", timing.snapshot())
    return run_dir, manifest


def release_documents(base: Path, root: Path, op: str, *, control_kit_allowed: bool = False) -> tuple[Path, Manifest]:
    """Повторно выпускает только A5 по проверенным снимкам и итоговым результатам."""
    base = participant_path(base)
    manifest = read_manifest(base)
    if manifest.status not in {"complete", "blocked"} or manifest.documents_from or "A5" not in manifest.outputs:
        raise ValueError("Для КЭ нужен завершённый прогон с итоговыми документами A5.")
    if manifest.code_sha256 != code_hash():
        raise ValueError("Код изменился. Выполните базовый прогон этой версией.")
    root = participant_path(root)
    if root.is_relative_to(base):
        raise ValueError("Укажите папку выпуска вне исходного прогона.")
    kit_path = participant_path(base / "00_kit.json")
    saved_kit = json.loads(kit_path.read_text(encoding="utf-8"))
    paths = {key: Path(item["file"]) for key, item in saved_kit["files"].items()}
    for key, name in saved_kit.get("relative_files", {}).items():
        target = participant_path(base / name)
        if not target.is_relative_to(base / "inputs"):
            raise ValueError(f"{key}: снимок вне папки входных файлов.")
        paths[key] = target
    if {key: source_ref(path).sha256 for key, path in paths.items()} != manifest.input_hashes:
        raise ValueError("Файлы действующего комплекта изменились после расчёта. Выполните новый прогон.")
    as_of = manifest.as_of if manifest.as_of_source == "cli" else None
    kit = build_kit(manifest.kit, manifest.common, paths, as_of)
    results = {}
    for agent in ("A1", "A2", "A3", "A4", "A6"):
        path = participant_path(base / FILES[agent])
        if sha256(path.read_bytes()).hexdigest() != manifest.output_hashes.get(agent):
            raise ValueError(f"{agent}: изменился файл результата базового прогона.")
        results[agent] = rebase_cached_sources(load_envelope(path, agent), kit)
    check_geometry(kit, results["A2"].payload)
    run_dir = new_run_dir(root)
    manifest = manifest.model_copy(
        update={
            "documents_from": base,
            "sketch": op,
            "sketch_result": None,
            "sketch_target": None,
            "agents": {"A5": "повторный выпуск"},
            "outputs": {},
            "output_hashes": {},
            "input_snapshots": {},
            "telemetry_snapshot": None,
            "control_kit_allowed": control_kit_allowed,
        }
    )
    save(run_dir / "manifest.json", manifest)
    try:
        result = plugin_result("A5", manifest.plugins["A5"], RunContext(kit, manifest.as_of, run_dir, results))
        validation = check_documents(run_dir, result.payload)
        if not validation.ok:
            raise ValueError(" ".join(validation.details))
        manifest.sketch_result = getattr(result.payload, "sketch", None)
        if manifest.sketch_result:
            manifest.sketch_target = manifest.sketch_result.get("target")
        path = run_dir / FILES["A5"]
        save(path, result)
        manifest.outputs["A5"] = FILES["A5"]
        manifest.output_hashes["A5"] = sha256(path.read_bytes()).hexdigest()
    except Exception:
        manifest.status = "failed"
        raise
    finally:
        save(run_dir / "manifest.json", manifest)
    return run_dir, manifest


def same_norms(base: Path | None, current: Envelope) -> bool:
    """Совпадает ли результат A1 с базовым прогоном: только тогда LLM-пояснение A1 берётся из базы."""
    if base is None:
        return False
    path = participant_path(base / FILES["A1"])
    if not path.is_file():
        return False
    previous = Envelope[NormsReport].model_validate_json(path.read_text(encoding="utf-8"))
    return norms_facts(previous.payload) == norms_facts(current.payload)


def read_manifest(run_dir: Path) -> Manifest:
    """Читает manifest.json прогона."""
    path = participant_path(run_dir / "manifest.json")
    return Manifest.model_validate_json(path.read_text(encoding="utf-8"))


def read_route(run_dir: Path) -> RoutePlan:
    """Читает итоговый маршрут прогона."""
    path = participant_path(run_dir / FILES["A3"])
    return Envelope[RoutePlan].model_validate_json(path.read_text(encoding="utf-8")).payload


def agent_facts(agent: str, payload: dict) -> str:
    """Короткая характеристика результата агента для сводки цепочки."""
    if agent == "A1":
        return f"правил: {len(payload.get('rules') or [])}"
    if agent == "A2":
        return f"элементов: {len(payload.get('features') or [])}, связей: {len(payload.get('links') or [])}"
    if agent == "A6":
        return "; ".join(
            f"{item['machine_id']} {format_risk(item.get('risk'))} ({item.get('level') or 'unknown'})"
            for item in payload.get("forecasts") or []
        )
    if agent == "A3":
        ops = payload.get("ops") or []
        blocked = sum(op.get("status") == "blocked" for op in ops)
        return f"операций: {len(ops)}, заблокировано: {blocked}, итерация: {payload.get('iteration')}"
    if agent == "A4":
        return f"ОК: {len(payload.get('op_cards') or [])}, отказов: {len(payload.get('infeasible') or [])}"
    return f"файлов: {len(payload.get('files') or [])} в out/"


def chain_summary(run_dir: Path, manifest: Manifest) -> list[str]:
    """Сводка передачи данных: агент → файл результата → как получен и что внутри."""
    lines = [f"Цепочка агентов ({run_dir}):"]
    for agent in ("A1", "A2", "A6", "A3", "A4", "A5"):
        name = f"{agent} {AGENT_NAMES[agent]}"
        file = manifest.outputs.get(agent)
        if file is None or not (run_dir / file).is_file():
            lines.append(f"  {name:<14} → не запускался")
            continue
        data = json.loads((run_dir / file).read_text(encoding="utf-8"))
        how = manifest.agents.get(agent, "расчёт")
        questions = len(data.get("questions") or [])
        lines.append(
            f"  {name:<14} → {file:<17} {how}; {agent_facts(agent, data.get('payload') or {})}; вопросов: {questions}"
        )
    lines.append(f"Статус: {manifest.status}; замечаний к входам: {len(manifest.issues)}")
    if manifest.readiness is not None:
        lines.append(f"Готовность к исполнению: {manifest.readiness.status}")
        lines.extend(f"  {item.code}: {', '.join(item.details)}" for item in manifest.readiness.reasons)
    lines.extend(f"  ! {issue}" for issue in manifest.issues)
    return lines
