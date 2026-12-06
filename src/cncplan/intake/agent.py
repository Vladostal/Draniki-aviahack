"""Приёмщик документов целиком: документ → предложения (правила и модель) → предохранитель → отчёт.

Сам приёмщик ничего не пересчитывает и не пишет в комплект: он возвращает отчёт с принятыми изменениями в
формате ядра (Change). Пересчёт запускает CLI обычным `rerun` с этими изменениями (cli.intake).
"""

import tempfile
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

from cncplan.io.change_applier import Change, KitEditor
from cncplan.io.kit_loader import Kit
from cncplan.orchestrator.checks import check_kit

from . import llm, rules
from .catalog import ORDER_FIELDS, Catalog
from .guard import Guard, Trial
from .models import IntakeReport, Proposal, Verdict
from .text import fold, plain, segments


def make_trial(editor: Callable[[], KitEditor], build: Callable[[dict[str, Path]], Kit]) -> Trial:
    """Пробная сборка: изменения применяются к свежей копии комплекта во временной папке, оригиналы не меняются."""
    def trial(changes: list[Change]):
        kit_editor = editor()
        applied = [kit_editor.apply(change) for change in changes]
        with tempfile.TemporaryDirectory() as folder:
            return applied, check_kit(build(kit_editor.materialize(Path(folder))))
    return trial


def unparsed(document: str, catalog: Catalog, verdicts: list[Verdict]) -> list[str]:
    """Предложения документа, где названа строка комплекта или поле задания, но изменение не применено."""
    settled = [fold(item.proposal.quote) for item in verdicts if item.accepted or item.code == "NO_CHANGE"]
    result = []
    for segment in segments(document):
        folded, text = fold(segment), plain(segment)
        about_order = any(stem in text for stem in ORDER_FIELDS.values()) and any(char.isdigit() for char in text)
        if not (catalog.mentioned(folded) or about_order):
            continue
        if not any(quote in folded or folded in quote for quote in settled):
            result.append(segment[:400])
    return result


def digest(document: str, name: str, base_run: str, editor: Callable[[], KitEditor],
           build: Callable[[dict[str, Path]], Kit], llm_mode: str | None = None) -> IntakeReport:
    """Разбирает документ и возвращает отчёт: решения предохранителя и то, что осталось технологу."""
    catalog = Catalog.from_editor(editor())
    proposals: list[Proposal] = rules.extract(document, catalog)
    suggested, status = llm.propose(document, catalog, llm_mode)
    verdicts, new_issues = Guard(document, catalog, make_trial(editor, build)).review(proposals + suggested)
    return IntakeReport(
        document=name, document_sha256=sha256(document.encode()).hexdigest(), chars=len(document),
        base_run=base_run, llm=status, verdicts=verdicts, unparsed=unparsed(document, catalog, verdicts),
        new_issues=new_issues,
    )


def changes(report: IntakeReport) -> list[Change]:
    """Принятые изменения в порядке применения."""
    return [item.change for item in report.accepted if item.change is not None]
