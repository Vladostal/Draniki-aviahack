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
    """Маршрутная карта по разделу формы A07_01."""
    doc = section_document(d.kit.path("A07_01"), MK_TITLE)
    fill_header(doc, c.mk_header(d))
    fill_rows(doc.tables[0], c.mk_rows(d))
    for note in c.mk_notes(d):
        add_text(doc, note, size=9)
    return save(doc, out / "МК.docx", f"МК {d.kit.order.part_id}", d.as_of)


def write_ok(d: c.DocInput, card: OpCard, out: Path) -> Path:
    """Операционная карта (или заглушка заблокированной операции) по форме A07_01."""
    doc = section_document(d.kit.path("A07_01"), OK_TITLE)
    fill_header(doc, c.ok_header(d, card))
    fill_rows(doc.tables[0], c.ok_rows(card))
    for note in c.ok_notes(card):
        add_text(doc, note, size=9)
    name = file_name(card.card_id, card.op_code, card.status == "blocked")
    return save(doc, out / name, f"{card.card_id} {d.kit.order.part_id}", d.as_of)


def write_tk(d: c.DocInput, card: InspectionCard, out: Path) -> Path:
    """Операционная карта технического контроля по форме A07_01."""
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
    table = doc.tables[0]
    form_ids = tuple(row.cells[0].text.strip() for row in list(table.rows)[1:] if row.cells[0].text.strip())
    rows = c.a07_02_rows(d, form_ids)
    filled = set()
    for row in list(table.rows)[1:]:
        machine = row.cells[0].text.strip()
        if machine in rows:
            for cell, value in zip(row.cells[1:], rows[machine][1:]):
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
    """Таблица с жирной шапкой; источник пишется мелко под значением."""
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
    """Вопросы технологу отдельным документом; без вопросов — явная строка «Вопросов нет»."""
    doc = new_landscape(f"Вопросы технологу · {d.part}")
    rows = c.question_rows(d)
    if rows:
        simple_table(doc, ["№", "Агент", "Важность", "Вопрос", "Операции", "Что уточнить", "Принято по умолчанию"], rows)
    else:
        add_text(doc, "Вопросов нет.", bold=True)
    return save(doc, out / "Вопросы_технологу.docx", "Вопросы технологу", d.as_of)


def link_method(link) -> str:
    """Метод связи элемента STEP со строкой A02 (поле A2 необязательное)."""
    return c.METHOD_RU.get(link.method, link.method) if link.method else "не указан A2"


def geometry_rows(d: c.DocInput) -> list[list[c.Cell]]:
    """Таблица «элемент STEP ↔ строки A02 ↔ метод связи ↔ невязка» без пустых ячеек."""
    g = d.geometry
    links: dict[str, list] = {}
    for link in g.links:
        links.setdefault(link.fid, []).append(link)
    rows = [[("Габарит", "STEP (A2)"), ("габарит детали", None),
             (f"{fmt(g.bbox.x)} × {fmt(g.bbox.y)} × {fmt(g.bbox.z)} мм", "ограничивающий параллелепипед"),
             ("—", None), ("сравнивается с заготовкой Задания", None), ("—", None), ("—", None)]]
    datum = getattr(g, "datum", None) or {}
    for key, rqs in (getattr(g, "reference_requirements", None) or {}).items():
        place = datum.get(key) if isinstance(datum, dict) else None
        rows.append([(f"база / общее {key}", "A2"), ("база или общее требование", None),
                     (str(place) if place else "—", "A2 datum" if place else None), ("—", None),
                     (f"{key}: {', '.join(rqs)}", "A02"), ("по обозначению в A02", None), ("—", None)])
    for f in g.features:
        dims = ", ".join(f"{c.DIM_RU.get(k, k)} {fmt(v)}" for k, v in f.dims.items()) or "—"
        pos = ", ".join(f"{k} {fmt(v)}" for k, v in f.position.items()) or "—"
        found = links.get(f.fid, [])
        element = "; ".join(f"{link.element_id}: {', '.join(link.requirement_ids) or 'строк нет'}"
                            for link in found) or "не связан — см. «Ограничения»"
        methods = "; ".join(link_method(link) for link in found) or "—"
        residuals = [link.residual_mm for link in found]
        residual = "; ".join(fmt(r) if r is not None else "не указана A2" for r in residuals) or "—"
        rows.append([(f.fid, "STEP (A2)"), (c.KIND_NAMES.get(f.kind, f.kind), f.kind), (f"{dims}; {pos}", None),
                     (", ".join(f.access_dirs) or "—", None), (element, "A02"), (methods, None), (residual, None)])
    return rows


def unmatched(d: c.DocInput, name: str) -> list[str]:
    """Нераспознанные элементы A2 (unmatched_features / unmatched_requirements) как строки."""
    items = getattr(d.geometry, name, None) or []
    texts = []
    for item in items:
        if isinstance(item, dict):
            texts.append(", ".join(f"{k} {v}" for k, v in item.items()))
        else:
            texts.append(str(item))
    return texts


def limitation_rows(d: c.DocInput) -> list[list[c.Cell]]:
    """Ограничения решения и что проверить технологу: из маршрута, A2, A6 и вопросов."""
    items: list[tuple[str, str]] = []
    for op in d.route.ops:
        if op.status == "blocked":
            items.append((f"Операция {c.op_label(d, op)} не обоснована: {c.reason_text(op.reason_code)}; "
                          f"{c.question_ref(d, op.seq)}.", "A3 03_route.json"))
        elif c.status_of(d, op) == "conditional":
            items.append((f"Операция {c.op_label(d, op)} назначена на {op.machine_id} условно: "
                          f"{c.status_reason(d, op)}; {c.question_ref(d, op.seq)}.", "A3 03_route.json, A4"))
    for text in unmatched(d, "unmatched_features"):
        items.append((f"Элемент STEP не связан со строками A02: {text}.", "A2"))
    for text in unmatched(d, "unmatched_requirements"):
        items.append((f"Строка A02 не найдена в STEP: {text}.", "A2"))
    for feature in (d.geometry.features if d.geometry else []):
        if feature.kind == "unknown":
            items.append((f"Элемент STEP {feature.fid} не распознан (тип не определён).", "A2"))
    data_type = c.data_type_of(d)
    if data_type:
        items.append((f"Прогноз отказов построен на данных A08/A09 с пометкой {data_type}: это учебные данные, "
                      "уровни риска не переносятся на реальный цех без переобучения.", "A6"))
    for item in (d.forecast.forecasts if d.forecast else []):
        if item.risk is None:
            items.append((f"{item.machine_id}: {c.risk_cell_text(item).split(' / ')[0]}. "
                          f"{item.question or ''}".strip(), "A6"))
    for reset in ((d.forecast.data_quality or {}).get("operating_hours_resets") or [] if d.forecast else []):
        items.append((f"Сброс наработки на стыке истории: {reset}. Подтвердить замену или сброс счётчика.", "A6"))
    for text in (d.forecast.assumptions if d.forecast else []):
        if "SYNTHETIC" not in text:
            items.append((c.humanize(text), "A6, допущение"))
    listed = {op.seq for op in d.route.ops if c.status_of(d, op) in {"blocked", "conditional"}}
    for index, question in enumerate(d.questions, 1):
        if question.severity != "info" and not set(question.affected_ops) & listed:
            items.append((f"Вопрос {index}: {c.humanize(question.text)}", question.origin_agent))
    if not items:
        items.append(("Ограничений, требующих решения технолога, не найдено.", "A3, A4, A6"))
    return [[(str(i), None), (text, None), (source, None)] for i, (text, source) in enumerate(items, 1)]


def change_rows(d: c.DocInput) -> list[list[c.Cell]]:
    """Изменённые условия перезапуска из manifest.changes: что было → что стало."""
    rows = []
    for change in d.manifest.get("changes") or []:
        if not isinstance(change, dict):
            rows.append([(str(change), "changeset.json"), ("—", None), ("—", None)])
            continue
        where = ".".join(str(change[k]) for k in ("table", "key", "field") if change.get(k) is not None)
        old, new = change.get("old"), change.get("value")
        rows.append([(where or "изменение", "changeset.json"),
                     ("нет значения" if old in (None, "") else str(old), None),
                     ("удалено" if new in (None, "") else str(new), None)])
    return rows


def summary_sections(d: c.DocInput) -> list[tuple[str, list[str], list[list[c.Cell]]]]:
    """Разделы сводки исходных данных: заголовок, шапка таблицы, строки (их же рендерит HTML)."""
    kit = d.kit
    files = [[(role, None), (Path(ref.file).name, None), (ref.sha256[:16] + "…", "sha256")]
             for role, ref in sorted(kit.files.items())]
    order = d.order_cells
    task = [[(key, "Задание"), (value or "—", None)] for key, value in order.items() if key != "Параметр"]
    task.append([("Момент прогноза (as_of)", "Задание / --as-of"), (d.as_of.isoformat(), None)])
    sections = [("Входные файлы комплекта", ["Роль", "Файл", "sha256"], files)]
    changes = change_rows(d)
    if changes:
        base = d.manifest.get("reused_from")
        title = "Изменённые условия (перезапуск" + (f" от {Path(base).name}" if base else "") + ")"
        sections.append((title, ["Справочник.ключ.поле", "Было", "Стало"], changes))
    sections.append(("Производственное задание", ["Параметр", "Значение"], task))
    if d.geometry is not None:
        sections.append(("Геометрия STEP и связь с A02 (A2)",
                         ["Элемент STEP", "Тип", "Размеры и положение, мм", "Доступ", "Элемент A02: строки",
                          "Метод связи", "Невязка, мм"], geometry_rows(d)))
    table = []
    for row in d.process.get("feasibility_table", []):
        failed = [c.humanize(ch["text"]) for ch in row["checks"] if not ch["ok"]]
        passed = [c.humanize(ch["text"]) for ch in row["checks"] if ch["ok"]]
        detail = "; ".join(failed) if failed else "; ".join(passed[:4]) + ("…" if len(passed) > 4 else "")
        reasons = "; ".join(c.reason_text(code) for code in row["reason_codes"])
        table.append([(row["seq"], None), (row["op_code"] or "—", None),
                      (row["machine_id"] + (" (выбран)" if row["chosen"] else ""), None),
                      (row["verdict"], reasons or None), (detail or "—", None)])
    sections.append(("Обоснование выполнимости (A4)", ["№ оп.", "Код", "Станок", "Вердикт", "Проверки"], table))
    coverage = [[(rq, "A02"), ("; ".join(refs) or "НЕ ПОКРЫТО", None)]
                for rq, refs in d.process.get("coverage", {}).items()]
    sections.append(("Покрытие требований A02 картами", ["Строка A02", "Где обеспечено и проверено"], coverage))
    rules = [[(r.rule_id, "A04"), (r.text_excerpt, None), (", ".join(r.applies_to) or "—", None)]
             for r in getattr(d.norms, "rules", [])]
    sections.append(("Применённые правила A04 (A1)", ["Пункт", "Содержание", "Где применяется"], rules))
    sections.append(("Ограничения решения и что проверить технологу", ["№", "Ограничение / что проверить", "Источник"],
                     limitation_rows(d)))
    # Допущения A6 напечатаны в разделе «Ограничения» и в A07_02, здесь — допущения A4.
    assumptions = [[(str(i), None), (text, None), ("A4", None)]
                   for i, text in enumerate(d.process.get("assumptions", []), 1)]
    sections.append(("Допущения", ["№", "Допущение", "Агент"], assumptions))
    return sections


def write_summary(d: c.DocInput, out: Path) -> Path:
    """Сводка исходных данных: разделы summary_sections по порядку."""
    doc = new_landscape(f"Сводка исходных данных · {d.part}")
    for title, header, rows in summary_sections(d):
        doc.add_heading(title, level=2)
        if rows:
            simple_table(doc, header, rows)
        else:
            add_text(doc, "нет данных")
    return save(doc, out / "Сводка_исходных_данных.docx", "Сводка исходных данных", d.as_of)
