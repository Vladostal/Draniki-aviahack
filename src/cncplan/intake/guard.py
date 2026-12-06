"""Предохранитель приёмщика: решает кодом, какие предложения из документа можно применить.

Модель и правила только предлагают. Изменение применяется, если выполнено всё сразу:
1. Таблица и действие — из белого списка (catalog.SCOPE, поля задания ORDER_FIELDS). Журнал событий, телеметрия,
   новые строки справочников и файлы на диске документом не меняются.
2. Строка и столбец существуют в комплекте.
3. Цитата-основание дословно есть в документе и лежит внутри одного предложения; в ней названа изменяемая строка.
4. Новое значение взято из цитаты: число — то же число, ссылка — названный код, состояние станка — слова о
   выбытии или возврате. Значение, которого в документе нет, применить нельзя, что бы ни ответила модель.
5. Тип и границы: числовая ячейка остаётся числом и меняется не более чем в MAX_RATIO раз; ссылка ведёт на
   существующую строку; свободный текст справочников не меняется.
6. Пробная сборка: изменение применяется к копии комплекта, и комплект должен собраться теми же проверками,
   что и при обычном расчёте. Не собрался — изменение отклоняется, остальные остаются.
Отклонённое не теряется: оно попадает в извещение с причиной и остаётся технологу.
"""

import re
from collections.abc import Callable

from cncplan.io.change_applier import ORDER, AppliedChange, Change
from cncplan.io.kit_loader import parse_moment

from .catalog import BOUNDARY, FORMAT_DOMAINS, ORDER_FIELDS, SCOPE, Catalog, TableInfo
from .models import Proposal, Verdict
from .rules import polarity
from .text import fold, number, numbers, plain, segments

# Сколько изменений принимается из одного документа.
MAX_CHANGES = 20
# Во сколько раз документ может изменить число в справочнике (9000 об/мин → не больше 90000 и не меньше 900).
MAX_RATIO = 10
MAX_BATCH = 100_000
# Какое слово о состоянии соответствует значению столбца из закрытого списка.
INTENTS = {("A05_01", "available"): {"neg": "no", "pos": "yes"}}
# Таблицы, где «удалить строку» означает «сделать недоступной» (как в CSV-замене A05_01).
DROP_AS_SET = {"A05_01": ("available", "no")}

# Пробная сборка: применяет изменения к копии комплекта и возвращает (применённые, замечания check_kit).
Trial = Callable[[list[Change]], tuple[list[AppliedChange | None], list[str]]]


class Reject(Exception):
    """Предложение отклонено: код причины и текст для извещения."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code, self.reason = code, reason


def named(folded: str, name: str) -> bool:
    """Код назван во фрагменте отдельным словом."""
    return re.search(rf"(?<![{BOUNDARY}]){re.escape(fold(name))}(?![{BOUNDARY}])", folded) is not None


class Guard:
    """Проверяет предложения по документу и каталогу комплекта."""

    def __init__(self, document: str, catalog: Catalog, trial: Trial) -> None:
        self.catalog = catalog
        self.sentences = [fold(segment) for segment in segments(document)]
        self.trial = trial

    def check(self, proposal: Proposal) -> Change:
        """Проверки 1–5; возвращает изменение в формате ядра или поднимает Reject."""
        quote = fold(proposal.quote)
        if not any(quote in sentence for sentence in self.sentences):
            raise Reject("QUOTE_NOT_IN_DOCUMENT", "цитаты нет в документе одним предложением")
        if proposal.table == ORDER:
            return self.check_order(proposal, quote)
        table = self.catalog.tables.get(proposal.table)
        if proposal.table not in SCOPE or table is None:
            raise Reject("TABLE_FORBIDDEN", f"таблицу {proposal.table} документом менять нельзя")
        op, field, value = proposal.op, proposal.field, proposal.value
        if op == "drop" and proposal.table in DROP_AS_SET:
            op, (field, value) = "set", DROP_AS_SET[proposal.table]
        if op not in SCOPE[proposal.table]:
            raise Reject("OP_FORBIDDEN", f"в {proposal.table} строки документом не удаляются")
        row = table.rows.get(proposal.key)
        if row is None:
            raise Reject("UNKNOWN_KEY", f"в {proposal.table} нет строки {proposal.key}")
        if proposal.key not in table.find(quote):
            raise Reject("KEY_NOT_IN_QUOTE", f"в цитате не названа строка {proposal.key}")
        if op == "drop":
            if polarity(plain(proposal.quote), resource=True) != "neg":
                raise Reject("INTENT_NOT_IN_QUOTE", "в цитате нет слов о том, что позиция выбыла")
            return Change(table=proposal.table, key=proposal.key, op="drop")
        if field not in table.columns or field == table.key_column:
            raise Reject("UNKNOWN_FIELD", f"в {proposal.table} нет изменяемого столбца {field}")
        if value is None:
            raise Reject("VALUE_MISSING", "не указано новое значение")
        new = self.checked_value(table, row, field, value.strip(), proposal, quote)
        return Change(table=proposal.table, key=proposal.key, field=field, value=new)

    def checked_value(self, table: TableInfo, row: dict[str, str], field: str, value: str,
                      proposal: Proposal, quote: str) -> str:
        """Новое значение ячейки в записи справочника; проверки 4 и 5 по виду столбца."""
        old = row.get(field) or ""
        domain = FORMAT_DOMAINS.get((table.code, field))
        if domain is not None:
            if value not in domain:
                raise Reject("VALUE_DOMAIN", f"{field} принимает только {', '.join(sorted(domain))}")
            if INTENTS[(table.code, field)].get(polarity(plain(proposal.quote))) != value:
                raise Reject("INTENT_NOT_IN_QUOTE", f"цитата не говорит однозначно, что {field} = {value}")
            return value
        if field.endswith(("_ids", "_id")):
            return self.checked_links(field, old, value, quote)
        old_number = number(old)
        if old_number is not None or (not old.strip() and table.numeric(field)):
            new_number = number(value)
            if new_number is None:
                raise Reject("VALUE_TYPE", f"{field} — число, а предложено «{value}»")
            found = numbers(self.catalog.without_names(quote))
            if new_number not in found and not (new_number > 0 and -new_number in found):
                raise Reject("VALUE_NOT_IN_QUOTE", f"числа {value} нет в цитате")
            if old_number and not (1 / MAX_RATIO <= abs(new_number / old_number) <= MAX_RATIO):
                raise Reject("VALUE_RANGE", f"{field}: «{old}» → «{value}» — больше чем в {MAX_RATIO} раз, нужен технолог")
            return format(new_number.normalize(), "f")
        if not value:
            raise Reject("VALUE_MISSING", "не указано новое значение")
        if value not in table.observed(field):
            raise Reject("TEXT_FIELD", f"{field}: свободный текст справочника документом не меняется")
        if fold(value) not in quote:
            raise Reject("VALUE_NOT_IN_QUOTE", f"значения «{value}» нет в цитате")
        return value

    def checked_links(self, field: str, old: str, value: str, quote: str) -> str:
        """Столбец-ссылка (machine_ids, tool_id…): существующие коды, а добавленные и убранные названы в цитате."""
        items = list(dict.fromkeys(item.strip() for item in value.split("|") if item.strip()))
        old_items = [item for item in old.split("|") if item]
        if field.endswith("_id") and len(items) > 1:
            raise Reject("VALUE_TYPE", f"{field} — одна ссылка, а не список")
        unknown = [item for item in items if item not in self.catalog.ids and item not in old_items]
        if unknown:
            raise Reject("UNKNOWN_REFERENCE", f"в комплекте нет {', '.join(unknown)}")
        mentioned = self.catalog.mentioned(quote)
        silent = sorted(item for item in set(items) ^ set(old_items) if item not in mentioned and not named(quote, item))
        if silent:
            raise Reject("VALUE_NOT_IN_QUOTE", f"в цитате не названы {', '.join(silent)}")
        # Прежний порядок сохраняется, новые коды — в конец: порядок из ответа модели не влияет на результат
        return "|".join([item for item in old_items if item in items] + [item for item in items if item not in old_items])

    def check_order(self, proposal: Proposal, quote: str) -> Change:
        """Поле производственного задания: партия, момент прогноза, материал, заготовка."""
        field = proposal.field
        if proposal.op != "set" or field not in ORDER_FIELDS:
            raise Reject("FIELD_FORBIDDEN", f"в задании документом меняются только {', '.join(ORDER_FIELDS)}")
        text = plain(proposal.quote)
        if ORDER_FIELDS[field] not in text:
            raise Reject("KEY_NOT_IN_QUOTE", f"в цитате нет слова «{ORDER_FIELDS[field]}…»")
        value = (proposal.value or "").strip()
        if field == "batch_size":
            size = number(value)
            if size is None or size != size.to_integral_value() or not 0 < size <= MAX_BATCH:
                raise Reject("VALUE_TYPE", f"партия — целое число от 1 до {MAX_BATCH}")
            if size not in numbers(text):
                raise Reject("VALUE_NOT_IN_QUOTE", f"числа {value} нет в цитате")
            value = str(int(size))
        elif field == "as_of":
            try:
                moment, quoted = parse_moment(value), parse_moment(proposal.quote)
            except ValueError:
                moment = quoted = None
            if moment is None:
                raise Reject("VALUE_TYPE", "момент прогноза — дата и время")
            if quoted != moment:
                raise Reject("VALUE_NOT_IN_QUOTE", "такой даты и времени нет в цитате")
            value = moment.isoformat()
        elif not value or fold(value) not in quote:
            raise Reject("VALUE_NOT_IN_QUOTE", "значения нет в цитате дословно")
        return Change(table=ORDER, key=ORDER, field=field, value=value)

    def review(self, proposals: list[Proposal]) -> tuple[list[Verdict], list[str]]:
        """Решения по всем предложениям и новые замечания к комплекту после принятых изменений."""
        verdicts: list[Verdict] = []
        checked: list[tuple[Proposal, Change]] = []
        for proposal in proposals:
            try:
                checked.append((proposal, self.check(proposal)))
            except Reject as error:
                verdicts.append(Verdict(proposal=proposal, accepted=False, code=error.code, reason=error.reason))

        # Одна ячейка — одно значение: расхождение правил и модели или двух фраз документа решает технолог
        slots: dict[tuple, list[tuple[Proposal, Change]]] = {}
        for proposal, change in checked:
            slots.setdefault((change.table, change.key, change.field if change.op == "set" else None), []).append((proposal, change))
        dropped = {(table, key) for table, key, field in slots if field is None and table != ORDER}
        candidates: list[tuple[Proposal, Change]] = []
        for (table, key, field), group in slots.items():
            values = {change.value for _, change in group}
            if len(values) > 1 or (field is not None and (table, key) in dropped):
                verdicts.extend(Verdict(proposal=proposal, accepted=False, code="CONFLICT",
                                        reason="в документе два разных указания для одной строки") for proposal, _ in group)
                continue
            proposal, change = group[0]
            sources = {item.source for item, _ in group}
            if len(sources) > 1 or "rules+llm" in sources:
                proposal = proposal.model_copy(update={"source": "rules+llm"})
            candidates.append((proposal, change))

        baseline = self.trial([])[1]
        accepted: list[Change] = []
        issues = baseline
        for proposal, change in candidates:
            if len(accepted) >= MAX_CHANGES:
                verdicts.append(Verdict(proposal=proposal, accepted=False, code="LIMIT",
                                        reason=f"из одного документа принимается не больше {MAX_CHANGES} изменений"))
                continue
            try:
                applied, found = self.trial([*accepted, change])
            except (ValueError, KeyError, OSError) as error:
                verdicts.append(Verdict(proposal=proposal, accepted=False, code="KIT_BROKEN",
                                        reason=f"комплект с этим изменением не собирается: {str(error)[:300]}"))
                continue
            last = applied[-1]
            if last is None:
                verdicts.append(Verdict(proposal=proposal, accepted=False, code="NO_CHANGE", reason="в комплекте уже так"))
                continue
            accepted.append(change)
            issues = found
            verdicts.append(Verdict(proposal=proposal, accepted=True, code="OK", reason="проверено по документу и комплекту",
                                    old=last.old, new=None if change.op == "drop" else last.value, change=change))
        # То же изменение, принятое по другой цитате, не показываем отклонённым: это повтор, а не отказ
        settled = {self.slot(item.proposal): item for item in verdicts if item.accepted or item.code == "NO_CHANGE"}
        result = []
        for item in verdicts:
            twin = settled.get(self.slot(item.proposal))
            if twin is None or twin is item:
                result.append(item)
            elif twin.proposal.source != item.proposal.source and twin.proposal.source != "rules+llm":
                twin.proposal.source = "rules+llm"
        return result, [issue for issue in issues if issue not in baseline]

    @staticmethod
    def slot(proposal: Proposal) -> tuple:
        """Что именно предлагается: адрес и значение (удаление станка — то же, что available=no)."""
        if proposal.op == "drop" and proposal.table in DROP_AS_SET:
            return (proposal.table, proposal.key, *DROP_AS_SET[proposal.table])
        return (proposal.table, proposal.key, proposal.field if proposal.op == "set" else None,
                (proposal.value or "").strip() if proposal.op == "set" else None)
