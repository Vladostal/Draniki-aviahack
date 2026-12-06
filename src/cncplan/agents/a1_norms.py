"""A1. Выбирает применимые пункты из выданного документа A04."""

import re
from hashlib import sha256

from docx import Document

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.norms import NormsReport, Rule
from cncplan.io.kit_loader import Kit

RULE_AREAS = {
    "N01": ("cards",),
    "N02": ("route_card",),
    "N03": ("process_card",),
    "N04": ("inspection_card",),
    "N05": ("sketch",),
    "N06": ("setup",),
    "N07": ("forecast",),
    "U01": ("geometry",),
    "U02": ("inspection_card",),
    "U03": ("machine_choice",),
    "U04": ("route",),
    "U05": ("process_card",),
    "U06": ("input",),
    "U07": ("forecast",),
    "U08": ("forecast",),
    "U09": ("forecast",),
    "U10": ("forecast",),
}
RULE_CHECKS = {"U03": "machine_eligible", "U04": "sequence_and_control"}
FORECAST_RULES = {"N07", "U07", "U08", "U09", "U10"}
# Версии текста A04, под которые реализованы критические политики. Пробелы и регистр игнорируются.
IMPLEMENTED_RULES = {
    "U01": "eb04b9e07d03478ff9477e417a4d02abbf06fe80db2ef520e60acfb0d7b2f98b",
    "U02": "b49f85f6737572adce8f578e9eb5aaf118de0799f72246d4a7bd807a76e4f139",
    "U03": "c7ae9fcf911c3152052afc2a8456faf1b1a267cad1232f648b533db57dedd6d2",
    "U04": "ce555a607ae9c302ca463fee44d2cb466ed2e2fdf9041ef0828fcafae5c8436f",
    "U06": "897295568adcf0e0003d54aebaa0a35539681f18f29f10abd5de18b3e3a89c46",
    "U08": "4f2b993ca0115567a35257093602759dd279292af5d04138ae54aebecc49d5c8",
    "U09": "b27257f980307445f4d1a304fa84511f28a2345ca72bc97b4e66c97da4da2bf7",
}


def applicability(rule_id: str, kit: Kit, sketch: bool) -> tuple[bool, str]:
    """Применим ли пункт к этому комплекту и почему — по данным комплекта, а не по списку."""
    rows = kit.requirements.values()
    if rule_id in FORECAST_RULES:
        if not {"A08", "A09"} <= kit.files.keys():
            return False, "в комплекте нет A08/A09 — прогноз отказа не строится"
        machines = ", ".join(kit.machine_tool_ids()) or "нет"
        return True, (
            f"момент прогноза {kit.order.as_of:%d.%m.%Y %H:%M}, горизонт 24 ч; "
            f"данные A08, A09; станки со шпинделем в A05_01: {machines}"
        )
    if rule_id == "N05":
        return (True, "карта эскизов запрошена") if sketch else (False, "Карта эскизов не запрошена")
    if rule_id in {"N04", "U02"}:
        limits = [row for row in rows if row["lower_deviation"] or row["upper_deviation"]]
        maxima = [row for row in rows if row["parameter"].casefold().endswith("_макс")]
        measured = [row for row in rows if row.get("measurement_id")]
        if rule_id == "U02":
            if not (limits or maxima):
                return False, "в A02 нет отклонений и предельных значений «_макс»"
            return (
                True,
                f"в A02 строк с отклонениями: {len(limits)}, с «_макс»: {len(maxima)} — предельные размеры по U02",
            )
        if not measured:
            return False, "в A02 не назначены средства контроля (measurement_id)"
        return True, f"в A02 строк со средством контроля (measurement_id): {len(measured)} — нужна ОК ТК"
    if rule_id == "U03":
        several = [code for code, op in sorted(kit.operations.items()) if len(op.machine_ids) > 1]
        if not several:
            return True, "в A05_02 у каждой операции один станок: проверяется только доступность"
        return True, f"в A05_02 несколько допустимых станков у {', '.join(several)}: выбор по доступности и риску"
    if rule_id == "N06":
        bases = sorted({row["nominal_or_limit"] for row in rows if row["parameter"].casefold() == "обозначение базы"})
        return (
            True,
            f"в A02 заданы базы {', '.join(bases)}" if bases else "в A02 базы не обозначены: базирование по установу",
        )
    if rule_id in {"N01", "N02", "U04"}:
        return True, f"маршрут строится по операциям A05_02 с нормами времени (операций: {len(kit.operations)})"
    if rule_id in {"N03", "U05"}:
        modes = [t for t in kit.transitions.values() if t["cutting_resource_id"]]
        if not modes:
            return False, "в A05_03 нет переходов с режимами резания"
        return True, f"в A05_03 переходов с режимами A06_02: {len(modes)}"
    if rule_id == "U01":
        return True, f"STEP {kit.path('step').name} и A02 (строк: {len(kit.requirements)})"
    if rule_id == "U06":
        csv_files = sorted(key for key in kit.files if kit.path(key).suffix.lower() == ".csv")
        return True, f"CSV комплекта читаются по U06: {', '.join(csv_files)}"
    return True, "Относится к текущему техпроцессу"


def run(kit: Kit, *, sketch: bool = False) -> Envelope[NormsReport]:
    """Разбирает пункты A04 и отбирает применимые к комплекту с причиной и ссылкой на пункт."""
    rules = []
    not_applicable = []
    unencoded = []
    questions = []
    seen = set()
    source = kit.files["A04"]
    for paragraph in Document(kit.path("A04")).paragraphs:
        match = re.fullmatch(r"([NU]\d+)\.\s*(.+)", paragraph.text.strip())
        if not match:
            continue
        rule_id, text = match.groups()
        if rule_id in seen:
            raise ValueError(f"A04: повторяется пункт {rule_id}")
        seen.add(rule_id)
        fields = {
            "rule_id": rule_id,
            "source": source.at(rule_id),
            "text_excerpt": text,
            "applies_to": list(RULE_AREAS.get(rule_id, ())),
            "check_id": RULE_CHECKS.get(rule_id),
        }
        if rule_id not in RULE_AREAS:
            unencoded.append(Rule(**fields, status="unencoded", reason="Требуется проверка технологом"))
            questions.append(
                Question(
                    qid=f"A1-{rule_id}",
                    origin_agent="A1",
                    severity="warn",
                    text=f"В A04 новый пункт {rule_id}: «{text[:120]}». Программа его не учитывает.",
                    what_to_clarify=f"Как пункт {rule_id} влияет на маршрут, ОК или контроль.",
                    default_assumed=f"Пункт {rule_id} не применяется к расчёту.",
                )
            )
            continue
        expected = IMPLEMENTED_RULES.get(rule_id)
        if expected and sha256(" ".join(text.casefold().split()).encode()).hexdigest() != expected:
            unencoded.append(Rule(**fields, status="unencoded", reason="Изменился текст реализованного правила"))
            questions.append(
                Question(
                    qid=f"A1-changed-{rule_id}",
                    origin_agent="A1",
                    severity="warn",
                    text=f"Текст {rule_id} отличается от версии A04, по которой реализован расчёт.",
                    what_to_clarify=f"Подтвердить применимость текущего алгоритма к новой редакции {rule_id}.",
                    default_assumed="Документы выпущены по прежней политике и требуют проверки.",
                )
            )
            continue
        applicable, reason = applicability(rule_id, kit, sketch)
        if applicable:
            rules.append(Rule(**fields, status="applicable", reason=reason))
        else:
            not_applicable.append(Rule(**fields, status="not_applicable", reason=reason))
    for rule_id in sorted(IMPLEMENTED_RULES.keys() - seen):
        questions.append(
            Question(
                qid=f"A1-missing-{rule_id}",
                origin_agent="A1",
                severity="blocker",
                text=f"В A04 отсутствует необходимый пункт {rule_id}.",
                what_to_clarify=f"Предоставить A04 с пунктом {rule_id}.",
                default_assumed="Прогон останавливается до исправления A04.",
            )
        )
    return Envelope[NormsReport](
        agent="A1",
        version="0.3",
        sources=[source],
        questions=questions,
        payload=NormsReport(rules=rules, not_applicable=not_applicable, unencoded=unencoded),
    )
