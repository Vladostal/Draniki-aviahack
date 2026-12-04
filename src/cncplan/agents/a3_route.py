"""A3. Сопоставление элементов с операциями и выбор рабочего места."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import product
from math import isclose
import re

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.forecast import ForecastReport, MachineForecast
from cncplan.contracts.geometry import Feature, GeometryReport
from cncplan.contracts.norms import NormsReport
from cncplan.contracts.route import Candidate, RouteDecision, RouteOperation, RoutePlan
from cncplan.io.kit_loader import Kit, Machine

ORDER = ("OP10", "OP20", "OP25", "OP30", "OP40", "OP50", "OP60", "OP70", "OP75", "OP80")
FINISH_PAIR = ("OP50", "OP60")
SERVICE_OPS = {"OP15", "OP80"}
RISK_ORDER = {"low": 0, "medium": 1, "unknown": 2, "high": 3}


@dataclass
class OperationNeed:
    code: str | None
    features: list[str] = field(default_factory=list)
    requirements: set[str] = field(default_factory=set)


def tool_diameters(kit: Kit, operation: str) -> list[Decimal]:
    diameters = []
    for transition_id in kit.operations[operation].transition_ids:
        transition = kit.transitions[transition_id]
        tool = kit.resources.get(transition["tool_id"], {})
        if tool.get("diameter_mm"):
            diameters.append(Decimal(tool["diameter_mm"]))
    return diameters


def hole_operations(kit: Kit, requirements: list[str]) -> tuple[str, ...]:
    rows = [kit.requirements[key] for key in requirements]
    diameter = next((row for row in rows if row["parameter"].casefold() == "диаметр"), None)
    if not diameter:
        return ()
    nominal = Decimal(diameter["nominal_or_limit"])
    lower = nominal + Decimal(diameter["lower_deviation"] or "0")
    upper = nominal + Decimal(diameter["upper_deviation"] or "0")
    surface_finish = any(row["parameter"].casefold().startswith("ra") for row in rows)
    reamers = tool_diameters(kit, "OP60")
    if nominal in reamers and any(d < lower for d in tool_diameters(kit, "OP50")):
        return FINISH_PAIR
    if not surface_finish and any(lower <= d <= upper for d in tool_diameters(kit, "OP40")):
        return ("OP40",)
    return ()


def feature_operations(
    kit: Kit, feature: Feature, requirements: list[str], has_stock_allowance: bool
) -> tuple[str, ...]:
    if feature.kind == "base_plane":
        return ("OP10",)
    if feature.kind == "outer_contour":
        return ("OP20",) if has_stock_allowance else ()
    if feature.kind in {"through_hole", "blind_hole"} and "+Z" in feature.access_dirs:
        # Справочник текущего комплекта задаёт переходы для сквозных отверстий.
        return hole_operations(kit, requirements) if feature.kind == "through_hole" else ()
    if feature.kind == "pocket" and "+Z" in feature.access_dirs:
        return ("OP30",)
    if feature.kind == "step" and "+Z" in feature.access_dirs:
        return ("OP25",)
    if feature.kind in {"bottom_step", "counterbore"} and "-Z" in feature.access_dirs:
        return ("OP70",)
    return ()


def operation_needs(kit: Kit, geometry: GeometryReport) -> list[OperationNeed]:
    needs = {"OP10": OperationNeed("OP10")}
    unknown = []
    links = defaultdict(set)
    for link in geometry.links:
        links[link.fid].update(link.requirement_ids)
    has_stock_allowance = any(
        getattr(kit.order.blank, axis) > getattr(geometry.bbox, axis) for axis in ("x", "y")
    )
    if has_stock_allowance:
        needs["OP20"] = OperationNeed("OP20")

    bottom_features = []
    for feature in sorted(geometry.features, key=lambda entry: entry.fid):
        requirement_ids = sorted(links[feature.fid])
        codes = feature_operations(kit, feature, requirement_ids, has_stock_allowance)
        if not codes:
            unknown.append(OperationNeed(None, [feature.fid], set(requirement_ids)))
        for code in codes:
            if code == "OP70":
                bottom_features.append(feature)
                continue
            need = needs.setdefault(code, OperationNeed(code))
            need.features.append(feature.fid)
            need.requirements.update(requirement_ids)

    if bottom_features:
        transition_text = " ".join(
            kit.transitions[key]["action"] for key in kit.operations["OP70"].transition_ids
        )
        axis = re.search(r"\bоси\s+([A-Z]\d+)\b", transition_text)
        drilled = set(needs.get("OP40", OperationNeed(None)).features)
        axis_ids = {link.fid for link in geometry.links if axis and link.element_id == axis[1]} & drilled
        axis_features = [feature for feature in geometry.features if feature.fid in axis_ids]
        for feature in bottom_features:
            aligned = any(all(
                coord in feature.position and coord in hole.position
                and isclose(feature.position[coord], hole.position[coord], rel_tol=0, abs_tol=1e-6)
                for coord in ("x", "y")
            ) for hole in axis_features)
            if aligned:
                need = needs.setdefault("OP70", OperationNeed("OP70"))
                need.features.append(feature.fid)
                need.requirements.update(links[feature.fid])
            else:
                unknown.append(OperationNeed(None, [feature.fid], links[feature.fid]))

    # Габариты и базы могут входить в bbox и datum A2 без отдельных граней в features.
    for key, row in kit.requirements.items():
        parameter = row["parameter"].casefold()
        if row["element_id"] == "A" or parameter == "толщина_z":
            needs["OP10"].requirements.add(key)
        if "OP20" in needs and (row["element_id"] in {"B", "C"} or parameter in {"габарит_x", "габарит_y"}):
            needs["OP20"].requirements.add(key)

    # ОК техконтроля не заменяет привязку обрабатываемого элемента к маршруту.
    covered = set().union(*(need.requirements for need in (*needs.values(), *unknown)))
    missing = defaultdict(set)
    for key, row in kit.requirements.items():
        if row["element_id"] not in {"A", "B", "C"} and row["feature_type"] != "Габарит" and key not in covered:
            missing[row["element_id"]].add(key)
    unknown.extend(OperationNeed(None, [], keys) for _, keys in sorted(missing.items()))

    needs["OP75"] = OperationNeed("OP75")
    needs["OP80"] = OperationNeed("OP80", requirements=set(kit.requirements))
    return [needs[code] for code in ORDER[:-2] if code in needs] + unknown + [
        needs["OP75"], needs["OP80"],
    ]


def transition_conflict(kit: Kit, code: str, machine: Machine) -> str | None:
    for transition_id in kit.operations[code].transition_ids:
        transition = kit.transitions[transition_id]
        tool_id = transition["tool_id"]
        fixtures = transition["fixture_ids"].split("|") if transition["fixture_ids"] else []
        if tool_id and machine.machine_id not in kit.resources[tool_id]["machine_ids"].split("|"):
            return "TOOL_NOT_SUPPORTED"
        if fixtures and not any(
            machine.machine_id in kit.resources[fixture]["machine_ids"].split("|") for fixture in fixtures
        ):
            return "FIXTURE_NOT_SUPPORTED"
        if transition["cutting_resource_id"]:
            mode = kit.modes[transition["cutting_resource_id"]]
            if (
                machine.machine_id not in mode["machine_ids"].split("|")
                or kit.order.material.casefold() != mode["material"].casefold()
                or mode["tool_id"] != tool_id
            ):
                return "NO_MODE_ROW"
            if machine.max_spindle_rpm is None or float(mode["n_min_rpm"]) > min(
                float(mode["n_max_rpm"]), machine.max_spindle_rpm
            ):
                return "RPM_RANGE_EMPTY"
            if machine.max_feed_mm_min is None or float(mode["feed_min_mm_min"]) > min(
                float(mode["feed_max_mm_min"]), machine.max_feed_mm_min
            ):
                return "FEED_RANGE_EMPTY"
    return None


def machine_conflict(
    kit: Kit, code: str, machine: Machine, geometry: GeometryReport,
    forecast: MachineForecast | None, banned: set[tuple[str, str]],
) -> str | None:
    if machine.available == "no":
        return "NOT_AVAILABLE"
    if code not in machine.operation_ids or machine.machine_id not in kit.operations[code].machine_ids:
        return "NOT_ALLOWED_A05"
    if (code, machine.machine_id) in banned:
        return "BANNED_BY_A4"
    if forecast and forecast.failed:
        return "ACTIVE_FAILURE"
    workpiece = geometry.bbox if code in SERVICE_OPS else kit.order.blank
    if not workpiece.fits(machine.capacity):
        return "ENVELOPE"
    return transition_conflict(kit, code, machine)


def make_candidates(
    kit: Kit, code: str, geometry: GeometryReport,
    forecasts: dict[str, MachineForecast], banned: set[tuple[str, str]],
) -> list[Candidate]:
    candidates = []
    for machine_id, machine in sorted(kit.machines.items()):
        prediction = forecasts.get(machine_id)
        conflict = machine_conflict(kit, code, machine, geometry, prediction, banned)
        candidates.append(Candidate(
            machine=machine_id, verdict="rejected" if conflict else "feasible", reason_code=conflict,
            risk=prediction.risk if prediction else None,
            level=(prediction.level or "unknown") if prediction and prediction.risk is not None
            else (None if code in SERVICE_OPS else "unknown"),
            sources=[kit.files["A05_01"].at(machine_id), kit.files["A05_02"].at(code)],
        ))
    return candidates


def assignments(candidates: dict[str, list[Candidate]], *, use_risk: bool) -> dict[str, str | None]:
    groups = []
    for code, options in candidates.items():
        if code == "OP60" and "OP50" in candidates:
            continue
        allowed = {candidate.machine for candidate in options if candidate.verdict == "feasible"}
        codes = (code,)
        if code == "OP50" and "OP60" in candidates:
            codes = FINISH_PAIR
            allowed &= {candidate.machine for candidate in candidates["OP60"] if candidate.verdict == "feasible"}
        groups.append((codes, sorted(allowed) or [None]))

    by_machine = {(code, c.machine): c for code, entries in candidates.items() for c in entries}

    def score(choices: tuple[str | None, ...]) -> tuple:
        chosen = [
            by_machine[code, machine]
            for (codes, _), machine in zip(groups, choices)
            for code in codes
            if machine is not None
        ]
        workplaces = [machine for machine in choices if machine is not None]
        transfers = sum(left != right for left, right in zip(workplaces, workplaces[1:]))
        high = sum(c.level == "high" for c in chosen) if use_risk else 0
        levels = sum(RISK_ORDER.get(c.level, 0) for c in chosen) if use_risk else 0
        risks = sum(c.risk or 0 for c in chosen) if use_risk else 0.0
        return high, transfers, levels, risks, tuple(machine or "" for machine in choices)

    chosen = min(product(*(options for _, options in groups)), key=score)
    return {code: machine for (codes, _), machine in zip(groups, chosen) for code in codes}


def make_operation(
    kit: Kit, need: OperationNeed, key: str, machine: str | None,
    candidates: list[Candidate], baseline: str | None, rule_ids: list[str],
) -> RouteOperation:
    op = kit.operations.get(need.code) if need.code else None
    chosen = next((entry for entry in candidates if entry.machine == machine), None)
    status = "planned"
    reason = None
    effect = None
    if machine is None:
        status = "blocked"
        reason = "NO_COMMON_MACHINE" if any(c.verdict == "feasible" for c in candidates) else (
            "NO_APPLICABLE_MACHINE" if op else "UNSUPPORTED_FEATURE"
        )
    elif chosen and chosen.level in {"high", "unknown"}:
        status = "conditional"
        reason = "HIGH_RISK" if chosen.level == "high" else "RISK_UNCONFIRMED"
    if machine and baseline and machine != baseline:
        effect = f"С учётом риска выбрано {machine} вместо {baseline}."
    elif chosen and chosen.risk is not None:
        effect = f"При выборе {machine} учтён прогноз {chosen.risk:.3f}."
    sources = [kit.files["order"].at("Партия")] if op and machine else []
    if op:
        sources.append(kit.files["A05_02"].at(op.operation_id))
    if chosen:
        sources.extend(chosen.sources[:1])
    sources.extend(kit.files["A02"].at(rq) for rq in sorted(need.requirements))
    return RouteOperation(
        key=key, seq="", op_code=need.code, name=op.operation_name if op else "Требуется решение технолога",
        features=need.features, requirement_ids=sorted(need.requirements), machine_id=machine, workplace=machine,
        status=status, reason_code=reason, t_pz=op.setup_min_per_batch if op and machine else None,
        t_sht=op.piece_min if op and machine else None,
        t_batch=round(op.setup_min_per_batch + kit.order.batch_size * op.piece_min, 6) if op and machine else None,
        candidates=[c.model_copy(update={"verdict": "chosen"}) if c is chosen else c for c in candidates],
        decision=RouteDecision(rule_ids=rule_ids, risk_effect=effect), sources=sources,
    )


def run(
    kit: Kit, norms: NormsReport, geometry: GeometryReport, forecast: ForecastReport,
    banned: set[tuple[str, str]], iteration: int,
) -> Envelope[RoutePlan]:
    forecasts = {item.machine_id: item for item in forecast.forecasts}
    needs = operation_needs(kit, geometry)
    ordered_codes = [need.code for need in needs if need.code is not None]
    candidate_lists = {
        code: make_candidates(kit, code, geometry, forecasts, banned)
        for code in (*ordered_codes, "OP15")
    }
    if "OP70" in candidate_lists and not any(c.verdict == "feasible" for c in candidate_lists["OP40"]):
        candidate_lists["OP70"] = [
            c.model_copy(update={"verdict": "rejected", "reason_code": "PREDECESSOR_BLOCKED"})
            if c.verdict == "feasible" else c for c in candidate_lists["OP70"]
        ]
    production = {code: candidate_lists[code] for code in ordered_codes}
    chosen = assignments(production, use_risk=True)
    baseline = assignments(production, use_risk=False)
    rule_ids = [rule.rule_id for rule in norms.rules if rule.rule_id in {"U03", "U04"}]
    route = []
    previous = None
    for need in needs:
        code = need.code
        key = code or (f"unsupported:{need.features[0]}" if need.features else f"unlinked:{min(need.requirements)}")
        current = make_operation(
            kit, need, key, chosen.get(code), candidate_lists.get(code, []), baseline.get(code), rule_ids,
        )
        if code in FINISH_PAIR and current.machine_id:
            current.setup_id = "setup-OP50-OP60"
        if previous and previous.machine_id and current.machine_id and previous.machine_id != current.machine_id:
            logistics = candidate_lists["OP15"]
            transport = next((c.machine for c in logistics if c.verdict == "feasible"), None)
            route.append(make_operation(
                kit, OperationNeed("OP15"), f"OP15:{previous.key}:{key}", transport, logistics, None, rule_ids,
            ))
        route.append(current)
        previous = current
    questions = []
    for index, operation in enumerate(route, 1):
        operation.seq = f"{10 * index:03}"
        if operation.status == "planned":
            continue
        description = {
            "HIGH_RISK": "Риск отказа высокий, подтвердите назначение станка.",
            "RISK_UNCONFIRMED": "Для назначения требуется подтверждённый прогноз отказа.",
            "NO_COMMON_MACHINE": "Для связанных переходов требуется общий станок.",
            "UNSUPPORTED_FEATURE": "Для элемента требуется подобрать подтверждённую технологию.",
            "NO_APPLICABLE_MACHINE": "По справочникам отсутствует допустимое рабочее место.",
        }[operation.reason_code]
        questions.append(Question(
            qid=f"A3-{operation.key}", origin_agent="A3",
            severity="blocker" if operation.status == "blocked" else "warn",
            text=f"{operation.name}. {description}", affected_ops=[operation.seq],
        ))
    result = RoutePlan(
        ops=route, iteration=iteration, batch_size=kit.order.batch_size, questions=questions,
        total_planned_minutes=round(sum(op.t_batch or 0 for op in route), 6),
    )
    return Envelope[RoutePlan](
        agent="A3", version="0.1", payload=result, questions=questions,
        sources=[kit.files[key] for key in ("A02", "A05_01", "A05_02", "A05_03", "A06_01", "A06_02")],
    )
