"""Выбор операции A5, проверка её установочных данных и размеров по A02."""

import os
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from pathlib import Path

from reportlab import rl_config

from cncplan.agents.a2_geometry.brep import AXES, GEOMETRY_TOLERANCE_MM, near
from cncplan.agents.a4_process.models import OpCard, Transition
from cncplan.agents.a4_process.tables import limits, num
from cncplan.contracts.geometry import Feature, GeometryLink
from cncplan.contracts.route import RouteOperation

from .content import DocInput, reason_text, status_reason
from .sketch_geometry import FeatureViews, SketchUnavailable, StepViews

KINDS = {
    "OP25": {"step"},
    "OP30": {"pocket"},
    "OP40": {"through_hole"},
    "OP50": {"through_hole"},
    "OP60": {"through_hole"},
    "OP70": {"bottom_step", "counterbore"},
}
SURFACES = {"OP10", "OP20", "OP75"}
SERVICES = {"OP15", "OP80"}
SUPPORTED = KINDS.keys() | SURFACES | SERVICES
PARAMETERS = {
    "ширина_x": "width_x",
    "длина_y": "length_y",
    "глубина_от_верха": "depth",
    "x_центра": "x",
    "y_центра": "y",
    "радиус_скруглений": "corner_radius",
    **{f"ширина_от_торца_{axis}{side}": "width" for axis in ("x", "y") for side in ("min", "max")},
    "диаметр": "dia",
    "x_оси": "x",
    "y_оси": "y",
    "габарит_x": "part_x",
    "габарит_y": "part_y",
    "толщина_z": "part_z",
    "ra_макс": "roughness",
    "плоскостность_макс": "flatness",
}
LABELS = {
    "width_x": "Ширина X",
    "length_y": "Длина Y",
    "depth": "Глубина",
    "x": "X центра",
    "y": "Y центра",
    "corner_radius": "Радиус",
    "width": "Ширина уступа",
    "roughness": "Ra, мкм",
    "dia": "Диаметр",
    "part_x": "Габарит X",
    "part_y": "Габарит Y",
    "part_z": "Толщина Z",
    "flatness": "Плоскостность",
}
REQUIRED = {
    "step": {"width", "depth"},
    "pocket": {"width_x", "length_y", "depth", "x", "y"},
    "through_hole": {"dia", "x", "y"},
    "bottom_step": {"width", "depth"},
    "counterbore": {"dia", "depth"},
}
BASE_AXES = {"A": "z", "B": "x", "C": "y"}


@dataclass(frozen=True)
class Dimension:
    """Размер, предельные отклонения и источник из одной строки A02."""

    label: str
    value: str
    requirement_id: str
    bases: str


@dataclass(frozen=True)
class SketchPage:
    """Элемент на отдельном листе КЭ с разрезом, размерами и переходами."""

    element: str
    views: FeatureViews | None
    dimensions: dict[str, Dimension]
    transitions: tuple[Transition, ...]
    note: str = ""
    setup: str = ""
    datum_labels: str = "ABC"


@dataclass(frozen=True)
class Sketch:
    """Готовые к выпуску листы одной операционной карты."""

    card: OpCard
    target: dict
    pages: tuple[SketchPage, ...]
    views: StepViews
    bases: dict[str, str]
    transfer: tuple[str, str] | None = None

    @property
    def quality(self) -> int:
        """Число различных типов подтверждённых размеров, без учёта повторов и Ra."""
        return len({role for page in self.pages for role in page.dimensions if role != "roughness"})


def font_candidates() -> list[Path]:
    """Пути к кириллическим шрифтам по порядку: переменная окружения, затем папки Linux, Windows и macOS.

    В rl_config.TTFSearchPath нет `/System/Library/Fonts/Supplemental`, где macOS хранит Arial,
    а Windows может стоять не на диске C:, поэтому эти папки добавлены явно.
    """
    override = os.environ.get("CNCPLAN_SKETCH_FONT")
    folders = [
        *rl_config.TTFSearchPath,
        "/usr/share/fonts/truetype/dejavu",
        "/usr/share/fonts/truetype/liberation",
        str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"),
        "/System/Library/Fonts/Supplemental",
        "/Library/Fonts",
    ]
    names = ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "arial.ttf", "Arial.ttf")
    found = [Path(override)] if override else []
    found.append(Path(__file__).with_name("fonts") / "LiberationSans-Regular.ttf")
    found += [Path(folder).expanduser() / name for folder in folders for name in names]
    return found


def linked_features(d: DocInput, op: RouteOperation) -> list[tuple[Feature, GeometryLink]]:
    """Подтверждает уникальную связь каждого элемента операции со строками A02."""
    pairs = []
    for fid in op.features:
        features = [feature for feature in d.geometry.features if feature.fid == fid]
        links = [link for link in d.geometry.links if link.fid == fid]
        if len(features) != 1 or len(links) != 1:
            raise SketchUnavailable(f"Для элемента STEP {fid} нет единственного соответствия в A02.")
        pairs.append((features[0], links[0]))
    if not pairs or len({link.element_id for _, link in pairs}) != len(pairs):
        raise SketchUnavailable("Элементы операции отсутствуют либо их соответствие A02 неоднозначно.")
    return sorted(pairs, key=lambda pair: pair[1].element_id)


def identity(d: DocInput, op: RouteOperation) -> dict:
    """Устойчивое обозначение операции по коду A05 и элементам A02."""
    elements = (
        [link.element_id for _, link in linked_features(d, op)]
        if op.features
        else sorted({d.kit.requirements[rid]["element_id"] for rid in op.requirement_ids if rid in d.kit.requirements})
    )
    return {"key": op.key, "op_code": op.op_code, "elements": elements}


def matches(d: DocInput, op: RouteOperation, target: dict) -> bool:
    """Сравнивает ручной выбор с актуальным маршрутом после смены его нумерации."""
    if d.geometry is None or op.op_code != target.get("op_code") or op.key != target.get("key"):
        return False
    try:
        return identity(d, op)["elements"] == target.get("elements")
    except SketchUnavailable:
        return False


def datum_bases(d: DocInput, views: StepViews) -> dict[str, str]:
    """Проверяет заявленные базы A/B/C, соответствие A02 и реальные плоскости STEP."""
    datum = getattr(d.geometry, "datum", None)
    if not isinstance(datum, dict) or datum.get("method") != "bbox_min":
        raise SketchUnavailable("A2 не подтвердил систему координат от трёх баз.")
    bases = {}
    for name, axis in BASE_AXES.items():
        required = [
            rid
            for rid, row in d.kit.requirements.items()
            if row.get("element_id") == name
            and row.get("parameter", "").casefold() == "обозначение базы"
            and row.get("nominal_or_limit") == name
            and (coordinate := num(row.get(f"{axis}_mm"))) is not None
            and near(coordinate, 0)
        ]
        index = AXES.index(axis)
        if (
            datum.get(name) != f"{axis}=0"
            or len(required) != 1
            or not any(
                face.kind == "plane" and face.axis == index and near(face.bounds.lower[index], 0)
                for _, face in views.faces
            )
        ):
            raise SketchUnavailable(f"База {name} по оси {axis.upper()} не подтверждена A02 и STEP.")
        bases[name] = required[0]
    return bases


def decimal_text(value: Decimal) -> str:
    """Печатает исходную десятичную величину без округления и лишних нулей."""
    integer, sep, fraction = format(value, "f").partition(".")
    fraction = fraction.rstrip("0")
    return f"{integer},{fraction}" if sep and fraction else integer


def deviation_text(row: dict) -> str:
    """Показывает предельные отклонения со знаком, оставляя точность исходной записи A02."""
    lower = Decimal(row["lower_deviation"] or "0")
    upper = Decimal(row["upper_deviation"] or "0")
    nominal = decimal_text(Decimal(row["nominal_or_limit"]))
    if lower == -upper:
        return f"{nominal} ±{decimal_text(abs(upper))}"
    signed = [("+" if value > 0 else "") + decimal_text(value) if value else "0" for value in (lower, upper)]
    return f"{nominal} ({signed[0]} / {signed[1]})"


def dimension(d: DocInput, rid: str, role: str, actual: float | None = None) -> Dimension:
    """Величина из A02 с проверкой поля допуска по измеренному размеру STEP."""
    row = d.kit.requirements[rid]
    expected = limits(row)
    bases = row.get("reference_bases", "").split("|") if row.get("reference_bases") else []
    if expected.nominal is None or not isfinite(expected.nominal) or not set(bases) <= BASE_AXES.keys():
        raise SketchUnavailable(f"В строке {rid} не подтверждены численное требование или его базы.")
    if role in {"roughness", "flatness"}:
        unit = "um" if role == "roughness" else "mm"
        if row["unit"] != unit or expected.upper is None:
            raise SketchUnavailable(f"В строке {rid} не подтверждён предельный размер.")
        value = "≤ " + decimal_text(Decimal(row["nominal_or_limit"]))
    else:
        if (
            row["unit"] != "mm"
            or expected.lower is None
            or expected.upper is None
            or expected.lower > expected.upper
            or actual is None
            or not (expected.lower - GEOMETRY_TOLERANCE_MM <= actual <= expected.upper + GEOMETRY_TOLERANCE_MM)
        ):
            raise SketchUnavailable(f"Размер STEP и пределы A02 расходятся либо отсутствуют в {rid}.")
        value = deviation_text(row)
    label = LABELS[role]
    if role in {"x", "y"} and "оси" in row["parameter"].casefold():
        label = f"{role.upper()} оси"
    return Dimension(label, value, rid, "|".join(bases))


def dimensions_for(
    d: DocInput,
    feature: Feature,
    link: GeometryLink,
    op: RouteOperation,
    card: OpCard,
    geometry: FeatureViews,
) -> dict[str, Dimension]:
    """Берёт размеры только из связанных строк A02 и сверяет их с моделью STEP."""
    values = {**feature.dims, **feature.position}
    roles = REQUIRED[feature.kind].copy()
    if "corner_radius" in feature.dims:
        roles.add("corner_radius")
    result = {}
    ids = set(link.requirement_ids)
    if not ids <= set(op.requirement_ids) & set(card.requirement_ids):
        raise SketchUnavailable(f"ОК и маршрут не содержат весь набор требований для {link.element_id}.")
    for rid in sorted(ids):
        row = d.kit.requirements.get(rid, {})
        parameter = row.get("parameter", "").casefold()
        role = PARAMETERS.get(parameter)
        if parameter.startswith("глубина") and feature.kind in {"bottom_step", "counterbore"}:
            role = "depth"
        if row.get("element_id") != link.element_id or role not in roles | {"roughness", "x", "y"} or role in result:
            raise SketchUnavailable(f"Строку A02 {rid} нельзя однозначно нанести на профиль {link.element_id}.")
        if role in {"x", "y"} and row.get("reference_bases") != {"x": "B", "y": "C"}[role]:
            raise SketchUnavailable(f"В строке {rid} не подтверждена база отсчёта координаты.")
        if role == "width":
            axis = geometry.axis
            side = "min" if near(geometry.wall_at, geometry.bounds.upper[axis]) else "max"
            if not parameter.endswith(AXES[axis] + side):
                raise SketchUnavailable(f"Торец уступа в строке {rid} расходится с моделью STEP.")
        result[role] = dimension(d, rid, role, values.get(role))
    if missing := roles - result.keys():
        labels = ", ".join(LABELS[role] for role in sorted(missing))
        raise SketchUnavailable(f"В A02 для {link.element_id} отсутствуют размеры: {labels}.")
    return result


def prepare(d: DocInput, op: RouteOperation, views: StepViews) -> Sketch:
    """Привязывает технологически согласованную ОК к размерным листам реальных поверхностей."""
    card = d.card_of(op.seq)
    if op.status == "blocked" or (card and card.status == "blocked"):
        reason = reason_text(op.reason_code, card.block_reason if card else None)
        raise SketchUnavailable(f"Операция {op.seq} заблокирована ({reason}).")
    if op.op_code not in SUPPORTED:
        raise SketchUnavailable(f"Для операции {op.seq} ({op.op_code or op.name}) в справочнике нет схемы КЭ.")
    if op.status == "conditional" or (card and card.status == "conditional"):
        raise SketchUnavailable(f"Операция {op.seq} условна: {status_reason(d, op)}.")
    from .sketch_operations import preliminary_page, service_sketch, surface_pages

    if op.op_code in SERVICES:
        return service_sketch(d, op, views)
    if (
        card is None
        or card.op_code != op.op_code
        or card.machine != op.machine_id
        or not card.machine
        or not card.setup_text
        or not card.transitions
        or op.status != "planned"
        or card.status != "planned"
    ):
        raise SketchUnavailable(f"Для операции {op.seq} не подтверждены переходы, станок или окончательный установ.")
    if op.op_code not in d.kit.operations or not any(t.fixture_ids for t in card.transitions):
        raise SketchUnavailable(f"Для операции {op.seq} не подтверждено приспособление.")
    bases = datum_bases(d, views)
    if op.op_code in SURFACES:
        return Sketch(card, identity(d, op), surface_pages(d, op, card, views), views, bases)
    pages = []
    for feature, link in linked_features(d, op):
        if feature.kind not in KINDS[op.op_code]:
            raise SketchUnavailable(f"Для {op.seq} не поддерживается такой профиль элемента {link.element_id}.")
        if op.op_code == "OP50":
            pages.append(preliminary_page(d, op, card, views, feature, link))
            continue
        if feature.kind == "through_hole":
            geometry = views.bore(feature)
        elif feature.kind == "counterbore":
            geometry = views.counterbore(feature)
        else:
            geometry = views.flat(feature)
        dimensions = dimensions_for(d, feature, link, op, card, geometry)
        transitions = tuple(t for t in card.transitions if set(t.requirement_refs) & set(link.requirement_ids))
        if not transitions or set(link.requirement_ids) - {rid for t in transitions for rid in t.requirement_refs}:
            raise SketchUnavailable(f"В переходах ОК не подтверждена обработка {link.element_id}.")
        if op.op_code == "OP70":
            transitions = tuple(t for t in card.transitions if t in transitions or t.mode is None)
        pages.append(SketchPage(link.element_id, geometry, dimensions, transitions))
    return Sketch(card, identity(d, op), tuple(pages), views, bases)


def eligible(d: DocInput, mode: str, previous: dict | None) -> list[Sketch]:
    """Возвращает прошедшие проверку кандидаты в порядке полноты набора размеров."""
    if not d.geometry or d.geometry.step_sha256 != d.kit.files["step"].sha256:
        raise SketchUnavailable("Активный STEP не соответствует результату A2.")
    if mode == "finish":
        candidates = [op for op in d.route.ops if op.op_code == "OP60"]
        if not candidates:
            raise SketchUnavailable("В итоговом маршруте нет операции развёртывания OP60.")
    elif mode == "auto":
        candidates = [op for op in d.route.ops if op.op_code in KINDS.keys() | SURFACES]
        if not candidates:
            raise SketchUnavailable("В итоговом маршруте нет операций поддерживаемых типов.")
    elif mode == "previous":
        candidates = [op for op in d.route.ops if previous and matches(d, op, previous)]
        if len(candidates) != 1:
            raise SketchUnavailable("Прежняя операция не найдена однозначно по коду и элементам A02.")
    else:
        candidates = [op for op in d.route.ops if op.seq == mode]
        if len(candidates) != 1:
            raise SketchUnavailable(f"В итоговом маршруте нет однозначной операции с номером {mode}.")
    views = StepViews(d.kit.path("step"))
    valid = []
    failures = []
    for candidate in candidates:
        try:
            valid.append(prepare(d, candidate, views))
        except SketchUnavailable as error:
            failures.append(f"{candidate.seq}: {error}" if mode == "auto" else str(error))
    if not valid:
        raise SketchUnavailable(" ".join(failures))
    return sorted(valid, key=lambda sketch: sketch.quality, reverse=True)
