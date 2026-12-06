"""Технологические факты операции: глубина резания, ширина и радиусы кармана, пределы
диаметров, позиционный допуск и сторона доступа.

Всё берётся из строк A02, которые A3 привязал к операции, и из габарита STEP (A2).
Ни одного размера детали в коде нет: только корни слов в именах параметров и типах.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from cncplan.contracts.common import SourceRef
from cncplan.contracts.geometry import Feature, GeometryReport

from .tables import Limits, Shop, limits

HOLE_ROOT = "отверст"
POCKET_ROOT = "карман"
CBORE_ROOTS = ("ступен", "цеков", "зенков")


@dataclass
class Depth:
    """Глубина, которую снимает операция, и как она получена."""

    value: float | None
    kind: str  # вид: blind (глухой), through (сквозной), face (плоскость), none (не определена)
    sources: list[SourceRef] = field(default_factory=list)
    text: str = ""


@dataclass
class Bound:
    """Числовое ограничение с источником (ширина кармана, радиус угла, допуск)."""

    value: float
    sources: list[SourceRef]
    text: str


@dataclass
class HoleLimit:
    """Пределы диаметра элемента из строки A02 «Диаметр»."""

    element_id: str
    requirement_id: str
    limits: Limits
    feature_type: str


@dataclass
class ElementFacts:
    """Факты одного элемента операции: по ним выполнимость проверяется отдельно для каждого элемента.

    Элемент — `element_id` строк A02; если у элемента STEP нет строк A02, элементом служит его fid.
    """

    element_id: str
    fids: list[str]
    rows: list[tuple[str, dict[str, str]]]
    depth: Depth
    closed_width: Bound | None
    corner_radius: Bound | None
    holes: list[HoleLimit]
    position_tol: Bound | None
    pocket_without_radius: bool = False

    @property
    def label(self) -> str:
        """«<id A02> (<fid>)» — элемент A02 и его элементы STEP."""
        if self.fids and self.fids != [self.element_id]:
            return f"{self.element_id} ({', '.join(self.fids)})"
        return self.element_id


@dataclass
class OpFacts:
    """Всё, что A4 знает об операции до выбора режима и проверок."""

    rows: list[tuple[str, dict[str, str]]]
    features: list[Feature]
    depth: Depth
    items: list[ElementFacts]
    side: str  # сторона доступа: +Z (сверху) или -Z (снизу, после переустанова)

    @property
    def elements(self) -> list[str]:
        """Элементы A02 операции в порядке появления."""
        return list(dict.fromkeys(row["element_id"] for _, row in self.rows))


def _param(row: dict[str, str]) -> str:
    """Имя параметра строки A02 в нижнем регистре."""
    return row.get("parameter", "").casefold()


def _type(row: dict[str, str]) -> str:
    """Тип элемента строки A02 в нижнем регистре."""
    return row.get("feature_type", "").casefold()


def op_depth(
    shop: Shop, geometry: GeometryReport, rows: list[tuple[str, dict[str, str]]], features: list[Feature]
) -> Depth:
    """Глубина резания операции (или одного элемента) по строкам A02 (U02) и габариту STEP."""
    thickness = geometry.bbox.z
    step_ref = shop.ref("step")
    depth_rows = [(rq, row) for rq, row in rows if "глубин" in _param(row) and limits(row).nominal is not None]
    if depth_rows:
        rq, row = max(depth_rows, key=lambda item: limits(item[1]).nominal or 0)
        value = limits(row).nominal
        return Depth(
            value, "blind", [shop.ref("A02", rq, "nominal_or_limit")], f"глубина {row['parameter']} = {value} мм ({rq})"
        )
    if any(HOLE_ROOT in _type(row) and "сквозн" in _type(row) for _, row in rows) or any(
        f.kind == "through_hole" for f in features
    ):
        return Depth(
            thickness,
            "through",
            [step_ref.at("bbox", "z")],
            f"сквозная обработка на толщину {thickness} мм (габарит Z из STEP)",
        )
    thickness_rows = [(rq, row) for rq, row in rows if _param(row) == "толщина_z"]
    if thickness_rows:
        rq, row = thickness_rows[0]
        part_z = limits(row).nominal or thickness
        blank_z = shop.kit.order.blank.z
        stock = round((blank_z - part_z) / 2, 6)
        return Depth(
            stock,
            "face",
            [shop.ref("order", "Заготовка"), shop.ref("A02", rq, "nominal_or_limit")],
            f"припуск на сторону ({blank_z} − {part_z}) / 2 = {stock} мм",
        )
    if any(_param(row).startswith("габарит") for _, row in rows):
        return Depth(
            thickness, "through", [step_ref.at("bbox", "z")], f"контур на всю высоту {thickness} мм (габарит Z из STEP)"
        )
    return Depth(None, "none", [], "глубина резания не определяется по A02")


def element_facts(
    shop: Shop,
    geometry: GeometryReport,
    element_id: str,
    rows: list[tuple[str, dict[str, str]]],
    features: list[Feature],
) -> ElementFacts:
    """Ширина и радиус кармана, диаметры, позиционный допуск и глубина одного элемента.

    Сначала строки A02 этого элемента; размеры STEP — только его собственных элементов STEP
    (запасной путь, если в A02 их нет). Чужие строки другого кармана не используются.
    """
    is_pocket = any(POCKET_ROOT in _type(row) for _, row in rows) or any(f.kind == "pocket" for f in features)
    width = None
    radius = None
    if is_pocket:
        for rq, row in rows:
            lim = limits(row)
            param = _param(row)
            if (
                param.startswith(("ширина", "длина"))
                and lim.lower is not None
                and (width is None or lim.lower < width.value)
            ):
                width = Bound(lim.lower, [shop.ref("A02", rq)], f"{row['parameter']} не менее {lim.lower} мм ({rq})")
            if "радиус" in param and (lim.lower if lim.lower is not None else lim.nominal) is not None:
                value = lim.lower if lim.lower is not None else lim.nominal
                radius = Bound(value, [shop.ref("A02", rq)], f"{row['parameter']} не менее {value} мм ({rq})")

    # Запасной путь: если в A02 нет ширины или радиуса кармана, берём их из STEP (A2).
    step_ref = shop.ref("step")
    for feature in features:
        if feature.kind != "pocket":
            continue
        sizes = [feature.dims[k] for k in ("width_x", "length_y", "width", "length") if k in feature.dims]
        if width is None and sizes:
            width = Bound(
                min(sizes), [step_ref.at(feature.fid, "dims")], f"ширина кармана {min(sizes)} мм (STEP, {feature.fid})"
            )
        if radius is None and "corner_radius" in feature.dims:
            value = feature.dims["corner_radius"]
            radius = Bound(
                value, [step_ref.at(feature.fid, "corner_radius")], f"радиус угла {value} мм (STEP, {feature.fid})"
            )

    holes = [
        HoleLimit(row["element_id"], rq, limits(row), row.get("feature_type", ""))
        for rq, row in rows
        if _param(row) == "диаметр" and limits(row).lower is not None
    ]
    position = None
    for rq, row in rows:
        lim = limits(row)
        if re.match(r"[xy]_", _param(row)) and lim.tolerance:
            half = lim.tolerance / 2
            if position is None or half < position.value:
                position = Bound(half, [shop.ref("A02", rq)], f"±{half:g} мм по {row['parameter']} ({rq})")
    return ElementFacts(
        element_id=element_id,
        fids=[f.fid for f in features],
        rows=rows,
        depth=op_depth(shop, geometry, rows, features),
        closed_width=width,
        corner_radius=radius,
        holes=holes,
        position_tol=position,
        pocket_without_radius=is_pocket and radius is None,
    )


def op_facts(
    shop: Shop, geometry: GeometryReport, requirement_ids: list[str], fids: list[str], actions: list[str]
) -> OpFacts:
    """Собирает факты операции из её строк A02, элементов STEP и текста переходов A05_03.

    Элементы группируются по `element_id` A02; элементы STEP привязываются к ним по связям A2.
    """
    rows = shop.requirement_rows(requirement_ids)
    by_fid = {f.fid: f for f in geometry.features}
    features = [by_fid[fid] for fid in fids if fid in by_fid]

    element_fids: dict[str, list[str]] = {}
    for link in geometry.links:
        if link.fid in by_fid and link.fid in fids:
            element_fids.setdefault(link.element_id, []).append(link.fid)
    order = list(dict.fromkeys(row["element_id"] for _, row in rows))
    linked = {fid for ids in element_fids.values() for fid in ids}
    items = []
    for element_id in order:
        own_rows = [(rq, row) for rq, row in rows if row["element_id"] == element_id]
        own_features = [by_fid[fid] for fid in element_fids.get(element_id, [])]
        items.append(element_facts(shop, geometry, element_id, own_rows, own_features))
    for feature in features:
        if feature.fid not in linked:
            items.append(element_facts(shop, geometry, feature.fid, [], [feature]))

    side = "+Z"
    if any(f.access_dirs and "+Z" not in f.access_dirs and "-Z" in f.access_dirs for f in features) or any(
        re.search(r"доступ\w* к поверхност\w* [A-ZА-Я]\b", a, re.IGNORECASE) for a in actions
    ):
        side = "-Z"
    return OpFacts(rows=rows, features=features, depth=op_depth(shop, geometry, rows, features), items=items, side=side)
