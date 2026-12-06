"""База SQLite прогона для помощника технолога: только то, что уже рассчитали агенты, без пересчёта.

Источники — файлы прогона: 00_kit.json, 01_norms.json, 02_geometry.json, 03_route.json, 04_process.json, 05_docs.json,
06_forecast.json, questions.json, manifest.json и снимки A02 и A05_01 из inputs/. База пишется рядом
с прогоном (assistant.sqlite) и пересобирается, если файлы прогона новее. Помощник читает её только
через sql.query (SELECT на соединении только для чтения), поэтому ничего в прогоне изменить не может.

Схема (SCHEMA) — единственное описание таблиц: её же видит модель в описании инструмента sql.
"""

import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from cncplan.io.kit_loader import order_cells, read_table

DB_NAME = "assistant.sqlite"
# Версия схемы: при изменении таблиц старые базы пересобираются.
SCHEMA_VERSION = 4

SCHEMA = {
    "run": "Прогон: run_id, part (деталь), material, blank (заготовка, мм), batch_size (партия, шт), as_of "
    "(момент прогноза), status (complete/blocked/…), readiness (ready/review_required/blocked), "
    "total_minutes (время на готовую партию, мин; NULL, если есть заблокированные операции — партия тогда "
    "не будет изготовлена), assigned_minutes (сумма времени назначенных операций, мин), base_run (базовый "
    "прогон перезапуска), changes (изменённые условия)",
    "operations": "Операции маршрута A3 по порядку: seq (номер позиции), op_code (код A05_02), name, machine_id, "
    "status (planned/conditional/blocked), reason_code, t_pz (мин на партию), t_sht (мин на деталь), "
    "t_batch (мин на партию всего), why (почему этот станок, текст A3), features (элементы STEP), "
    "requirement_ids (строки A02)",
    "candidates": "Станки-кандидаты операции: seq, op_code, machine_id, verdict (chosen/feasible/rejected), "
    "level (риск low/medium/high), risk (оценка 0–1), reason_code, detail (причина)",
    "transitions": "Переходы операционных карт A4: card_id (ОК-070), seq, op_code, machine_id, tr_no, transition_id, "
    "text (что сделать), tool_id, holder_id, fixtures, tooling (оснастка словами), "
    "cutting_resource_id (режим A06_02), n_rpm, n_how (как получено n), feed_mm_min, feed_how, "
    "ap_mm, passes, control_text (какие требования проверяются после перехода)",
    "requirements": "Требования A02: requirement_id, element_id, feature_type, locator, x_mm, y_mm, z_mm, parameter, "
    "nominal, lower_deviation, upper_deviation, unit, reference_bases, measurement_id, note",
    "inspection": "Строки ОК технического контроля: line_no, requirement_id, element_id, element_label, parameter, "
    "lower, upper, unit, criterion (предел годности словами), instrument_id, instrument_ok "
    "(1 — средство подходит, 0 — нет, NULL — не подтверждено), instrument_note, method, result",
    "features": "Элементы детали из STEP (A2): fid, kind (through_hole/pocket/step/…), element_id (обозначение "
    "в A02), dims (JSON размеров, мм), position (JSON координат, мм), access_dirs (стороны доступа)",
    "machines": "Оборудование A05_01: machine_id, model, equipment_type, available (yes/no), operation_ids, "
    "max_spindle_rpm, max_feed_mm_min, capacity (рабочая зона X×Y×Z, мм)",
    "forecast": "Прогноз отказа A6 на 24 ч: machine_id, risk (0–1), level (low/medium/high), status, as_of, "
    "horizon_end, factors (главные признаки словами)",
    "questions": "Вопросы технологу: qid, agent, severity (blocker/warn/info), text, what_to_clarify, "
    "default_assumed, affected_ops (номера позиций)",
    "documents": "Выпущенные документы: kind (МК, ОК, ОК ТК, A07_02, …), card_id, file_name, format",
    "rules": "Правила и нормы A04, отобранные A1: rule_id (N01…, U01…), text (выдержка из A04), applies_to "
    "(к чему относится), status (applicable/not_applicable/unencoded), reason (почему применено)",
    "formats": "Входные файлы комплекта и как они выглядят: code (step, A02, order, A05_01, A05_02, A05_03, A06_01, "
    "A06_02, A08, A09), title, required (1 — обязателен, 0 — по желанию, иначе стандартный), purpose "
    "(что в файле и зачем), columns (столбцы через «,», как в файле этого прогона), example (первые строки "
    "файла этого прогона в CSV), template (имя шаблона для скачивания)",
}

TABLES = {
    "run": "run_id TEXT, part TEXT, material TEXT, blank TEXT, batch_size INTEGER, as_of TEXT, status TEXT, "
    "readiness TEXT, total_minutes REAL, assigned_minutes REAL, base_run TEXT, changes TEXT",
    "operations": "seq TEXT, op_code TEXT, name TEXT, machine_id TEXT, status TEXT, reason_code TEXT, t_pz REAL, "
    "t_sht REAL, t_batch REAL, why TEXT, features TEXT, requirement_ids TEXT",
    "candidates": "seq TEXT, op_code TEXT, machine_id TEXT, verdict TEXT, level TEXT, risk REAL, reason_code TEXT, "
    "detail TEXT",
    "transitions": "card_id TEXT, seq TEXT, op_code TEXT, machine_id TEXT, tr_no TEXT, transition_id TEXT, text TEXT, "
    "tool_id TEXT, holder_id TEXT, fixtures TEXT, tooling TEXT, cutting_resource_id TEXT, n_rpm REAL, "
    "n_how TEXT, feed_mm_min REAL, feed_how TEXT, ap_mm REAL, passes INTEGER, control_text TEXT",
    "requirements": "requirement_id TEXT, element_id TEXT, feature_type TEXT, locator TEXT, x_mm TEXT, y_mm TEXT, "
    "z_mm TEXT, parameter TEXT, nominal TEXT, lower_deviation TEXT, upper_deviation TEXT, unit TEXT, "
    "reference_bases TEXT, measurement_id TEXT, note TEXT",
    "inspection": "line_no TEXT, requirement_id TEXT, element_id TEXT, element_label TEXT, parameter TEXT, lower REAL, "
    "upper REAL, unit TEXT, criterion TEXT, instrument_id TEXT, instrument_ok INTEGER, "
    "instrument_note TEXT, method TEXT, result TEXT",
    "features": "fid TEXT, kind TEXT, element_id TEXT, dims TEXT, position TEXT, access_dirs TEXT",
    "machines": "machine_id TEXT, model TEXT, equipment_type TEXT, available TEXT, operation_ids TEXT, "
    "max_spindle_rpm TEXT, max_feed_mm_min TEXT, capacity TEXT",
    "forecast": "machine_id TEXT, risk REAL, level TEXT, status TEXT, as_of TEXT, horizon_end TEXT, factors TEXT",
    "questions": "qid TEXT, agent TEXT, severity TEXT, text TEXT, what_to_clarify TEXT, default_assumed TEXT, "
    "affected_ops TEXT",
    "documents": "kind TEXT, card_id TEXT, file_name TEXT, format TEXT",
    "rules": "rule_id TEXT, text TEXT, applies_to TEXT, status TEXT, reason TEXT",
    "formats": "code TEXT, title TEXT, required INTEGER, purpose TEXT, columns TEXT, example TEXT, template TEXT",
}

# Входные файлы комплекта: заголовок и назначение (столбцы и примерные строки берутся из файлов прогона).
INPUT_FILES = {
    "step": (
        "3D-модель STEP",
        1,
        "Номинальная геометрия детали в мм (U01). Базы: A — плоскость z = 0, B — x = 0, "
        "C — y = 0. Если тел несколько, разбирается самое большое. По модели A2 находит элементы, по ней же "
        "строится 3D-вид на «Маршруте».",
    ),
    "A02": (
        "Требования A02 (CSV)",
        1,
        "Одна строка — одно требование к элементу: параметр, номинал, отклонения, "
        "координаты от баз, средство контроля. Пустое поле — параметра нет; поле с «макс» в имени — уже верхняя "
        "граница (U02).",
    ),
    "order": (
        "Производственное задание (CSV «Параметр,Значение» или Word)",
        1,
        "Деталь (обозначение до «·» как "
        "part_id в A02), материал (как в режимах A06_02), заготовка (три размера через ×, мм), партия, "
        "момент прогноза.",
    ),
    "A05_01": (
        "A05_01 Оборудование (CSV)",
        0,
        "Станки и рабочие места: тип, доступность yes/no, допустимые "
        "операции через «|», рабочая зона, пределы оборотов и подачи.",
    ),
    "A05_02": (
        "A05_02 Операции (CSV)",
        0,
        "Операции: допустимые станки и переходы через «|», контроль, "
        "средства измерения, Тпз на партию и Тшт на деталь, мин.",
    ),
    "A05_03": (
        "A05_03 Переходы (CSV)",
        0,
        "Переходы операций: действие, инструмент, оснастка, режим резания. "
        "Связывает операцию A05_02 с инструментом A06_01 и режимом A06_02.",
    ),
    "A06_01": (
        "A06_01 Оснастка (CSV)",
        0,
        "Инструмент, оснастка и средства измерения: категория, описание, диаметр и рабочая длина, допустимые станки.",
    ),
    "A06_02": (
        "A06_02 Режимы (CSV)",
        0,
        "Режимы резания для материала, инструмента и станков: диапазоны n, F "
        "и ap. Из них A4 выбирает значения для перехода.",
    ),
    "A08": (
        "A08 История показаний (CSV)",
        0,
        "Показания станков с шагом 3 ч: состояние, наработка, нагрузка "
        "и температура шпинделя, вибрация, предупреждения. По ним A6 считает риск отказа.",
    ),
    "A09": (
        "A09 Журнал событий (CSV)",
        0,
        "События станков: FAILURE, PLANNED_MAINT, OTHER_STOP с началом и концом. Метки отказа для обучения модели A6.",
    ),
}
# Примерных строк в столбце example.
EXAMPLE_ROWS = 2


def template_name(code: str, source: Path) -> str:
    """Имя шаблона входного файла: как у шаблонов окна загрузки (uploads.templates)."""
    if code == "A02":
        return "Пример_Требования_A02.csv"
    if code == "order":
        return "Пример_Задание.csv"
    return source.name.lstrip("!")


def read_json(path: Path, default: Any = None) -> Any:
    """JSON-файл прогона или default."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def payload(run_dir: Path, name: str) -> dict:
    """Payload конверта агента или пустой словарь."""
    envelope = read_json(run_dir / name, {}) or {}
    return envelope.get("payload") or {} if isinstance(envelope, dict) else {}


def value(item: object) -> float | None:
    """Значение режима {value, unit} или число."""
    if isinstance(item, dict):
        return item.get("value")
    return item


def snapshot(run_dir: Path, code: str) -> Path | None:
    """Снимок входного файла прогона (inputs/…) по коду из manifest.json."""
    manifest = read_json(run_dir / "manifest.json", {}) or {}
    relative = (manifest.get("input_snapshots") or {}).get(code)
    if relative and (run_dir / relative).is_file():
        return run_dir / relative
    original = ((manifest.get("source_inputs") or {}).get(code) or {}).get("file")
    return Path(original) if original and Path(original).is_file() else None


def rows(run_dir: Path) -> dict[str, list[tuple]]:
    """Строки всех таблиц из файлов прогона."""
    manifest = read_json(run_dir / "manifest.json", {}) or {}
    kit = read_json(run_dir / "00_kit.json", {}) or {}
    order = kit.get("order") or {}
    route = payload(run_dir, "03_route.json")
    process = payload(run_dir, "04_process.json")
    geometry = payload(run_dir, "02_geometry.json")
    forecast = payload(run_dir, "06_forecast.json")
    docs = payload(run_dir, "05_docs.json")
    blank = order.get("blank") or {}
    changes = "; ".join(
        f"{c.get('table')}.{c.get('key')}{'.' + c['field'] if c.get('field') else ''}"
        f"{'=' + str(c.get('value')) if c.get('op') == 'set' else ' удалена'}"
        for c in manifest.get("changes") or []
    )
    result: dict[str, list[tuple]] = {table: [] for table in TABLES}
    result["run"].append(
        (
            run_dir.name,
            order.get("part_id"),
            order.get("material"),
            "×".join(f"{blank[a]:g}" for a in ("x", "y", "z") if a in blank) or None,
            order.get("batch_size"),
            order.get("as_of"),
            manifest.get("status"),
            (manifest.get("readiness") or {}).get("status"),
            # Время партии — только если ни одна операция не заблокирована (как RoutePlan.full_batch_minutes)
            None
            if any(op.get("status") == "blocked" for op in route.get("ops") or [])
            else route.get("total_planned_minutes"),
            route.get("total_planned_minutes"),
            Path(str(manifest["reused_from"])).name if manifest.get("reused_from") else None,
            changes or None,
        )
    )
    for op in route.get("ops") or []:
        decision = op.get("decision") or {}
        result["operations"].append(
            (
                op.get("seq"),
                op.get("op_code"),
                op.get("name"),
                op.get("machine_id"),
                op.get("status"),
                op.get("reason_code"),
                op.get("t_pz"),
                op.get("t_sht"),
                op.get("t_batch"),
                decision.get("risk_effect"),
                "|".join(op.get("features") or []),
                "|".join(op.get("requirement_ids") or []),
            )
        )
        for c in op.get("candidates") or []:
            result["candidates"].append(
                (
                    op.get("seq"),
                    op.get("op_code"),
                    c.get("machine"),
                    c.get("verdict"),
                    c.get("level"),
                    c.get("risk"),
                    c.get("reason_code"),
                    c.get("detail"),
                )
            )
    for card in [*(process.get("op_cards") or []), *(process.get("blocked_cards") or [])]:
        for t in card.get("transitions") or []:
            mode = t.get("mode") or {}
            n, feed = mode.get("n") or {}, mode.get("F") or {}
            result["transitions"].append(
                (
                    card.get("card_id"),
                    card.get("seq"),
                    card.get("op_code"),
                    card.get("machine"),
                    t.get("tr_no"),
                    t.get("tid"),
                    t.get("text"),
                    t.get("tool_id"),
                    t.get("holder_id"),
                    "|".join(t.get("fixture_ids") or []),
                    t.get("tooling_text"),
                    mode.get("cutting_resource_id"),
                    value(n),
                    (n or {}).get("derivation") if isinstance(n, dict) else None,
                    value(feed),
                    (feed or {}).get("derivation") if isinstance(feed, dict) else None,
                    value(mode.get("ap")),
                    mode.get("passes"),
                    t.get("control_text"),
                )
            )
    for line in (process.get("inspection_card") or {}).get("lines") or []:
        ok = line.get("instrument_ok")
        result["inspection"].append(
            (
                line.get("line_no"),
                line.get("requirement_id"),
                line.get("element_id"),
                line.get("element_label"),
                line.get("parameter"),
                line.get("lower"),
                line.get("upper"),
                line.get("unit"),
                line.get("criterion_text"),
                line.get("instrument_id"),
                None if ok is None else int(bool(ok)),
                line.get("instrument_note"),
                line.get("method"),
                line.get("result"),
            )
        )
    linked = {link.get("fid"): link.get("element_id") for link in geometry.get("links") or []}
    for f in geometry.get("features") or []:
        result["features"].append(
            (
                f.get("fid"),
                f.get("kind"),
                linked.get(f.get("fid")),
                json.dumps(f.get("dims") or {}, ensure_ascii=False),
                json.dumps(f.get("position") or {}, ensure_ascii=False),
                "|".join(f.get("access_dirs") or []),
            )
        )
    if (path := snapshot(run_dir, "A02")) is not None:
        _, table = read_table(path)
        for r in table:
            result["requirements"].append(
                tuple(
                    r.get(column) or None
                    for column in (
                        "requirement_id",
                        "element_id",
                        "feature_type",
                        "locator",
                        "x_mm",
                        "y_mm",
                        "z_mm",
                        "parameter",
                        "nominal_or_limit",
                        "lower_deviation",
                        "upper_deviation",
                        "unit",
                        "reference_bases",
                        "measurement_id",
                        "note",
                    )
                )
            )
    if (path := snapshot(run_dir, "A05_01")) is not None:
        _, table = read_table(path)
        for r in table:
            capacity = "×".join(r.get(f"capacity_{a}_mm") or "?" for a in "xyz")
            result["machines"].append(
                (
                    r.get("machine_id"),
                    r.get("model"),
                    r.get("equipment_type"),
                    r.get("available"),
                    r.get("operation_ids"),
                    r.get("max_spindle_rpm") or None,
                    r.get("max_feed_mm_min") or None,
                    capacity,
                )
            )
    for f in forecast.get("forecasts") or []:
        factors = "; ".join(f"{x.get('label_ru')} = {x.get('value')}" for x in f.get("top_factors") or [])
        result["forecast"].append(
            (
                f.get("machine_id"),
                f.get("risk"),
                f.get("level"),
                f.get("status"),
                f.get("as_of"),
                f.get("horizon_end"),
                factors or None,
            )
        )
    for q in read_json(run_dir / "questions.json", []) or []:
        result["questions"].append(
            (
                q.get("qid"),
                q.get("origin_agent"),
                q.get("severity"),
                q.get("text"),
                q.get("what_to_clarify"),
                q.get("default_assumed"),
                "|".join(q.get("affected_ops") or []),
            )
        )
    norms = payload(run_dir, "01_norms.json")
    for group in ("rules", "not_applicable", "unencoded"):
        for r in norms.get(group) or []:
            applies = r.get("applies_to")
            result["rules"].append(
                (
                    r.get("rule_id"),
                    r.get("text_excerpt"),
                    "|".join(applies) if isinstance(applies, list) else applies,
                    r.get("status"),
                    r.get("reason"),
                )
            )
    for code, (title, required, purpose) in INPUT_FILES.items():
        columns, example, template = "", "", ""
        path = snapshot(run_dir, code)
        if code == "step":
            columns, template = "—", ""
        elif code == "order":
            columns = "Параметр,Значение"
            if path is not None:
                template = template_name(code, path)
                cells = list(order_cells(path).items())[:6]
                example = "\n".join(f"{label},{text}" for label, text in cells)
        elif path is not None:
            header, table = read_table(path)
            columns = ",".join(header)
            example = "\n".join([columns, *(",".join(r.get(c) or "" for c in header) for r in table[:EXAMPLE_ROWS])])
            template = template_name(code, path)
        result["formats"].append((code, title, required, purpose, columns or None, example or None, template or None))
    for d in docs.get("files") or []:
        name = Path(str(d.get("path") or "")).name
        result["documents"].append((d.get("kind"), d.get("card_id"), name, Path(name).suffix.lstrip(".").lower()))
    return result


def source_mtime(run_dir: Path) -> float:
    """Время последнего изменения файлов, из которых строится база."""
    names = (
        "manifest.json",
        "00_kit.json",
        "01_norms.json",
        "02_geometry.json",
        "03_route.json",
        "04_process.json",
        "05_docs.json",
        "06_forecast.json",
        "questions.json",
    )
    return max((run_dir / name).stat().st_mtime for name in names if (run_dir / name).is_file())


def build(run_dir: Path) -> Path:
    """База прогона: создаётся при первом обращении и пересобирается, если файлы прогона изменились."""
    path = run_dir / DB_NAME
    if path.is_file() and path.stat().st_mtime >= source_mtime(run_dir):
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            if conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
                return path
    data = rows(run_dir)
    # Своё временное имя у каждой сборки: два одновременных первых обращения к прогону
    # не пишут в один файл, а готовая база подменяется атомарно (последняя сборка побеждает).
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        conn = sqlite3.connect(temporary)
        try:
            for table, columns in TABLES.items():
                conn.execute(f"CREATE TABLE {table} ({columns})")
                width = len(columns.split(","))
                if data[table]:
                    conn.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * width)})", data[table])
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()
        finally:
            conn.close()
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return path
