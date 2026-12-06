"""Нормализация текста документа: сравнение без учёта регистра, «ё», вида тире и похожих букв."""

import re
from decimal import Decimal, InvalidOperation

# Кириллические буквы, неотличимые на вид от латинских: «М02» в письме и «M02» в справочнике — один станок.
LOOKALIKE = str.maketrans("авекмнорстух", "abekmhopctyx")
DASHES = str.maketrans({"–": "-", "—": "-", "−": "-", "‑": "-", " ": " ", "ё": "е"})
# Конец предложения: знак, пробел и начало нового предложения (дата «30.11.2026» и «шт. в партии» не делятся).
SENTENCE_END = re.compile(r"(?<=[.!?;])\s+(?=[A-ZА-ЯЁ0-9«\"(])")
NUMBER = re.compile(r"(?<![\w.,])[-+]?\d+(?:[.,]\d+)?(?!\d|[.,]\d)")


def plain(text: str) -> str:
    """Текст для поиска слов: нижний регистр, «ё» как «е», одно тире, одиночные пробелы."""
    return " ".join(text.casefold().translate(DASHES).split())


def fold(text: str) -> str:
    """Текст для поиска кодов и цитат: как plain, плюс похожие кириллические буквы заменены латинскими."""
    return plain(text).translate(LOOKALIKE)


def segments(text: str) -> list[str]:
    """Предложения документа: каждая строка отдельно, внутри строки — по знакам конца предложения."""
    result = []
    for line in text.splitlines():
        result.extend(part.strip() for part in SENTENCE_END.split(line.strip()) if part.strip())
    return result


def number(value: str) -> Decimal | None:
    """Число из ячейки или None; десятичная запятая допускается."""
    try:
        result = Decimal(value.strip().replace(",", ".").replace("−", "-"))
    except (InvalidOperation, AttributeError):
        return None
    return result if result.is_finite() else None


def numbers(text: str) -> set[Decimal]:
    """Все числа фрагмента (уже приведённого plain или fold)."""
    return {found for match in NUMBER.finditer(text) if (found := number(match[0])) is not None}
