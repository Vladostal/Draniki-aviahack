"""Проверка данных комплекта до расчёта: формат CSV, задание и сверка требований A02 с моделью STEP.

Ничего не рассчитывает (маршрут, режимы и риск не трогаются): только читает файлы комплекта и ищет
противоречия между ними. Пример: в STEP отверстие Ø10, а в CSV требований то же отверстие Ø11.

Каждая находка указывает файл, строку (requirement_id) и столбец, чтобы технолог мог её исправить:
  level  — error (данные противоречат друг другу или не читаются) или warn (стоит проверить);
  file, row, column — где смотреть; csv / step — сравниваемые значения, если они есть.

Результат кэшируется по хешам файлов комплекта: повторная проверка того же комплекта мгновенная.
"""

import json
from collections import Counter, defaultdict
from hashlib import sha256
from math import isfinite
from pathlib import Path

from cncplan.agents.a2_geometry.brep import AXES, Element, extract_geometry
from cncplan.agents.a2_geometry.matching import (
    EITHER_END_Z,
    MATCH_TOLERANCE_MM,
    dimension,
    element_kinds,
    end_axis,
    match,
    required_side,
    subgroups,
)
from cncplan.io.kit_loader import COMMON_DIRECTORY, Kit, load_kit, read_table
from cncplan.orchestrator.checks import check_kit as shop_issues

# Версия правил проверки: меняется — кэш прежних проверок не используется.
CHECK_VERSION = "2"
# Столбцы A02, без которых требование не прочитать (как при загрузке комплекта, web/uploads.py).
A02_COLUMNS = (
    "requirement_id",
    "part_id",
    "element_id",
    "feature_type",
    "parameter",
    "nominal_or_limit",
    "lower_deviation",
    "upper_deviation",
)
# Столбцы A02, которые по U06 должны быть числами с точкой.
NUMERIC_COLUMNS = ("x_mm", "y_mm", "z_mm", "lower_deviation", "upper_deviation")
# Имена размеров элемента STEP для текста находки.
DIM_TITLES = {
    "dia": "диаметр",
    "depth": "глубина",
    "width": "ширина от торца",
    "size": "размер фаски",
    "height": "высота",
    "width_x": "ширина X",
    "length_y": "длина Y",
    "corner_radius": "радиус скруглений",
}
KIND_TITLES = {
    "through_hole": "сквозное отверстие",
    "blind_hole": "глухое отверстие",
    "counterbore": "цековка",
    "chamfer": "фаска",
    "pocket": "карман",
    "slot": "паз",
    "step": "уступ",
    "bottom_step": "уступ дна",
    "boss": "бобышка",
    "unknown": "нераспознанный элемент",
}


def fmt(value: float) -> str:
    """Число для текста: до тысячных, без лишних нулей."""
    return f"{round(value, 3):g}"


def finding(
    level: str,
    text: str,
    file: str = "",
    row: str = "",
    column: str = "",
    csv: str | None = None,
    step: str | None = None,
) -> dict:
    """Одна находка проверки."""
    return {"level": level, "text": text, "file": file, "row": row, "column": column, "csv": csv, "step": step}


def parse_number(raw: str | None) -> tuple[float | None, str | None]:
    """Число из ячейки по U06: (значение, None) или (None, причина); пустая ячейка — (None, None)."""
    text = (raw or "").strip()
    if not text:
        return None, None
    if "," in text:
        return None, "десятичный разделитель должен быть точкой (правило U06)"
    try:
        value = float(text)
    except ValueError:
        return None, "не число"
    if not isfinite(value):
        return None, "недопустимое число"
    return value, None


def check_rows(name: str, rows: list[dict[str, str]]) -> list[dict]:
    """Формат строк A02: уникальные requirement_id, числа с точкой, отклонения в правильном порядке."""
    found = []
    counts = Counter(row.get("requirement_id", "") for row in rows)
    for rid, count in sorted(counts.items()):
        if not rid:
            found.append(finding("error", "Строка без requirement_id", name, column="requirement_id"))
        elif count > 1:
            found.append(
                finding(
                    "error",
                    f"{rid} встречается {count} раза: обозначение требования должно быть единственным",
                    name,
                    rid,
                    "requirement_id",
                )
            )
    for row in rows:
        rid = row.get("requirement_id", "")
        if not (row.get("element_id") or "").strip():
            found.append(finding("error", f"{rid}: не указан element_id", name, rid, "element_id"))
        values = {}
        for column in NUMERIC_COLUMNS:
            value, problem = parse_number(row.get(column))
            if problem:
                found.append(
                    finding(
                        "error",
                        f"{rid}: {column} = «{row.get(column)}»: {problem}",
                        name,
                        rid,
                        column,
                        csv=row.get(column),
                    )
                )
            values[column] = value
        parameter = (row.get("parameter") or "").casefold()
        numeric_parameter = dimension(parameter) or parameter.startswith(("x_", "y_", "z_", "габарит", "толщина"))
        if numeric_parameter:
            _, problem = parse_number(row.get("nominal_or_limit"))
            if problem or not (row.get("nominal_or_limit") or "").strip():
                found.append(
                    finding(
                        "error",
                        f"{rid}: {row.get('parameter')} = «{row.get('nominal_or_limit', '')}»: "
                        f"{problem or 'номинал не указан'}",
                        name,
                        rid,
                        "nominal_or_limit",
                        csv=row.get("nominal_or_limit"),
                    )
                )
        low, high = values["lower_deviation"], values["upper_deviation"]
        if low is not None and high is not None and low > high:
            found.append(
                finding(
                    "error",
                    f"{rid}: нижнее отклонение {fmt(low)} больше верхнего {fmt(high)}",
                    name,
                    rid,
                    "lower_deviation",
                    csv=f"{fmt(low)} / {fmt(high)}",
                )
            )
    return found


def compare(element: Element, rows: list[dict[str, str]]) -> tuple[float, list[tuple[dict, str, float, float]]]:
    """Сравнение группы A02 с элементом STEP: (ошибка положения в плане, [(строка, столбец, CSV, STEP)]).

    Положение — только координаты X/Y: по ним ищем «тот же» элемент, а уже у него сравниваем размеры.
    """
    location = 0.0
    differences = []
    ends = end_axis(element)
    for row in rows:
        for i, axis in enumerate(AXES):
            value, _ = parse_number(row.get(f"{axis}_mm"))
            if value is None:
                continue
            measured = (element.position[axis],)
            if axis == ends and element.kind in EITHER_END_Z:
                measured = (element.bounds.lower[i], element.bounds.upper[i])
            nearest = min(measured, key=lambda item: abs(item - value))
            error = abs(nearest - value)
            if axis in ("x", "y"):
                location = max(location, error)
            if error > MATCH_TOLERANCE_MM:
                differences.append((row, f"{axis}_mm", value, nearest))
        parameter = (row.get("parameter") or "").casefold()
        nominal, _ = parse_number(row.get("nominal_or_limit"))
        if nominal is None:
            continue
        for prefix in ("x", "y", "z"):
            if parameter in (f"{prefix}_оси", f"{prefix}_центра"):
                error = abs(element.position[prefix] - nominal)
                if prefix in ("x", "y"):
                    location = max(location, error)
                if error > MATCH_TOLERANCE_MM:
                    differences.append((row, "nominal_or_limit", nominal, element.position[prefix]))
        key = dimension(parameter)
        if key and key in element.dims and abs(element.dims[key] - nominal) > MATCH_TOLERANCE_MM:
            differences.append((row, "nominal_or_limit", nominal, element.dims[key]))
    return location, differences


class StepError(ValueError):
    """Модель STEP не разобрана (а не ошибка в строках A02)."""


def numeric_only(requirements: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """Копия требований, где нечисловые значения числовых столбцов заменены пустыми."""
    clean = {}
    for rid, row in requirements.items():
        row = dict(row)
        for column in (*NUMERIC_COLUMNS, "nominal_or_limit"):
            _, problem = parse_number(row.get(column))
            if problem and (
                column != "nominal_or_limit"
                or dimension((row.get("parameter") or "").casefold())
                or (row.get("parameter") or "").casefold().startswith(("x_", "y_", "z_", "габарит", "толщина"))
            ):
                row[column] = ""
        clean[rid] = row
    return clean


def near_features(features: dict[str, Element], rows: list[dict[str, str]]) -> set[str]:
    """Элементы STEP, в плане которых лежит точка строк группы (x_mm, y_mm)."""
    point = None
    for row in rows:
        x, _ = parse_number(row.get("x_mm"))
        y, _ = parse_number(row.get("y_mm"))
        if x is not None and y is not None:
            point = (x, y)
            break
    if point is None:
        return set()
    return {
        fid
        for fid, element in features.items()
        if element.bounds.lower[0] - MATCH_TOLERANCE_MM <= point[0] <= element.bounds.upper[0] + MATCH_TOLERANCE_MM
        and element.bounds.lower[1] - MATCH_TOLERANCE_MM <= point[1] <= element.bounds.upper[1] + MATCH_TOLERANCE_MM
    }


def describe(fid: str, element: Element) -> str:
    """Элемент STEP для текста: вид, номер и положение в плане."""
    kind = KIND_TITLES.get(element.kind, element.kind)
    return f"{kind} {fid} в X{fmt(element.position['x'])} Y{fmt(element.position['y'])}"


def check_geometry(kit: Kit) -> tuple[list[dict], tuple[float, float, float]]:
    """Сверка требований A02 с элементами STEP: (находки, габарит детали X, Y, Z по STEP)."""
    a02 = kit.path("A02").name
    step_name = kit.path("step").name
    try:
        geometry = extract_geometry(kit.path("step"))
    except (OSError, ValueError, RuntimeError) as error:
        raise StepError(str(error)) from None
    features = {f"F{index:03d}": element for index, element in enumerate(geometry.elements, 1)}
    # Нечисловые ячейки уже названы check_rows; для сверки с моделью они считаются пустыми,
    # чтобы одна запятая вместо точки не скрыла остальные расхождения
    result = match(features, numeric_only(kit.requirements), geometry.part)
    found = [finding("warn", note, step_name) for note in geometry.notes]

    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in kit.requirements.values():
        groups[row["element_id"]].append(row)
    unmatched = set(result.unmatched_requirements)
    claimed: set[str] = set()
    for element_id, rows in sorted(groups.items()):
        if not any(row["requirement_id"] in unmatched for row in rows):
            continue
        types = {row["feature_type"].casefold() for row in rows}
        if "габарит" in types:
            size = dict(zip(("габарит_x", "габарит_y", "толщина_z"), geometry.part.size(), strict=True))
            for row in rows:
                measured = size.get(row["parameter"].casefold())
                nominal, _ = parse_number(row.get("nominal_or_limit"))
                if measured is None and row["requirement_id"] in unmatched:
                    found.append(
                        finding(
                            "error",
                            f"{row['requirement_id']}: параметр габарита «{row['parameter']}» не распознан "
                            "(ожидается Габарит_X, Габарит_Y или Толщина_Z)",
                            a02,
                            row["requirement_id"],
                            "parameter",
                            csv=row["parameter"],
                        )
                    )
                    continue
                if measured is not None and nominal is not None and abs(measured - nominal) > MATCH_TOLERANCE_MM:
                    found.append(
                        finding(
                            "error",
                            f"{row['requirement_id']} {row['parameter']}: в CSV {fmt(nominal)} мм, "
                            f"в STEP {fmt(measured)} мм",
                            a02,
                            row["requirement_id"],
                            "nominal_or_limit",
                            csv=fmt(nominal),
                            step=fmt(measured),
                        )
                    )
            continue
        if "базовая поверхность" in types:
            found.append(
                finding(
                    "warn",
                    f"{element_id}: {result.reasons.get(element_id, 'база не распознана')}",
                    a02,
                    ", ".join(sorted(row["requirement_id"] for row in rows)),
                    "element_id",
                )
            )
            continue
        for subgroup in subgroups(rows):
            if not any(row["requirement_id"] in unmatched for row in subgroup):
                continue
            kinds = set().union(*(element_kinds(row) for row in subgroup))
            ids = ", ".join(sorted(row["requirement_id"] for row in subgroup))
            title = subgroup[0]["feature_type"] if subgroup else element_id
            if not kinds:
                # Вид не из словаря A2 («Расточка»): A2 эти строки не свяжет — ошибка в столбце feature_type.
                # Строки без вида в группе с распознаваемым видом (шероховатость, допуск формы) сюда не попадают
                if all(row["requirement_id"] in unmatched for row in subgroup):
                    reason = result.reasons.get(element_id) or "вид элемента не распознаётся A2"
                    found.append(
                        finding(
                            "error",
                            f"{element_id} «{title}» ({ids}): {reason}",
                            a02,
                            ids,
                            "feature_type",
                            csv=title,
                        )
                    )
                    # Элемент STEP в этом месте, скорее всего, и есть этот элемент: «лишним» его не называем
                    claimed.update(near_features(features, subgroup))
                continue
            side = required_side(subgroup)
            options = [
                (compare(feature, subgroup), fid, feature)
                for fid, feature in features.items()
                if feature.kind in kinds and (not side or side in feature.access_dirs)
            ]
            if not options:
                found.append(
                    finding(
                        "error",
                        f"{element_id} «{title}» ({ids}): в STEP нет элемента такого вида"
                        + (f" с доступом {side}" if side else ""),
                        a02,
                        ids,
                        "feature_type",
                        csv=title,
                        step="нет",
                    )
                )
                continue
            (_, differences), fid, feature = min(options, key=lambda item: (item[0][0], len(item[0][1])))
            claimed.add(fid)
            if not differences:
                found.append(
                    finding(
                        "warn",
                        f"{element_id} «{title}» ({ids}): {result.reasons.get(element_id, 'связь не однозначна')}",
                        a02,
                        ids,
                        "element_id",
                    )
                )
                continue
            for row, column, expected, measured in differences:
                what = row["parameter"] if column == "nominal_or_limit" else column
                found.append(
                    finding(
                        "error",
                        f"{row['requirement_id']} {element_id} «{title}», {what}: в CSV {fmt(expected)} мм, "
                        f"в STEP {fmt(measured)} мм ({describe(fid, feature)})",
                        a02,
                        row["requirement_id"],
                        column,
                        csv=fmt(expected),
                        step=fmt(measured),
                    )
                )
    for fid in result.unmatched_features:
        if fid in claimed:
            continue
        element = features[fid]
        dims = ", ".join(f"{DIM_TITLES.get(name, name)} {fmt(value)}" for name, value in element.dims.items())
        found.append(
            finding(
                "warn",
                f"В STEP есть {describe(fid, element)}"
                + (f" ({dims} мм)" if dims else "")
                + ", а в CSV требований строк для него нет",
                step_name,
                step=fid,
            )
        )
    return found, tuple(geometry.part.size())


def check_order(kit: Kit, part_size: tuple[float, float, float] | None) -> list[dict]:
    """Задание: заготовка не меньше детали, материал есть в справочнике режимов A06_02."""
    found = []
    order_name = kit.path("order").name
    blank = kit.order.blank
    if part_size is not None:
        blank_sizes, part_sizes = sorted((blank.x, blank.y, blank.z)), sorted(part_size)
        if any(b < p - MATCH_TOLERANCE_MM for b, p in zip(blank_sizes, part_sizes, strict=True)):
            found.append(
                finding(
                    "error",
                    f"Заготовка {fmt(blank.x)}×{fmt(blank.y)}×{fmt(blank.z)} мм меньше детали "
                    f"{'×'.join(fmt(size) for size in part_size)} мм",
                    order_name,
                    "заготовка",
                    csv=f"{fmt(blank.x)}×{fmt(blank.y)}×{fmt(blank.z)}",
                    step="×".join(fmt(size) for size in part_size),
                )
            )
    # Режим подходит, только если материал в A06_02 совпадает с заданием дословно (без учёта регистра) —
    # так сравнивает A4 (feasibility: NO_MODE_FOR_MATERIAL)
    material = kit.order.material.strip().casefold()
    materials = {row.get("material", "").strip().casefold() for row in kit.modes.values()}
    if material and material not in materials:
        known = ", ".join(sorted(row.get("material", "") for row in kit.modes.values() if row.get("material")))
        found.append(
            finding(
                "error",
                f"Материала «{kit.order.material}» нет в справочнике режимов A06_02 (есть: {known or 'пусто'}): "
                "A4 не подберёт режимы, операции резания заблокируются",
                order_name,
                "материал",
                csv=kit.order.material,
            )
        )
    return found


def check_kit(folder: Path) -> dict:
    """Проверяет комплект: {"ok", "errors", "warnings", "findings"}; findings — ошибки первыми."""
    try:
        kit = load_kit(folder)
    except (KeyError, ValueError, OSError) as error:
        findings = [finding("error", f"Комплект не читается: {error}")]
        return summary(findings)
    header, rows = read_table(kit.path("A02"))
    absent = [column for column in A02_COLUMNS if column not in header]
    if absent:
        return summary(
            [
                finding(
                    "error",
                    f"В требованиях A02 нет столбцов {', '.join(absent)}",
                    kit.path("A02").name,
                    column=", ".join(absent),
                )
            ]
        )
    findings = check_rows(kit.path("A02").name, rows)
    part_size = None
    try:
        geometry_findings, part_size = check_geometry(kit)
        findings += geometry_findings
    except StepError as error:
        findings.append(finding("error", f"Модель STEP не разобрана: {error}", kit.path("step").name))
    findings += check_order(kit, part_size)
    # Связность справочников цеха (те же правила, что в прогоне: orchestrator/checks.check_kit). Такие разрывы
    # блокируют операции в A3/A4, поэтому видны технологу до расчёта
    findings += [finding("error", issue, issue.split(":", 1)[0]) for issue in shop_issues(kit)]
    return summary(findings)


def summary(findings: list[dict]) -> dict:
    """Итог проверки: счётчики и находки, ошибки первыми."""
    findings = sorted(findings, key=lambda item: item["level"] != "error")
    errors = sum(item["level"] == "error" for item in findings)
    return {
        "ok": errors == 0,
        "errors": errors,
        "warnings": len(findings) - errors,
        "findings": findings,
        "version": CHECK_VERSION,
    }


def kit_digest(folder: Path) -> str:
    """Отпечаток комплекта для кэша: версия правил, хеши файлов папки и общих справочников рядом с ней."""
    digest = sha256(CHECK_VERSION.encode())
    # Код проверки и разбора STEP тоже в отпечатке: после правки A2 старый кэш не используется
    for source in (Path(__file__), *sorted((Path(__file__).parents[1] / "agents" / "a2_geometry").glob("*.py"))):
        digest.update(sha256(source.read_bytes()).digest())
    roots = [folder] + [common for common in (folder.parent / COMMON_DIRECTORY,) if common.is_dir()]
    for root in roots:
        for path in sorted(item for item in root.rglob("*") if item.is_file()):
            digest.update(root.name.encode() + b"/" + path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def check_cached(folder: Path, cache: Path) -> dict:
    """check_kit с кэшем на диске по отпечатку файлов комплекта."""
    target = cache / f"{kit_digest(folder)}.json"
    if target.is_file():
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except ValueError:
            pass
    result = check_kit(folder)
    cache.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result
