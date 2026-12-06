"""Листы установки, промежуточного сверления и служебных операций из данных A3/A4."""

from collections import defaultdict
from decimal import Decimal
from math import isfinite

from cncplan.agents.a4_process.models import OpCard, Transition
from cncplan.agents.a4_process.tables import limits, num, split_list
from cncplan.contracts.route import RouteOperation

from .content import DocInput
from .sketch import (
    LABELS,
    PARAMETERS,
    Dimension,
    Sketch,
    SketchPage,
    datum_bases,
    decimal_text,
    dimension,
    dimensions_for,
    identity,
    reason_text,
)
from .sketch_geometry import FeatureViews, SketchUnavailable, StepViews


def operation_dimensions(d, card, transition, actuals, required) -> dict[str, Dimension]:
    """Реквизиты одного перехода, размеры которого проверяются по STEP."""
    result = {}
    seen = set()
    for rid in transition.requirement_refs:
        if rid not in card.requirement_ids or rid in seen:
            raise SketchUnavailable("В переходе ОК несогласованный набор строк A02.")
        seen.add(rid)
        row = d.kit.requirements[rid]
        role = PARAMETERS.get(row["parameter"].casefold())
        if row["parameter"].casefold() == "обозначение базы":
            continue
        if role not in actuals.keys() | {"flatness", "roughness"} or role in result:
            raise SketchUnavailable(f"Строку A02 {rid} нельзя нанести на этот установ.")
        result[role] = dimension(d, rid, role, actuals.get(role))
    if missing := required - result.keys():
        raise SketchUnavailable(f"В переходе не заданы размеры: {', '.join(LABELS[role] for role in sorted(missing))}.")
    return result


def surface_pages(d, op, card, views) -> tuple[SketchPage, ...]:
    """Формирует листы базовых плоскостей, наружного контура и ручной обработки."""
    x, y, z = views.part.size()
    if op.op_code == "OP10":
        first, *rest = card.transitions
        if (
            len(rest) != 1
            or not all(word in rest[0].text.casefold() for word in ("переустанов", "противополож"))
            or not any(d.kit.requirements[rid]["element_id"] == "A" for rid in first.requirement_refs)
        ):
            raise SketchUnavailable("По переходам ОК нельзя подтвердить два последовательных установа плоскостей.")
        second = rest[0]
        base = operation_dimensions(d, card, first, {}, set())
        thickness = operation_dimensions(d, card, second, {"part_z": z}, {"part_z"})
        return (
            SketchPage(
                "Установ 1 · плоскость A",
                views.face_view(-1),
                base,
                (first,),
                "Показана формируемая плоскость A. Черновое положение — по схеме в ОК.",
                datum_labels="",
            ),
            SketchPage(
                "Установ 2 · верхняя плоскость",
                views.face_view(1),
                thickness,
                (second,),
                "Толщина выдерживается после переустановки на сформированную базу A.",
                datum_labels="A",
            ),
        )
    if op.op_code == "OP20":
        if len(card.transitions) != 1:
            raise SketchUnavailable("Для наружного контура не подтверждён единственный проходной установ.")
        (transition,) = card.transitions
        dims = operation_dimensions(d, card, transition, {"part_x": x, "part_y": y}, {"part_x", "part_y"})
        level = decimal_text(Decimal(str(z / 2)))
        return (
            SketchPage(
                "Наружный контур",
                views.contour(),
                dims,
                (transition,),
                f"Выделен наружный контур сечения Z = {level} мм по STEP. Внутренние провода исключены.",
            ),
        )

    tools = ", ".join(sorted({t.tool_id for t in card.transitions if t.tool_id}))
    if not tools:
        raise SketchUnavailable("ОК не подтверждает инструмент для ручной обработки кромок.")
    pages = []
    setup = f"Ручной инструмент {tools} (A05_03, A06_01). {card.setup_text}"
    for transition in card.transitions:
        for rid in transition.requirement_refs:
            row = d.kit.requirements[rid]
            if "кромк" not in row["feature_type"].casefold():
                continue
            point = tuple(num(row.get(f"{axis}_mm")) for axis in "xyz")
            if any(value is None or not isfinite(value) for value in point):
                raise SketchUnavailable(f"Строка {rid} не задаёт точку на обрабатываемой кромке.")
            view = views.marked_edge(point)
            pages.append(
                SketchPage(
                    f"Кромка {row['element_id']}",
                    view,
                    {},
                    (transition,),
                    f"Кромка задана точкой из {rid} (A02). Режим и контроль — в ОК.",
                    setup,
                )
            )
    return tuple(pages) or (
        SketchPage(
            "Снятие заусенцев",
            views.overview(),
            {},
            tuple(card.transitions),
            "Обзор детали. Участки обработки и размеры притупления не заданы в ОК или A02.",
            setup,
        ),
    )


def preliminary_page(d, op, card, views, feature, link) -> SketchPage:
    """Восстанавливает отверстие по диаметру назначенного сверла и подтверждает припуск."""
    if feature.kind != "through_hole":
        raise SketchUnavailable("Для подготовительного сверления не подтверждено сквозное отверстие.")
    cutting = [t for t in card.transitions if t.tool_id and t.mode is not None]
    if len(cutting) != 1 or cutting[0].tool_id not in d.kit.resources:
        raise SketchUnavailable("В ОК не найдено однозначно назначенное сверло.")
    (transition,) = cutting
    tool = transition.tool_id
    raw = d.kit.resources[tool].get("diameter_mm", "")
    if not raw:
        raise SketchUnavailable("В A06_01 не задан диаметр назначенного сверла.")
    diameter = Decimal(raw)
    if not diameter.is_finite() or diameter <= 0:
        raise SketchUnavailable("В A06_01 задан некорректный диаметр сверла.")

    final = [
        candidate
        for candidate in d.route.ops
        if candidate.op_code == "OP60"
        and candidate.setup_id == op.setup_id
        and op.setup_id
        and feature.fid in candidate.features
    ]
    if len(final) != 1 or final[0].status != "planned" or final[0].machine_id != op.machine_id:
        raise SketchUnavailable("Операция развёртывания на том же установе не подтверждена.")
    checks = [
        check
        for candidate in d.process.get("feasibility_table", [])
        if candidate["seq"] == op.seq and candidate["chosen"] and candidate["machine_id"] == card.machine
        for check in candidate["checks"]
        if check["check"] == "allowance" and check["ok"] and feature.fid in check["fids"]
    ]
    if len(checks) != 1:
        raise SketchUnavailable("A4 не подтвердила припуск для этого отверстия.")
    geometry = views.bore(feature, float(diameter))
    dims = dimensions_for(d, feature, link, op, card, geometry)
    final_rid = dims["dia"].requirement_id
    final_size = limits(d.kit.requirements[final_rid]).lower
    allowance = (Decimal(str(final_size)) - diameter) / 2
    dims["dia"] = Dimension("Ø по сверлу", decimal_text(diameter), f"A06_01 {tool}", "")
    dims.pop("roughness", None)
    dims["allowance"] = Dimension("Припуск на сторону", decimal_text(allowance), final_rid, "")
    return SketchPage(
        link.element_id,
        geometry,
        dims,
        (transition,),
        "Промежуточный цилиндр восстановлен по STEP и сверлу. Допуск сверления в исходных данных не задан.",
    )


def route_neighbours(d: DocInput, op: RouteOperation) -> tuple[RouteOperation, RouteOperation]:
    """Проверяет рабочие места по соседним исполняемым операциям маршрута."""
    index = d.route.ops.index(op)
    before = next(
        (item for item in reversed(d.route.ops[:index]) if item.machine_id and item.status != "blocked"), None
    )
    after = next((item for item in d.route.ops[index + 1 :] if item.machine_id and item.status != "blocked"), None)
    if before is None or after is None or op.key != f"OP15:{before.key}:{after.key}":
        raise SketchUnavailable("Маршрут не подтвердил рабочие места передачи детали.")
    return before, after


def catalogue_transitions(d: DocInput, op: RouteOperation) -> tuple[Transition, ...]:
    """Реквизиты служебной операции из A05_03 с подтверждённой оснасткой A06_01."""
    result = []
    for index, tid in enumerate(d.shop.transition_ids(op.op_code), 1):
        row = d.shop.transition(tid)
        fixtures = [
            fixture
            for fixture in split_list(row.get("fixture_ids"))
            if op.machine_id in d.shop.resource_machines(fixture)
        ]
        result.append(Transition(tr_no=f"{index:02d}", tid=tid, text=row["action"], fixture_ids=fixtures))
    if not result or not any(t.fixture_ids for t in result):
        raise SketchUnavailable("Для служебной операции не подтверждены переходы и оснастка.")
    return tuple(result)


def control_view(d: DocInput, views: StepViews, element: str) -> FeatureViews:
    """Выбирает область измерений только при подтверждённой связи с геометрией."""
    if element == "A":
        return views.face_view(-1)
    if element in {"B", "C"}:
        return views.side_datum(0 if element == "B" else 1)
    links = [link for link in d.geometry.links if link.element_id == element]
    if len(links) != 1:
        return views.overview()
    feature = next(item for item in d.geometry.features if item.fid == links[0].fid)
    try:
        if feature.kind in {"pocket", "step", "bottom_step"}:
            return views.flat(feature)
        if feature.kind == "counterbore":
            return views.counterbore(feature)
        if feature.kind == "through_hole":
            return views.bore(feature)
    except SketchUnavailable:
        return views.overview()
    return views.overview()


def service_sketch(d, op, views) -> Sketch:
    """Печатает схему передачи к МК или эскиз измерений к ОК ТК."""
    if not op.machine_id or op.status != "planned":
        raise SketchUnavailable("Рабочее место служебной операции не подтверждено.")
    if op.op_code == "OP15":
        if not any(row["key"] == op.key and row["machine"] == op.machine_id for row in d.process.get("transfers", [])):
            raise SketchUnavailable("A4 не подтвердила перемещение детали.")
        transitions = catalogue_transitions(d, op)
        before, after = route_neighbours(d, op)
        fixtures = list(dict.fromkeys(f for t in transitions for f in t.fixture_ids))
        setup = " · ".join(f"{fx} — {d.kit.resources[fx]['description']}" for fx in fixtures)
        card = OpCard(
            card_id="МК",
            seq=op.seq,
            op_code=op.op_code,
            op_name=op.name,
            machine=op.machine_id,
            workplace=op.workplace,
            status=op.status,
            setup_text=setup,
        )
        page = SketchPage("Передача между рабочими местами", None, {}, transitions)
        return Sketch(
            card,
            identity(d, op),
            (page,),
            views,
            {},
            transfer=(f"{before.seq} · {before.machine_id}", f"{after.seq} · {after.machine_id}"),
        )

    inspection = d.inspection
    if not inspection or inspection.seq != op.seq or inspection.machine != op.machine_id:
        raise SketchUnavailable("ОК технического контроля для операции отсутствует.")
    if inspection.status != "planned":
        raise SketchUnavailable(
            f"ОК технического контроля недоступна: {reason_text(op.reason_code, inspection.block_reason)}."
        )
    transitions = catalogue_transitions(d, op)
    groups = defaultdict(list)
    for line in inspection.lines:
        groups[line.element_id].append(line)
    if not groups:
        raise SketchUnavailable("В ОК технического контроля отсутствуют измеряемые требования.")
    pages = []
    for element, lines in groups.items():
        view = control_view(d, views, element)
        info = (
            "Выделена область контроля по A02. Способ измерения — в ОК ТК."
            if view.outlines
            else "Обзор детали. Критерии и метод измерений — в ОК ТК."
        )
        for start in range(0, len(lines), 7):
            group = lines[start : start + 7]
            dims = {
                line.requirement_id: Dimension(
                    LABELS.get(PARAMETERS.get(line.parameter.casefold()), line.parameter.replace("_", " ")),
                    line.criterion_text if line.parameter != "Обозначение базы" else line.element_id,
                    line.requirement_id,
                    line.instrument_id or "",
                )
                for line in group
            }
            pages.append(SketchPage(f"Контроль · {element}", view, dims, transitions, info))
    card = OpCard(
        card_id=inspection.card_id,
        seq=op.seq,
        op_code=op.op_code,
        op_name=op.name,
        machine=op.machine_id,
        workplace=op.workplace,
        status=op.status,
        setup_text=inspection.setup_text,
    )
    return Sketch(card, identity(d, op), tuple(pages), views, datum_bases(d, views))
