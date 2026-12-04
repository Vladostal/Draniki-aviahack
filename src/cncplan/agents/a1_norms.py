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


def run(kit: Kit, *, sketch: bool = False) -> Envelope[NormsReport]:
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
                text=f"Уточнить, как учитывать новый пункт A04 {rule_id}.",
            ))
        elif rule_id == "N05" and not sketch:
            not_applicable.append(Rule(**fields, status="not_applicable", reason="Карта эскизов не запрошена"))
        else:
            rules.append(Rule(**fields, status="applicable", reason="Относится к текущему техпроцессу"))
    for rule_id in sorted({"U01", "U02", "U03", "U04", "U06", "U08", "U09"} - seen):
        questions.append(Question(
            qid=f"A1-missing-{rule_id}", origin_agent="A1", severity="blocker",
            text=f"В A04 отсутствует необходимый пункт {rule_id}.",
        ))
    return Envelope[NormsReport](
        agent="A1", version="0.1", sources=[source], questions=questions,
        payload=NormsReport(rules=rules, not_applicable=not_applicable, unencoded=unencoded),
    )
