"""Сопоставляет измеренные элементы STEP с группами строк A02."""

from collections import defaultdict
from math import isfinite

from cncplan.contracts.geometry import GeometryLink

from .brep import AXES, Bounds, Element

# Порог сравнения номиналов модели и A02, независимо от допуска изготовления.
MATCH_TOLERANCE_MM = 0.05


def number(raw: str) -> float | None:
    if not raw.strip():
        return None
    value = float(raw)
    if not isfinite(value):
        raise ValueError(f"A2: недопустимое числовое значение A02 {raw!r}")
    return value


def element_kinds(row: dict[str, str]) -> set[str]:
    shape = row["feature_type"].casefold()
    if "цеков" in shape or "ступен" in shape:
        return {"counterbore", "bottom_step"}
    if "уступ" in shape:
        return {"step", "bottom_step"}
    if "карман" in shape:
        return {"pocket"}
    if "отверст" in shape:
        if "сквоз" in shape:
            return {"through_hole"}
        if "глух" in shape:
            return {"blind_hole"}
        return {"through_hole", "blind_hole"}
    return set()


def dimension(parameter: str) -> str | None:
    if parameter.startswith("диаметр"):
        return "dia"
    if parameter.startswith("глубина"):
        return "depth"
    if parameter.startswith("ширина_от_торца"):
        return "width"
    return {
        "ширина_x": "width_x",
        "длина_y": "length_y",
        "радиус_скруглений": "corner_radius",
    }.get(parameter)


def mismatch_mm(element: Element, rows: list[dict[str, str]]) -> float | None:
    """Сравнивает доступные номинальные координаты и размеры в миллиметрах."""
    errors = []
    located = False
    for row in rows:
        for i, axis in enumerate(AXES):
            coordinate = number(row.get(f"{axis}_mm", ""))
            if coordinate is None:
                continue
            measured = (element.position[axis],)
            if axis == "z" and element.kind in {
                "through_hole",
                "blind_hole",
                "counterbore",
            }:
                # Для отверстия A02 может задавать координату на торце или у дна.
                measured = (element.bounds.lower[i], element.bounds.upper[i])
            errors.append(min(abs(value - coordinate) for value in measured))
            located |= axis in ("x", "y")

        parameter = row["parameter"].casefold()
        nominal = row.get("nominal_or_limit", "")
        for prefix in ("x", "y", "z"):
            if (
                parameter in (f"{prefix}_оси", f"{prefix}_центра")
                and (value := number(nominal)) is not None
            ):
                errors.append(abs(element.position[prefix] - value))
                located |= prefix in ("x", "y")
        if key := dimension(parameter):
            value = number(nominal)
            if value is not None:
                if key not in element.dims:
                    return None
                errors.append(abs(element.dims[key] - value))
    return max(errors) if located else None


def match(
    features: dict[str, Element],
    requirements: dict[str, dict[str, str]],
    part: Bounds,
) -> tuple[list[GeometryLink], dict[str, list[str]], list[str], list[str]]:
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in requirements.values():
        groups[row["element_id"]].append(row)

    hits: dict[str, list[tuple[str, float]]] = {}
    usage: dict[str, list[str]] = defaultdict(list)
    references = {}
    unmatched = []
    for element_id, rows in sorted(groups.items()):
        types = {row["feature_type"].casefold() for row in rows}
        ids = sorted(row["requirement_id"] for row in rows)
        if "базовая поверхность" in types:
            if element_id in {"A", "B", "C"}:
                references[element_id] = ids
            else:
                unmatched.extend(ids)
            continue
        if "габарит" in types:
            dimensions = dict(zip(("габарит_x", "габарит_y", "толщина_z"), part.size()))
            for row in rows:
                value = dimensions.get(row["parameter"].casefold())
                nominal = number(row["nominal_or_limit"]) if value is not None else None
                if nominal is not None and abs(value - nominal) <= MATCH_TOLERANCE_MM:
                    references.setdefault(element_id, []).append(row["requirement_id"])
                else:
                    unmatched.append(row["requirement_id"])
            continue

        kinds = set().union(*(element_kinds(row) for row in rows))
        candidates = []
        for fid, feature in features.items():
            if feature.kind in kinds:
                error = mismatch_mm(feature, rows)
                if error is not None and error <= MATCH_TOLERANCE_MM:
                    candidates.append((fid, error))
                    usage[fid].append(element_id)
        hits[element_id] = candidates

    links = []
    for element_id, candidates in hits.items():
        ids = sorted(row["requirement_id"] for row in groups[element_id])
        if len(candidates) == 1:
            fid, error = candidates[0]
            if len(usage[fid]) == 1:
                links.append(
                    GeometryLink(
                        fid=fid,
                        element_id=element_id,
                        requirement_ids=ids,
                        method="type+coordinates+dimensions",
                        residual_mm=round(error, 6),
                    )
                )
                continue
        unmatched.extend(ids)
    linked = {link.fid for link in links}
    return links, references, sorted(set(features) - linked), sorted(unmatched)
