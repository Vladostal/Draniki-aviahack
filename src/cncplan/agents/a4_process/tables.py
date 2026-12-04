"""Вспомогательное чтение справочников и требований для A4 (правила U02 и U06).

Модель `Kit` из KitLoader хранит не все колонки A05_01/A05_02 (нет positioning_limit_mm,
constraints, method, control, measurement_ids). Их A4 дочитывает здесь из тех же файлов,
на которые ссылается `kit.files` (`kit.path(...)`), поэтому источник и sha256 совпадают.
При перезапуске с изменёнными условиями оркестратор кладёт изменённые CSV в папку прогона,
и `kit.path` указывает уже на них. Пределы n и F берутся из `kit.machines`.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from cncplan.contracts.common import SourceRef
from cncplan.io.kit_loader import Kit

# Допущения A4. Все печатаются в Сводке исходных данных и в вопросах технологу.
EXIT_ALLOWANCE_MM = 2.0  # выход инструмента за нижнюю плоскость для сквозной обработки
BLIND_ALLOWANCE_MM = 1.0  # запас вылета над глубиной глухого элемента
INSTRUMENT_RATIO_MIN = 4.0  # минимальное отношение «допуск / шаг (погрешность) СИ»
UNITS_RU = {"mm": "мм", "um": "мкм", "мм": "мм", "мкм": "мкм"}


def split_list(value: str | None) -> list[str]:
    """Список через «|» по U06. Пустое поле — пустой список."""
    return [item.strip() for item in (value or "").split("|") if item.strip()]


def num(value: str | None) -> float | None:
    """Число по U06 (десятичная точка). Пустое или нечисловое поле — None (U02)."""
    if value is None or not value.strip():
        return None
    try:
        return float(value)
    except ValueError:
        return None


def decimals_of(*values: str | None) -> int:
    """Сколько знаков после точки в исходных записях: так печатаем пределы без потери точности."""
    best = 0
    for value in values:
        if value and "." in value:
            best = max(best, len(value.strip().split(".", 1)[1]))
    return best


def fmt(value: float | None, decimals: int | None = None) -> str:
    """Число для карты: десятичная запятая, без лишних нулей (или ровно `decimals` знаков)."""
    if value is None:
        return "—"
    if decimals is None:
        text = f"{value:.6f}".rstrip("0").rstrip(".")
    else:
        text = f"{value:.{decimals}f}"
    return text.replace(".", ",")


def read_rows(path: Path, key: str) -> dict[str, dict[str, str]]:
    """Читает CSV по U06 целиком (все колонки), ключ — значение колонки `key`."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {
            row[key].strip(): {k.strip(): (v or "").strip() for k, v in row.items() if k}
            for row in csv.DictReader(stream)
            if row.get(key)
        }


@dataclass(frozen=True)
class Limits:
    """Предельные значения параметра по U02."""

    lower: float | None
    upper: float | None
    nominal: float | None
    decimals: int
    numeric: bool

    @property
    def tolerance(self) -> float | None:
        """Допуск = разность предельных размеров (U02)."""
        if self.lower is None or self.upper is None:
            return None
        return float(Decimal(str(self.upper)) - Decimal(str(self.lower)))


def limits(row: dict[str, str]) -> Limits:
    """Пределы строки A02 по U02: номинал + отклонения; «_макс» / «_мин» — уже граница."""
    raw = row.get("nominal_or_limit", "")
    nominal = num(raw)
    digits = decimals_of(raw, row.get("lower_deviation"), row.get("upper_deviation"))
    if nominal is None:
        return Limits(None, None, None, digits, False)
    parameter = row.get("parameter", "").casefold()
    if parameter.endswith("макс"):
        return Limits(None, nominal, nominal, digits, True)
    if parameter.endswith("мин"):
        return Limits(nominal, None, nominal, digits, True)
    low, high = row.get("lower_deviation", ""), row.get("upper_deviation", "")
    if not low and not high:
        return Limits(None, None, nominal, digits, True)
    try:
        base = Decimal(raw)
        lower = float(base + Decimal(low or "0"))
        upper = float(base + Decimal(high or "0"))
    except InvalidOperation:
        return Limits(None, None, nominal, digits, True)
    return Limits(lower, upper, nominal, digits, True)


class Shop:
    """Справочники цеха и требования в удобном для A4/A5 виде, с источниками."""

    def __init__(self, kit: Kit):
        """Дочитывает колонки A05_01 и A05_02, которых нет в моделях `Kit`."""
        self.kit = kit
        self.machines_raw = read_rows(kit.path("A05_01"), "machine_id")
        self.operations_raw = read_rows(kit.path("A05_02"), "operation_id")

    def ref(self, table: str, row: str | None = None, column: str | None = None) -> SourceRef:
        """Ссылка на ячейку исходного файла комплекта."""
        base = self.kit.files[table]
        return base.at(row, column) if row else base

    def machine_max(self, machine_id: str, column: str) -> float | None:
        """Предел станка из A05_01 (max_spindle_rpm, max_feed_mm_min, positioning_limit_mm).

        n и F берутся из `kit.machines` (их видит и A3), остальные колонки — из файла `kit.path`.
        """
        machine = self.kit.machines.get(machine_id)
        if machine is not None and column in ("max_spindle_rpm", "max_feed_mm_min"):
            return getattr(machine, column)
        return num(self.machines_raw.get(machine_id, {}).get(column))

    def transition(self, transition_id: str) -> dict[str, str]:
        """Строка A05_03; отсутствующий переход — пустой словарь (его ловит проверка выполнимости)."""
        return self.kit.transitions.get(transition_id, {})

    def transition_ids(self, op_code: str) -> list[str]:
        """Переходы операции по A05_02; операции нет в справочнике — пустой список."""
        operation = self.kit.operations.get(op_code)
        return list(operation.transition_ids) if operation else []

    def machine_label(self, machine_id: str | None) -> str:
        """«<станок> (<модель>)» по A05_01."""
        if not machine_id:
            return "не назначен"
        model = self.machines_raw.get(machine_id, {}).get("model")
        return f"{machine_id} ({model})" if model else machine_id

    def workplace(self, machine_id: str | None) -> str:
        """Рабочее место — тип оборудования из A05_01."""
        if not machine_id:
            return "—"
        return self.machines_raw.get(machine_id, {}).get("equipment_type") or machine_id

    def resource_machines(self, resource_id: str) -> list[str]:
        """На каких станках разрешена оснастка по A06_01.machine_ids."""
        return split_list(self.kit.resources.get(resource_id, {}).get("machine_ids"))

    def holder_for(self, tool_id: str) -> str | None:
        """Вспомогательный инструмент для режущего: ищем «T..» в примечании строк A06_01."""
        for resource_id, row in sorted(self.kit.resources.items()):
            if "вспомогательн" not in row.get("category", "").casefold():
                continue
            mentioned = re.findall(r"\b[A-ZА-Я]+\d+\b", row.get("note", "") + " " + row.get("description", ""))
            if tool_id in mentioned:
                return resource_id
        return None

    def requirement_rows(self, ids: list[str]) -> list[tuple[str, dict[str, str]]]:
        """Строки A02 в порядке файла."""
        wanted = set(ids)
        return [(key, row) for key, row in self.kit.requirements.items() if key in wanted]

    def base_elements(self) -> list[tuple[str, str]]:
        """Базы из A02 (feature_type «Базовая поверхность»): [(«A», «Нижняя плоскость z=0»)]."""
        seen: dict[str, str] = {}
        for row in self.kit.requirements.values():
            if "базов" in row.get("feature_type", "").casefold():
                seen.setdefault(row["element_id"], row.get("locator", ""))
        return list(seen.items())
