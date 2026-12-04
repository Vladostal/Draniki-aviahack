"""Параллельный старт A1/A2/A6, согласование A3/A4 и выпуск результата."""

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, Field

from cncplan.agents import a1_norms, a3_route
from cncplan.contracts.common import Envelope
from cncplan.contracts.forecast import ForecastReport
from cncplan.contracts.geometry import GeometryReport
from cncplan.contracts.norms import NormsReport
from cncplan.contracts.route import DocsReport, ProcessPlan, RoutePlan
from cncplan.io.change_applier import AppliedChange
from cncplan.io.kit_loader import Kit, participant_path
from cncplan.llm.facts import norms_facts, route_facts
from cncplan.llm.provider import ClaudeResult, LLMSettings, explain, read_llm_environment

from .checks import check_forecast, check_geometry, check_kit, check_route

FILES = {
    "A1": "01_norms.json", "A2": "02_geometry.json", "A6": "06_forecast.json",
    "A3": "03_route.json", "A4": "04_process.json", "A5": "05_docs.json",
}
MODELS = {"A2": GeometryReport, "A4": ProcessPlan, "A5": DocsReport, "A6": ForecastReport}
MAX_ITERATIONS = 5


@dataclass(frozen=True)
class RunContext:
    """Данные, которые получает подключаемый агент."""

    kit: Kit
    as_of: datetime
    run_dir: Path
    results: dict[str, Envelope] = field(default_factory=dict)


class Manifest(BaseModel):
    kit: Path
    common: Path
    as_of: AwareDatetime
    telemetry: Path | None = None
    input_hashes: dict[str, str]
    code_sha256: str
    plugins: dict[str, str]
    changes: list[AppliedChange]
    reused_from: Path | None = None
    status: str
    outputs: dict[str, str] = Field(default_factory=dict)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    llm_status: dict[str, str] = Field(default_factory=dict)


def save(path: Path, value: BaseModel | dict | list) -> None:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def code_hash() -> str:
    root = Path(__file__).resolve().parents[1]
    digest = sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def load_envelope(path: Path, agent: str) -> Envelope:
    payload = json.loads(participant_path(path).read_text(encoding="utf-8-sig"))
    return validated_result(agent, payload)


def validated_result(agent: str, value: BaseModel | dict) -> Envelope:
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
    module, delimiter, function = spec.partition(":")
    if not delimiter or not module or not function:
        raise ValueError("Адаптер задаётся в формате пакет.модуль:функция")
    handler = getattr(import_module(module), function)
    isolated = RunContext(
        ctx.kit.model_copy(deep=True), ctx.as_of, ctx.run_dir,
        {key: result.model_copy(deep=True) for key, result in ctx.results.items()},
    )
    return validated_result(agent, handler(isolated))


def execute(
    kit: Kit, as_of: datetime, root: Path, *, plugins: dict[str, str],
    reports: dict[str, Path], changes: list[AppliedChange] | None = None,
    base: Path | None = None, llm: LLMSettings | None = None, api_key: str | None = None,
) -> tuple[Path, Manifest]:
    """Сохраняет самостоятельный прогон с валидированными результатами."""
    llm = llm or LLMSettings()
    if api_key is None:
        api_key = read_llm_environment()["ANTHROPIC_API_KEY"]
    active_provider = llm.effective_provider(api_key)
    check_kit(kit)
    if reports.keys() & plugins.keys():
        raise ValueError("Для каждой роли укажите JSON-результат или адаптер")
    for agent in ("A2", "A6"):
        if base is None and agent not in reports and agent not in plugins:
            raise ValueError(f"Для запуска нужен результат {agent} или его адаптер --agent")
    if "A5" in plugins and "A4" not in plugins:
        raise ValueError("Для подключения A5 требуется адаптер A4")

    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    run_dir = participant_path(root) / f"{now}-{uuid4().hex[:8]}"
    run_dir.mkdir(parents=True)
    manifest = Manifest(
        kit=kit.folder, common=kit.common, as_of=as_of, code_sha256=code_hash(),
        telemetry=kit.path("telemetry") if "telemetry" in kit.files else None,
        input_hashes={name: ref.sha256 for name, ref in kit.files.items()},
        plugins=plugins, changes=changes or [], reused_from=base, status="running", llm=llm,
    )
    results = {}

    def event(agent: str, kind: str, **fields) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(), "agent": agent, "kind": kind, **fields}
        with (run_dir / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def record_result(agent: str, envelope: Envelope, kind: str = "output") -> None:
        results[agent] = envelope
        save(run_dir / FILES[agent], envelope)
        manifest.outputs[agent] = FILES[agent]
        event(agent, kind, file=FILES[agent])

    def record_explanation(agent: str, task: str, facts: dict, reuse: bool = False) -> None:
        filename = Path(FILES[agent]).with_suffix(".anthropic.json").name
        model = llm.model_for(agent)
        result = None
        if active_provider == "anthropic" and reuse and base is not None:
            previous = participant_path(base / filename)
            if previous.is_file():
                cached = ClaudeResult.model_validate_json(previous.read_text(encoding="utf-8"))
                if cached.status == "ok" and cached.model == model:
                    result = cached
        reused = result is not None
        if result is None:
            result = explain(model, task, facts, api_key=api_key if active_provider == "anthropic" else None)
        save(run_dir / filename, result)
        manifest.outputs[f"{agent}_claude"] = filename
        manifest.llm_status[agent] = result.status
        event(
            agent, "llm_cache_hit" if reused else "llm", provider=result.provider,
            model=model, status=result.status, reason=result.reason,
        )

    def initial(agent: str) -> Envelope:
        if agent in reports:
            return load_envelope(reports[agent], agent)
        if base is not None:
            if agent == "A1":
                return Envelope[NormsReport].model_validate_json(
                    (base / FILES["A1"]).read_text(encoding="utf-8")
                )
            return load_envelope(base / FILES[agent], agent)
        if agent == "A1":
            return a1_norms.run(kit)
        return plugin_result(agent, plugins[agent], RunContext(kit, as_of, run_dir))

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
                pending[pool.submit(initial, agent)] = agent
            for future in as_completed(pending):
                agent = pending[future]
                record_result(agent, future.result(), "cache_hit" if base and agent not in reports else "output")

        if any(question.severity == "blocker" for question in results["A1"].questions):
            raise ValueError("A1: отсутствуют обязательные правила A04")
        geometry = results["A2"].payload
        forecast = results["A6"].payload
        check_geometry(kit, geometry)
        check_forecast(kit, as_of, forecast)

        banned: set[tuple[str, str]] = set()
        process = None
        unresolved = False
        for iteration in range(1, MAX_ITERATIONS + 1):
            event("A3", "started", iteration=iteration)
            route = a3_route.run(kit, results["A1"].payload, geometry, forecast, banned, iteration)
            record_result("A3", route)
            save(run_dir / f"03_route.iter{iteration}.json", route)
            if "A4" not in plugins:
                break
            event("A4", "started", iteration=iteration)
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
            banned.update(newly_banned)
            event("A4", "replan", iteration=iteration, refusals=[item.model_dump() for item in refusals])
            unresolved = iteration == MAX_ITERATIONS

        checks = check_route(kit, route.payload, process.payload if process and not unresolved else None)
        save(run_dir / "invariants.json", [check.model_dump() for check in checks])
        if unresolved or any(not check.ok for check in checks):
            manifest.status = "invalid"
        elif any(op.status == "blocked" for op in route.payload.ops):
            manifest.status = "blocked"
        elif "A5" in plugins:
            manifest.status = "complete"
        else:
            manifest.status = "process_only" if process is not None else "route_only"

        if active_provider != "none" and manifest.status != "invalid":
            record_explanation(
                "A1", "Объясни, какие группы нормативных правил использованы и зачем.",
                norms_facts(results["A1"].payload), reuse=True,
            )
            record_explanation(
                "A3", "Объясни выбор оборудования, влияние риска и причины блокировок маршрута.",
                route_facts(route.payload),
            )

        if "A5" in plugins and manifest.status != "invalid":
            event("A5", "started")
            (run_dir / "out").mkdir()
            record_result("A5", plugin_result("A5", plugins["A5"], RunContext(kit, as_of, run_dir, results.copy())))
        save(run_dir / "questions.json", [
            question.model_dump() for result in results.values() for question in result.questions
        ])
    except Exception as error:
        manifest.status = "failed"
        event("runner", "failed", message=str(error))
        raise
    finally:
        save(run_dir / "manifest.json", manifest)
    return run_dir, manifest


def read_manifest(run_dir: Path) -> Manifest:
    path = participant_path(run_dir / "manifest.json")
    return Manifest.model_validate_json(path.read_text(encoding="utf-8"))


def read_route(run_dir: Path) -> RoutePlan:
    path = participant_path(run_dir / FILES["A3"])
    return Envelope[RoutePlan].model_validate_json(path.read_text(encoding="utf-8")).payload
