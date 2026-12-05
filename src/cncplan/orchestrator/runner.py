"""Параллельный старт A1/A2/A6, согласование A3/A4 и выпуск результата."""

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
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
from cncplan.io.kit_loader import Kit, participant_path, source_ref
from cncplan.llm.facts import forecast_facts, norms_facts, route_facts
from cncplan.llm.provider import ClaudeResult, LLMSettings, explain, explanation_prompt, read_llm_environment

from .checks import check_forecast, check_geometry, check_kit, check_route
from .timing import RunTiming, milliseconds

FILES = {
    "A1": "01_norms.json", "A2": "02_geometry.json", "A6": "06_forecast.json",
    "A3": "03_route.json", "A4": "04_process.json", "A5": "05_docs.json",
}
MODELS = {"A2": GeometryReport, "A4": ProcessPlan, "A5": DocsReport, "A6": ForecastReport}
# Встроенные адаптеры: `cncplan run --kit X` без флагов запускает все шесть агентов.
DEFAULT_PLUGINS = {
    "A2": "cncplan.agents.a2_geometry.agent:run",
    "A4": "cncplan.agents.a4_process.agent:run",
    "A5": "cncplan.agents.a5_docs.agent:run",
    "A6": "cncplan.agents.a6_forecast.agent:run",
}
AGENT_NAMES = {
    "A1": "Нормативы", "A2": "Геометрия", "A6": "Прогноз ML",
    "A3": "Маршрут", "A4": "Переходы", "A5": "Документы",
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
    source_inputs: dict[str, SourceRef] = Field(default_factory=dict)
    input_hashes: dict[str, str]
    reports: dict[str, SourceRef] = Field(default_factory=dict)
    fingerprints: dict[str, str] = Field(default_factory=dict)
    code_sha256: str
    plugins: dict[str, str]
    changes: list[AppliedChange]
    reused_from: Path | None = None
    control_kit_allowed: bool = False
    status: str
    agents: dict[str, str] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)
    outputs: dict[str, str] = Field(default_factory=dict)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    llm_status: dict[str, str] = Field(default_factory=dict)


def save(path: Path, value: BaseModel | dict | list) -> None:
    """Сохраняет модель или JSON-значение с отступами (UTF-8)."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def code_hash() -> str:
    """Хеш исходного кода пакета и uv.lock (версии библиотек): rerun разрешён только той же версией."""
    root = Path(__file__).resolve().parents[1]
    digest = sha256()
    for path in sorted(root.rglob("*.py")):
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
        # Импорт ленивый: модуль A6 тянет numpy/sklearn.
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


def validated_result(agent: str, value: BaseModel | dict) -> Envelope:
    """Приводит результат агента к Envelope и проверяет, что он от нужного агента."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="python")
    if not isinstance(value, dict):
        raise ValueError(f"{agent}: ожидается JSON-объект результата")
    if "payload" not in value:
        value = {"agent": agent, "version": "external", "payload": value}
    result = Envelope[MODELS[agent]].model_validate(value)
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
        ctx.kit.model_copy(deep=True), ctx.as_of, ctx.run_dir,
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
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    run_dir = participant_path(root) / f"{now}-{uuid4().hex[:8]}"
    run_dir.mkdir(parents=True)
    return run_dir


def block_refused(route: Envelope[RoutePlan], refusals: list[Infeasibility]) -> Envelope[RoutePlan]:
    """После исчерпания итераций A3↔A4 блокирует операции, от которых A4 всё ещё отказывается."""
    reasons = {(item.op_code, item.machine_id): item for item in refusals}
    plan = route.payload.model_copy(deep=True)
    questions = []
    for op in plan.ops:
        refusal = reasons.get((op.op_code, op.machine_id))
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
        questions.append(Question(
            qid=f"runner-{op.key}", origin_agent="runner", severity="blocker",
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
        ))
    plan.questions.extend(questions)
    plan.total_planned_minutes = round(sum(op.t_batch or 0 for op in plan.ops), 6)
    return route.model_copy(update={"payload": plan, "questions": [*route.questions, *questions]})


def execute(
    kit: Kit, as_of: datetime, root: Path, *, plugins: dict[str, str],
    reports: dict[str, Path], changes: list[AppliedChange] | None = None,
    base: Path | None = None, llm: LLMSettings | None = None, api_key: str | None = None,
    run_dir: Path | None = None, source_inputs: dict[str, SourceRef] | None = None,
    as_of_source: Literal["order", "cli"] = "order", control_kit_allowed: bool = False,
    timing: RunTiming | None = None,
    refresh_forecast_explanation: bool = False,
) -> tuple[Path, Manifest]:
    """Сохраняет самостоятельный прогон с валидированными результатами.

    При `base` агенты A2/A6 берутся из базового прогона, только если отпечаток их входов
    не изменился; иначе они пересчитываются адаптером. A1, A3, A4 и A5 считаются всегда.
    """
    timing = timing or RunTiming()
    llm = llm or LLMSettings()
    if api_key is None:
        api_key = read_llm_environment()["ANTHROPIC_API_KEY"]
    active_provider = llm.effective_provider(api_key)
    if reports.keys() & plugins.keys():
        raise ValueError("Для каждой роли укажите JSON-результат или адаптер")
    if "A5" in plugins and "A4" not in plugins:
        raise ValueError("Для подключения A5 требуется адаптер A4")
    previous = read_manifest(base) if base is not None else None

    run_dir = run_dir or new_run_dir(root)
    manifest = Manifest(
        kit=kit.folder, common=kit.common, as_of=as_of, as_of_source=as_of_source, code_sha256=code_hash(),
        telemetry=kit.path("telemetry") if "telemetry" in kit.files else None,
        source_inputs=source_inputs or kit.files,
        input_hashes={name: ref.sha256 for name, ref in kit.files.items()},
        reports={agent: source_ref(path) for agent, path in reports.items()},
        fingerprints={agent: fingerprint(agent, kit, as_of) for agent in AGENT_INPUTS},
        plugins=plugins, changes=changes or [], reused_from=base, status="running", llm=llm,
        control_kit_allowed=control_kit_allowed, issues=check_kit(kit),
    )
    results = {}

    def event(agent: str, kind: str, **fields) -> None:
        """Дописывает событие в events.jsonl."""
        record = {"ts": datetime.now(timezone.utc).isoformat(), "agent": agent, "kind": kind, **fields}
        with (run_dir / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def record_result(agent: str, envelope: Envelope, kind: str = "output") -> None:
        """Сохраняет результат агента в файл прогона и пишет событие с sha256."""
        results[agent] = envelope
        save(run_dir / FILES[agent], envelope)
        manifest.outputs[agent] = FILES[agent]
        digest = sha256((run_dir / FILES[agent]).read_bytes()).hexdigest()
        event(agent, kind, file=FILES[agent], sha256=digest)

    def record_explanation(agent: str, task: str, facts: dict, provider: str, reuse: bool = False) -> None:
        """Сохраняет LLM-пояснение агента (или берёт его из базы при rerun)."""
        filename = Path(FILES[agent]).with_suffix(".anthropic.json").name
        model = llm.model_for(agent)
        result = None
        if provider == "anthropic" and reuse and base is not None:
            previous_file = participant_path(base / filename)
            try:
                cached = ClaudeResult.model_validate_json(previous_file.read_text(encoding="utf-8"))
            except (OSError, ValidationError, UnicodeError):
                cached = None
            if cached and cached.provider == provider and cached.status == "ok" and cached.model == model and cached.text:
                _, _, prompt_hash = explanation_prompt(task, facts)
                if cached.prompt_sha256 == prompt_hash:
                    result = cached
        reused = result is not None
        requested = provider == "anthropic" and not reused
        if requested and not api_key:
            manifest.llm_status[agent] = "missing_api_key"
            event(agent, "llm", status="missing_api_key", api_requested=False, model=model)
            return
        started = perf_counter_ns()
        if result is None:
            result = explain(model, task, facts, api_key=api_key if requested else None)
        api_ms = milliseconds(started, perf_counter_ns()) if requested else None
        save(run_dir / filename, result)
        manifest.outputs[f"{agent}_claude"] = filename
        manifest.llm_status[agent] = result.status
        event(
            agent, "llm_cache_hit" if reused else "llm", provider=result.provider,
            model=model, status=result.status, reason=result.reason,
            api_requested=requested, api_ms=api_ms, response_model=result.response_model,
            usage=result.usage if requested else None,
        )

    def initial(agent: str) -> tuple[Envelope, str]:
        """Результат A1/A2/A6 и способ его получения (вид события)."""
        if agent in reports:
            manifest.agents[agent] = f"внешний JSON {reports[agent].name}"
            return load_envelope(reports[agent], agent), "external"
        if agent == "A1":
            # A1 считается всегда: правила и причины применимости строятся по данным комплекта.
            manifest.agents[agent] = "пересчёт" if previous is not None else "расчёт"
            return a1_norms.run(kit), "recomputed" if previous is not None else "output"
        same_inputs = (
            previous is not None and previous.fingerprints.get(agent) == manifest.fingerprints[agent]
            and (base / FILES[agent]).is_file()
        )
        if same_inputs:
            manifest.agents[agent] = "из базового прогона (входы не изменились)"
            return load_envelope(base / FILES[agent], agent), "cache_hit"
        kind = "recomputed" if previous is not None else "output"
        manifest.agents[agent] = "пересчёт (изменились входы)" if previous is not None else "расчёт"
        spec = plugins.get(agent, DEFAULT_PLUGINS[agent])
        return plugin_result(agent, spec, RunContext(kit, as_of, run_dir)), kind

    def timed_initial(agent: str) -> tuple[Envelope, str]:
        with timing.stage(agent):
            return initial(agent)

    save(run_dir / "manifest.json", manifest)
    save(run_dir / "00_kit.json", {
        "order": kit.order.model_dump(mode="json"),
        "files": {name: ref.model_dump(mode="json") for name, ref in kit.files.items()},
        "machines": {key: machine.model_dump(mode="json") for key, machine in kit.machines.items()},
    })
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
                except Exception as error:
                    event(agent, "failed", message=str(error))
                    raise
                record_result(agent, envelope, kind)

        if any(question.severity == "blocker" for question in results["A1"].questions):
            raise ValueError("A1: отсутствуют обязательные правила A04")
        geometry = results["A2"].payload
        forecast = results["A6"].payload
        check_geometry(kit, geometry)
        manifest.issues.extend(check_forecast(kit, as_of, forecast))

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
            refusals = process.payload.infeasible
            if not refusals:
                break
            newly_banned = {(item.op_code, item.machine_id) for item in refusals}
            assigned = {(op.op_code, op.machine_id) for op in route.payload.ops if op.machine_id}
            if newly_banned - assigned:
                raise ValueError("A4: отклонённая пара отсутствует в текущем маршруте")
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
                        "A4 после блокировки по лимиту итераций сообщает отказы: " + ", ".join(
                            sorted(f"{item.op_code}@{item.machine_id}" for item in process.payload.infeasible))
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
            record_explanation(
                "A1", "Объясни, какие группы нормативных правил использованы и зачем.",
                norms_facts(results["A1"].payload), active_provider, reuse=same_norms(base, results["A1"]),
            )
            record_explanation(
                "A3", "Объясни выбор оборудования, влияние риска и причины блокировок маршрута.",
                route_facts(route.payload), active_provider,
            )
        if llm.forecast_enabled:
            record_explanation(
                "A6", "Кратко опиши готовые оценки риска и ключевые факторы. Если оценки нет, укажи статус. "
                "Не называй причины отказа и не рекомендуй выбор станка.",
                forecast_facts(forecast), "anthropic", reuse=not refresh_forecast_explanation,
            )
        if any(status != "missing_api_key" for status in manifest.llm_status.values()):
            timing.mark("explanations_finished")

        if "A5" in plugins and manifest.status != "invalid":
            event("A5", "started")
            (run_dir / "out").mkdir()
            # A5 читает manifest.json из папки прогона: сохраняем актуальное состояние до выпуска.
            save(run_dir / "manifest.json", manifest)
            with timing.stage("A5"):
                result = plugin_result("A5", plugins["A5"], RunContext(kit, as_of, run_dir, results.copy()))
            record_result("A5", result)
            timing.mark("documents_saved")
        for agent in ("A3", "A4", "A5"):
            if agent in results:
                manifest.agents[agent] = "расчёт"
        save(run_dir / "questions.json", [
            question.model_dump() for result in results.values() for question in result.questions
        ])
    except Exception as error:
        manifest.status = "failed"
        event("runner", "failed", message=str(error))
        raise
    finally:
        save(run_dir / "issues.json", manifest.issues)
        save(run_dir / "manifest.json", manifest)
        save(run_dir / "timing.json", timing.snapshot())
    return run_dir, manifest


def same_norms(base: Path | None, current: Envelope) -> bool:
    """Совпадает ли результат A1 с базовым прогоном: только тогда LLM-пояснение A1 берётся из базы."""
    if base is None:
        return False
    path = participant_path(base / FILES["A1"])
    if not path.is_file():
        return False
    previous = Envelope[NormsReport].model_validate_json(path.read_text(encoding="utf-8"))
    return previous.payload.model_dump(mode="json") == current.payload.model_dump(mode="json")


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
            f"  {name:<14} → {file:<17} {how}; {agent_facts(agent, data.get('payload') or {})}; "
            f"вопросов: {questions}"
        )
    lines.append(f"Статус: {manifest.status}; замечаний к входам: {len(manifest.issues)}")
    lines.extend(f"  ! {issue}" for issue in manifest.issues)
    return lines
