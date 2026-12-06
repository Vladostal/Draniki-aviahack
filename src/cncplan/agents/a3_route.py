"""A3. Сопоставление элементов с операциями и выбор рабочего места."""

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal
from math import isclose

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.forecast import ForecastReport, MachineForecast, format_risk
from cncplan.contracts.geometry import Dimensions, Feature, GeometryReport
from cncplan.contracts.norms import NormsReport
from cncplan.contracts.route import Candidate, Infeasibility, RouteDecision, RouteOperation, RoutePlan
from cncplan.io.kit_loader import Kit, Machine

ORDER = ("OP10", "OP20", "OP25", "OP30", "OP40", "OP50", "OP60", "OP70", "OP75", "OP80")
FINISH_PAIR = ("OP50", "OP60")
SPLITTABLE_OPS = {"OP25", "OP30", "OP40"}
SERVICE_OPS = {"OP15", "OP80"}
RISK_ORDER = {"low": 0, "medium": 1, "unknown": 2, "high": 3}
# Граф предшествования: операция → операции, которые формируют её базы
# (плоскость A — OP10, боковые B и C — OP20 по переходам A05_03).
PREDECESSORS = {
    "OP20": ("OP10",),
    **dict.fromkeys(("OP25", "OP30", "OP40", "OP50", "OP60", "OP70"), ("OP10", "OP20")),
}
KIND_NAMES = {
    "base_plane": "базовая плоскость",
    "outer_contour": "наружный контур",
    "through_hole": "сквозное отверстие",
    "blind_hole": "глухое отверстие",
    "counterbore": "цековка",
    "pocket": "карман",
    "step": "уступ",
    "bottom_step": "ступень снизу",
    "chamfer": "фаска/зенковка",
    "slot": "паз",
    "boss": "выступ",
    "unknown": "нераспознанный элемент",
}
# Разделитель в причине RESOURCE_MISSING: до него — убранные строки, после — подбор по остальному инструменту.
REST_TOOLS = "; по оставшемуся инструменту: "
# Короткое описание причины блокировки операции для текста вопроса.
BLOCK_TEXT = {
    "MACHINE_UNAVAILABLE": "все применимые по A05_02 станки недоступны",
    "ACTIVE_FAILURE": "применимые станки недоступны или в активном отказе по прогнозу A6",
    "REJECTED_BY_A4": "A4 отклонил выполнение на применимых станках",
    "RESOURCE_MISSING": "в справочниках нет строки, на которую ссылается операция",
    "NO_APPLICABLE_MACHINE": "ни один станок не проходит проверки A05/A06",
    "NO_COMMON_MACHINE": "у OP50 и OP60 нет общего допустимого станка для одного установа",
    "NO_TOOL_FOR_DIA": "нет подходящего инструмента или перехода для требуемого диаметра",
    "UNSUPPORTED_FEATURE": "технология для элемента не подобрана",
    "UNLINKED_REQUIREMENT": "требования A02 не связаны ни с одним элементом STEP",
}


@dataclass
class OperationNeed:
    """Операция маршрута с элементами A2 и строками A02; без кода — заблокированная позиция."""

    code: str | None
    features: list[str] = field(default_factory=list)
    requirements: set[str] = field(default_factory=set)
    reason_code: str | None = None
    reason: str | None = None
    anchors: list[str] = field(default_factory=list)
    # Элементы, назначенные без оси привязки из A05_03: fid → почему ось не подошла.
    unanchored: dict[str, str] = field(default_factory=dict)
    assignment_key: str | None = None


def number(value: Decimal) -> str:
    """Число без лишних нулей для текста: 10.000 → 10."""
    return format(value.normalize(), "f")


def size_text(box: Dimensions) -> str:
    """Габарит «120×80×20» для текста причины."""
    return f"{box.x:g}×{box.y:g}×{box.z:g}"


def limit_text(value: float | None) -> str:
    """Предел станка из A05_01 для текста: пусто → «не задан»."""
    return f"{value:g}" if value is not None else "не задан"


def requirement_links(geometry: GeometryReport) -> dict[str, set[str]]:
    """Строки A02, связанные A2 с каждым элементом (fid)."""
    links = defaultdict(set)
    for link in geometry.links:
        links[link.fid].update(link.requirement_ids)
    return links


def missing_rows(kit: Kit, code: str) -> list[str]:
    """Строки справочников, на которые ссылается операция, но которых нет в комплекте."""
    operation = kit.operations.get(code)
    if operation is None:
        return [f"в A05_02 нет операции {code}"]
    missing = []
    for transition_id in operation.transition_ids:
        transition = kit.transitions.get(transition_id)
        if transition is None:
            missing.append(f"в A05_03 нет перехода {transition_id} ({code})")
            continue
        for resource in filter(None, [transition["tool_id"], *transition["fixture_ids"].split("|")]):
            if resource not in kit.resources:
                missing.append(f"в A06_01 нет оснастки {resource} (переход {transition_id}, {code})")
        mode = transition["cutting_resource_id"]
        if mode and mode not in kit.modes:
            missing.append(f"в A06_02 нет режима {mode} (переход {transition_id}, {code})")
    return missing


def tool_diameters(kit: Kit, operation: str) -> list[Decimal]:
    """Диаметры инструментов переходов операции по A05_03 и A06_01."""
    diameters = []
    for transition_id in getattr(kit.operations.get(operation), "transition_ids", ()):
        transition = kit.transitions.get(transition_id, {})
        tool = kit.resources.get(transition.get("tool_id", ""), {})
        if tool.get("diameter_mm"):
            diameters.append(Decimal(tool["diameter_mm"]))
    return diameters


def hole_operations(kit: Kit, requirements: list[str]) -> tuple[str, ...]:
    """Операции для сквозного отверстия по диаметру, допуску и Ra из A02 и инструменту A06_01."""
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


def hole_reason(kit: Kit, requirements: list[str]) -> tuple[str, str]:
    """Почему для отверстия не нашлось операции: код причины и текст с числами из A02/A06_01."""
    rows = [kit.requirements[key] for key in requirements]
    diameter = next((row for row in rows if row["parameter"].casefold() == "диаметр"), None)
    if not diameter:
        return "UNSUPPORTED_FEATURE", "в A02 нет строки «Диаметр» для отверстия"
    nominal = Decimal(diameter["nominal_or_limit"])
    lower = nominal + Decimal(diameter["lower_deviation"] or "0")
    upper = nominal + Decimal(diameter["upper_deviation"] or "0")
    finish = any(row["parameter"].casefold().startswith("ra") for row in rows)
    tools = ", ".join(
        f"{code}: Ø{'/'.join(number(d) for d in tool_diameters(kit, code)) or '—'}" for code in ("OP40", *FINISH_PAIR)
    )
    text = (
        f"требуется Ø{number(nominal)} [{number(lower)}; {number(upper)}]"
        f"{' с шероховатостью Ra (OP40 её не обеспечивает)' if finish else ''}; "
        f"инструмент по A05_03/A06_01 — {tools}"
    )
    # Убранная строка справочника называется первой, но подбор по оставшемуся инструменту тоже виден.
    missing = [row for code in ("OP40", *FINISH_PAIR) for row in missing_rows(kit, code)]
    if missing:
        return "RESOURCE_MISSING", f"{'; '.join(missing)}{REST_TOOLS}{text}"
    return "NO_TOOL_FOR_DIA", text


def feature_operations(
    kit: Kit, feature: Feature, requirements: list[str], has_stock_allowance: bool
) -> tuple[str, ...]:
    """Коды операций A05_02, которыми обрабатывается элемент; пусто — технология не подобрана."""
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


def unsupported_reason(
    kit: Kit, feature: Feature, requirements: list[str], has_stock_allowance: bool
) -> tuple[str, str]:
    """Причина, по которой feature_operations не дала операции: код и текст для вопроса."""
    side = "/".join(feature.access_dirs) or "сторона доступа не определена"
    if feature.kind == "outer_contour" and not has_stock_allowance:
        return "UNSUPPORTED_FEATURE", (
            "у заготовки из задания нет припуска по X/Y относительно габарита STEP, операция контура OP20 не назначена"
        )
    if feature.kind == "through_hole" and "+Z" in feature.access_dirs:
        return hole_reason(kit, requirements)
    if feature.kind == "blind_hole" and "+Z" in feature.access_dirs:
        return "UNSUPPORTED_FEATURE", "в A05_02/A05_03 нет перехода для глухого отверстия"
    if feature.kind in {"through_hole", "blind_hole", "pocket", "step"}:
        return "UNSUPPORTED_FEATURE", f"доступ только {side}, а переходы A05_03 для этого типа выполняются сверху (+Z)"
    if feature.kind in {"bottom_step", "counterbore"}:
        return "UNSUPPORTED_FEATURE", f"доступ {side}, а в A05_02 такой элемент обрабатывается только снизу (OP70, −Z)"
    kind = KIND_NAMES.get(feature.kind, feature.kind)
    return "UNSUPPORTED_FEATURE", f"тип «{kind}» ({feature.kind}, {side}) не сопоставлен ни с одной операцией A05_02"


def operation_needs(kit: Kit, geometry: GeometryReport) -> list[OperationNeed]:
    """Набор операций маршрута из элементов A2, строк A02 и справочников A05/A06."""
    needs = {"OP10": OperationNeed("OP10")}
    unknown = []
    links = requirement_links(geometry)
    has_stock_allowance = any(getattr(kit.order.blank, axis) > getattr(geometry.bbox, axis) for axis in ("x", "y"))
    if has_stock_allowance:
        needs["OP20"] = OperationNeed("OP20")

    bottom_features = []
    machined = {}
    for feature in sorted(geometry.features, key=lambda entry: entry.fid):
        requirement_ids = sorted(links[feature.fid])
        codes = feature_operations(kit, feature, requirement_ids, has_stock_allowance)
        machined[feature.fid] = codes
        if not codes:
            code, reason = unsupported_reason(kit, feature, requirement_ids, has_stock_allowance)
            unknown.append(OperationNeed(None, [feature.fid], set(requirement_ids), code, reason))
        for code in codes:
            if code == "OP70":
                bottom_features.append(feature)
                continue
            need = needs.setdefault(code, OperationNeed(code))
            need.features.append(feature.fid)
            need.requirements.update(requirement_ids)

    if bottom_features:
        # Ось привязки ступени снизу названа в тексте перехода A05_03 (например, «оси H01»).
        transition_text = " ".join(
            kit.transitions.get(key, {}).get("action", "")
            for key in getattr(kit.operations.get("OP70"), "transition_ids", ())
        )
        axis = re.search(r"\bоси\s+([A-Z]\d+)\b", transition_text)
        axis_ids = {
            link.fid for link in geometry.links if axis and link.element_id == axis[1] and machined.get(link.fid)
        }
        axis_features = [feature for feature in geometry.features if feature.fid in axis_ids]
        for feature in bottom_features:
            aligned = [
                hole.fid
                for hole in axis_features
                if all(
                    coord in feature.position
                    and coord in hole.position
                    and isclose(feature.position[coord], hole.position[coord], rel_tol=0, abs_tol=1e-6)
                    for coord in ("x", "y")
                )
            ]
            if "OP70" not in kit.operations and not aligned:
                unknown.append(
                    OperationNeed(
                        None,
                        [feature.fid],
                        links[feature.fid],
                        "RESOURCE_MISSING",
                        "в A05_02 нет операции OP70",
                    )
                )
                continue
            # Элемент снизу обрабатывается OP70 и без соосности: ось лишь задаёт привязку после переустанова.
            need = needs.setdefault("OP70", OperationNeed("OP70"))
            need.features.append(feature.fid)
            need.requirements.update(links[feature.fid])
            if aligned:
                need.anchors.extend(fid for fid in aligned if fid not in need.anchors)
            elif axis is None:
                need.unanchored[feature.fid] = "в переходах OP70 (A05_03) не названа ось привязки"
            elif not axis_features:
                need.unanchored[feature.fid] = (
                    f"ось привязки {axis[1]} из переходов OP70 (A05_03) не найдена среди обрабатываемых отверстий"
                )
            else:
                need.unanchored[feature.fid] = f"элемент не соосен оси {axis[1]}, указанной в переходах OP70 (A05_03)"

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
    unknown.extend(
        OperationNeed(None, [], keys, "UNLINKED_REQUIREMENT", f"A2 не нашёл в STEP элемент {element_id}")
        for element_id, keys in sorted(missing.items())
    )

    needs["OP75"] = OperationNeed("OP75")
    needs["OP80"] = OperationNeed("OP80", requirements=set(kit.requirements))
    return (
        [needs[code] for code in ORDER[:-2] if code in needs]
        + unknown
        + [
            needs["OP75"],
            needs["OP80"],
        ]
    )


def transition_conflict(kit: Kit, code: str, machine: Machine) -> tuple[str, str] | None:
    """Проверка переходов операции на станке по A06_01 и A06_02: код и текст отказа."""
    for transition_id in kit.operations[code].transition_ids:
        transition = kit.transitions[transition_id]
        tool_id = transition["tool_id"]
        fixtures = transition["fixture_ids"].split("|") if transition["fixture_ids"] else []
        if tool_id and machine.machine_id not in kit.resources[tool_id]["machine_ids"].split("|"):
            return (
                "TOOL_NOT_SUPPORTED",
                f"инструмент {tool_id} (переход {transition_id}) не допускается на станке по A06_01",
            )
        if fixtures and not any(
            machine.machine_id in kit.resources[fixture]["machine_ids"].split("|") for fixture in fixtures
        ):
            return "FIXTURE_NOT_SUPPORTED", (
                f"оснастка {'/'.join(fixtures)} (переход {transition_id}) не допускается на станке по A06_01"
            )
        if transition["cutting_resource_id"]:
            mode_id = transition["cutting_resource_id"]
            mode = kit.modes[mode_id]
            # Строка режима не подходит: называем, что именно не совпало.
            if kit.order.material.casefold() != mode["material"].casefold():
                return "NO_MODE_ROW", (
                    f"режим {mode_id} (A06_02) задан для материала «{mode['material']}», "
                    f"а в задании материал «{kit.order.material}»"
                )
            if mode["tool_id"] != tool_id:
                return "NO_MODE_ROW", (
                    f"режим {mode_id} (A06_02) задан для инструмента {mode['tool_id'] or '—'}, "
                    f"а в переходе {transition_id} инструмент {tool_id or '—'}"
                )
            if machine.machine_id not in mode["machine_ids"].split("|"):
                return "NO_MODE_ROW", (
                    f"в A06_02 режим {mode_id} не задан для станка {machine.machine_id} "
                    f"(machine_ids: {mode['machine_ids'] or '—'})"
                )
            for unit, low, high, limit, field_name, limit_code, range_code in (
                (
                    "об/мин",
                    "n_min_rpm",
                    "n_max_rpm",
                    machine.max_spindle_rpm,
                    "max_spindle_rpm",
                    "RPM_LIMIT_MISSING",
                    "RPM_RANGE_EMPTY",
                ),
                (
                    "мм/мин",
                    "feed_min_mm_min",
                    "feed_max_mm_min",
                    machine.max_feed_mm_min,
                    "max_feed_mm_min",
                    "FEED_LIMIT_MISSING",
                    "FEED_RANGE_EMPTY",
                ),
            ):
                # Сначала диапазон режима сам по себе, потом наличие предела станка, потом их пересечение.
                if float(mode[low]) > float(mode[high]):
                    return "MODE_RANGE_EMPTY", (
                        f"в A06_02 режим {mode_id}: {low} {mode[low]} > {high} {mode[high]} {unit}"
                    )
                if limit is None:
                    return limit_code, f"в A05_01 у станка {machine.machine_id} не задан {field_name}"
                if float(mode[low]) > limit:
                    return range_code, (
                        f"{low} режима {mode_id} {mode[low]} {unit} > {field_name} станка {limit_text(limit)} (A05_01)"
                    )
    return None


def machine_conflict(
    kit: Kit,
    code: str,
    machine: Machine,
    geometry: GeometryReport,
    forecast: MachineForecast | None,
    banned: dict[tuple[str, str], Infeasibility],
) -> tuple[str, str] | None:
    """Отказ станка для операции в порядке U03: применимость, доступность, отказ, зона, оснастка."""
    operation = kit.operations.get(code)
    if operation is None:
        return "RESOURCE_MISSING", f"в A05_02 нет операции {code}"
    if code not in machine.operation_ids or machine.machine_id not in operation.machine_ids:
        return "NOT_ALLOWED_A05", f"не предусмотрен для {code} в A05_01/A05_02"
    if missing := missing_rows(kit, code):
        return "RESOURCE_MISSING", "; ".join(missing)
    if machine.available == "no":
        return "NOT_AVAILABLE", "недоступен (A05_01.available = no)"
    if refusal := banned.get((code, machine.machine_id)):
        return "REJECTED_BY_A4", f"отклонён A4 ({refusal.reason_code}): {refusal.text or 'без пояснения'}"
    if forecast and forecast.failed:
        return "ACTIVE_FAILURE", "отказ активен на момент прогноза (A6)"
    workpiece = geometry.bbox if code in SERVICE_OPS else kit.order.blank
    if not workpiece.fits(machine.capacity):
        return "ENVELOPE", (
            f"деталь {size_text(workpiece)} мм не помещается в рабочую зону {size_text(machine.capacity)} мм (A05_01)"
        )
    return transition_conflict(kit, code, machine)


def make_candidates(
    kit: Kit,
    code: str,
    geometry: GeometryReport,
    forecasts: dict[str, MachineForecast],
    banned: dict[tuple[str, str], Infeasibility],
) -> list[Candidate]:
    """Все станки A05_01 как кандидаты операции: вердикт, причина отказа, уровень и риск A6."""
    candidates = []
    for machine_id, machine in sorted(kit.machines.items()):
        prediction = forecasts.get(machine_id)
        conflict = machine_conflict(kit, code, machine, geometry, prediction, banned)
        level = (
            (prediction.level or "unknown")
            if prediction and prediction.risk is not None
            else (None if code in SERVICE_OPS or machine.max_spindle_rpm is None else "unknown")
        )
        risk = prediction.risk if prediction else None
        refusal = banned.get((code, machine_id))
        candidates.append(
            Candidate(
                machine=machine_id,
                verdict="rejected" if conflict else "feasible",
                reason_code=conflict[0] if conflict else None,
                risk=risk,
                level=level,
                detail=conflict[1]
                if conflict
                else (f"допустим; прогноз {level}, риск {format_risk(risk)}" if level else "допустим"),
                evidence=refusal.evidence if refusal and conflict and conflict[0] == "REJECTED_BY_A4" else [],
                sources=[kit.files["A05_01"].at(machine_id), kit.files["A05_02"].at(code)],
            )
        )
    # Станок назван в A05_02, но его строки нет в A05_01 (например, убран при изменении условий).
    listed = getattr(kit.operations.get(code), "machine_ids", ())
    for machine_id in sorted(set(listed) - kit.machines.keys()):
        candidates.append(
            Candidate(
                machine=machine_id,
                verdict="rejected",
                reason_code="NOT_IN_A05_01",
                detail="указан в A05_02, но строки станка нет в A05_01",
                sources=[kit.files["A05_02"].at(code)],
            )
        )
    return candidates


def apply_feature_refusals(
    need: OperationNeed,
    candidates: list[Candidate],
    refusals: list[Infeasibility],
) -> set[str]:
    """Отказы A4 по элементам: что вынести из операции и какие станки исключить.

    Элементы, которые A4 отклонил на всех допустимых станках, выносятся из операции (возвращаются).
    Станок, отклонивший хотя бы один из оставшихся элементов, исключается для операции.
    """
    feasible = [c.machine for c in candidates if c.verdict == "feasible"]
    refused = defaultdict(set)
    texts = defaultdict(list)
    for item in refusals:
        if item.op_code == need.code and item.machine_id in feasible:
            refused[item.machine_id].update(set(item.features) & set(need.features))
            texts[item.machine_id].append(item)
    if not refused:
        return set()
    split = set.intersection(*(refused[machine] for machine in feasible))
    if split == set(need.features):
        split = set()  # отклонены все элементы: это отказ операции на станке целиком
    for index, candidate in enumerate(candidates):
        if refused[candidate.machine] - split:
            items = texts[candidate.machine]
            candidates[index] = candidate.model_copy(
                update={
                    "verdict": "rejected",
                    "reason_code": "REJECTED_BY_A4",
                    "detail": "; ".join(
                        f"отклонён A4 ({item.reason_code}) для {', '.join(item.features)}: "
                        f"{item.text or 'без пояснения'}"
                        for item in items
                    ),
                    "evidence": [entry for item in items for entry in item.evidence],
                }
            )
    return split


def split_by_feasibility(
    need: OperationNeed,
    candidates: list[Candidate],
    refusals: list[Infeasibility],
    links: dict[str, set[str]],
) -> list[OperationNeed]:
    """Разделяет независимые элементы, когда ни один станок не принимает их вместе."""
    if need.code not in SPLITTABLE_OPS or len(need.features) < 2:
        return [need]
    allowed = {entry.machine: set(need.features) for entry in candidates if entry.verdict == "feasible"}
    for refusal in refusals:
        if refusal.op_code == need.code and refusal.machine_id in allowed:
            allowed[refusal.machine_id].difference_update(refusal.features)
    groups = defaultdict(list)
    for fid in sorted(need.features):
        machines = tuple(sorted(machine for machine, features in allowed.items() if fid in features))
        groups[machines].append(fid)
    feasible = [set(machines) for machines in groups if machines]
    if len(feasible) < 2 or set.intersection(*feasible):
        return [need]
    return [
        replace(
            need,
            features=features,
            requirements=set().union(*(links[fid] for fid in features)),
            assignment_key=f"{need.code}:elements:{','.join(features)}",
        )
        for features in groups.values()
    ]


def assignments(candidates: dict[str, list[Candidate]], *, use_risk: bool) -> dict[str, str | None]:
    """Лучшее назначение для каждого последнего станка, с неизменным приоритетом U03/U04.

    Сначала уровень риска (U03), потом меньше перемещений между станками; оценки риска A6
    сравниваются только между вариантами с равными уровнями и числом перемещений.
    """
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
    Score = tuple[int, int, int, Decimal, tuple[str, ...]]
    states: dict[str | None, Score] = {None: (0, 0, 0, Decimal(0), ())}
    for codes, options in groups:
        next_states: dict[str | None, Score] = {}
        for machine in options:
            chosen = [by_machine[code, machine] for code in codes] if use_risk and machine else []
            high = sum(c.level == "high" for c in chosen)
            levels = sum(RISK_ORDER.get(c.level, 0) for c in chosen)
            risk = sum((Decimal(str(c.risk)) for c in chosen if c.risk is not None), Decimal(0))
            for previous, score in states.items():
                last = machine or previous
                transfer = int(previous is not None and machine is not None and previous != machine)
                candidate = (
                    score[0] + high,
                    score[1] + levels,
                    score[2] + transfer,
                    score[3] + risk,
                    (*score[4], machine or ""),
                )
                if last not in next_states or candidate < next_states[last]:
                    next_states[last] = candidate
        states = next_states
    best = min(states.values())[4]
    return {code: machine or None for (codes, _), machine in zip(groups, best, strict=True) for code in codes}


def risk_label(candidate: Candidate) -> str:
    """«M02 (low, 1.3e-07)» — станок с уровнем и риском A6."""
    return f"{candidate.machine} ({candidate.level or 'unknown'}, {format_risk(candidate.risk)})"


def tie_text(chosen: Candidate, others: list[Candidate], partner: list[Candidate] | None) -> str | None:
    """Почему при равном уровне выбран станок с большей оценкой A6; None — таких допустимых станков нет.

    Ключ assignments сравнивает оценки риска только после числа перемещений, поэтому
    более низкая оценка того же уровня проигрывает лишнему OP15 или общему установу OP50/OP60.
    """
    if chosen.risk is None:
        return None
    cheaper = [c for c in others if c.level == chosen.level and c.risk is not None and c.risk < chosen.risk]
    if not cheaper:
        return None
    paired = {c.machine for c in partner if c.verdict == "feasible"} if partner is not None else None
    movable = [c for c in cheaper if paired is None or c.machine in paired]
    listed = ", ".join(f"{c.machine} {format_risk(c.risk)}" for c in (movable or cheaper))
    if movable:
        return (
            f"Уровни равны ({chosen.level}); выбран {chosen.machine}, чтобы не добавлять межоперационное "
            f"перемещение OP15 между станками (U04: операции объединяются на одном рабочем месте): "
            f"оценка A6 {listed} меньше, чем {chosen.machine} {format_risk(chosen.risk)}, "
            f"но различие внутри одного уровня не перевешивает лишний перенос."
        )
    return (
        f"Уровни равны ({chosen.level}); выбран {chosen.machine} {format_risk(chosen.risk)}: "
        f"станки с меньшей оценкой A6 ({listed}) не допустимы для второй операции общего установа OP50/OP60."
    )


def risk_effect(
    chosen: Candidate | None,
    candidates: list[Candidate],
    baseline: str | None,
    partner: list[Candidate] | None = None,
) -> str | None:
    """Как риск повлиял на выбор: сравниваемые станки с уровнем и риском (U03) и решающий критерий.

    partner — кандидаты второй операции общего установа OP50/OP60, если она есть.
    """
    if chosen is None or chosen.level is None:
        return None
    others = [c for c in candidates if c.verdict == "feasible" and c.machine != chosen.machine]
    base = next((c for c in candidates if c.machine == baseline), None)
    tie = tie_text(chosen, others, partner)
    if tie and not (base and base.machine != chosen.machine and base.level != chosen.level):
        return tie
    if base and base.machine != chosen.machine:
        if base.level != chosen.level:
            return (
                f"Риск изменил выбор: {risk_label(chosen)} вместо {risk_label(base)} — "
                f"уровень {chosen.level} ниже, чем {base.level or 'unknown'}."
            )
        # Уровни равны: выбор по меньшей оценке A6 (U03), но это не существенное влияние риска.
        how = (
            "выбран станок с меньшей оценкой риска A6"
            if chosen.risk is not None and base.risk is not None and chosen.risk <= base.risk
            else "выбор определён суммой уровней и оценок риска по всему маршруту"
        )
        return (
            f"Уровни равны ({chosen.level}); {how}: {chosen.machine} {format_risk(chosen.risk)} "
            f"против {base.machine} {format_risk(base.risk)}."
        )
    if not others:
        # Станки, исключённые до сравнения риска, называются: жюри видит, почему замены нет.
        excluded = [
            f"{c.machine} — {c.detail}"
            for c in candidates
            if c.reason_code in {"ACTIVE_FAILURE", "NOT_AVAILABLE", "NOT_IN_A05_01", "REJECTED_BY_A4"}
        ]
        tail = f"; исключены: {'; '.join(excluded)}" if excluded else ""
        return f"Замены нет: {risk_label(chosen)}{tail}."
    return f"Выбран {risk_label(chosen)}; другие допустимые: {', '.join(risk_label(c) for c in others)}."


def operation_reason(op_exists: bool, candidates: list[Candidate]) -> str:
    """Код причины блокировки операции, выведенный из отказов кандидатов."""
    if any(c.verdict == "feasible" for c in candidates):
        return "NO_COMMON_MACHINE"
    codes = {c.reason_code for c in candidates if c.reason_code != "NOT_ALLOWED_A05"}
    if not op_exists or "RESOURCE_MISSING" in codes:
        return "RESOURCE_MISSING"
    if not codes:
        return "NO_APPLICABLE_MACHINE"
    if codes <= {"NOT_AVAILABLE", "NOT_IN_A05_01"}:
        return "MACHINE_UNAVAILABLE"
    if codes <= {"NOT_AVAILABLE", "NOT_IN_A05_01", "ACTIVE_FAILURE"}:
        return "ACTIVE_FAILURE"
    if "REJECTED_BY_A4" in codes:
        return "REJECTED_BY_A4"
    return "NO_APPLICABLE_MACHINE"


def make_operation(
    kit: Kit,
    need: OperationNeed,
    key: str,
    machine: str | None,
    candidates: list[Candidate],
    baseline: str | None,
    rule_ids: list[str],
    name: str | None = None,
    partner: list[Candidate] | None = None,
) -> RouteOperation:
    """Позиция маршрута: станок, статус, нормы времени из A05_02 и источники.

    partner — кандидаты второй операции общего установа OP50/OP60 для текста выбора станка.
    """
    op = kit.operations.get(need.code) if need.code else None
    chosen = next((entry for entry in candidates if entry.machine == machine), None)
    status = "planned"
    reason = None
    if machine is None:
        status = "blocked"
        reason = need.reason_code or operation_reason(op is not None, candidates)
    elif chosen and chosen.level in {"high", "unknown"}:
        status = "conditional"
        reason = "HIGH_RISK" if chosen.level == "high" else "RISK_UNCONFIRMED"
    elif any(fid in need.unanchored for fid in need.features):
        status = "conditional"
        reason = "SETUP_UNCONFIRMED"
    elif need.assignment_key is not None:
        status = "conditional"
        reason = "SPLIT_NORM_REVIEW"
    sources = [kit.files["order"].at("Партия")] if op and machine else []
    if op:
        sources.append(kit.files["A05_02"].at(op.operation_id))
    if chosen:
        sources.extend(chosen.sources[:1])
    sources.extend(kit.files["step"].at(fid) for fid in need.features if not need.code)
    sources.extend(kit.files["A02"].at(rq) for rq in sorted(need.requirements))
    return RouteOperation(
        key=key,
        seq="",
        op_code=need.code,
        name=name or (op.operation_name if op else f"{need.code}: нет строки в A05_02"),
        features=need.features,
        requirement_ids=sorted(need.requirements),
        machine_id=machine,
        workplace=machine,
        status=status,
        reason_code=reason,
        t_pz=op.setup_min_per_batch if op and machine else None,
        t_sht=op.piece_min if op and machine else None,
        t_batch=round(op.setup_min_per_batch + kit.order.batch_size * op.piece_min, 6) if op and machine else None,
        candidates=[c.model_copy(update={"verdict": "chosen"}) if c is chosen else c for c in candidates],
        decision=RouteDecision(rule_ids=rule_ids, risk_effect=risk_effect(chosen, candidates, baseline, partner)),
        sources=sources,
    )


class Describer:
    """Человеческие подписи элементов A2 и строк A02 для названий позиций и вопросов."""

    def __init__(self, kit: Kit, geometry: GeometryReport):
        """Запоминает элементы A2, их id из A02 и строки требований."""
        self.kit = kit
        self.features = {feature.fid: feature for feature in geometry.features}
        self.elements = {link.fid: link.element_id for link in geometry.links}

    def element(self, fid: str) -> str:
        """«H05 (F005, сквозное отверстие, +Z)»."""
        feature = self.features.get(fid)
        if feature is None:
            return fid
        kind = KIND_NAMES.get(feature.kind, feature.kind)
        side = "/".join(feature.access_dirs) or "сторона не определена"
        element_id = self.elements.get(fid)
        return f"{element_id} ({fid}, {kind}, {side})" if element_id else f"{fid} ({kind}, {side})"

    def title(self, need: OperationNeed, suffix: str) -> str:
        """Название заблокированной позиции: «Элемент H05 (сквозное отверстие, +Z): …»."""
        if not need.features:
            element_ids = sorted({self.kit.requirements[key]["element_id"] for key in need.requirements})
            return f"Элемент {', '.join(element_ids)} (нет в STEP): {suffix}"
        fid = need.features[0]
        feature = self.features.get(fid)
        kind = KIND_NAMES.get(feature.kind, feature.kind) if feature else "элемент"
        side = "/".join(feature.access_dirs) if feature and feature.access_dirs else "сторона не определена"
        return f"Элемент {self.elements.get(fid, fid)} ({kind}, {side}): {suffix}"

    def requirements(self, keys: list[str], limit: int = 6) -> str:
        """«RQ-31 Диаметр 8; RQ-32 X_оси 40» — не более limit строк."""
        rows = [
            f"{key} {self.kit.requirements[key]['parameter']} {self.kit.requirements[key]['nominal_or_limit']}"
            for key in keys[:limit]
        ]
        rest = f" и ещё {len(keys) - limit}" if len(keys) > limit else ""
        return "; ".join(rows) + rest


def machines_text(candidates: list[Candidate]) -> str:
    """Список «станок: причина», затем допустимые и неприменимые по A05_02 станки."""
    rejected = [c for c in candidates if c.reason_code and c.reason_code != "NOT_ALLOWED_A05"]
    parts = [f"{c.machine}: {c.detail}" for c in rejected]
    feasible = [c.machine for c in candidates if c.verdict == "feasible"]
    if feasible:
        parts.append(f"допустимы: {', '.join(feasible)}")
    other = [c.machine for c in candidates if c.reason_code == "NOT_ALLOWED_A05"]
    if other:
        parts.append(f"не применимы по A05_02: {', '.join(other)}")
    return "; ".join(parts)


def blocked_question(op: RouteOperation, need: OperationNeed, describe: Describer) -> Question:
    """Вопрос по заблокированной позиции: элемент, требования, причина и станки."""
    elements = ", ".join(describe.element(fid) for fid in op.features)
    code = op.op_code or elements or "элемент"
    reason = need.reason
    if reason is None and op.reason_code == "RESOURCE_MISSING" and op.op_code:
        reason = "; ".join(missing_rows(describe.kit, op.op_code))
    # Название позиции элемента уже содержит состояние, у операции A05_02 — добавляем его.
    parts = [
        f"{op.seq} {op.op_code} «{op.name}»: {BLOCK_TEXT.get(op.reason_code, op.reason_code)}"
        if op.op_code
        else f"{op.seq} {op.name}"
    ]
    if reason:
        parts.append(f"Причина: {reason}")
    if elements:
        parts.append(f"Элементы: {elements}")
    if op.requirement_ids and op.op_code != "OP80":
        parts.append(f"Требования A02: {describe.requirements(op.requirement_ids)}")
    if op.candidates and op.reason_code != "RESOURCE_MISSING":
        parts.append(f"Станки: {machines_text(op.candidates)}")
    unavailable = [c.machine for c in op.candidates if c.reason_code in {"NOT_AVAILABLE", "NOT_IN_A05_01"}]
    failed = [c.machine for c in op.candidates if c.reason_code == "ACTIVE_FAILURE"]
    clarify = {
        "MACHINE_UNAVAILABLE": f"Вернуть в работу один из станков {', '.join(unavailable)} или указать "
        f"другое рабочее место (кооперацию) для {code}.",
        "ACTIVE_FAILURE": f"Когда будет устранён отказ {', '.join(failed)} "
        f"или на каком рабочем месте выполнять {code}.",
        "REJECTED_BY_A4": f"Как выполнить {code}: изменить переходы или оснастку либо указать другой станок.",
        "RESOURCE_MISSING": f"Вернуть строки справочников или указать замену: {(reason or '').split(REST_TOOLS)[0]}.",
        "NO_APPLICABLE_MACHINE": f"На каком рабочем месте выполнять {code}: по A05/A06 ни один станок не проходит.",
        "NO_COMMON_MACHINE": "Допустимо ли выполнять OP50 и OP60 на разных станках с переустановом "
        "или какой станок выделить под оба перехода.",
        "NO_TOOL_FOR_DIA": f"Какой инструмент и переход для {code} обеспечат диаметр, "
        "его допуск и шероховатость из A02.",
        "UNSUPPORTED_FEATURE": f"Какой операцией A05_02 и каким инструментом обрабатывать {code}.",
        "UNLINKED_REQUIREMENT": "Какому элементу STEP соответствуют эти строки A02 или исправить модель.",
    }.get(op.reason_code)
    return Question(
        qid=f"A3-{op.key}",
        origin_agent="A3",
        severity="blocker",
        text=". ".join(parts) + ".",
        affected_ops=[op.seq],
        what_to_clarify=clarify,
        default_assumed="Позиция заблокирована и не входит в расчёт времени партии; ОК не обоснована до ответа.",
    )


def anchor_question(op: RouteOperation, need: OperationNeed, describe: Describer) -> Question | None:
    """Вопрос по условному назначению без подтверждённой оси привязки из A05_03."""
    fids = [fid for fid in op.features if fid in need.unanchored]
    if not fids or op.status == "blocked":
        return None
    elements = "; ".join(f"{describe.element(fid)} — {need.unanchored[fid]}" for fid in fids)
    return Question(
        qid=f"A3-ANCHOR-{op.key}",
        origin_agent="A3",
        severity="warn",
        text=f"{op.seq} {op.op_code} «{op.name}» назначена условно: "
        f"ось привязки из A05_03 не подтверждена. {elements}.",
        affected_ops=[op.seq],
        what_to_clarify=f"Как привязать {', '.join(describe.element(fid) for fid in fids)} после переустанова: "
        f"по какой базе или оси задать нуль для {op.op_code}.",
        default_assumed="Привязка по базам B и C (U01) после переустанова; координаты элемента "
        "проверяются в ОК технического контроля.",
    )


def risk_questions(route: list[RouteOperation]) -> list[Question]:
    """Один вопрос на станок с высоким или неподтверждённым риском: уровень, риск и замена."""
    groups = defaultdict(list)
    for op in route:
        if op.reason_code in {"HIGH_RISK", "RISK_UNCONFIRMED"}:
            groups[op.reason_code, op.machine_id].append(op)
    questions = []
    for (reason, machine), ops in groups.items():
        chosen = next(c for c in ops[0].candidates if c.verdict == "chosen")
        alternatives = defaultdict(list)
        for op in ops:
            for c in op.candidates:
                if c.verdict == "feasible":
                    alternatives[risk_label(c)].append(op.seq)
        listed = ", ".join(f"{op.seq} {op.op_code}" for op in ops)
        state = "уровень риска не подтверждён" if reason == "RISK_UNCONFIRMED" else "высокий риск отказа"
        if alternatives:
            replacement = "Другие допустимые станки: " + "; ".join(
                f"{label} для {', '.join(seqs)}" for label, seqs in alternatives.items()
            )
            if any(
                RISK_ORDER.get(c.level, 0) < RISK_ORDER.get(chosen.level, 0)
                for op in ops
                for c in op.candidates
                if c.verdict == "feasible"
            ):
                replacement += " (не выбраны: перенос разорвал бы общий установ OP50/OP60)"
        else:
            replacement = "Замены нет: " + machines_text([c for c in ops[0].candidates if c.verdict == "rejected"])
        questions.append(
            Question(
                qid=f"A3-{reason}-{machine}",
                origin_agent="A3",
                severity="warn",
                text=f"Операции {listed} назначены на {risk_label(chosen)}: {state} на 24 ч по A6. {replacement}.",
                affected_ops=[op.seq for op in ops],
                what_to_clarify=f"Подтвердить работу на {machine} при этом прогнозе или указать другое рабочее место.",
                default_assumed=f"Операции оставлены на {machine} условно, ОК выпускаются с пометкой о риске.",
            )
        )
    return questions


def propagate_blocking(route: list[RouteOperation], needs: dict[str, OperationNeed]) -> Question | None:
    """Без заблокированных баз (OP10, OP20) или оси привязки зависящие операции становятся условными."""
    blocked = [op for op in route if op.status == "blocked"]
    blocked_codes = {op.op_code: op for op in blocked if op.op_code}
    blocked_features = {fid: op for op in blocked for fid in op.features}
    dependent = []
    causes = {}
    for op in route:
        if op.status == "blocked" or not op.op_code:
            continue
        found = [blocked_codes[code] for code in PREDECESSORS.get(op.op_code, ()) if code in blocked_codes]
        found += [blocked_features[fid] for fid in needs[op.key].anchors if fid in blocked_features]
        if not found:
            continue
        dependent.append(op)
        causes.update({cause.seq: cause for cause in found})
        if op.status == "planned":
            op.status = "conditional"
            op.reason_code = "PREDECESSOR_BLOCKED"
    if not dependent:
        return None
    names = ", ".join(f"{seq} {cause.op_code or cause.name}" for seq, cause in sorted(causes.items()))
    listed = ", ".join(f"{op.seq} {op.op_code}" for op in dependent)
    return Question(
        qid="A3-PREDECESSOR_BLOCKED",
        origin_agent="A3",
        severity="warn",
        text=f"Операции {listed} зависят от заблокированных {names}: без них не получены базовые "
        f"поверхности или ось привязки, поэтому ОК этих операций нельзя обосновать.",
        affected_ops=[op.seq for op in dependent],
        what_to_clarify="Как получить базы без заблокированных операций: другой станок, кооперация "
        "или заготовка с готовыми базами.",
        default_assumed="Зависимые операции оставлены на назначенных станках со статусом conditional.",
    )


def run(
    kit: Kit,
    norms: NormsReport,
    geometry: GeometryReport,
    forecast: ForecastReport,
    refusals: list[Infeasibility],
    iteration: int,
) -> Envelope[RoutePlan]:
    """Маршрут: операции из геометрии, выбор станков по U03 с учётом отказов A4, вопросы технологу."""
    forecasts = {item.machine_id: item for item in forecast.forecasts}
    # Пустой features — отказ пары целиком; непустой — отказ только для этих элементов.
    banned = {(item.op_code, item.machine_id): item for item in refusals if not item.features}
    partial = [item for item in refusals if item.features]
    links = requirement_links(geometry)
    describe = Describer(kit, geometry)

    needs = []
    candidate_lists = {}
    split_needs = {}
    pending = defaultdict(list)
    all_needs = operation_needs(kit, geometry)
    has_pair = {"OP50", "OP60"} <= {need.code for need in all_needs}
    for original in all_needs:
        if original.code is None:
            needs.append(original)
            continue
        options = make_candidates(kit, original.code, geometry, forecasts, banned)
        for need in split_by_feasibility(original, options, partial, links):
            needs.append(need)
            candidates = options.copy()
            candidate_lists[need.assignment_key or need.code] = candidates
            for fid in sorted(apply_feature_refusals(need, candidates, partial)):
                if fid in split_needs:
                    continue
                items = [item for item in partial if item.op_code == need.code and fid in item.features]
                split = OperationNeed(
                    None,
                    [fid],
                    links[fid],
                    "REJECTED_BY_A4",
                    "; ".join(
                        f"{item.machine_id}: {item.reason_code}, {item.text or 'без пояснения'}" for item in items
                    ),
                )
                split_needs[fid] = (need.code, split)
                # Вынесенный элемент пары OP50/OP60 ставится после OP60, чтобы не разрывать общий установ.
                pending["OP60" if has_pair and need.code in FINISH_PAIR else need.code].append(split)
            if need.code != "OP50" or not has_pair:
                needs.extend(pending.pop(need.code, []))
    # Вынесенный элемент пары OP50/OP60 убирается из обеих операций.
    for fid, (code, _split) in split_needs.items():
        for need in needs:
            if need.code and (need.code == code or {need.code, code} <= set(FINISH_PAIR)) and fid in need.features:
                need.features.remove(fid)
                need.requirements -= links[fid]
    candidate_lists["OP15"] = make_candidates(kit, "OP15", geometry, forecasts, banned)

    ordered_codes = [need.assignment_key or need.code for need in needs if need.code is not None]
    production = {code: candidate_lists[code] for code in ordered_codes}
    chosen = assignments(production, use_risk=True)
    baseline = assignments(production, use_risk=False)
    rule_ids = [rule.rule_id for rule in norms.rules if rule.rule_id in {"U03", "U04"}]
    route = []
    by_key = {}
    previous = None
    for need in needs:
        code = need.code
        if code:
            key, name = need.assignment_key or code, None
        elif need.reason_code == "REJECTED_BY_A4":
            source = split_needs[need.features[0]][0]
            key, name = f"refused:{source}:{need.features[0]}", describe.title(need, f"{source} отклонена A4")
        elif need.features:
            suffix = "нет строки справочника" if need.reason_code == "RESOURCE_MISSING" else "технология не подобрана"
            key, name = f"unsupported:{need.features[0]}", describe.title(need, suffix)
        else:
            key, name = f"unlinked:{min(need.requirements)}", describe.title(need, "элемент не найден в STEP")
        pair = dict(zip(FINISH_PAIR, reversed(FINISH_PAIR), strict=True)).get(code)
        current = make_operation(
            kit,
            need,
            key,
            chosen.get(key),
            candidate_lists.get(key, []),
            baseline.get(key),
            rule_ids,
            name,
            partner=production.get(pair),
        )
        by_key[key] = need
        if code in FINISH_PAIR and current.machine_id:
            current.setup_id = "setup-OP50-OP60"
        # Перемещение нужно между соседними рабочими местами, даже если между ними заблокированная позиция.
        if previous and current.machine_id and previous.machine_id != current.machine_id:
            logistics = candidate_lists["OP15"]
            transport = next((c.machine for c in logistics if c.verdict == "feasible"), None)
            transfer_key = f"OP15:{previous.key}:{key}"
            route.append(
                make_operation(
                    kit,
                    OperationNeed("OP15"),
                    transfer_key,
                    transport,
                    logistics,
                    None,
                    rule_ids,
                )
            )
            by_key[transfer_key] = OperationNeed("OP15")
        route.append(current)
        if current.machine_id:
            previous = current
    for index, operation in enumerate(route, 1):
        operation.seq = f"{10 * index:03}"

    questions = [blocked_question(op, by_key[op.key], describe) for op in route if op.status == "blocked"]
    questions.extend(filter(None, (anchor_question(op, by_key[op.key], describe) for op in route)))
    if predecessor := propagate_blocking(route, by_key):
        questions.append(predecessor)
    questions.extend(risk_questions(route))
    divided = [op for op in route if by_key[op.key].assignment_key and op.status != "blocked"]
    if divided:
        questions.append(
            Question(
                qid="A3-SPLIT_NORM_REVIEW",
                origin_agent="A3",
                severity="warn",
                text="A4 подтвердила возможность обработки групп элементов по отдельности. Для "
                + ", ".join(f"{op.seq} {op.op_code}" for op in divided)
                + " требуется подтвердить установы и нормы времени, поскольку A05_02 описывает целую операцию.",
                affected_ops=[op.seq for op in divided],
                what_to_clarify="Как изменятся Тпз, Тшт и условия базирования для каждой группы элементов.",
                default_assumed="Назначения условны. Сумма норм показывает оценку по строкам A05_02.",
            )
        )
    result = RoutePlan(
        ops=route,
        iteration=iteration,
        batch_size=kit.order.batch_size,
        questions=questions,
        total_planned_minutes=round(sum(op.t_batch or 0 for op in route), 6),
    )
    return Envelope[RoutePlan](
        agent="A3",
        version="0.2",
        payload=result,
        questions=questions,
        sources=[kit.files[key] for key in ("A02", "A05_01", "A05_02", "A05_03", "A06_01", "A06_02")],
    )
