"""Документы прогона в нужном формате: МК, ОК, ОК ТК, сводки и вопросы из DOCX — в MD, TXT, CSV, PDF или JSON.

Перевод детерминированный: текст и таблицы берутся из выпущенного A5 файла Word как есть, ничего не
пересчитывается и не дописывается. Результат кладётся в out/export/ прогона и отдаётся сервером
по адресу /runs/<id>/out/export/<имя>. «Весь комплект» — ZIP из всех документов в выбранном формате.

Шаблон входного файла (template) — копия файла, на котором считан этот прогон (требования, задание, справочник
цеха), в out/export/templates/: оператор правит его и загружает свой комплект.
"""

import csv
import io
import json
import zipfile
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from cncplan.io.kit_loader import order_cells

from .db import INPUT_FILES, snapshot, template_name

FORMATS = ("md", "txt", "csv", "pdf", "json", "docx")
FORMAT_TITLES = {
    "md": "Markdown",
    "txt": "текст",
    "csv": "таблицы CSV",
    "pdf": "PDF",
    "json": "JSON",
    "docx": "Word (исходный)",
}
ALL = "all"


class ExportError(ValueError):
    """Документ или формат не найден: текст для модели или оператора."""


def file_url(run_dir: Path, path: Path) -> str:
    """Адрес файла прогона на сервере (/runs/<id>/out/…), имена с кириллицей — в %-кодировке."""
    return "/runs/" + quote(run_dir.name) + "/" + quote(path.relative_to(run_dir).as_posix())


def documents(run_dir: Path) -> list[Path]:
    """Документы Word, выпущенные A5 в out/ (их и переводим)."""
    out = run_dir / "out"
    return sorted(out.glob("*.docx")) if out.is_dir() else []


def blocks(path: Path) -> list[tuple[str, object]]:
    """Содержимое документа по порядку: ("h", текст), ("p", текст) или ("table", строки ячеек)."""
    doc = Document(path)
    result: list[tuple[str, object]] = []
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = Paragraph(child, doc)
            text = paragraph.text.strip()
            if text:
                heading = paragraph.style is not None and paragraph.style.name.startswith("Heading")
                result.append(("h" if heading else "p", text))
        elif tag == "tbl":
            table = Table(child, doc)
            rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
            if rows:
                result.append(("table", rows))
    return result


def to_markdown(content: list[tuple[str, object]]) -> str:
    """Markdown: заголовки, абзацы и таблицы."""
    lines: list[str] = []
    for kind, item in content:
        if kind == "h":
            lines += [f"## {item}", ""]
        elif kind == "p":
            lines += [str(item), ""]
        else:
            rows = [[cell.replace("|", "\\|").replace("\n", "<br>") for cell in row] for row in item]
            width = max(len(row) for row in rows)
            rows = [row + [""] * (width - len(row)) for row in rows]
            lines.append("| " + " | ".join(rows[0]) + " |")
            lines.append("|" + "---|" * width)
            lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def to_text(content: list[tuple[str, object]]) -> str:
    """Простой текст: таблицы — строками через « | »."""
    lines: list[str] = []
    for kind, item in content:
        if kind == "table":
            lines += [" | ".join(cell.replace("\n", " / ") for cell in row) for row in item]
        else:
            lines.append(str(item))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def to_csv(content: list[tuple[str, object]]) -> str:
    """CSV (U06: UTF-8 с BOM, разделитель «,»): все таблицы документа подряд, между ними пустая строка."""
    stream = io.StringIO()
    writer = csv.writer(stream)
    tables = [item for kind, item in content if kind == "table"]
    for index, table in enumerate(tables):
        if index:
            writer.writerow([])
        writer.writerows([[cell.replace("\n", " / ") for cell in row] for row in table])
    return "\ufeff" + stream.getvalue()


def to_json(title: str, content: list[tuple[str, object]]) -> str:
    """JSON: заголовок, абзацы и таблицы."""
    data = {
        "document": title,
        "paragraphs": [item for kind, item in content if kind in {"h", "p"}],
        "tables": [item for kind, item in content if kind == "table"],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def to_pdf(title: str, content: list[tuple[str, object]], target: Path) -> None:
    """PDF A4 альбомный: абзацы и таблицы с переносом текста в ячейках; шрифт с кириллицей, как у карты эскизов."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import LongTable, SimpleDocTemplate, Spacer, TableStyle
    from reportlab.platypus import Paragraph as PdfParagraph

    from cncplan.agents.a5_docs.sketch_pdf import register_fonts

    # Шрифт с кириллицей из комплекта A5 (Liberation Sans в репозитории): PDF одинаков на Mac, Windows и Linux
    register_fonts()
    body = ParagraphStyle("body", fontName="KE-Regular", fontSize=9, leading=11.5)
    head = ParagraphStyle("head", parent=body, fontSize=13, leading=16, spaceAfter=4)
    cell = ParagraphStyle("cell", parent=body, fontSize=7.5, leading=9.5)
    page = landscape(A4)
    doc = SimpleDocTemplate(
        str(target),
        pagesize=page,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=title,
    )
    width = page[0] - 24 * mm
    story = []
    for kind, item in content:
        if kind == "table":
            columns = max(len(row) for row in item)
            data = [
                [PdfParagraph(escape(text).replace("\n", "<br/>"), cell) for text in row + [""] * (columns - len(row))]
                for row in item
            ]
            table = LongTable(data, colWidths=[width / columns] * columns, repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]
                )
            )
            story += [table, Spacer(1, 6)]
        else:
            story.append(PdfParagraph(escape(str(item)), head if kind == "h" else body))
    doc.build(story or [PdfParagraph(escape(title), head)])


def convert(source: Path, fmt: str, out_dir: Path) -> Path:
    """Один документ в формате fmt; результат — в out_dir под именем исходного файла."""
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{source.stem}.{fmt}"
    if fmt == "docx":
        target.write_bytes(source.read_bytes())
        return target
    content = blocks(source)
    if fmt == "md":
        target.write_text(to_markdown(content), encoding="utf-8")
    elif fmt == "txt":
        target.write_text(to_text(content), encoding="utf-8")
    elif fmt == "csv":
        if not any(kind == "table" for kind, _ in content):
            raise ExportError(f"В документе {source.name} нет таблиц для CSV")
        target.write_text(to_csv(content), encoding="utf-8")
    elif fmt == "json":
        target.write_text(to_json(source.stem, content), encoding="utf-8")
    elif fmt == "pdf":
        to_pdf(source.stem, content, target)
    else:
        raise ExportError(f"Формат {fmt} не поддерживается (можно: {', '.join(FORMATS)})")
    return target


def template(run_dir: Path, code: str) -> Path:
    """Шаблон входного файла code (A02, order, A05_01 … A09) — копия файла этого прогона; путь к результату.

    Имя — из таблицы formats базы помощника. Задание из Word переводится в CSV «Параметр,Значение».
    """
    if code not in INPUT_FILES or code == "step":
        raise ExportError(f"Шаблона «{code}» нет (есть: {', '.join(c for c in INPUT_FILES if c != 'step')})")
    source = snapshot(run_dir, code)
    if source is None:
        raise ExportError(f"В прогоне нет входного файла {code}")
    target = run_dir / "out" / "export" / "templates" / template_name(code, source)
    target.parent.mkdir(parents=True, exist_ok=True)
    if code == "order":
        cells = list(order_cells(source).items())
        if not cells or cells[0][0].casefold() != "параметр":
            cells.insert(0, ("Параметр", "Значение"))
        stream = io.StringIO()
        csv.writer(stream).writerows(cells)
        target.write_text("\ufeff" + stream.getvalue(), encoding="utf-8")
    else:
        target.write_bytes(source.read_bytes())
    return target


def export(run_dir: Path, document: str, fmt: str) -> Path:
    """Документ прогона (имя файла из out/ или «all» — весь комплект) в формате fmt; путь к результату."""
    fmt = (fmt or "").strip().lower().lstrip(".")
    if fmt not in FORMATS:
        raise ExportError(f"Формат «{fmt}» не поддерживается (можно: {', '.join(FORMATS)})")
    docs = documents(run_dir)
    out_dir = run_dir / "out" / "export"
    if document == ALL:
        if not docs:
            raise ExportError("В прогоне нет документов Word")
        archive = out_dir / f"Комплект_ТД_{fmt}.zip"
        out_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for source in docs:
                try:
                    converted = convert(source, fmt, out_dir / "_parts")
                except ExportError:
                    continue
                bundle.write(converted, converted.name)
        return archive
    names = {path.name: path for path in docs} | {path.stem: path for path in docs}
    source = names.get(Path(document).name) or names.get(Path(document).stem)
    if source is None:
        known = ", ".join(path.name for path in docs)
        raise ExportError(f"Документ «{document}» не найден (есть: {known})")
    return convert(source, fmt, out_dir)
