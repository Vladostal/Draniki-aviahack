"""Сопоставляет измеренные элементы STEP с группами строк A02."""

from collections import defaultdict
from dataclasses import dataclass, field
from math import isfinite

from cncplan.contracts.geometry import GeometryLink

from .brep import AXES, Bounds, Element

# Порог сравнения номиналов модели и A02, независимо от допуска изготовления.
MATCH_TOLERANCE_MM = 0.05

# Слово в feature_type A02 → виды элементов A2, которые могут ему соответствовать.
# Проверяется по порядку: первое совпадение решает («Фаска отверстия» — фаска, а не отверстие).
KIND_WORDS = (
    ("фаск", {"chamfer"}),
    ("зенков", {"chamfer"}),
    ("скос", {"chamfer"}),
    ("цеков", {"counterbore", "bottom_step"}),
    # Ступень может быть соосной отверстию (цековка) или самостоятельной цилиндрической выемкой.
    ("ступен", {"counterbore", "bottom_step", "blind_hole"}),
    ("уступ", {"step", "bottom_step"}),
    ("карман", {"pocket"}),
    ("паз", {"slot"}),
    ("канавк", {"slot"}),
    ("бобыш", {"boss"}),
    ("выступ", {"boss"}),
)

# Слова в feature_type A02, указывающие сторону, с которой открыт элемент.
# locator не читаем: там часто описана плоскость отсчёта координат, а не сторона доступа.
SIDE_WORDS = {
    "-Z": ("нижн", "снизу", "z=0"),
    "+Z": ("верхн", "сверху", "z=t"),
}

# Для этих видов координата вдоль оси элемента (обычно Z, см. end_axis) в A02 может относиться
# к любому его торцу.
EITHER_END_Z = {"through_hole", "blind_hole", "counterbore", "chamfer", "boss"}


@dataclass
class MatchResult:
    """Итог сопоставления: связи, ссылки на базы и габарит, несвязанное и причины."""

    links: list[GeometryLink]
    references: dict[str, list[str]]
    unmatched_features: list[str]
    unmatched_requirements: list[str]
    # element_id A02 → почему его строки не связаны (для вопроса технологу).
    reasons: dict[str, str] = field(default_factory=dict)


def number(raw: str | None) -> float | None:
    """Читает число из ячейки A02; пустая ячейка — None."""
    if raw is None or not raw.strip():
        return None
    value = float(raw)
    if not isfinite(value):
        raise ValueError(f"A2: недопустимое числовое значение A02 {raw!r}")
    return value


def element_kinds(row: dict[str, str]) -> set[str]:
    """Виды элементов STEP, которые могут соответствовать строке A02 (по feature_type)."""
    shape = row["feature_type"].casefold()
    for word, kinds in KIND_WORDS:
        if word in shape:
            return set(kinds)
    if "отверст" in shape:
        if "сквоз" in shape:
            return {"through_hole"}
        if "глух" in shape:
            return {"blind_hole"}
        return {"through_hole", "blind_hole"}
    return set()


def required_side(rows: list[dict[str, str]]) -> str | None:
    """Сторона доступа, которую однозначно называют строки группы A02, или None."""
    sides = set()
    for row in rows:
        text = row["feature_type"].casefold().replace(" ", "")
        sides |= {side for side, words in SIDE_WORDS.items() if any(w in text for w in words)}
    return sides.pop() if len(sides) == 1 else None


def dimension(parameter: str) -> str | None:
    """Имя размера в dims элемента A2 для параметра A02."""
    if parameter.startswith("диаметр"):
        return "dia"
    if parameter.startswith("глубина"):
        return "depth"
    if parameter.startswith("ширина_от_торца"):
        return "width"
    if parameter.startswith("размер_фаски"):
        return "size"
    if parameter.startswith("высота"):
        return "height"
    return {
        "ширина_x": "width_x",
        "длина_y": "length_y",
        "радиус_скруглений": "corner_radius",
    }.get(parameter)


def end_axis(element: Element) -> str:
    """Ось, по торцам которой A02 может задавать координату элемента.

    Обычно это Z. Если все стороны доступа лежат на одной оси X или Y (боковое отверстие),
    торцы элемента — на этой оси.
    """
    letters = {direction[-1].lower() for direction in element.access_dirs}
    return letters.pop() if len(letters) == 1 else "z"


def mismatch_mm(element: Element, rows: list[dict[str, str]]) -> tuple[float, str] | None:
    """Наибольшее расхождение координат и размеров, мм, и способ сравнения; None — несравнимо."""
    errors = []
    located = False
    sized = False
    ends = end_axis(element)
    for row in rows:
        for i, axis in enumerate(AXES):
            coordinate = number(row.get(f"{axis}_mm", ""))
            if coordinate is None:
                continue
            measured = (element.position[axis],)
            if axis == ends and element.kind in EITHER_END_Z:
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
                sized = True
    if not located:
        return None
    return max(errors), "type+coordinates+dimensions" if sized else "type+coordinates"


def subgroups(rows: list[dict[str, str]]) -> list[list[dict[str, str]]]:
    """Делит строки одного element_id по видам элементов STEP.

    «Сквозное отверстие» и «Фаска» одного <id A02> — это разные элементы STEP.

    Строки без вида (шероховатость, допуск формы) относятся к первой подгруппе с видом.
    """
    typed: dict[frozenset[str], list[dict[str, str]]] = {}
    untyped = []
    for row in sorted(rows, key=lambda row: row["requirement_id"]):
        kinds = frozenset(element_kinds(row))
        if kinds:
            typed.setdefault(kinds, []).append(row)
        else:
            untyped.append(row)
    groups = list(typed.values()) or [[]]
    groups[0].extend(untyped)
    return groups


def kind_names(kinds: set[str]) -> str:
    """Перечень видов элементов для текста вопроса."""
    return ", ".join(sorted(kinds)) or "—"


def match(
    features: dict[str, Element],
    requirements: dict[str, dict[str, str]],
    part: Bounds,
) -> MatchResult:
    """Связывает элементы STEP с группами A02 по виду, стороне, координатам и размерам."""
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in requirements.values():
        groups[row["element_id"]].append(row)

    hits: list[tuple[str, list[str], list[tuple[str, float, str]]]] = []
    # fid → обозначения A02, к которым подошёл элемент (подгруппы одного обозначения — одна запись).
    usage: dict[str, set[str]] = defaultdict(set)
    references = {}
    unmatched = []
    reasons: dict[str, str] = {}
    for element_id, rows in sorted(groups.items()):
        types = {row["feature_type"].casefold() for row in rows}
        ids = sorted(row["requirement_id"] for row in rows)
        if "базовая поверхность" in types:
            if element_id in {"A", "B", "C"}:
                references[element_id] = ids
            else:
                unmatched.extend(ids)
                reasons[element_id] = "база названа не A/B/C; A2 знает только базы A, B, C"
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
                    reasons[element_id] = (
                        f"{row['parameter']} {row['nominal_or_limit']} мм не совпадает с габаритом STEP "
                        f"{' × '.join(f'{size:g}' for size in part.size())} мм"
                        if value is not None
                        else f"параметр габарита {row['parameter']} не распознан"
                    )
            continue

        for subgroup in subgroups(rows):
            kinds = set().union(*(element_kinds(row) for row in subgroup))
            side = required_side(subgroup)
            sub_ids = sorted(row["requirement_id"] for row in subgroup)
            candidates = []
            nearest: tuple[float, str] | None = None
            for fid, feature in features.items():
                if feature.kind not in kinds or (side and side not in feature.access_dirs):
                    continue
                compared = mismatch_mm(feature, subgroup)
                if compared is None:
                    continue
                error, method = compared
                if nearest is None or error < nearest[0]:
                    nearest = (error, fid)
                if error <= MATCH_TOLERANCE_MM:
                    candidates.append((fid, error, method))
                    usage[fid].add(element_id)
            hits.append((element_id, sub_ids, candidates))
            if not kinds:
                reasons[element_id] = (
                    f"вид «{subgroup[0]['feature_type'] if subgroup else '—'}» не входит "
                    "в словарь распознаваемых элементов A2"
                )
            elif not candidates:
                reasons[element_id] = (
                    f"в STEP нет элемента вида {kind_names(kinds)}"
                    + (f" с доступом {side}" if side else "")
                    + (
                        f"; ближайший {nearest[1]} расходится на {nearest[0]:.3f} мм "
                        f"(порог {MATCH_TOLERANCE_MM} мм)"
                        if nearest
                        else ""
                    )
                )
            elif len(candidates) > 1:
                reasons[element_id] = (
                    "подходят несколько элементов STEP: "
                    + ", ".join(fid for fid, _, _ in candidates)
                )

    links = []
    for element_id, ids, candidates in hits:
        if len(candidates) == 1:
            fid, error, method = candidates[0]
            if len(usage[fid]) == 1:
                links.append(
                    GeometryLink(
                        fid=fid,
                        element_id=element_id,
                        requirement_ids=ids,
                        method=method,
                        residual_mm=round(error, 6),
                    )
                )
                continue
            others = sorted(set(usage[fid]) - {element_id})
            reasons[element_id] = (
                f"элемент STEP {fid} подходит сразу к нескольким строкам A02: {', '.join(others) or element_id}"
            )
        unmatched.extend(ids)
    linked = {link.fid for link in links}
    # Причина нужна только группам, у которых остались несвязанные строки.
    reasons = {
        key: text for key, text in reasons.items()
        if any(row["requirement_id"] in unmatched for row in groups[key])
    }
    return MatchResult(
        links, references, sorted(set(features) - linked), sorted(unmatched), reasons
    )
