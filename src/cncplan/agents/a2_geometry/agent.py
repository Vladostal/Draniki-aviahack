"""A2. Извлекает геометрию STEP и связывает её с требованиями A02.

Точка входа раннера: cncplan.agents.a2_geometry.agent:run.
"""

from math import hypot
from typing import TYPE_CHECKING

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.geometry import Dimensions, Feature, GeometryReport
from cncplan.io.kit_loader import Kit, source_ref

from .brep import AXES, Element, extract_geometry
from .matching import match, number

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext

AGENT_VERSION = "0.2"


def fmt(value: float) -> str:
    """Число для текста вопроса: до тысячных, без лишних нулей."""
    return f"{round(value, 3):g}"


def where(element: Element) -> str:
    """Где элемент: центр и габарит в координатах детали, доступ и грани."""
    center = element.bounds.center()
    size = "×".join(fmt(value) for value in element.bounds.size())
    text = (
        f"центр X{fmt(center['x'])} Y{fmt(center['y'])} Z{fmt(center['z'])} мм от баз B/C/A, "
        f"габарит {size} мм, доступ {'/'.join(element.access_dirs) or 'не определён'}"
    )
    return text + (f", грани: {element.faces}" if element.faces else "")


def anchor(rows: list[dict[str, str]]) -> tuple[float, float] | None:
    """Точка группы A02 в плане XY: столбцы x_mm/y_mm или параметры X_/Y_оси и центра."""
    point: dict[str, float] = {}
    for row in rows:
        for axis in ("x", "y"):
            value = number(row.get(f"{axis}_mm"))
            parameter = row["parameter"].casefold()
            if parameter in (f"{axis}_оси", f"{axis}_центра"):
                value = number(row.get("nominal_or_limit"))
            if value is not None:
                point.setdefault(axis, value)
    return (point["x"], point["y"]) if len(point) == 2 else None


def nearest_group(
    element: Element, unmatched: dict[str, list[dict[str, str]]]
) -> str:
    """Ближайшая к элементу несвязанная группа A02 — подсказка технологу."""
    best = None
    for element_id, rows in unmatched.items():
        point = anchor(rows)
        if point is None:
            continue
        dx = max(element.bounds.lower[0] - point[0], 0.0, point[0] - element.bounds.upper[0])
        dy = max(element.bounds.lower[1] - point[1], 0.0, point[1] - element.bounds.upper[1])
        distance = hypot(dx, dy)
        if best is None or distance < best[0]:
            best = (distance, element_id, rows)
    if best is None:
        return ""
    distance, element_id, rows = best
    ids = ", ".join(sorted(row["requirement_id"] for row in rows))
    return (
        f" Ближайшая несвязанная группа A02: {element_id} «{rows[0]['feature_type']}» "
        f"({ids}), {fmt(distance)} мм от контура элемента в плане."
    )


def feature_question(fid: str, element: Element, unmatched: dict[str, list[dict[str, str]]]) -> Question:
    """Вопрос по элементу STEP, который не распознан или не связан с A02."""
    hint = nearest_group(element, unmatched)
    if element.kind == "unknown":
        return Question(
            qid=f"A2-{fid}",
            origin_agent="A2",
            severity="warn",
            text=f"Элемент STEP {fid} не распознан: {where(element)}.{hint}",
            what_to_clarify=(
                f"Какой элемент чертежа (обозначение A02) находится в этом месте, его форма и "
                "требования к нему."
            ),
            default_assumed="Технология для элемента не назначается; операция по нему ждёт ответа.",
        )
    dims = ", ".join(f"{name} {fmt(value)}" for name, value in element.dims.items())
    return Question(
        qid=f"A2-{fid}",
        origin_agent="A2",
        severity="warn",
        text=(
            f"Элемент STEP {fid} ({element.kind}: {dims} мм) не связан со строками A02: "
            f"{where(element)}.{hint}"
        ),
        what_to_clarify="Какие строки A02 задают требования к этому элементу.",
        default_assumed=(
            "Размеры берутся из STEP; допуски, шероховатость и базы по A02 для элемента не заданы."
        ),
    )


def requirement_question(
    element_id: str, rows: list[dict[str, str]], unmatched: set[str], reason: str
) -> Question:
    """Вопрос по группе строк A02, для которой не найден элемент STEP."""
    rows = sorted(
        (row for row in rows if row["requirement_id"] in unmatched),
        key=lambda row: row["requirement_id"],
    )
    listed = "; ".join(
        f"{row['requirement_id']} {row['parameter']} {row.get('nominal_or_limit', '')}".strip()
        for row in rows
    )
    first = rows[0]
    return Question(
        qid=f"A2-A02-{element_id}",
        origin_agent="A2",
        severity="warn",
        text=(
            f"Строки A02 элемента {element_id} «{first['feature_type']}» "
            f"({first.get('locator', '')}): {listed} — не связаны с элементом STEP: "
            f"{reason or 'причина не определена'}."
        ),
        what_to_clarify=(
            f"Есть ли элемент {element_id} в модели STEP и верны ли его вид, координаты и размеры в A02."
        ),
        default_assumed="Требования этих строк не попадают в маршрут и карты до уточнения.",
    )


def analyze_kit(kit: Kit) -> Envelope[GeometryReport]:
    """Собирает измеренную геометрию, ссылки на исходные данные и вопросы."""
    path = kit.path("step")
    step = source_ref(path)
    if step.sha256 != kit.files["step"].sha256:
        raise ValueError(f"A2: STEP {path.name} изменился после загрузки комплекта")
    geometry = extract_geometry(path)
    part = geometry.part
    indexed = {f"F{index:03d}": element for index, element in enumerate(geometry.elements, 1)}
    features = [
        Feature(
            fid=fid,
            kind=element.kind,
            dims=element.dims,
            position=element.position,
            access_dirs=list(element.access_dirs),
        )
        for fid, element in indexed.items()
    ]
    result = match(indexed, kit.requirements, part)

    unmatched_rows = set(result.unmatched_requirements)
    unmatched_groups: dict[str, list[dict[str, str]]] = {}
    for row in kit.requirements.values():
        if row["requirement_id"] in unmatched_rows:
            unmatched_groups.setdefault(row["element_id"], []).append(row)
    questions = [
        Question(
            qid=f"A2-step-{index}",
            origin_agent="A2",
            severity="warn",
            text=note,
            what_to_clarify="Исправить модель STEP или подтвердить, что такой разбор допустим.",
            default_assumed="Используется разбор, описанный в замечании.",
        )
        for index, note in enumerate(geometry.notes, 1)
    ]
    questions += [
        feature_question(fid, indexed[fid], unmatched_groups) for fid in result.unmatched_features
    ]
    questions += [
        requirement_question(
            element_id,
            [row for row in kit.requirements.values() if row["element_id"] == element_id],
            unmatched_rows,
            result.reasons.get(element_id, ""),
        )
        for element_id in sorted(unmatched_groups)
    ]

    a02 = kit.files["A02"]
    source_rows = sorted(
        {rq for link in result.links for rq in link.requirement_ids}
        | {rq for ids in result.references.values() for rq in ids}
    )
    payload = GeometryReport(
        step_sha256=step.sha256,
        units="mm",
        bbox=Dimensions(**dict(zip(AXES, part.size()))),
        features=features,
        links=result.links,
        unmatched_features=result.unmatched_features,
        unmatched_requirements=result.unmatched_requirements,
        datum={
            "A": "z=0",
            "B": "x=0",
            "C": "y=0",
            "method": "bbox_min",
            "translation": [-coordinate for coordinate in part.lower],
        },
        volume_mm3=geometry.volume,
        reference_requirements=result.references,
        source_summary={
            "files": [step.model_dump(), a02.model_dump()],
            "rows": [a02.at(rq).model_dump() for rq in source_rows],
        },
    )
    return Envelope[GeometryReport](
        agent="A2",
        version=AGENT_VERSION,
        payload=payload,
        questions=questions,
        sources=[step, a02],
    )


def run(ctx: "RunContext") -> Envelope[GeometryReport]:
    """Входная точка A2 для раннера: читает STEP и A02 только через ctx.kit."""
    return analyze_kit(ctx.kit)
