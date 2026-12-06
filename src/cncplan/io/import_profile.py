"""Профиль импорта заводских таблиц: столбцы и названия цеха → каноническая схема комплекта.

Технолог один раз сопоставляет свой формат с форматом программы и кладёт профиль рядом с файлами
(или в архив заказа — тогда он действует на все детали заказа). Профиль — CSV из трёх столбцов:

    что,было,стало
    столбец,Обозначение,requirement_id
    столбец,Номинал,nominal_or_limit
    вид,Отв.,Сквозное отверстие
    параметр,Ø,Диаметр

«что»: «столбец» — переименовать заголовок; «вид» (feature_type), «параметр» (parameter), «единица» (unit)
или имя любого столбца схемы — заменить значение ячейки в этом столбце. Значение сравнивается целиком,
без учёта регистра и пробелов по краям; ячейки, которых нет в профиле, не меняются.

Заводской CSV может быть в UTF-8 или Windows-1251 и с разделителем «,», «;» или табуляцией: после профиля
файл записывается по правилу U06 (UTF-8 с BOM, «,»), а исходный сохраняется в комплекте рядом (источник
каждого числа остаётся проверяемым). Чего профиль не сопоставил, решают обычные проверки загрузки.
"""

import csv
import io
from dataclasses import dataclass, field

# Столбцы профиля и названия правил «что».
PROFILE_COLUMNS = ("что", "было", "стало")
COLUMN_RULE = "столбец"
VALUE_RULES = {"вид": "feature_type", "вид элемента": "feature_type", "параметр": "parameter", "единица": "unit"}
DELIMITERS = ",;\t"


class ProfileError(ValueError):
    """Профиль импорта не читается: текст называет строку и что исправить."""


@dataclass
class Profile:
    """Сопоставления профиля: заголовки и значения по столбцам схемы."""

    name: str
    columns: dict[str, str] = field(default_factory=dict)
    values: dict[str, dict[str, str]] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.columns or self.values)


def decode(data: bytes) -> str:
    """Текст заводского CSV: UTF-8 (BOM допустим), иначе Windows-1251."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1251")


def rows_of(text: str) -> list[list[str]]:
    """Строки CSV с разделителем, который чаще всего встречается в первой строке."""
    first = text.splitlines()[0] if text.strip() else ""
    delimiter = max(DELIMITERS, key=first.count) if first else ","
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def key(value: str) -> str:
    """Ключ сравнения: без регистра и пробелов по краям."""
    return value.strip().casefold()


def is_profile(data: bytes) -> bool:
    """Это профиль импорта: первая строка — «что,было,стало»."""
    try:
        rows = rows_of(decode(data))
    except (UnicodeDecodeError, csv.Error):
        return False
    return bool(rows) and [key(cell) for cell in rows[0][:3]] == list(PROFILE_COLUMNS)


def parse(name: str, data: bytes) -> Profile:
    """Читает профиль; ошибка — ProfileError с номером строки."""
    profile = Profile(name=name)
    for number, row in enumerate(rows_of(decode(data))[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(row) < 3 or not row[1].strip() or not row[2].strip():
            raise ProfileError(f"{name}, строка {number}: нужны три значения «что, было, стало»")
        rule, old, new = (cell.strip() for cell in row[:3])
        if key(rule) == COLUMN_RULE:
            profile.columns[key(old)] = new
        else:
            column = VALUE_RULES.get(key(rule), rule)
            profile.values.setdefault(column, {})[key(old)] = new
    if not profile:
        raise ProfileError(f"{name}: в профиле нет ни одного сопоставления")
    return profile


def apply(profile: Profile, name: str, data: bytes, columns: bool = True) -> tuple[bytes, list[str]]:
    """Заводской CSV → CSV по U06 со столбцами и значениями схемы; список сделанных замен для журнала.

    columns=False — заголовки не трогать (файл уже в схеме программы: задание «Параметр,Значение»,
    стандартный справочник); заменяются только значения.
    """
    rows = rows_of(decode(data))
    if not rows:
        return data, []
    log: list[str] = []
    header = []
    for cell in rows[0]:
        target = profile.columns.get(key(cell)) if columns else None
        if target and target != cell.strip():
            log.append(f"{name}: столбец «{cell.strip()}» → «{target}»")
        header.append(target or cell.strip())
    counts: dict[tuple[str, str, str], int] = {}
    body = []
    for row in rows[1:]:
        cells = list(row)
        for index, column in enumerate(header[:len(cells)]):
            mapping = profile.values.get(column)
            if mapping and (new := mapping.get(key(cells[index]))) is not None and new != cells[index]:
                counts[(column, cells[index].strip(), new)] = counts.get((column, cells[index].strip(), new), 0) + 1
                cells[index] = new
        body.append(cells)
    log += [f"{name}: {column} «{old}» → «{new}» ({count} стр.)" for (column, old, new), count in counts.items()]
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(body)
    return ("﻿" + stream.getvalue()).encode("utf-8"), log


def template() -> bytes:
    """Пример профиля для оператора (U06)."""
    rows = [
        list(PROFILE_COLUMNS),
        [COLUMN_RULE, "Обозначение", "requirement_id"],
        [COLUMN_RULE, "Деталь", "part_id"],
        [COLUMN_RULE, "Элемент", "element_id"],
        [COLUMN_RULE, "Вид", "feature_type"],
        [COLUMN_RULE, "Параметр", "parameter"],
        [COLUMN_RULE, "Номинал", "nominal_or_limit"],
        [COLUMN_RULE, "Нижн. откл.", "lower_deviation"],
        [COLUMN_RULE, "Верхн. откл.", "upper_deviation"],
        ["вид", "Отв.", "Сквозное отверстие"],
        ["вид", "Карман глух.", "Глухой карман"],
        ["параметр", "Ø", "Диаметр"],
        ["параметр", "Глуб.", "Глубина_от_верха"],
    ]
    stream = io.StringIO()
    csv.writer(stream, lineterminator="\n").writerows(rows)
    return ("﻿" + stream.getvalue()).encode("utf-8")
