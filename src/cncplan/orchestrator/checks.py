"""Проверки комплекта, результатов агентов и согласованности маршрута."""

from datetime import datetime
from hashlib import sha256
from itertools import pairwise
from math import isfinite
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from cncplan.agents.a4_process.tables import limits
from cncplan.contracts.common import Question
from cncplan.contracts.forecast import ForecastReport
from cncplan.contracts.geometry import GeometryReport
from cncplan.contracts.route import DocsReport, ProcessPlan, RoutePlan
from cncplan.io.kit_loader import Kit


class Check(BaseModel):
    """Результат одной проверки инварианта прогона."""

    check_id: str
    ok: bool
    details: list[str]


class ReadinessFinding(BaseModel):
    """Машиночитаемая причина, по которой комплект требует проверки или заблокирован."""

    code: str
    details: list[str]


class Readiness(BaseModel):
    """Оценка готовности расчёта к передаче технологу для исполнения."""

    status: Literal["ready", "review_required", "blocked", "not_evaluated"]
    reasons: list[ReadinessFinding] = Field(default_factory=list)


def assess_readiness(
    kit: Kit,
    route: RoutePlan,
    process: ProcessPlan | None,
    questions: list[Question],
    checks: list[Check],
    *,
    docs_generated: bool,
) -> Readiness:
    """Выводит готовность из проверок, фактических назначений и вопросов технологу."""
    cards = [*process.op_cards, process.inspection_card] if process is not None else []
    blocked = {op.seq for op in route.ops if op.status == "blocked"}
    blocked.update(str(card.get("seq")) for card in cards if card.get("status") == "blocked")
    failures = [ReadinessFinding(code=check.check_id, details=check.details) for check in checks if not check.ok]
    if blocked:
        failures.append(ReadinessFinding(code="blocked_operations", details=sorted(blocked)))
    if process is not None and process.infeasible:
        failures.append(
            ReadinessFinding(
                code="unresolved_feasibility",
                details=[f"{item.op_code}@{item.machine_id}: {item.reason_code}" for item in process.infeasible],
            )
        )
    blockers = [question.qid for question in questions if question.severity == "blocker"]
    if blockers:
        failures.append(ReadinessFinding(code="blocking_questions", details=blockers))
    if failures:
        return Readiness(status="blocked", reasons=failures)
    if not docs_generated:
        return Readiness(
            status="not_evaluated",
            reasons=[
                ReadinessFinding(code="documents_not_generated", details=["Полный комплект A5 не выпущен."]),
            ],
        )

    conditional = {op.seq for op in route.ops if op.status == "conditional"}
    conditional.update(str(card.get("seq")) for card in cards if card.get("status") == "conditional")
    reasons = []
    if conditional:
        reasons.append(ReadinessFinding(code="conditional_operations", details=sorted(conditional)))
    if process is not None and (unverified := unverified_measurements(kit, process)):
        reasons.append(ReadinessFinding(code="unverified_measurements", details=unverified))
    warnings = [question.qid for question in questions if question.severity == "warn"]
    if warnings:
        reasons.append(ReadinessFinding(code="technologist_review", details=warnings))
    return Readiness(status="review_required" if reasons else "ready", reasons=reasons)


def unverified_measurements(kit: Kit, process: ProcessPlan) -> list[str]:
    """Проверяет статус СИ, пределы и происхождение числовых строк ОК ТК независимо от вопросов A4."""
    measurements = []
    for line in process.inspection_card.get("lines") or []:
        requirement = line["requirement_id"]
        row = kit.requirements[requirement]
        expected = limits(row)
        if not expected.numeric:
            continue
        bounds = [line.get(k) for k in ("lower", "upper") if line.get(k) is not None]
        sources = line.get("sources") or []
        instrument = row.get("measurement_id")
        trace = {(source.get("sha256"), source.get("row_key")) for source in sources if isinstance(source, dict)}
        if (
            line.get("instrument_ok") is not True
            or not instrument
            or instrument not in kit.resources
            or line.get("instrument_id") != instrument
            or not line.get("criterion_text")
            or not bounds
            or (line.get("lower"), line.get("upper")) != (expected.lower, expected.upper)
            or any(type(value) not in {int, float} or not isfinite(value) for value in bounds)
            or (len(bounds) == 2 and bounds[0] > bounds[1])
            or (kit.files["A02"].sha256, requirement) not in trace
            or (kit.files["A06_01"].sha256, instrument) not in trace
        ):
            measurements.append(requirement)
    return measurements


def check_inspection_coverage(kit: Kit, process: ProcessPlan) -> Check:
    """Каждой строке A02 соответствует ровно одна строка ОК ТК, в том числе при блокировке контроля."""
    seen = set()
    details = []
    for line in process.inspection_card.get("lines") or []:
        requirement = line.get("requirement_id") if isinstance(line, dict) else None
        if not isinstance(requirement, str) or requirement not in kit.requirements or requirement in seen:
            details.append(f"ОК ТК: неизвестное или повторное требование {requirement}.")
        else:
            seen.add(requirement)
    details.extend(f"ОК ТК: нет строки для {requirement}." for requirement in sorted(kit.requirements.keys() - seen))
    return Check(check_id="inspection_covers_requirements", ok=not details, details=details)


def check_documents(run_dir: Path, docs: DocsReport) -> Check:
    """Проверяет ссылки МК, обязательные документы и файлы, заявленные адаптером A5."""
    details = [] if docs.links_ok is True else ["A5 не подтвердил ссылки МК на карты."]
    required = {"МК", "ОК ТК", "A07_02", "Сводка исходных данных", "Вопросы технологу"}
    seen = set()
    out = (run_dir / "out").resolve()
    for item in docs.files:
        name = item.get("path")
        if not isinstance(name, str) or not name:
            details.append("A5: в перечне есть документ без пути.")
            continue
        path = (run_dir / name).resolve()
        if Path(name).anchor or not path.is_relative_to(out) or path in seen:
            details.append(f"A5: недопустимый или повторный путь {name}.")
            continue
        seen.add(path)
        if not path.is_file():
            details.append(f"A5: нет заявленного файла {name}.")
            continue
        if sha256(path.read_bytes()).hexdigest() != item.get("sha256"):
            details.append(f"A5: SHA-256 файла {name} не совпадает с отчётом.")
            continue
        kind = item.get("kind")
        if isinstance(kind, str):
            required.discard(kind)
    details.extend(f"A5: отсутствует обязательный документ {kind}." for kind in sorted(required))
    return Check(check_id="documents_verified", ok=not details, details=details)


def check_kit(kit: Kit) -> list[str]:
    """Проблемы справочников комплекта списком; прогон не прерывают, операции блокируют A3/A4."""
    issues = []
    for operation in kit.operations.values():
        unknown = set(operation.machine_ids) - kit.machines.keys()
        if unknown:
            issues.append(
                f"A05_02: {operation.operation_id} ссылается на отсутствующее в A05_01 оборудование "
                f"{', '.join(sorted(unknown))}"
            )
        for key in operation.transition_ids:
            transition = kit.transitions.get(key)
            if transition is None or operation.operation_id != transition["operation_id"]:
                issues.append(f"A05_03: переход {key} отсутствует или не принадлежит {operation.operation_id}")
                continue
            resources = set(filter(None, [transition["tool_id"], *transition["fixture_ids"].split("|")]))
            missing = resources - kit.resources.keys()
            if missing:
                issues.append(
                    f"A06_01: нет оснастки {', '.join(sorted(missing))} для перехода {key} ({operation.operation_id})"
                )
            mode = transition["cutting_resource_id"]
            if mode and mode not in kit.modes:
                issues.append(f"A06_02: нет режима {mode} для перехода {key} ({operation.operation_id})")
    return issues


def check_geometry(kit: Kit, report: GeometryReport) -> None:
    """Отчёт A2 относится к STEP комплекта, а связи ведут на требования того же элемента."""
    if report.step_sha256 != kit.files["step"].sha256:
        raise ValueError("A2: отчёт геометрии относится к другому STEP")
    feature_ids = {feature.fid for feature in report.features}
    if len(feature_ids) != len(report.features):
        raise ValueError("A2: повторяются идентификаторы элементов")
    for link in report.links:
        if link.fid not in feature_ids or set(link.requirement_ids) - kit.requirements.keys():
            raise ValueError(f"A2: неизвестный элемент или требование в связи {link.fid}")
        if any(kit.requirements[key]["element_id"] != link.element_id for key in link.requirement_ids):
            raise ValueError(f"A2: связь {link.fid} ссылается на требования другого элемента")


def check_forecast(kit: Kit, as_of: datetime, report: ForecastReport) -> list[str]:
    """Сверяет прогноз A6 со станками комплекта.

    Ошибка — только повтор станка и другой момент прогноза. Нет прогноза для станка или прогноз
    для лишнего станка — замечания: такой станок A3 считает станком с неизвестным риском.
    """
    # Импорт ленивый: модуль A6 тянет numpy/sklearn.
    from cncplan.agents.a6_forecast.agent import forecast_machines

    seen = set()
    expected = set(forecast_machines(kit))
    issues = []
    for forecast in report.forecasts:
        if forecast.machine_id in seen:
            raise ValueError(f"A6: повторный прогноз для станка {forecast.machine_id}")
        if forecast.as_of != as_of:
            raise ValueError(
                f"A6: момент прогноза {forecast.machine_id} ({forecast.as_of.isoformat()}) "
                f"отличается от as_of прогона ({as_of.isoformat()})"
            )
        if forecast.machine_id not in expected:
            issues.append(f"A6: прогноз для станка {forecast.machine_id}, которого нет среди станков A05_01")
        seen.add(forecast.machine_id)
    for machine_id in sorted(expected - seen):
        issues.append(f"A6: нет прогноза для {machine_id}, риск считается неизвестным (unknown)")
    return issues


def mode_value(transition: dict, name: str) -> float | None:
    """Значение режима (n или F) из перехода ОК, если оно есть."""
    value = ((transition.get("mode") or {}).get(name) or {}).get("value")
    return value if isinstance(value, (int, float)) else None


def check_mode_limits(kit: Kit, process: ProcessPlan) -> Check:
    """Режимы каждой ОК не превышают пределы станка из A05_01 (n ≤ max_spindle_rpm, F ≤ max_feed_mm_min)."""
    details = []
    for card in process.op_cards:
        machine = kit.machines.get(str(card.get("machine")))
        if machine is None:
            continue
        for transition in card.get("transitions") or []:
            for name, limit in (("n", machine.max_spindle_rpm), ("F", machine.max_feed_mm_min)):
                value = mode_value(transition, name)
                if value is not None and limit is not None and value > limit:
                    details.append(
                        f"ОК {card.get('seq')} {transition.get('tid')}: {name}={value:g} > {limit:g} "
                        f"({machine.machine_id}, A05_01)"
                    )
    return Check(check_id="mode_within_machine_limits", ok=not details, details=details)


def check_route(kit: Kit, route: RoutePlan, process: ProcessPlan | None) -> list[Check]:
    """Инварианты маршрута (U03, U04) и соответствие карт A4 маршруту."""
    eligibility = []
    sequence = []
    for op in route.ops:
        if op.machine_id is None:
            continue
        machine = kit.machines.get(op.machine_id)
        operation = kit.operations.get(op.op_code)
        if (
            machine is None
            or machine.available == "no"
            or operation is None
            or op.machine_id not in operation.machine_ids
            or op.op_code not in machine.operation_ids
            or not any(c.machine == op.machine_id and c.verdict == "chosen" for c in op.candidates)
        ):
            eligibility.append(op.seq)
    if not route.ops or route.ops[0].op_code != "OP10" or route.ops[-1].op_code != "OP80":
        sequence.append("Ожидается OP10 в начале и отдельная OP80 в конце.")
    pair = [op for op in route.ops if op.op_code in {"OP50", "OP60"}]
    if pair and (
        [op.op_code for op in pair] != ["OP50", "OP60"]
        or pair[0].machine_id != pair[1].machine_id
        or pair[0].setup_id != pair[1].setup_id
    ):
        sequence.append("OP50 и OP60 требуют общего станка и установа.")
    # Заблокированные операции (без станка) пропускаем: сравниваем соседние операции со станком.
    placed = [op for op in route.ops if op.machine_id or op.op_code == "OP15"]
    for left, right in pairwise(placed):
        if left.op_code == "OP15" or right.op_code == "OP15":
            continue
        if left.machine_id != right.machine_id:
            sequence.append(f"Между {left.seq} и {right.seq} отсутствует OP15.")
    if len({op.key for op in route.ops}) != len(route.ops):
        sequence.append("Повторяется идентификатор операции.")
    result = [
        Check(check_id="machine_eligible", ok=not eligibility, details=eligibility),
        Check(check_id="sequence_and_control", ok=not sequence, details=sequence),
    ]
    if process is not None:
        planned = {op.seq: op for op in route.ops if op.machine_id and op.op_code != "OP80" and op.status != "blocked"}
        required = {seq for seq, op in planned.items() if op.op_code != "OP15"}
        blocked = {op.seq for op in route.ops if op.status == "blocked"}
        seen = set()
        mismatches = []
        for card in process.op_cards:
            seq = str(card.get("seq", ""))
            if seq in blocked:
                # Для заблокированной операции A4 выпускает заглушку (blocked_cards), а не ОК.
                mismatches.append(f"ОК {seq}: операция заблокирована в маршруте, а карта обработки выпущена.")
                continue
            if seq in seen or seq not in planned or planned[seq].machine_id != card.get("machine"):
                mismatches.append(f"ОК {seq}: неверный номер, повтор номера или назначение станка.")
            seen.add(seq)
        mismatches.extend(f"ОК {seq}: отсутствует карта обработки." for seq in sorted(required - seen))
        inspection = next((op for op in route.ops if op.op_code == "OP80" and op.machine_id), None)
        if inspection and (
            str(process.inspection_card.get("seq")) != inspection.seq
            or process.inspection_card.get("workplace") != inspection.workplace
        ):
            mismatches.append("ОК ТК отсутствует или расходится с OP80 по номеру или рабочему месту.")
        result.append(Check(check_id="process_matches_route", ok=not mismatches, details=mismatches))
        result.append(check_mode_limits(kit, process))
    return result
