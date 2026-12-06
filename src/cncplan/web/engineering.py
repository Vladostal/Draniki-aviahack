"""Инженерные данные прогона для веб-интерфейса: всё, что нужно технологу, из файлов прогона без пересчёта.

engineering(run_dir) → ответ GET /api/runs/<id>/engineering (интерфейс Engineering в frontend/src/types.ts):
задание, геометрия с элементами, требования A02 с покрытием, операции маршрута A3 вместе с картами A4
(переходы, режимы, источники чисел), матрица выполнимости, ОК технического контроля, правила A04,
паспорта станков, оснастка, режимы и сведения о модели A6.

telemetry(run_dir) → ответ GET /api/runs/<id>/telemetry (интерфейс Telemetry): показания A08 и события A09
не позже момента прогноза (правило U08: данные после момента прогноза не показываем).

Читаются только файлы прогона: конверты агентов 0x_*.json, manifest.json и входные справочники
(изменённая копия inputs/<имя> при перезапуске, иначе снимок inputs/original/…, иначе исходный файл).
Отсутствующий или недописанный файл не роняет ответ: его часть возвращается как None или [].
Производные величины режима (vc, подача на оборот) считаются здесь и помечены словом «расчёт».
"""

import csv
import math
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from cncplan.io.kit_loader import read_table

from .summary import payload, read_json

# Названия входов для источника числа: задание и STEP по-русски, справочники — их кодом (A02, A06_02…).
TABLE_LABELS = {"order": "Задание", "step": "STEP"}
# Код справочника в имени файла: «!A06_02_Режимы.csv» → A06_02.
TABLE_CODE = re.compile(r"A\d\d(?:_\d\d)?")
# Ошибки разбора данных чужой формы: часть ответа заменяется пустой.
SHAPE_ERRORS = (AttributeError, KeyError, TypeError, ValueError, OSError)
# Поля кандидата на станок — те же, что в summary.route_summary.
CANDIDATE_KEYS = ("machine", "verdict", "reason_code", "risk", "level", "detail")
AXES = ("x", "y", "z")


def guarded(build: Callable[[], Any], default: Any) -> Any:
    """Результат build() или default, если данные прогона другой формы."""
    try:
        return build()
    except SHAPE_ERRORS:
        return default


def number(value: object) -> int | float | None:
    """Число из ячейки CSV или JSON; пустое и нечисловое — None. Целые остаются целыми."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
    else:
        try:
            result = float(str(value).strip().replace(",", "."))
        except ValueError:
            return None
    if not math.isfinite(result):
        return None
    return int(result) if result.is_integer() else result


def text(value: object) -> str | None:
    """Непустая строка или None."""
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def split_list(value: object) -> list[str]:
    """Список из ячейки CSV с разделителем «|» (U06) или из JSON-списка."""
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    return [item.strip() for item in str(value or "").split("|") if item.strip()]


def ru(value: float, digits: int) -> str:
    """Число с десятичной запятой без лишних нулей."""
    return f"{value:.{digits}f}".rstrip("0").rstrip(".").replace(".", ",")


class RunInputs:
    """Входные файлы прогона и имена справочников для источников чисел."""

    def __init__(self, run_dir: Path) -> None:
        """run_dir — папка прогона с manifest.json."""
        self.run_dir = run_dir
        self.manifest = read_json(run_dir / "manifest.json", {}) or {}
        if not isinstance(self.manifest, dict):
            self.manifest = {}
        self.files: dict[str, Path] = {}
        # Имя файла → код входа: по нему источник числа получает название справочника.
        self.names: dict[str, str] = {}
        sources = self.manifest.get("source_inputs")
        snapshots = self.manifest.get("input_snapshots")
        snapshots = snapshots if isinstance(snapshots, dict) else {}
        for key, ref in (sources if isinstance(sources, dict) else {}).items():
            original = Path(str((ref or {}).get("file") or "")) if isinstance(ref, dict) else Path("")
            snapshot = snapshots.get(key)
            candidates = []
            if original.name:
                self.names[original.name] = key
                # Перезапуск кладёт изменённую копию справочника в inputs/<имя>.
                candidates.append(run_dir / "inputs" / original.name)
            if isinstance(snapshot, str) and snapshot:
                self.names[Path(snapshot).name] = key
                candidates.append(run_dir / snapshot)
            if original.name:
                candidates.append(original)
            found = next((path for path in candidates if guarded(path.is_file, False)), None)
            if found is not None:
                self.files[key] = found

    def table_label(self, file: str) -> str:
        """Название справочника по имени файла: код входа, иначе код A.. из имени, иначе имя без расширения."""
        key = self.names.get(file)
        if key:
            return TABLE_LABELS.get(key, key)
        code = TABLE_CODE.search(file)
        return code.group(0) if code else Path(file).stem

    def source(self, ref: object) -> dict | None:
        """SourceRef интерфейса: справочник, имя файла, строка и столбец (без абсолютных путей)."""
        if not isinstance(ref, dict):
            return None
        name = Path(str(ref.get("file") or "")).name
        return {
            "table": self.table_label(name),
            "file": name,
            "row": text(ref.get("row_key")),
            "column": text(ref.get("column")),
        }

    def sources(self, refs: object) -> list[dict]:
        """Список SourceRef без пустых и повторов."""
        result = []
        for ref in refs if isinstance(refs, list) else []:
            item = self.source(ref)
            if item is not None and item not in result:
                result.append(item)
        return result

    def quantity(self, value: object) -> dict | None:
        """Quantity интерфейса: значение, единица, правило получения, источники."""
        if not isinstance(value, dict):
            return None
        return {
            "value": number(value.get("value")),
            "unit": str(value.get("unit") or ""),
            "derivation": str(value.get("derivation") or ""),
            "sources": self.sources(value.get("sources")),
        }

    def rows(self, key: str) -> list[dict[str, str]]:
        """Строки справочника прогона (CSV по U06); нет файла или он не читается — []."""
        path = self.files.get(key)
        if path is None:
            return []
        try:
            if path.resolve().is_relative_to(self.run_dir.resolve()):
                # Снимок внутри папки прогона уже принят раннером: читаем как есть.
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    return list(csv.DictReader(stream))
            return read_table(path)[1]
        except (OSError, ValueError):
            return []

    def file_name(self, key: str) -> str:
        """Имя файла входа или пустая строка."""
        path = self.files.get(key)
        return path.name if path else ""

    def row_source(self, key: str, row: str, column: str | None) -> dict:
        """Источник: строка и столбец справочника прогона."""
        return {"table": TABLE_LABELS.get(key, key), "file": self.file_name(key), "row": row, "column": column}


def rules_of(line: object) -> list[str]:
    """Правила A04 из строки карты «Применённые правила A04: N01, N03»."""
    if not isinstance(line, str) or not line.strip():
        return []
    tail = line.split(":", 1)[1] if ":" in line else line
    return [item for item in re.split(r"[,;\s]+", tail) if item]


def unique(items: list[str]) -> list[str]:
    """Список без повторов в порядке появления."""
    return list(dict.fromkeys(items))


def geometry_part(geometry: dict | None, route_ops: list[dict]) -> dict | None:
    """Геометрия детали: габарит, базы, элементы со связями A02 и операциями маршрута."""
    if geometry is None:
        return None
    links = {link.get("fid"): link for link in geometry.get("links") or [] if isinstance(link, dict)}
    features = []
    for feature in geometry.get("features") or []:
        fid = feature.get("fid")
        link = links.get(fid) or {}
        features.append(
            {
                "fid": fid,
                "kind": feature.get("kind"),
                "dims": {key: number(value) for key, value in (feature.get("dims") or {}).items()},
                "position": {axis: number((feature.get("position") or {}).get(axis)) for axis in AXES},
                "access_dirs": list(feature.get("access_dirs") or []),
                "element_id": link.get("element_id"),
                "requirement_ids": list(link.get("requirement_ids") or []),
                "method": link.get("method"),
                "residual_mm": number(link.get("residual_mm")),
                "ops": [op.get("seq") for op in route_ops if fid in (op.get("features") or [])],
            }
        )
    datum = geometry.get("datum")
    bbox = geometry.get("bbox") or {}
    return {
        "units": geometry.get("units") or "mm",
        "bbox": {axis: number(bbox.get(axis)) for axis in AXES},
        "volume_mm3": number(geometry.get("volume_mm3")),
        "datum": {
            "A": datum.get("A"),
            "B": datum.get("B"),
            "C": datum.get("C"),
            "method": datum.get("method"),
            "translation": [number(value) for value in datum.get("translation") or []],
        }
        if isinstance(datum, dict)
        else None,
        "features": features,
        "unmatched_features": [str(item) for item in geometry.get("unmatched_features") or []],
        "unmatched_requirements": [str(item) for item in geometry.get("unmatched_requirements") or []],
    }


def requirements_part(
    inputs: RunInputs, geometry: dict | None, route_ops: list[dict], process: dict | None
) -> list[dict]:
    """Строки A02 прогона: что требуется, каким элементом STEP, какими операциями и где закрыто."""
    by_element: dict[str, str] = {}
    by_requirement: dict[str, str] = {}
    for link in (geometry or {}).get("links") or []:
        if link.get("element_id"):
            by_element.setdefault(link["element_id"], link.get("fid"))
        for requirement in link.get("requirement_ids") or []:
            by_requirement.setdefault(requirement, link.get("fid"))
    coverage = (process or {}).get("coverage") or {}
    result = []
    for row in inputs.rows("A02"):
        rid = (row.get("requirement_id") or "").strip()
        if not rid:
            continue
        element = (row.get("element_id") or "").strip()
        result.append(
            {
                "requirement_id": rid,
                "element_id": element,
                "feature_type": row.get("feature_type") or "",
                "locator": row.get("locator") or "",
                "x_mm": number(row.get("x_mm")),
                "y_mm": number(row.get("y_mm")),
                "z_mm": number(row.get("z_mm")),
                "parameter": row.get("parameter") or "",
                "nominal": row.get("nominal_or_limit") or "",
                "lower": row.get("lower_deviation") or "",
                "upper": row.get("upper_deviation") or "",
                "unit": row.get("unit") or "",
                "bases": split_list(row.get("reference_bases")),
                "measurement_id": row.get("measurement_id") or "",
                "note": row.get("note") or "",
                "fid": by_requirement.get(rid) or by_element.get(element),
                "ops": [op.get("seq") for op in route_ops if rid in (op.get("requirement_ids") or [])],
                "coverage": [str(item) for item in coverage.get(rid) or []],
            }
        )
    return result


def range_pair(row: dict | None, low: str, high: str) -> list | None:
    """Диапазон [мин, макс] из строки A06_02 или None."""
    if not row:
        return None
    lower, upper = number(row.get(low)), number(row.get(high))
    return [lower, upper] if lower is not None and upper is not None else None


def derived_part(inputs: RunInputs, mode: dict, tool_id: str | None, tools: dict[str, dict]) -> dict:
    """Производные величины режима: vc = π·D·n/1000 и подача на оборот f = F/n (расчёт, не из справочника)."""
    n, feed = mode.get("n") or {}, mode.get("F") or {}
    n_value, feed_value = number(n.get("value")), number(feed.get("value"))
    diameter = number((tools.get(tool_id or "") or {}).get("diameter_mm"))
    vc = f_rev = None
    if n_value and diameter:
        value = round(math.pi * diameter * n_value / 1000, 1)
        vc = {
            "value": value,
            "unit": "м/мин",
            "derivation": f"расчёт: vc = π·D·n/1000 = π·{ru(diameter, 3)}·{ru(n_value, 1)}/1000 = {ru(value, 1)} м/мин "
            f"(D — диаметр {tool_id} по A06_01)",
            "sources": [inputs.row_source("A06_01", tool_id, "diameter_mm"), *inputs.sources(n.get("sources"))],
        }
    if n_value and feed_value is not None:
        value = round(feed_value / n_value, 3)
        f_rev = {
            "value": value,
            "unit": "мм/об",
            "derivation": f"расчёт: f = F/n = {ru(feed_value, 1)}/{ru(n_value, 1)} = {ru(value, 3)} мм/об",
            "sources": unique_sources([*inputs.sources(feed.get("sources")), *inputs.sources(n.get("sources"))]),
        }
    return {"vc": vc, "f_rev": f_rev}


def unique_sources(items: list[dict]) -> list[dict]:
    """Источники без повторов в порядке появления."""
    result = []
    for item in items:
        if item not in result:
            result.append(item)
    return result


def mode_part(
    inputs: RunInputs,
    mode: object,
    tool_id: str | None,
    machine: dict | None,
    mode_rows: dict[str, dict],
    tools: dict[str, dict],
) -> dict | None:
    """Режим перехода: выбранные n, F, ap, диапазон строки A06_02, предел станка A05_01 и производные."""
    if not isinstance(mode, dict):
        return None
    resource = mode.get("cutting_resource_id")
    row = mode_rows.get(resource or "")
    return {
        "cutting_resource_id": resource or "",
        "policy": mode.get("policy"),
        "n": inputs.quantity(mode.get("n")),
        "F": inputs.quantity(mode.get("F")),
        "ap": inputs.quantity(mode.get("ap")),
        "passes": number(mode.get("passes")),
        "range": {
            "n": range_pair(row, "n_min_rpm", "n_max_rpm"),
            "F": range_pair(row, "feed_min_mm_min", "feed_max_mm_min"),
            "ap": range_pair(row, "ap_min_mm", "ap_max_mm"),
            "n_limit": number((machine or {}).get("max_spindle_rpm")),
            "F_limit": number((machine or {}).get("max_feed_mm_min")),
        },
        "derived": guarded(lambda: derived_part(inputs, mode, tool_id, tools), {"vc": None, "f_rev": None}),
    }


def transition_part(
    inputs: RunInputs, transition: dict, machine: dict | None, mode_rows: dict[str, dict], tools: dict[str, dict]
) -> dict:
    """Переход операционной карты с режимом и источниками."""
    tool_id = transition.get("tool_id")
    return {
        "tr_no": str(transition.get("tr_no") or ""),
        "tid": str(transition.get("tid") or ""),
        "text": transition.get("text") or "",
        "tool_id": tool_id,
        "holder_id": transition.get("holder_id"),
        "fixture_ids": list(transition.get("fixture_ids") or []),
        "mode": mode_part(inputs, transition.get("mode"), tool_id, machine, mode_rows, tools),
        "mode_note": transition.get("mode_note"),
        "compat_line": transition.get("compat_line"),
        "requirement_refs": [str(item) for item in transition.get("requirement_refs") or []],
        "control_text": transition.get("control_text"),
        "sources": inputs.sources(transition.get("sources")),
    }


def route_quantity(inputs: RunInputs, value: object, op: dict) -> dict | None:
    """Норма времени операции без карты A4: число маршрута с источниками операции."""
    if number(value) is None:
        return None
    return {"value": number(value), "unit": "мин", "derivation": "", "sources": inputs.sources(op.get("sources"))}


def ops_part(
    inputs: RunInputs,
    route: dict | None,
    process: dict | None,
    machines: dict[str, dict],
    mode_rows: dict[str, dict],
    tools: dict[str, dict],
) -> list[dict]:
    """Операции маршрута A3 по порядку, слитые с картами A4 по номеру позиции."""
    cards = {card.get("seq"): card for card in (process or {}).get("op_cards") or [] if isinstance(card, dict)}
    inspection = (process or {}).get("inspection_card")
    inspection = inspection if isinstance(inspection, dict) else {}
    result = []
    for op in (route or {}).get("ops") or []:
        seq = op.get("seq")
        card = cards.get(seq) or (inspection if inspection.get("seq") == seq else {})
        decision = op.get("decision") or {}
        machine = machines.get(op.get("machine_id") or "")
        result.append(
            {
                "key": op.get("key") or op.get("op_code") or f"seq-{seq}",
                "seq": seq,
                "op_code": op.get("op_code"),
                "name": op.get("name") or "",
                "machine_id": op.get("machine_id"),
                "workplace": op.get("workplace") or card.get("workplace"),
                "status": op.get("status"),
                "setup_id": op.get("setup_id"),
                "features": list(op.get("features") or []),
                "requirement_ids": list(op.get("requirement_ids") or []),
                "t_pz": inputs.quantity(card.get("t_pz")) or route_quantity(inputs, op.get("t_pz"), op),
                "t_sht": inputs.quantity(card.get("t_sht")) or route_quantity(inputs, op.get("t_sht"), op),
                "t_batch": number(op.get("t_batch")),
                "card_id": card.get("card_id"),
                "setup_text": card.get("setup_text"),
                "op_control": card.get("op_control"),
                "risk_note": card.get("risk_note"),
                "feasibility_text": card.get("feasibility_text"),
                "block_reason": card.get("block_reason"),
                "reason_code": op.get("reason_code"),
                "rules": unique(
                    [*rules_of(card.get("rules_line")), *[str(rule) for rule in decision.get("rule_ids") or []]]
                ),
                "risk_effect": decision.get("risk_effect"),
                "candidates": [
                    {key: candidate.get(key) for key in CANDIDATE_KEYS} for candidate in op.get("candidates") or []
                ],
                "transitions": [
                    transition_part(inputs, transition, machine, mode_rows, tools)
                    for transition in card.get("transitions") or []
                    if isinstance(transition, dict)
                ],
                "sources": inputs.sources(op.get("sources")),
            }
        )
    return result


def feasibility_part(process: dict | None) -> list[dict]:
    """Матрица выполнимости «операция × станок» с проверками."""
    result = []
    for cell in (process or {}).get("feasibility_table") or []:
        result.append(
            {
                "seq": cell.get("seq"),
                "op_code": cell.get("op_code"),
                "machine_id": cell.get("machine_id"),
                "chosen": bool(cell.get("chosen")),
                "verdict": cell.get("verdict") or "",
                "reason_codes": [str(code) for code in cell.get("reason_codes") or []],
                "checks": [
                    {
                        "check": check.get("check") or "",
                        "ok": bool(check.get("ok")),
                        "reason_code": check.get("reason_code"),
                        "text": check.get("text") or "",
                        "elements": list(check.get("elements") or []),
                        "fids": list(check.get("fids") or []),
                    }
                    for check in cell.get("checks") or []
                    if isinstance(check, dict)
                ],
            }
        )
    return result


def inspection_part(inputs: RunInputs, process: dict | None) -> dict | None:
    """ОК технического контроля: строки с допуском, методом, прибором и его пригодностью."""
    card = (process or {}).get("inspection_card")
    if not isinstance(card, dict):
        return None
    lines = []
    for line in card.get("lines") or []:
        ok = line.get("instrument_ok")
        lines.append(
            {
                "line_no": str(line.get("line_no") or ""),
                "requirement_id": line.get("requirement_id") or "",
                "element_id": line.get("element_id"),
                "element_label": line.get("element_label"),
                "parameter": line.get("parameter") or "",
                "lower": number(line.get("lower")),
                "upper": number(line.get("upper")),
                "unit": line.get("unit") or "",
                "criterion_text": line.get("criterion_text") or "",
                "method": line.get("method") or "",
                "instrument_id": line.get("instrument_id"),
                "instrument_ok": ok if isinstance(ok, bool) else None,
                "instrument_note": line.get("instrument_note") or "",
                "result": line.get("result") or "",
                "sources": inputs.sources(line.get("sources")),
            }
        )
    return {
        "card_id": card.get("card_id") or "",
        "seq": card.get("seq") or "",
        "op_code": card.get("op_code"),
        "machine": card.get("machine"),
        "setup_text": card.get("setup_text"),
        "lines": lines,
        "t_pz": inputs.quantity(card.get("t_pz")),
        "t_sht": inputs.quantity(card.get("t_sht")),
        "rules": rules_of(card.get("rules_line")),
    }


def rules_part(norms: dict | None, ops: list[dict]) -> list[dict]:
    """Правила A04 с выдержкой и позициями маршрута, где они применены."""
    result = []
    for rule in (norms or {}).get("rules") or []:
        rule_id = rule.get("rule_id")
        result.append(
            {
                "rule_id": rule_id,
                "text_excerpt": rule.get("text_excerpt") or "",
                "applies_to": [str(item) for item in rule.get("applies_to") or []],
                "status": rule.get("status") or "",
                "reason": rule.get("reason"),
                "check_id": rule.get("check_id"),
                "ops": [op["seq"] for op in ops if rule_id in op["rules"]],
            }
        )
    return result


def machines_part(rows: list[dict[str, str]]) -> list[dict]:
    """Паспорта станков: все строки A05_01 прогона."""
    return [
        {
            "id": row.get("machine_id"),
            "model": text(row.get("model")),
            "equipment_type": text(row.get("equipment_type")),
            "cnc_type": text(row.get("cnc_type")),
            "available": (row.get("available") or "").strip().casefold() == "yes",
            "operation_ids": split_list(row.get("operation_ids")),
            "capacity": {axis: number(row.get(f"capacity_{axis}_mm")) for axis in AXES},
            "tool_slots": number(row.get("tool_slots")),
            "max_spindle_rpm": number(row.get("max_spindle_rpm")),
            "max_feed_mm_min": number(row.get("max_feed_mm_min")),
            "positioning_limit_mm": number(row.get("positioning_limit_mm")),
            "constraints": text(row.get("constraints")),
        }
        for row in rows
        if (row.get("machine_id") or "").strip()
    ]


def tooling_part(rows: list[dict[str, str]]) -> list[dict]:
    """Оснастка A06_01: инструмент, державки, приспособления, средства измерений."""
    return [
        {
            "id": row.get("resource_id"),
            "category": text(row.get("category")),
            "description": text(row.get("description")),
            "diameter_mm": number(row.get("diameter_mm")),
            "work_length_mm": number(row.get("work_length_mm")),
            "machine_ids": split_list(row.get("machine_ids")),
            "note": text(row.get("note")),
        }
        for row in rows
        if (row.get("resource_id") or "").strip()
    ]


def modes_part(rows: list[dict[str, str]]) -> list[dict]:
    """Режимы A06_02."""
    return [
        {
            "id": row.get("cutting_resource_id"),
            "material": text(row.get("material")),
            "tool_id": text(row.get("tool_id")),
            "machine_ids": split_list(row.get("machine_ids")),
            "n_min": number(row.get("n_min_rpm")),
            "n_max": number(row.get("n_max_rpm")),
            "feed_min": number(row.get("feed_min_mm_min")),
            "feed_max": number(row.get("feed_max_mm_min")),
            "ap_min": number(row.get("ap_min_mm")),
            "ap_max": number(row.get("ap_max_mm")),
            "note": text(row.get("note")),
        }
        for row in rows
        if (row.get("cutting_resource_id") or "").strip()
    ]


def scalars(values: object) -> dict:
    """Только скалярные значения словаря (числа, строки, None)."""
    if not isinstance(values, dict):
        return {}
    return {
        key: value
        for key, value in values.items()
        if value is None or (isinstance(value, (int, float, str)) and not isinstance(value, bool))
    }


def forecast_part(forecast: dict | None) -> dict | None:
    """Модель A6: пороги уровней, метрики, сравнение с простыми правилами, качество данных."""
    if forecast is None:
        return None
    model = forecast.get("inference_model") or forecast.get("model") or {}
    levels = forecast.get("levels") or {}
    level = levels.get("inference_model") or levels.get("validation_model")
    quality = forecast.get("data_quality")

    def count(value: object) -> int | float:
        """Число записей: длина списка или словаря, иначе само число (пусто — 0)."""
        return len(value) if isinstance(value, (list, dict)) else (number(value) or 0)

    dropped = (quality or {}).get("dropped_after_as_of")
    return {
        "split": forecast.get("split"),
        "model": {
            "name": model.get("name"),
            "n_features": len(model.get("features") or []),
            "n_train": number(model.get("n_train")),
            "n_pos_train": number(model.get("n_pos_train")),
            "n_events_train": number(model.get("n_events_train")),
            "trained_on": model.get("trained_on"),
        },
        "thresholds": {"high": number(level.get("high")), "medium": number(level.get("medium"))}
        if isinstance(level, dict)
        else None,
        "levels_summary": levels.get("summary"),
        "metrics": scalars(forecast.get("metrics")),
        "baselines": {
            name: scalars(values)
            for name, values in (forecast.get("baselines") or {}).items()
            if isinstance(values, dict)
        },
        "data_quality": {
            "duplicates": count(quality.get("duplicates")),
            "dropped_after_as_of": {
                "a08_rows": number(dropped.get("a08_rows")) or 0,
                "a09_events": number(dropped.get("a09_events")) or 0,
            }
            if isinstance(dropped, dict)
            else None,
            "time_gaps": count(quality.get("time_gaps")),
            "operating_hours_resets": count(quality.get("operating_hours_resets")),
            "machines_without_forecast": [str(item) for item in quality.get("machines_without_forecast") or []],
        }
        if isinstance(quality, dict)
        else None,
        "assumptions": [str(item) for item in forecast.get("assumptions") or []],
    }


def order_part(run_dir: Path) -> dict | None:
    """Производственное задание из 00_kit.json."""
    kit = read_json(run_dir / "00_kit.json", {}) or {}
    order = kit.get("order") if isinstance(kit, dict) else None
    if not isinstance(order, dict):
        return None
    blank = order.get("blank")
    return {
        "part_id": order.get("part_id"),
        "material": order.get("material"),
        "blank": {axis: number(blank.get(axis)) for axis in AXES} if isinstance(blank, dict) else None,
        "batch_size": number(order.get("batch_size")),
        "as_of": order.get("as_of"),
    }


def engineering(run_dir: Path) -> dict:
    """Инженерные данные прогона для GET /api/runs/<id>/engineering."""
    inputs = RunInputs(run_dir)
    geometry = payload(run_dir, "02_geometry.json")
    route = payload(run_dir, "03_route.json")
    process = payload(run_dir, "04_process.json")
    route_ops = guarded(lambda: [op for op in route.get("ops") or [] if isinstance(op, dict)], [])
    machine_rows, tool_rows, mode_rows = inputs.rows("A05_01"), inputs.rows("A06_01"), inputs.rows("A06_02")
    machines = {row.get("machine_id"): row for row in machine_rows}
    tools = {row.get("resource_id"): row for row in tool_rows}
    modes = {row.get("cutting_resource_id"): row for row in mode_rows}
    ops = guarded(lambda: ops_part(inputs, route, process, machines, modes, tools), [])
    return {
        "order": guarded(lambda: order_part(run_dir), None),
        "code_sha256": inputs.manifest.get("code_sha256"),
        "geometry": guarded(lambda: geometry_part(geometry, route_ops), None),
        "requirements": guarded(lambda: requirements_part(inputs, geometry, route_ops, process), []),
        "ops": ops,
        "assumptions": guarded(lambda: [str(item) for item in process.get("assumptions") or []], []),
        "feasibility": guarded(lambda: feasibility_part(process), []),
        "inspection": guarded(lambda: inspection_part(inputs, process), None),
        "rules": guarded(lambda: rules_part(payload(run_dir, "01_norms.json"), ops), []),
        "machines": guarded(lambda: machines_part(machine_rows), []),
        "tooling": guarded(lambda: tooling_part(tool_rows), []),
        "modes": guarded(lambda: modes_part(mode_rows), []),
        "forecast": guarded(lambda: forecast_part(payload(run_dir, "06_forecast.json")), None),
    }


def moment(value: object) -> datetime | None:
    """Время ISO с часовым поясом или None."""
    try:
        parsed = datetime.fromisoformat(str(value or "").strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def telemetry(run_dir: Path, days: float | None = None) -> dict:
    """Показания A08 и события A09 по станкам не позже момента прогноза (U08).

    days — оставить только последние days суток до момента прогноза (None — всю историю).
    """
    inputs = RunInputs(run_dir)
    as_of_text = inputs.manifest.get("as_of") or (guarded(lambda: order_part(run_dir), None) or {}).get("as_of")
    as_of = moment(as_of_text)
    since = as_of - timedelta(days=days) if as_of is not None and days else None
    machines: dict[str, dict] = {}
    data_type = None

    def slot(machine_id: str) -> dict:
        """Показания и события станка (создаются при первом обращении)."""
        return machines.setdefault(machine_id, {"points": [], "events": []})

    points = []
    for row in inputs.rows("A08"):
        stamp, machine_id = moment(row.get("timestamp")), (row.get("machine_id") or "").strip()
        if (
            stamp is None
            or not machine_id
            or (as_of is not None and stamp > as_of)
            or (since is not None and stamp < since)
        ):
            continue
        data_type = data_type or text(row.get("data_type"))
        points.append(
            (
                stamp,
                machine_id,
                {
                    "t": row.get("timestamp"),
                    "state": row.get("state") or "",
                    "hours": number(row.get("operating_hours_h")),
                    "load": number(row.get("spindle_load_pct")),
                    "temp": number(row.get("spindle_temp_c")),
                    "vib": number(row.get("vibration_rms_mm_s")),
                    "warn": number(row.get("warning_count")),
                },
            )
        )
    for _, machine_id, point in sorted(points, key=lambda item: item[0]):
        slot(machine_id)["points"].append(point)

    events = []
    for row in inputs.rows("A09"):
        start, machine_id = moment(row.get("started_at")), (row.get("machine_id") or "").strip()
        if start is None or not machine_id or (as_of is not None and start > as_of):
            continue
        end = moment(row.get("ended_at"))
        # Конец события позже момента прогноза на этот момент ещё не известен.
        known_end = end is not None and (as_of is None or end <= as_of)
        if since is not None and (end if known_end else as_of) < since:
            continue
        data_type = data_type or text(row.get("data_type"))
        events.append(
            (
                start,
                machine_id,
                {
                    "id": row.get("event_id") or "",
                    "start": row.get("started_at"),
                    "end": row.get("ended_at") if known_end else None,
                    "type": row.get("event_type") or "",
                    "cause": text(row.get("cause_code")),
                },
            )
        )
    for _, machine_id, event in sorted(events, key=lambda item: item[0]):
        slot(machine_id)["events"].append(event)

    return {"as_of": as_of_text, "data_type": data_type, "machines": dict(sorted(machines.items()))}
