"""A5. Выпуск документов: МК, ОК, ОК ТК и A07_02 по выданным формам, сводка исходных
данных, вопросы технологу и HTML-комплект со ссылками по номерам карт.

Документы выпускаются всегда, в том числе при заблокированных операциях: вместо ОК
печатается заглушка с причиной. Подключение: `--agent A5=cncplan.agents.a5_docs.agent:run`.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.route import DocsReport

from . import content as c
from . import html_kit
from .render_docx import file_name, write_a07_02, write_mk, write_ok, write_questions, write_summary, write_tk

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext

VERSION = "0.2"


def describe(path: Path, run_dir: Path, kind: str, card_id: str | None = None) -> dict:
    """Запись о выпущенном файле для 05_docs.json."""
    return {"kind": kind, "path": str(path.relative_to(run_dir)), "card_id": card_id,
            "sha256": sha256(path.read_bytes()).hexdigest()}


def link_check(d: c.DocInput, files: list[dict]) -> list[str]:
    """Каждая ссылка «Связанная карта» в МК ведёт на выпущенный файл карты."""
    names = {Path(f["path"]).name for f in files}
    problems = []
    for op in d.route.ops:
        target = c.related_card(d, op)
        if target in ("МК", "—"):
            continue
        card_id = target.split(" ")[0]
        expected = None
        if d.inspection and card_id == d.inspection.card_id:
            expected = file_name(card_id, d.inspection.op_code)
        else:
            card = d.card_of(op.seq)
            if card:
                expected = file_name(card.card_id, card.op_code, card.status == "blocked")
        if expected not in names:
            problems.append(f"МК {op.seq}: нет файла для {target}")
    for card in d.cards:
        if card.ke_ref and card.ke_ref not in names:
            problems.append(f"{card.card_id}: нет карты эскизов {card.ke_ref}")
    return problems


def run(ctx: "RunContext") -> Envelope[DocsReport]:
    """Входная точка A5 для раннера: пишет файлы в `run_dir/out`."""
    d = c.load(ctx)
    out = ctx.run_dir / "out"
    out.mkdir(parents=True, exist_ok=True)
    from . import sketch

    files = []
    sketch_issues = []
    try:
        if generated := sketch.write(d, out):
            seq, path = generated
            card = d.card_of(seq)
            if card is None:
                raise ValueError(f"Нет ОК для карты эскизов операции {seq}.")
            card.ke_ref = path.name
            files.append(describe(path, ctx.run_dir, "КЭ", card.card_id))
    except (OSError, RuntimeError, ValueError) as error:
        sketch_issues.append(f"Карта эскизов не выпущена: {error}")
    files.insert(0, describe(write_mk(d, out), ctx.run_dir, "МК"))
    for card in d.cards + d.blocked:
        kind = "ОК-заглушка" if card.status == "blocked" else "ОК"
        files.append(describe(write_ok(d, card, out), ctx.run_dir, kind, card.card_id))
    if d.inspection is not None:
        files.append(describe(write_tk(d, d.inspection, out), ctx.run_dir, "ОК ТК", d.inspection.card_id))
    files.append(describe(write_a07_02(d, out), ctx.run_dir, "A07_02"))
    files.append(describe(write_summary(d, out), ctx.run_dir, "Сводка исходных данных"))
    files.append(describe(write_questions(d, out), ctx.run_dir, "Вопросы технологу"))
    files.append(describe(html_kit.write(d, out), ctx.run_dir, "HTML-комплект"))

    problems = link_check(d, files)
    questions = [Question(qid="A5-LINKS", origin_agent="A5", severity="warn",
                          text="Не все ссылки МК ведут на выпущенные карты: " + "; ".join(problems))] if problems else []
    report = DocsReport(files=files, links_ok=not problems, questions_count=len(d.questions),
                        blocked_cards=[card.card_id for card in d.blocked])
    return Envelope[DocsReport](
        agent="A5", version=VERSION, payload=report, issues=[*problems, *sketch_issues], questions=questions,
        sources=[ctx.kit.files[key] for key in ("A07_01", "A07_02", "order") if key in ctx.kit.files],
    )
