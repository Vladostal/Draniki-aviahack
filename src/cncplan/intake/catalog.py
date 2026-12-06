"""Каталог комплекта для приёмщика: какие таблицы, строки и столбцы есть и что в них можно менять.

Всё берётся из файлов прогона через KitEditor — идентификаторы станков, оснастки и операций в коде не записаны.
"""

import re
from dataclasses import dataclass, field

from cncplan.io.change_applier import ORDER, TABLE_KEYS, KitEditor

from .text import fold, number

# Что документ может менять и каким действием. Журнал событий A09 и телеметрия A08 — факты, а не условия:
# документом они не меняются. Новая строка справочника (add) документом не создаётся — только CSV-заменой.
SCOPE: dict[str, frozenset[str]] = {
    "A02": frozenset({"set"}), "A05_01": frozenset({"set"}), "A05_02": frozenset({"set"}),
    "A05_03": frozenset({"set"}), "A06_01": frozenset({"set", "drop"}), "A06_02": frozenset({"set", "drop"}),
}
# Поля задания, которые можно менять, и слово, которое должно стоять в цитате рядом со значением.
ORDER_FIELDS = {"batch_size": "парти", "as_of": "прогноз", "material": "материал", "blank": "заготов"}
# Столбцы с названием, по которому строку называют в тексте (модель станка вместо его кода).
ALIAS_COLUMNS = {"A05_01": ("model",)}
# Столбцы со значениями из закрытого списка, заданного форматом таблицы.
FORMAT_DOMAINS = {("A05_01", "available"): frozenset({"yes", "no"})}
BOUNDARY = r"0-9a-zа-я_"


def nameable(name: str) -> bool:
    """Код годится для поиска в тексте: не короче двух знаков и не обычное короткое слово."""
    return len(name) >= 2 and (any(char.isdigit() or char == "_" for char in name) or len(name) >= 4)


@dataclass
class TableInfo:
    """Одна таблица комплекта: столбцы, строки и поиск её строк по тексту."""

    code: str
    key_column: str
    columns: list[str]
    rows: dict[str, dict[str, str]]
    names: dict[str, str] = field(default_factory=dict)
    pattern: re.Pattern | None = None

    def __post_init__(self) -> None:
        """Собирает имена строк: код и, если он уникален, название из ALIAS_COLUMNS."""
        names = {fold(key): key for key in self.rows if nameable(key)}
        for column in ALIAS_COLUMNS.get(self.code, ()):
            aliases: dict[str, list[str]] = {}
            for key, row in self.rows.items():
                alias = fold(row.get(column) or "")
                if nameable(alias):
                    aliases.setdefault(alias, []).append(key)
            names.update({alias: keys[0] for alias, keys in aliases.items() if len(keys) == 1 and alias not in names})
        self.names = names
        if names:
            options = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
            self.pattern = re.compile(rf"(?<![{BOUNDARY}])(?:{options})(?![{BOUNDARY}])")

    def find(self, folded: str) -> list[str]:
        """Ключи строк, названных во фрагменте (fold), в порядке упоминания без повторов."""
        if self.pattern is None:
            return []
        return list(dict.fromkeys(self.names[match[0]] for match in self.pattern.finditer(folded)))

    def numeric(self, column: str) -> bool:
        """Столбец числовой: все заполненные ячейки — числа."""
        values = [row.get(column) or "" for row in self.rows.values()]
        filled = [value for value in values if value.strip()]
        return bool(filled) and all(number(value) is not None for value in filled)

    def observed(self, column: str) -> set[str]:
        """Значения, которые столбец уже принимает в этой таблице."""
        return {row.get(column) or "" for row in self.rows.values()}


class Catalog:
    """Таблицы комплекта в текущем состоянии базового прогона и строки производственного задания."""

    def __init__(self, tables: dict[str, TableInfo], order: dict[str, str]) -> None:
        self.tables = tables
        self.order = order
        # Все ключи всех таблиц: на них могут ссылаться столбцы-списки (machine_ids, tool_id…)
        self.ids = {key for table in tables.values() for key in table.rows}

    @classmethod
    def from_editor(cls, editor: KitEditor) -> "Catalog":
        """Читает таблицы через редактор комплекта — с уже применёнными изменениями базового прогона."""
        tables = {}
        for code in SCOPE:
            if code in editor.paths:
                table = editor.table(code)
                tables[code] = TableInfo(code, TABLE_KEYS[code], list(table.columns),
                                         {key: dict(row) for key, row in table.rows.items()})
        return cls(tables, dict(editor.cells))

    def mentioned(self, folded: str) -> set[str]:
        """Ключи любых таблиц, названные во фрагменте."""
        return {key for table in self.tables.values() for key in table.find(folded)}

    def without_names(self, folded: str) -> str:
        """Фрагмент без кодов и названий строк: цифры из «M02» не должны сойти за новое значение."""
        for table in self.tables.values():
            if table.pattern is not None:
                folded = table.pattern.sub(" ", folded)
        return folded

    def editable(self, table: str) -> list[str]:
        """Столбцы таблицы, которые можно менять (все, кроме ключевого)."""
        info = self.tables[table]
        return [column for column in info.columns if column != info.key_column]


__all__ = ["ALIAS_COLUMNS", "FORMAT_DOMAINS", "ORDER", "ORDER_FIELDS", "SCOPE", "Catalog", "TableInfo"]
