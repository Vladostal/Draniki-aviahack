"""Изменение условий для повторного прогона: любая таблица комплекта, задание и телеметрия.

Изменения применяются к исходным строкам CSV (все столбцы), изменённые таблицы записываются
по U06 в папку прогона `inputs/` под исходным именем файла, и Kit строится из этих копий.
Поэтому все агенты, читающие kit.path(...) или словари Kit, видят одно и то же.
"""

import csv
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from docx import Document
from pydantic import BaseModel, TypeAdapter

from .kit_loader import (
    DATE_TIME,
    MOSCOW,
    ORDER_LABELS,
    order_cells,
    parse_moment,
    participant_path,
    read_table,
    write_table,
)

# Ключевой столбец каждой изменяемой таблицы.
TABLE_KEYS = {
    "A02": "requirement_id",
    "A05_01": "machine_id",
    "A05_02": "operation_id",
    "A05_03": "transition_id",
    "A06_01": "resource_id",
    "A06_02": "cutting_resource_id",
    "A09": "event_id",
}
ORDER = "order"
TELEMETRY = "telemetry"

Value = str | float | int | list[str] | dict[str, str] | None


class Change(BaseModel):
    """Одно изменение: значение ячейки (set), удаление строки (drop) или новая строка (add)."""

    table: str
    key: str
    field: str | None = None
    value: Value = None
    op: Literal["set", "drop", "add"] = "set"


class AppliedChange(Change):
    """Применённое изменение со старым значением (для манифеста и diff)."""

    old: Value = None


def cell(value: Value) -> str:
    """Значение для ячейки CSV по U06: список через «|», целые числа без «.0»."""
    if value is None:
        return ""
    if isinstance(value, list):
        return "|".join(str(item) for item in value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def describe(change: Change) -> str:
    """Человекочитаемая запись изменения «старое → новое»."""
    old = getattr(change, "old", None)
    if change.table == TELEMETRY:
        return f"Телеметрия A08: новые показания {Path(str(change.value)).name}"
    if change.op == "drop":
        return f"{change.table}: строка {change.key} удалена"
    if change.op == "add":
        return f"{change.table}: добавлена строка {change.key}"
    place = "Задание" if change.table == ORDER else f"{change.table} {change.key}"
    return f"{place}.{change.field}: «{cell(old)}» → «{cell(change.value)}»"


def parse_set(text: str) -> Change:
    """`--set A05_01.M01.available=no` или `--set order.batch_size=50`."""
    address, delimiter, value = text.partition("=")
    parts = address.strip().split(".")
    if not delimiter or len(parts) < 2:
        raise ValueError("--set ожидает ТАБЛИЦА.КЛЮЧ.ПОЛЕ=ЗНАЧЕНИЕ или order.ПОЛЕ=ЗНАЧЕНИЕ")
    if parts[0] == ORDER and len(parts) == 2:
        return Change(table=ORDER, key=ORDER, field=parts[1], value=value)
    if len(parts) < 3:
        raise ValueError(f"--set {text}: ожидается ТАБЛИЦА.КЛЮЧ.ПОЛЕ=ЗНАЧЕНИЕ")
    table, *key, field = parts
    return Change(table=table, key=".".join(key), field=field, value=value)


def parse_drop(text: str) -> Change:
    """`--drop A06_01.T05`: удалить строку справочника."""
    table, delimiter, key = text.strip().partition(".")
    if not delimiter or not key:
        raise ValueError("--drop ожидает ТАБЛИЦА.КЛЮЧ, например A06_01.T05")
    return Change(table=table, key=key, op="drop")


@dataclass
class Table:
    """Таблица CSV в памяти: исходный порядок столбцов и строк."""

    columns: list[str]
    rows: dict[str, dict[str, str]]


def order_text(field: str, old: str, value: Value) -> str:
    """Новый текст строки задания: в партии меняем число («24 шт.» → «50 шт.»), в моменте — дату-время."""
    if field == "batch_size":
        found = re.search(r"\d+", cell(value))
        number = int(found[0]) if found else 0
        if number <= 0:
            raise ValueError("Партия должна быть положительной")
        return re.sub(r"\d+", str(number), old, count=1) if re.search(r"\d+", old) else f"{number} шт."
    if field == "as_of":
        moment = parse_moment(cell(value))
        if moment is None:
            raise ValueError(f"as_of: ожидается ISO-время или «ДД.ММ.ГГГГ ЧЧ:ММ», получено «{cell(value)}»")
        # В задании время записано по Москве.
        stamp = moment.astimezone(MOSCOW).strftime("%d.%m.%Y %H:%M")
        if DATE_TIME.search(old):
            return DATE_TIME.sub(stamp, old, count=1)
        return f"{stamp} мск"
    return cell(value)


class KitEditor:
    """Применяет изменения к входным файлам и записывает изменённые копии."""

    def __init__(self, paths: dict[str, Path]):
        """`paths` — исходные файлы комплекта (код → путь)."""
        self.paths = dict(paths)
        self.tables: dict[str, Table] = {}
        self.changed: set[str] = set()
        self.cells = order_cells(paths["order"])
        self.order_updates: dict[str, str] = {}

    def table(self, code: str) -> Table:
        """Таблица в памяти (читается при первом обращении)."""
        if code not in self.tables:
            columns, rows = read_table(self.paths[code])
            self.tables[code] = Table(columns, {row[TABLE_KEYS[code]]: row for row in rows})
        return self.tables[code]

    def order_label(self, field: str) -> str:
        """Подпись строки задания по псевдониму (batch_size, as_of, material…) или по самой подписи."""
        prefix = ORDER_LABELS.get(field, field).casefold()
        for label in self.cells:
            if label.casefold().startswith(prefix):
                return label
        known = ", ".join(ORDER_LABELS)
        raise ValueError(f"Задание: нет строки «{field}» (поля: {known} или подпись строки таблицы)")

    def apply(self, change: Change) -> AppliedChange | None:
        """Применяет одно изменение; None, если значение не изменилось."""
        # Повторно применяемое AppliedChange из манифеста базы приводим к Change (без old).
        change = Change.model_validate(change.model_dump(include=set(Change.model_fields)))
        if change.table == TELEMETRY:
            path = participant_path(Path(str(change.value)))
            if not path.is_file():
                raise ValueError(f"Файл телеметрии не найден: {path}")
            old = self.paths.get(TELEMETRY)
            self.paths[TELEMETRY] = path
            return AppliedChange(**change.model_dump(), old=str(old) if old else None)
        if change.table == ORDER:
            if change.op != "set" or not change.field:
                raise ValueError("Задание меняется только как order.ПОЛЕ=ЗНАЧЕНИЕ")
            label = self.order_label(change.field)
            old = self.cells[label]
            new = order_text(change.field, old, change.value)
            if new == old:
                return None
            self.cells[label] = self.order_updates[label] = new
            return AppliedChange(**change.model_dump(exclude={"value"}), value=new, old=old)
        if change.table not in TABLE_KEYS:
            known = ", ".join([*TABLE_KEYS, ORDER, TELEMETRY])
            raise ValueError(f"Неизвестная таблица {change.table} (можно: {known})")
        table = self.table(change.table)
        key_column = TABLE_KEYS[change.table]
        row = table.rows.get(change.key)
        if change.op == "add":
            if row is not None:
                raise ValueError(f"{change.table}: строка {change.key} уже есть")
            values = change.value if isinstance(change.value, dict) else {}
            unknown = set(values) - set(table.columns)
            if unknown:
                raise ValueError(f"{change.table}: нет столбцов {', '.join(sorted(unknown))}")
            table.rows[change.key] = {column: cell(values.get(column)) for column in table.columns} | {
                key_column: change.key
            }
            self.changed.add(change.table)
            return AppliedChange(**change.model_dump(), old=None)
        if row is None:
            raise ValueError(f"{change.table}: нет строки {change.key}")
        if change.op == "drop":
            del table.rows[change.key]
            self.changed.add(change.table)
            return AppliedChange(**change.model_dump(), old=dict(row))
        if change.field not in table.columns or change.field == key_column:
            raise ValueError(
                f"{change.table}: нельзя изменить столбец {change.field} "
                f"(столбцы: {', '.join(c for c in table.columns if c != key_column)})"
            )
        old, new = row[change.field], cell(change.value)
        if old == new:
            return None
        row[change.field] = new
        self.changed.add(change.table)
        return AppliedChange(**change.model_dump(exclude={"value"}), value=new, old=old)

    def materialize(self, folder: Path) -> dict[str, Path]:
        """Записывает изменённые таблицы и задание в `folder` под исходными именами файлов."""
        paths = dict(self.paths)
        if not self.changed and not self.order_updates:
            return paths
        folder.mkdir(parents=True, exist_ok=True)
        for code in sorted(self.changed):
            table = self.tables[code]
            target = folder / self.paths[code].name
            write_table(target, table.columns, list(table.rows.values()))
            paths[code] = target
        if self.order_updates:
            target = folder / self.paths["order"].name
            if target.suffix.lower() == ".csv":
                # Задание в CSV: те же строки «Параметр,Значение», изменённые значения подставлены
                with target.open("w", encoding="utf-8-sig", newline="") as stream:
                    csv.writer(stream).writerows([label, value] for label, value in self.cells.items())
            else:
                shutil.copyfile(self.paths["order"], target)
                doc = Document(target)
                for doc_table in doc.tables:
                    for row in doc_table.rows:
                        if len(row.cells) == 2 and row.cells[0].text.strip() in self.order_updates:
                            row.cells[1].text = self.order_updates[row.cells[0].text.strip()]
                doc.save(target)
            paths["order"] = target
        return paths


def table_of(path: Path, columns: list[str], editor: KitEditor) -> str:
    """Определяет, какую таблицу заменяет CSV: по коду в имени файла, иначе по совпадению столбцов."""
    name = path.name.casefold()
    for code in sorted((*TABLE_KEYS, "A08"), key=len, reverse=True):
        if code.casefold() in name:
            return code
    if "требования" in name:
        return "A02"
    best, overlap = None, 0
    for code in (*TABLE_KEYS, "A08"):
        if code not in editor.paths:
            continue
        base_columns = read_table(editor.paths[code])[0] if code == "A08" else editor.table(code).columns
        score = len(set(columns) & set(base_columns))
        if (code == "A08" or TABLE_KEYS[code] in columns) and score > overlap:
            best, overlap = code, score
    if best is None:
        raise ValueError(f"{path.name}: не удалось определить таблицу по имени файла и столбцам")
    return best


def read_changes(path: Path, editor: KitEditor) -> list[Change]:
    """Читает файл изменения: JSON-патч (список Change) или CSV-замену любой таблицы.

    CSV сравнивается с текущим состоянием таблицы (после прежних изменений) по всем столбцам:
    изменённые ячейки, новые и удалённые строки.
    Отсутствующий в замене A05_01 станок считается недоступным (available=no), а не удалённым.
    Замена A08 считается новыми показаниями телеметрии.
    """
    path = participant_path(path)
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return TypeAdapter(list[Change]).validate_python(data if isinstance(data, list) else [data])
    if path.suffix.lower() != ".csv":
        raise ValueError("Файл изменения должен быть JSON-патчем или CSV-заменой таблицы")
    columns, new_rows = read_table(path)
    table = table_of(path, columns, editor)
    if table == "A08":
        return [Change(table=TELEMETRY, key="A08", field="file", value=str(path))]
    key = TABLE_KEYS[table]
    current = editor.table(table)
    base_columns = current.columns
    missing = [name for name in base_columns if name not in columns]
    extra = [name for name in columns if name not in base_columns]
    if key not in columns or missing or extra:
        raise ValueError(
            f"{path.name}: столбцы замены {table} не совпадают с исходными "
            f"(нет: {', '.join(missing) or '—'}; лишние: {', '.join(extra) or '—'})"
        )
    base = current.rows
    new = {row[key]: row for row in new_rows if row.get(key)}
    changes = []
    for row_key, row in base.items():
        if row_key not in new:
            if table == "A05_01":
                changes.append(Change(table=table, key=row_key, field="available", value="no"))
            else:
                changes.append(Change(table=table, key=row_key, op="drop"))
            continue
        for column in base_columns:
            if (new[row_key].get(column) or "") != (row.get(column) or ""):
                changes.append(Change(table=table, key=row_key, field=column, value=new[row_key][column]))
    for row_key, row in new.items():
        if row_key not in base:
            changes.append(Change(table=table, key=row_key, op="add", value=dict(row)))
    return changes
