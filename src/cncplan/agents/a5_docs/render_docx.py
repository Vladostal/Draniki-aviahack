"""DOCX-документы A5: МК, ОК, ОК ТК и A07_02 по выданным формам; сводка и вопросы."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Pt

from cncplan.agents.a4_process.models import InspectionCard, OpCard
from cncplan.agents.a4_process.tables import fmt

from . import content as c
from .docx_forms import add_text, fill_header, fill_rows, save, section_document, set_cell

MK_TITLE = "Маршрутная карта МК"
OK_TITLE = "Операционная карта ОК"
TK_TITLE = "Операционная карта технического контроля"


def file_name(card_id: str, op_code: str | None, blocked: bool = False) -> str:
    """Имя файла = номер карты: «ОК-040_OP30.docx», заглушка — «ОК-050_ЗАБЛОКИРОВАНО.docx»."""
    suffix = "ЗАБЛОКИРОВАНО" if blocked else (op_code or "OP")
    return f"{card_id}_{suffix}.docx"


def write_mk(d: c.DocInput, out: Path) -> Path:
    doc = section_document(d.kit.path("A07_01"), MK_TITLE)
    fill_header(doc, c.mk_header(d))
    fill_rows(doc.tables[0], c.mk_rows(d))
    for note in c.mk_notes(d):
        add_text(doc, note, size=9)
    return save(doc, out / "МК.docx", f"МК {d.kit.order.part_id}", d.as_of)


def write_ok(d: c.DocInput, card: OpCard, out: Path) -> Path:
    doc = section_document(d.kit.path("A07_01"), OK_TITLE)
    fill_header(doc, c.ok_header(d, card))
    fill_rows(doc.tables[0], c.ok_rows(card))
    for note in c.ok_notes(card):
        add_text(doc, note, size=9)
    name = file_name(card.card_id, card.op_code, card.status == "blocked")
    return save(doc, out / name, f"{card.card_id} {d.kit.order.part_id}", d.as_of)


def write_tk(d: c.DocInput, card: InspectionCard, out: Path) -> Path:
    doc = section_document(d.kit.path("A07_01"), TK_TITLE)
    fill_header(doc, c.tk_header(d, card))
    fill_rows(doc.tables[0], c.tk_rows(card))
    for note in c.tk_notes(d, card):
        add_text(doc, note, size=9)
    return save(doc, out / file_name(card.card_id, card.op_code), f"{card.card_id} {d.kit.order.part_id}", d.as_of)


def write_a07_02(d: c.DocInput, out: Path) -> Path:
    """Сводка прогноза по выданной форме A07_02: дописываем таблицу и пояснения."""
    doc = Document(d.kit.path("A07_02"))
    fill_header(doc, c.a07_02_header(d))
    rows = c.a07_02_rows(d)
    table = doc.tables[0]
    filled = set()
    for row in list(table.rows)[1:]:
        machine = row.cells[0].text.strip()
        if machine in rows:
            for cell, value in zip(row.cells[2:], rows[machine][2:]):
                set_cell(cell, value)
            filled.add(machine)
    extra = [values for machine, values in rows.items() if machine not in filled]
    for values in extra:
        new = table.add_row()
        for cell, value in zip(new.cells, values):
            set_cell(cell, value)
    # Инструкцию формы заменяем нашими пояснениями.
    explain = False
    for paragraph in list(doc.paragraphs):
        if paragraph.text.strip() == "Пояснения":
            explain = True
            continue
        if explain:
            paragraph._element.getparent().remove(paragraph._element)
    for note in c.a07_02_notes(d):
        add_text(doc, note, size=10)
    return save(doc, out / "Сводка_прогноза_A07_02.docx", f"A07_02 {d.kit.order.part_id}", d.as_of)


def new_landscape(title: str):
    """Новый документ A4 альбомной ориентации с заголовком."""
    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    doc.styles["Normal"].font.size = Pt(10)
    doc.add_heading(title, level=1)
    return doc


def simple_table(doc, header: list[str], rows: list[list[c.Cell]]) -> None:
    table = doc.add_table(rows=1, cols=len(header))
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, header):
        cell.text = text
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for values in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, values):
            set_cell(cell, value)


def write_questions(d: c.DocInput, out: Path) -> Path:
    doc = new_landscape(f"Вопросы технологу · {d.part}")
    rows = c.question_rows(d)
    if rows:
        simple_table(doc, ["№", "Агент", "Важность", "Вопрос", "Операции", "Что уточнить", "Принято по умолчанию"], rows)
    else:
        add_text(doc, "Вопросов нет.", bold=True)
    return save(doc, out / "Вопросы_технологу.docx", "Вопросы технологу", d.as_of)


def summary_sections(d: c.DocInput) -> list[tuple[str, list[str], list[list[c.Cell]]]]:
    """Разделы сводки исходных данных: заголовок, шапка таблицы, строки (их же рендерит HTML)."""
    kit = d.kit
    files = [[(role, None), (Path(ref.file).name, None), (ref.sha256[:16] + "…", "sha256")]
             for role, ref in sorted(kit.files.items())]
    order = d.order_cells
    task = [[(key, "Задание"), (value, None)] for key, value in order.items() if key != "Параметр"]
    task.append([("Момент прогноза (as_of)", "Задание / --as-of"), (d.as_of.isoformat(), None)])
    sections = [("Входные файлы комплекта", ["Роль", "Файл", "sha256"], files),
                ("Производственное задание", ["Параметр", "Значение"], task)]
    if d.geometry is not None:
        g = d.geometry
        links = {}
        for link in g.links:
            links.setdefault(link.fid, []).append(f"{link.element_id}: {', '.join(link.requirement_ids)}")
        geo = [[("Габарит X×Y×Z", "STEP"), (f"{fmt(g.bbox.x)} × {fmt(g.bbox.y)} × {fmt(g.bbox.z)} мм", None),
                ("", None), ("", None), ("", None)]]
        for f in g.features:
            dims = ", ".join(f"{k} {fmt(v)}" for k, v in f.dims.items())
            pos = ", ".join(f"{k} {fmt(v)}" for k, v in f.position.items())
            geo.append([(f.fid, "STEP (A2)"), (f.kind, None), (f"{dims}; {pos}", None),
                        (", ".join(f.access_dirs) or "—", None), ("; ".join(links.get(f.fid, [])) or "не связан", "A02")])
        sections.append(("Геометрия STEP и связь с A02 (A2)", ["Элемент", "Тип", "Размеры и положение, мм",
                                                              "Доступ", "Элемент A02: строки"], geo))
    table = []
    for row in d.process.get("feasibility_table", []):
        failed = [ch["text"] for ch in row["checks"] if not ch["ok"]]
        passed = [ch["text"] for ch in row["checks"] if ch["ok"]]
        detail = "; ".join(failed) if failed else "; ".join(passed[:4]) + ("…" if len(passed) > 4 else "")
        table.append([(row["seq"], None), (row["op_code"], None),
                      (row["machine_id"] + (" (выбран)" if row["chosen"] else ""), None),
                      (row["verdict"], ", ".join(row["reason_codes"]) or None), (detail, None)])
    sections.append(("Обоснование выполнимости (A4)", ["№ оп.", "Код", "Станок", "Вердикт", "Проверки"], table))
    coverage = [[(rq, "A02"), ("; ".join(refs) or "НЕ ПОКРЫТО", None)]
                for rq, refs in d.process.get("coverage", {}).items()]
    sections.append(("Покрытие требований A02 картами", ["Строка A02", "Где обеспечено и проверено"], coverage))
    rules = [[(r.rule_id, "A04"), (r.text_excerpt, None), (", ".join(r.applies_to), None)]
             for r in getattr(d.norms, "rules", [])]
    sections.append(("Применённые правила A04 (A1)", ["Пункт", "Содержание", "Где применяется"], rules))
    assumptions = [[(str(i), None), (text, None)] for i, text in enumerate(d.process.get("assumptions", []), 1)]
    sections.append(("Допущения", ["№", "Допущение"], assumptions))
    return sections


def write_summary(d: c.DocInput, out: Path) -> Path:
    doc = new_landscape(f"Сводка исходных данных · {d.part}")
    for title, header, rows in summary_sections(d):
        doc.add_heading(title, level=2)
        if rows:
            simple_table(doc, header, rows)
        else:
            add_text(doc, "нет данных")
    return save(doc, out / "Сводка_исходных_данных.docx", "Сводка исходных данных", d.as_of)
