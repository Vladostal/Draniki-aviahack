"""Проверки комплекта, результатов агентов и согласованности маршрута."""

from datetime import datetime

from pydantic import BaseModel

from cncplan.contracts.forecast import ForecastReport
from cncplan.contracts.geometry import GeometryReport
from cncplan.contracts.route import ProcessPlan, RoutePlan
from cncplan.io.kit_loader import Kit


class Check(BaseModel):
    check_id: str
    ok: bool
    details: list[str]


def check_kit(kit: Kit) -> None:
    for operation in kit.operations.values():
        if set(operation.machine_ids) - kit.machines.keys():
            raise ValueError(f"A05_02: неизвестное оборудование для {operation.operation_id}")
        for key in operation.transition_ids:
            transition = kit.transitions.get(key)
            if transition is None or operation.operation_id != transition["operation_id"]:
                raise ValueError(f"A05_03: переход {key} не принадлежит {operation.operation_id}")
            resources = set(filter(None, [transition["tool_id"], *transition["fixture_ids"].split("|")]))
            if resources - kit.resources.keys():
                raise ValueError(f"A06_01: отсутствует оснастка для перехода {key}")
            mode = transition["cutting_resource_id"]
            if mode and mode not in kit.modes:
                raise ValueError(f"A06_02: отсутствует режим {mode} для перехода {key}")


def check_geometry(kit: Kit, report: GeometryReport) -> None:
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


def check_forecast(kit: Kit, as_of: datetime, report: ForecastReport) -> None:
    seen = set()
    expected = {
        machine_id for machine_id, machine in kit.machines.items()
        if machine.max_spindle_rpm is not None or machine_id.startswith("M")
    }
    for forecast in report.forecasts:
        if forecast.machine_id not in expected or forecast.machine_id in seen:
            raise ValueError(f"A6: неожиданный или повторный станок {forecast.machine_id}")
        if forecast.as_of != as_of:
            raise ValueError(f"A6: момент прогноза {forecast.machine_id} отличается от as_of")
        seen.add(forecast.machine_id)
    if expected - seen:
        raise ValueError(f"A6: отсутствует прогноз для {', '.join(sorted(expected - seen))}")


def check_route(kit: Kit, route: RoutePlan, process: ProcessPlan | None) -> list[Check]:
    eligibility = []
    sequence = []
    for op in route.ops:
        if op.machine_id is None:
            continue
        machine = kit.machines.get(op.machine_id)
        operation = kit.operations.get(op.op_code)
        if (
            machine is None or machine.available == "no" or operation is None
            or op.machine_id not in operation.machine_ids or op.op_code not in machine.operation_ids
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
    for left, right in zip(route.ops, route.ops[1:]):
        if left.op_code == "OP15" or right.op_code == "OP15":
            continue
        if left.machine_id and right.machine_id and left.machine_id != right.machine_id:
            sequence.append(f"Между {left.seq} и {right.seq} отсутствует OP15.")
    if len({op.key for op in route.ops}) != len(route.ops):
        sequence.append("Повторяется идентификатор операции.")
    result = [
        Check(check_id="machine_eligible", ok=not eligibility, details=eligibility),
        Check(check_id="sequence_and_control", ok=not sequence, details=sequence),
    ]
    if process is not None:
        planned = {op.seq: op for op in route.ops if op.machine_id and op.op_code != "OP80"}
        required = {seq for seq, op in planned.items() if op.op_code != "OP15"}
        seen = set()
        mismatches = []
        for card in process.op_cards:
            seq = str(card.get("seq", ""))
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
    return result
