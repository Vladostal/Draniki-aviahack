"""Разбор документа по правилам, без LLM: недоступный станок, отсутствующая оснастка, партия, момент прогноза.

Правила ищут в предложении код строки справочника (из каталога комплекта) и слова о состоянии. Всё, что правила
нашли, проходит тот же предохранитель (guard.py), что и предложения модели.
"""

import re
from typing import Literal

from cncplan.io.change_applier import ORDER
from cncplan.io.kit_loader import parse_moment

from .catalog import Catalog
from .models import Proposal
from .text import fold, plain, segments

MACHINES, RESOURCES = "A05_01", "A06_01"
# Слова о том, что станок снова работает. Проверяются первыми: «отремонтирован» содержит «ремонт».
POSITIVE = re.compile(
    r"отремонтир|восстановл|введен\w* в|вернул\w* в|возвращен|снова (?:работает|доступ)"
    r"|(?:после|из) ремонта|ремонт\w* (?:заверш|законч)\w+|(?:заверш|законч)\w+ ремонт"
    r"|(?<!не)(?<!не )доступ(?:ен|на|ны|ным|ной)\b|(?<!не)исправ(?:ен|на|ны)\b"
)
NEGATIVE_WORDS = (
    r"недоступ|не доступ|\bремонт|неисправ|слома|поломк|вы(?:шел|шла|шли|йдет) из строя|выведен|вывод\w* из"
    r"|исключ|убра|убира|отключ|не работа(?:ет|ют)|авари|\bна то\b|обслуживани|останов|отказал|простаива"
    r"|отсутств|\bнет\b"
)
NEGATIVE = re.compile(NEGATIVE_WORDS)
# Оснастку и инструмент дополнительно «изымают», «списывают», они «изношены».
RESOURCE_NEGATIVE = re.compile(NEGATIVE_WORDS + r"|изъят|списан|изнош|затупил|утерян|не поставл|закончил")
# Фразы, где «нет» и «ремонт» не означают изменение условий.
NEUTRAL = re.compile(r"замечан|претенз|без изменен|не изменил")
CLAUSE = re.compile(r"[,;]|\s(?:а|но|однако)\s", re.IGNORECASE)
BATCH = re.compile(r"парти\w*\D{0,30}?(\d{1,6})(?![\d.,])|(?<![\d.,])(\d{1,6})\s*(?:шт\w*|детал\w*)\D{0,20}парти")


def polarity(text: str, resource: bool = False) -> Literal["neg", "pos"] | None:
    """Что фрагмент (plain) говорит о строке справочника: выбыла, вернулась или неясно (None)."""
    if NEUTRAL.search(text):
        return None
    positive = bool(POSITIVE.search(text))
    negative = bool((RESOURCE_NEGATIVE if resource else NEGATIVE).search(POSITIVE.sub(" ", text)))
    if positive == negative:
        return None
    return "pos" if positive else "neg"


def state_proposals(segment: str, catalog: Catalog) -> list[Proposal]:
    """Предложения по одному предложению документа: станки (available) или оснастка (удаление строки)."""
    machines, resources = catalog.tables.get(MACHINES), catalog.tables.get(RESOURCES)
    folded = fold(segment)
    has_machines = bool(machines and machines.find(folded))
    has_resources = bool(resources and resources.find(folded))
    # Станок и оснастка в одной фразе («на M02 нет T05») — это правка списка, а не выбытие: оставляем модели
    if has_machines == has_resources:
        return []
    table, resource = (resources, True) if has_resources else (machines, False)
    # Одна оценка на всё предложение; если в нём и «доступны», и «в ремонте» — оцениваем части по отдельности
    parts = [segment] if polarity(plain(segment), resource) else [part for part in CLAUSE.split(segment) if part.strip()]
    result = []
    for part in parts:
        state = polarity(plain(part), resource)
        for key in table.find(fold(part)):
            if resource and state == "neg":
                result.append(Proposal(table=RESOURCES, key=key, op="drop", quote=part.strip()))
            elif not resource and state:
                result.append(Proposal(table=MACHINES, key=key, field="available",
                                       value="no" if state == "neg" else "yes", quote=part.strip()))
    return result


def order_proposals(segment: str) -> list[Proposal]:
    """Партия и момент прогноза из предложения документа."""
    text, result = plain(segment), []
    batch = BATCH.search(text)
    if batch:
        result.append(Proposal(table=ORDER, key=ORDER, field="batch_size", value=batch[1] or batch[2], quote=segment))
    if "прогноз" in text:
        moment = parse_moment(segment)
        if moment is not None:
            result.append(Proposal(table=ORDER, key=ORDER, field="as_of", value=moment.isoformat(), quote=segment))
    return result


def extract(document: str, catalog: Catalog) -> list[Proposal]:
    """Все предложения правил по документу."""
    result = []
    for segment in segments(document):
        # Очень длинная строка без точек — не одно утверждение: цитата-основание должна быть короткой
        if len(segment) <= 400:
            result.extend(state_proposals(segment, catalog) + order_proposals(segment))
    return result
