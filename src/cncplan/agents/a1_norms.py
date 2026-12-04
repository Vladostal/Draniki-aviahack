"""A1. Выбирает применимые пункты из выданного документа A04."""

import re

from docx import Document

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.norms import NormsReport, Rule
from cncplan.io.kit_loader import Kit

RULE_AREAS = {
    "N01": ("cards",), "N02": ("route_card",), "N03": ("process_card",),
    "N04": ("inspection_card",), "N05": ("sketch",), "N06": ("setup",),
    "N07": ("forecast",), "U01": ("geometry",), "U02": ("inspection_card",),
    "U03": ("machine_choice",), "U04": ("route",), "U05": ("process_card",),
    "U06": ("input",), "U07": ("forecast",), "U08": ("forecast",),
    "U09": ("forecast",), "U10": ("forecast",),
}
RULE_CHECKS = {"U03": "machine_eligible", "U04": "sequence_and_control"}
FORECAST_RULES = {"N07", "U07", "U08", "U09", "U10"}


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
            return True, f"в A02 строк с отклонениями: {len(limits)}, с «_макс»: {len(maxima)} — предельные размеры по U02"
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
        return True, f"в A02 заданы базы {', '.join(bases)}" if bases else "в A02 базы не обозначены: базирование по установу"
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
        fields = dict(
            rule_id=rule_id, source=source.at(rule_id), text_excerpt=text,
            applies_to=list(RULE_AREAS.get(rule_id, ())), check_id=RULE_CHECKS.get(rule_id),
        )
        if rule_id not in RULE_AREAS:
            unencoded.append(Rule(**fields, status="unencoded", reason="Требуется проверка технологом"))
            questions.append(Question(
                qid=f"A1-{rule_id}", origin_agent="A1", severity="warn",
                text=f"В A04 новый пункт {rule_id}: «{text[:120]}». Программа его не учитывает.",
                what_to_clarify=f"Как пункт {rule_id} влияет на маршрут, ОК или контроль.",
                default_assumed=f"Пункт {rule_id} не применяется к расчёту.",
            ))
            continue
        applicable, reason = applicability(rule_id, kit, sketch)
        if applicable:
            rules.append(Rule(**fields, status="applicable", reason=reason))
        else:
            not_applicable.append(Rule(**fields, status="not_applicable", reason=reason))
    for rule_id in sorted({"U01", "U02", "U03", "U04", "U06", "U08", "U09"} - seen):
        questions.append(Question(
            qid=f"A1-missing-{rule_id}", origin_agent="A1", severity="blocker",
            text=f"В A04 отсутствует необходимый пункт {rule_id}.",
            what_to_clarify=f"Предоставить A04 с пунктом {rule_id}.",
            default_assumed="Прогон останавливается до исправления A04.",
        ))
    return Envelope[NormsReport](
        agent="A1", version="0.2", sources=[source], questions=questions,
        payload=NormsReport(rules=rules, not_applicable=not_applicable, unencoded=unencoded),
    )
