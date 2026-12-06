"""Извещение об изменении условий: что прочитано в документе, что применено, что отклонено и почему.

Каждая принятая строка несёт источник: дословную цитату документа и его SHA-256. Извещение пишется в папку
прогона (intake/) в трёх видах: intake.json для программы, .md и .docx для людей.
"""

from pathlib import Path

from docx import Document

from cncplan.io.change_applier import ORDER, cell

from .models import IntakeReport, Verdict

NAME = "Извещение_об_изменении"
SOURCES = {"rules": "правила", "llm": "модель", "rules+llm": "правила и модель"}
PROTECTION = [
    "Модель и правила только предлагают: решение принимает код-предохранитель (cncplan/intake/guard.py).",
    "Менять можно только ячейки справочников цеха и задания из белого списка; код программы, журнал событий, "
    "телеметрия и файлы на диске документу недоступны.",
    "Каждое значение взято из дословной цитаты документа; значения, которого в документе нет, применить нельзя.",
    "Перед расчётом комплект с изменениями проходит пробную сборку; маршрут, режимы и прогноз считает то же "
    "ядро A1–A6, что и в базовом прогоне (версия кода сверяется по хешу).",
]


def what(verdict: Verdict) -> str:
    """Адрес изменения: таблица, строка и столбец."""
    proposal = verdict.proposal
    if proposal.table == ORDER:
        return f"Задание.{proposal.field}"
    if proposal.op == "drop":
        return f"{proposal.table} {proposal.key}: строка удалена"
    return f"{proposal.table} {proposal.key}.{proposal.field}"


def proposed(verdict: Verdict) -> str:
    """Предложение одной строкой: адрес и значение."""
    value = verdict.new if verdict.accepted else verdict.proposal.value
    return what(verdict) if verdict.proposal.op == "drop" else f"{what(verdict)} = «{cell(value)}»"


def old_text(verdict: Verdict) -> str:
    """Прежнее значение; для удалённой строки — её непустые ячейки."""
    if isinstance(verdict.old, dict):
        return "; ".join(f"{name}={value}" for name, value in verdict.old.items() if value)
    return cell(verdict.old)


def tables(report: IntakeReport) -> list[tuple[str, list[str], list[list[str]]]]:
    """Таблицы извещения: (заголовок, столбцы, строки)."""
    accepted = [[str(index), what(item), old_text(item), cell(item.new) if item.proposal.op == "set" else "—",
                 item.proposal.quote, SOURCES[item.proposal.source]] for index, item in enumerate(report.accepted, 1)]
    rejected = [[proposed(item), item.reason, item.proposal.quote, SOURCES[item.proposal.source]]
                for item in report.rejected]
    return [
        ("Принято и применено", ["№", "Что изменено", "Было", "Стало", "Основание — цитата документа", "Кто предложил"], accepted),
        ("Отклонено предохранителем", ["Предложение", "Причина", "Цитата", "Кто предложил"], rejected),
    ]


def header(report: IntakeReport) -> list[str]:
    """Сведения о документе и разборе."""
    llm = report.llm
    reader = (f"правила и модель {llm.model} ({llm.provider}), предложений модели: {llm.proposed}" if llm.status == "ok"
              else f"только правила ({llm.reason or 'LLM выключена'})")
    return [
        f"Документ: {report.document}, SHA-256 {report.document_sha256}, знаков: {report.chars}",
        f"Базовый прогон: {report.base_run}",
        f"Новый прогон: {Path(report.run_dir).name}" if report.run_dir else "Новый прогон: не запускался — применять нечего",
        f"Разбор: {reader}",
    ]


def render_markdown(report: IntakeReport, diff_lines: list[str]) -> str:
    """Извещение в Markdown."""
    escape = lambda text: text.replace("|", "\\|").replace("\n", " ")  # noqa: E731
    lines = ["# Извещение об изменении условий", "", *[f"- {line}" for line in header(report)], ""]
    for title, columns, rows in tables(report):
        lines += [f"## {title}", ""]
        if rows:
            lines += ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
            lines += ["| " + " | ".join(escape(value) for value in row) + " |" for row in rows]
        else:
            lines.append("Нет.")
        lines.append("")
    sections = [
        ("Упомянуто в документе, но не применено — нужен технолог", report.unparsed),
        ("Новые замечания к комплекту после изменений", report.new_issues),
        ("Что изменилось в техпроцессе", diff_lines),
        ("Как защищён расчёт", PROTECTION),
    ]
    for title, items in sections:
        lines += [f"## {title}", "", *([f"- {item}" for item in items] or ["Нет."]), ""]
    return "\n".join(lines)


def write_docx(report: IntakeReport, diff_lines: list[str], path: Path) -> None:
    """Извещение в Word: те же разделы и таблицы."""
    doc = Document()
    doc.add_heading("Извещение об изменении условий", level=1)
    for line in header(report):
        doc.add_paragraph(line)
    for title, columns, rows in tables(report):
        doc.add_heading(title, level=2)
        if not rows:
            doc.add_paragraph("Нет.")
            continue
        table = doc.add_table(rows=1, cols=len(columns))
        table.style = "Table Grid"
        for target, text in zip(table.rows[0].cells, columns):
            target.text = text
        for row in rows:
            for target, text in zip(table.add_row().cells, row):
                target.text = text
    for title, items in (
        ("Упомянуто в документе, но не применено — нужен технолог", report.unparsed),
        ("Новые замечания к комплекту после изменений", report.new_issues),
        ("Что изменилось в техпроцессе", diff_lines),
        ("Как защищён расчёт", PROTECTION),
    ):
        doc.add_heading(title, level=2)
        for item in items or ["Нет."]:
            doc.add_paragraph(item)
    doc.save(path)


def write(report: IntakeReport, folder: Path, document: str, diff_lines: list[str]) -> dict[str, str]:
    """Пишет intake.json, текст документа и извещение (md, docx); возвращает пути файлов."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = {"json": folder / "intake.json", "md": folder / f"{NAME}.md", "docx": folder / f"{NAME}.docx",
             "document": folder / "document.txt"}
    paths["json"].write_text(report.model_dump_json(indent=2), encoding="utf-8")
    paths["document"].write_text(document, encoding="utf-8")
    paths["md"].write_text(render_markdown(report, diff_lines), encoding="utf-8")
    write_docx(report, diff_lines, paths["docx"])
    return {name: str(path) for name, path in paths.items()}
