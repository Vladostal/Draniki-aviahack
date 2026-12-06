"""Комплект_ТД.html: все карты в одном самодостаточном файле (без CDN и интернета).

МК ссылается на ОК и ОК ТК якорями, номер карты = якорь = имя DOCX-файла. Под каждым
значением мелко печатается источник; при наведении — тот же текст во всплывающей подсказке.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

from . import content as c
from .render_docx import file_name, summary_sections

CSS = """
body{font-family:-apple-system,Segoe UI,Arial,sans-serif;margin:24px;color:#1d1d1f;font-size:14px}
h1{font-size:22px}h2{font-size:18px;margin-top:36px;border-bottom:2px solid #333;padding-bottom:4px}
table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border:1px solid #888;padding:4px 6px;vertical-align:top}
th{background:#eee;text-align:left}small{display:block;color:#666;font-size:11px;margin-top:2px}
.head{background:#f6f6f6;padding:6px 8px;border-left:4px solid #333}.note{font-size:13px;margin:3px 0}
.banner{background:#fffbe6;border:1px solid #e0c060;padding:6px 10px;font-size:12px}
.blocked{background:#fde8e8}.warn{color:#a00}nav a{margin-right:12px}
@media print{h2{page-break-before:always}nav,.banner{display:none}}
"""


def anchor(card_id: str) -> str:
    """Якорь HTML из номера карты: «ОК-ТК-100» → «ОК-ТК-100» (кириллица в id допустима)."""
    return card_id


def cell(value: c.Cell, link: str | None = None) -> str:
    """Ячейка HTML: значение, при необходимости ссылка, источник мелким шрифтом."""
    text, source = value
    body = escape(text or "").replace("\n", "<br>")
    if link:
        body = f'<a href="#{escape(link)}">{body}</a>'
    title = f' title="{escape(source)}"' if source else ""
    small = f"<small>{escape(source)}</small>" if source else ""
    return f"<td{title}>{body}{small}</td>"


def table(
    header: list[str], rows: list[list[c.Cell]], links: dict[int, int] | None = None, classes: list[str] | None = None
) -> str:
    """Таблица HTML; в столбцах из `links` номер карты становится ссылкой на якорь."""
    out = ["<table><tr>" + "".join(f"<th>{escape(h)}</th>" for h in header) + "</tr>"]
    for index, row in enumerate(rows):
        css = f' class="{classes[index]}"' if classes and classes[index] else ""
        cells = []
        for col, value in enumerate(row):
            target = None
            if links and col in links:
                target = value[0].split(" ")[0] if value[0].startswith("ОК") else None
            cells.append(cell(value, target))
        out.append(f"<tr{css}>" + "".join(cells) + "</tr>")
    return "\n".join(out) + "</table>"


def notes(lines: list[str]) -> str:
    """Абзацы пояснений под таблицей."""
    return "".join(f'<p class="note">{escape(line)}</p>' for line in lines)


def header(labels: list[str], values: list[str]) -> str:
    """Шапка карты: «поле значение» через разделитель."""
    return (
        '<p class="head">'
        + " &nbsp;·&nbsp; ".join(
            f"<b>{escape(label)}</b> {escape(value)}" for label, value in zip(labels, values, strict=False)
        )
        + "</p>"
    )


def build(d: c.DocInput) -> str:
    """HTML всего комплекта."""
    manifest = d.manifest
    sha = (manifest.get("code_sha256") or "")[:12]
    banner = (
        f'<p class="banner">Прогон {escape(d.run_dir.name)} · хэш кода {escape(sha)} · '
        f"момент прогноза {escape(d.as_of.isoformat())}. Значения — из выданных файлов; "
        f"источник под каждым числом.</p>"
    )
    nav = ['<a href="#МК">МК</a>'] + [
        f'<a href="#{anchor(k.card_id)}">{escape(k.card_id)}</a>' for k in d.cards + d.blocked
    ]
    if d.inspection:
        nav.append(f'<a href="#{anchor(d.inspection.card_id)}">{escape(d.inspection.card_id)}</a>')
    nav += ['<a href="#A07_02">Прогноз A07_02</a>', '<a href="#Вопросы">Вопросы</a>', '<a href="#Сводка">Сводка</a>']
    parts = [
        f"<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>Комплект ТД · {escape(d.part)}</title><style>{CSS}</style></head><body>",
        f"<h1>Комплект технологической документации · {escape(d.part)}</h1>",
        banner,
        "<nav>" + "".join(nav) + "</nav>",
    ]

    mk_rows = c.mk_rows(d)
    classes = ["blocked" if op.status == "blocked" else "" for op in d.route.ops]
    parts += [
        '<h2 id="МК">Маршрутная карта МК</h2>',
        header(["Деталь", "Материал", "Заготовка", "Партия"], c.mk_header(d)),
        table(
            [
                "№ оп.",
                "Операция и код A05",
                "Рабочее место",
                "Оборудование ID",
                "Тпз на партию, мин",
                "Тшт, мин",
                "Связанная карта",
            ],
            mk_rows,
            links={6: 6},
            classes=classes,
        ),
        notes(c.mk_notes(d)),
    ]

    if scheme := d.scheme_links.get("OP15"):
        seq, filename = scheme
        parts.append(
            f'<p class="note">Операция {escape(seq)} · <a href="{escape(filename)}">Схема перемещения (PDF)</a></p>'
        )

    for card in d.cards + d.blocked:
        docx_name = file_name(card.card_id, card.op_code, card.status == "blocked")
        sketch_link = f' · <a href="{escape(card.ke_ref)}">Карта эскизов PDF</a>' if card.ke_ref else ""
        parts += [
            f'<h2 id="{anchor(card.card_id)}">Операционная карта {escape(card.card_id)}'
            f"{' — ЗАБЛОКИРОВАНО' if card.status == 'blocked' else ''}</h2>",
            header(["Деталь", "№ операции", "Станок", "Установ и базы"], c.ok_header(d, card)),
            table(
                [
                    "№ пер.",
                    "Содержание перехода",
                    "Оснастка и инструмент",
                    "Режимы n / F / ap",
                    "Требование и контроль",
                ],
                c.ok_rows(card),
            ),
            notes(c.ok_notes(card)),
            f'<p class="note">Файл: <a href="{escape(docx_name)}">{escape(docx_name)}</a>{sketch_link} · '
            f'<a href="#МК">к МК</a></p>',
        ]

    if d.inspection:
        card = d.inspection
        docx_name = file_name(card.card_id, card.op_code)
        scheme = d.scheme_links.get("OP80")
        sketch_link = f' · <a href="{escape(scheme[1])}">Эскиз технического контроля (PDF)</a>' if scheme else ""
        flagged = [
            "warn" if line.result == "Подлежит измерению" and line.instrument_ok is not True else ""
            for line in card.lines
        ]
        blocked = " — ЗАБЛОКИРОВАНО" if card.status == "blocked" else ""
        parts += [
            f'<h2 id="{anchor(card.card_id)}">Операционная карта технического контроля '
            f"{escape(card.card_id)}{blocked}</h2>",
            header(["Деталь", "№ операции", "Рабочее место"], c.tk_header(d, card)),
            table(
                ["№ пер.", "Элемент и параметр", "Критерий годности", "Метод и средство", "Результат / заключение"],
                c.tk_rows(card),
                classes=flagged,
            ),
            notes(c.tk_notes(d, card)),
            f'<p class="note">Файл: <a href="{escape(docx_name)}">{escape(docx_name)}</a>{sketch_link} · '
            f'<a href="#МК">к МК</a></p>',
        ]

    forecast_rows = list(c.a07_02_rows(d).values())
    parts += [
        '<h2 id="A07_02">Сводка прогноза отказов (A07_02)</h2>',
        header(["Деталь", "Модель и версия", "Время расчёта"], c.a07_02_header(d)),
        table(
            ["Станок ID", "Горизонт, ч", "Риск 0–1 / уровень", "Возможные признаки риска", "Влияние на рекомендацию"],
            forecast_rows,
        ),
        notes(c.a07_02_notes(d)),
    ]

    question_rows = c.question_rows(d)
    parts.append('<h2 id="Вопросы">Вопросы технологу</h2>')
    parts.append(
        table(["№", "Агент", "Важность", "Вопрос", "Операции", "Что уточнить", "Принято по умолчанию"], question_rows)
        if question_rows
        else "<p><b>Вопросов нет.</b></p>"
    )

    parts.append('<h2 id="Сводка">Сводка исходных данных</h2>')
    for title, head, rows in summary_sections(d):
        parts.append(f"<h3>{escape(title)}</h3>")
        parts.append(table(head, rows) if rows else "<p>нет данных</p>")
    parts.append("</body></html>")
    return "\n".join(parts)


def write(d: c.DocInput, out: Path) -> Path:
    """Пишет Комплект_ТД.html в папку out."""
    path = out / "Комплект_ТД.html"
    path.write_text(build(d), encoding="utf-8")
    return path
