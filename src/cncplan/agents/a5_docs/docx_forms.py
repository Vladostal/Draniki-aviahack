"""Заполнение выданных форм A07 через python-docx, без шаблонизатора.

Из формы A07_01 берём один раздел (МК, ОК или ОК ТК) с его шапкой и таблицей; остальные
разделы, инструкцию и пример DEMO-00 удаляем. Шапку заполняем по порядку полей «__________»,
строки таблицы добавляем копией последней строки формы.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

PLACEHOLDER = "__________"
SOURCE_COLOR = RGBColor(0x59, 0x59, 0x59)

# Ячейка: основной текст и (необязательно) строка «откуда число» мелким шрифтом.
CellValue = tuple[str, str | None] | str


def add_file_link(doc: DocxDocument, title: str, filename: str) -> None:
    """Добавляет ссылку Word на соседний файл комплекта."""
    paragraph = doc.add_paragraph()
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), paragraph.part.relate_to(filename, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
    run = OxmlElement("w:r")
    style = OxmlElement("w:rPr")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    style.append(underline)
    run.append(style)
    text = OxmlElement("w:t")
    text.text = title
    run.append(text)
    link.append(run)
    paragraph._p.append(link)


def section_document(template: Path, title: str) -> DocxDocument:
    """Открывает форму и оставляет только раздел с заголовком `title` до следующего заголовка."""
    doc = Document(template)
    body = doc.element.body
    children = [child for child in body.iterchildren() if not child.tag.endswith("}sectPr")]
    start = end = None
    for index, child in enumerate(children):
        if not child.tag.endswith("}p"):
            continue
        paragraph = Paragraph(child, doc)
        is_heading = paragraph.style is not None and paragraph.style.name.startswith("Heading")
        if start is None and is_heading and paragraph.text.strip() == title:
            start = index
        elif start is not None and is_heading:
            end = index
            break
    if start is None:
        raise ValueError(f"A5: в форме {template.name} нет раздела «{title}»")
    keep = set(range(start, end if end is not None else len(children)))
    for index, child in enumerate(children):
        if index not in keep:
            body.remove(child)
    return doc


def fill_header(doc: DocxDocument, values: list[str], marker: str | None = None) -> None:
    """Заменяет «__________» в первом (или содержащем `marker`) абзаце-шапке по порядку."""
    for paragraph in doc.paragraphs:
        if PLACEHOLDER not in paragraph.text or (marker and marker not in paragraph.text):
            continue
        parts = paragraph.text.split(PLACEHOLDER)
        text = parts[0]
        for index, tail in enumerate(parts[1:]):
            text += (values[index] if index < len(values) else "—") + tail
        runs = paragraph.runs
        runs[0].text = text
        for run in runs[1:]:
            run.text = ""
        return


def set_cell(cell: _Cell, value: CellValue) -> None:
    """Пишет текст ячейки; источник — отдельным абзацем мелким серым курсивом."""
    text, source = (value, None) if isinstance(value, str) else value
    first = cell.paragraphs[0]
    for extra in cell.paragraphs[1:]:
        extra._element.getparent().remove(extra._element)
    for run in first.runs:
        run.text = ""
    lines = (text or "").split("\n")
    run = first.runs[0] if first.runs else first.add_run()
    run.text = lines[0]
    for line in lines[1:]:
        run.add_break()
        run.add_text(line)
    if source:
        note = cell.add_paragraph()
        small = note.add_run(source)
        small.italic = True
        small.font.size = Pt(7)
        small.font.color.rgb = SOURCE_COLOR


def fill_rows(table: Table, rows: list[list[CellValue]]) -> None:
    """Заполняет строки таблицы формы, добавляя копии последней строки или удаляя лишние."""
    template_row = table.rows[-1]._tr
    data_rows = list(table.rows)[1:]
    while len(data_rows) < len(rows):
        clone = deepcopy(template_row)
        table._tbl.append(clone)
        data_rows = list(table.rows)[1:]
    for extra in data_rows[len(rows) :]:
        table._tbl.remove(extra._tr)
    for row, values in zip(list(table.rows)[1:], rows, strict=False):
        for cell, value in zip(row.cells, values, strict=False):
            set_cell(cell, value)


def add_text(
    doc: DocxDocument, text: str, *, bold: bool = False, size: float | None = None, style: str | None = None
) -> Paragraph:
    """Абзац в конце документа (перед свойствами раздела)."""
    paragraph = doc.add_paragraph(style=style) if style else doc.add_paragraph()
    run = paragraph.add_run(text)
    run.bold = bold
    if size:
        run.font.size = Pt(size)
    return paragraph


def save(doc: DocxDocument, path: Path, title: str, moment: datetime) -> Path:
    """Сохраняет документ; даты свойств = момент расчёта, чтобы повторный прогон совпадал."""
    props = doc.core_properties
    props.title = title
    props.author = "CNC-Plan NP, агент A5"
    props.created = moment.replace(tzinfo=None)
    props.modified = moment.replace(tzinfo=None)
    props.last_modified_by = "A5"
    props.revision = 1
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path
