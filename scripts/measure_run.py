"""Собирает метрики из сохранённых прогонов в JSON и CSV."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from statistics import mean
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml.etree import XMLSyntaxError

from cncplan.io.kit_loader import participant_path
from cncplan.llm.provider import API_PROVIDERS
from cncplan.orchestrator.runner import AGENT_NAMES, FILES

TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
OK_STATUSES = {"complete", "route_only", "process_only"}
FINISHED_EVENTS = {"output", "external", "cache_hit", "recomputed", "replan_limit"}


def json_optional(path: Path) -> dict | list:
    """Читает JSON прогона; отсутствующий файл — пустой словарь."""
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def load_config(path: Path | None) -> dict:
    """Читает необязательный JSON-объект настроек (эталон или экспертные оценки)."""
    if path is None:
        return {}
    data = json.loads(participant_path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Ожидается JSON-объект: {path}")
    return data


def fraction(passed: int, total: int) -> dict:
    """Доля прошедших проверок: число, всего и отношение (None при пустой выборке)."""
    return {"passed": passed, "total": total, "rate": passed / total if total else None}


def api_metrics(events: list[dict], review: bool | None = None) -> dict:
    """Сводка запросов LLM агента: принятые, отклонённые, кэш, время и токены."""
    calls = [
        event
        for event in events
        if event["kind"] == "llm" and event.get("api_requested", event.get("provider") in API_PROVIDERS)
    ]
    accepted = sum(event.get("status") == "ok" for event in calls)
    usage = [event["usage"] for event in calls if event.get("usage") is not None]
    tokens = {key: sum(item.get(key, 0) for item in usage) for key in TOKEN_KEYS}
    totals_known = len(usage) == len(calls)
    return {
        "calls": len(calls),
        "calls_with_usage": len(usage),
        "accepted": fraction(accepted, len(calls)),
        "fallback": fraction(sum(event.get("status") == "fallback" for event in calls), len(calls)),
        "fallback_reasons": dict(
            Counter(event.get("reason") or "unknown" for event in calls if event.get("status") == "fallback")
        ),
        "reused": sum(event["kind"] == "llm_cache_hit" for event in events),
        "stubs": sum(event["kind"] == "llm" and event.get("status") == "stub" for event in events),
        "durations_ms": [event["api_ms"] for event in calls if event.get("api_ms") is not None],
        "models": sorted({event.get("response_model") or event.get("model") or "unknown" for event in calls}),
        "tokens": tokens if totals_known else None,
        "tokens_total": sum(tokens.values()) if totals_known else None,
        "expert_review_pass": review,
    }


def errors(values: list[float]) -> dict:
    """Средняя и максимальная ошибка в миллиметрах по набору отклонений."""
    return {
        "samples": len(values),
        "mae_mm": sum(values) / len(values) if values else None,
        "max_mm": max(values, default=None),
    }


def geometry_quality(geometry: dict, reference: dict | None) -> dict:
    """Качество разбора A2: связи с требованиями и совпадение с эталоном геометрии."""
    features = {item["fid"]: item for item in geometry.get("features", [])}
    links = geometry.get("links", [])
    found = {item["element_id"]: item for item in links}
    result = {
        "detected_features": len(features),
        "linked_features": fraction(len({item["fid"] for item in links} & features.keys()), len(features)),
        "unmatched_requirements": len(geometry.get("unmatched_requirements", [])),
        "reported_residuals": errors(
            [abs(item["residual_mm"]) for item in links if item.get("residual_mm") is not None]
        ),
        "reference_detection": None,
        "reference_type_matches": None,
        "reference_requirement_links": None,
        "reference_access_matches": None,
        "reference_dims": None,
        "reference_positions": None,
    }
    if reference is None:
        return result
    expected = reference.get("elements", {})
    types, reqs, access, dims, coords = [], [], [], [], []
    dim_count = len(reference.get("bbox", {}))
    coord_count = 0
    for key, truth in expected.items():
        link = found.get(key, {})
        feature = features.get(link.get("fid"), {})
        if "kind" in truth:
            types.append(feature.get("kind") == truth["kind"])
        if "requirement_ids" in truth:
            reqs.append(bool(link) and set(link.get("requirement_ids", [])) == set(truth["requirement_ids"]))
        if "access_dirs" in truth:
            access.append(bool(feature) and set(feature.get("access_dirs", [])) == set(truth["access_dirs"]))
        dim_count += len(truth.get("dims", {}))
        coord_count += len(truth.get("position", {}))
        for field, out in (("dims", dims), ("position", coords)):
            actual = feature.get(field, {})
            out.extend(abs(actual[k] - v) for k, v in truth.get(field, {}).items() if k in actual)
    bbox = geometry.get("bbox", {})
    dims.extend(abs(bbox[k] - v) for k, v in reference.get("bbox", {}).items() if k in bbox)
    result.update(
        reference_detection=fraction(len(found.keys() & expected.keys()), len(expected)),
        reference_type_matches=fraction(sum(types), len(types)),
        reference_requirement_links=fraction(sum(reqs), len(reqs)),
        reference_access_matches=fraction(sum(access), len(access)),
        reference_dims=errors(dims) | {"expected_samples": dim_count},
        reference_positions=errors(coords) | {"expected_samples": coord_count},
    )
    return result


class PageLinks(HTMLParser):
    """Собирает якоря и ссылки HTML-страницы для проверки, что ссылки не битые."""

    def __init__(self):
        """Начинает с пустых наборов якорей и ссылок."""
        super().__init__()
        self.anchors = set()
        self.links = []

    def handle_starttag(self, tag, attrs):
        """Запоминает id тега и href ссылки."""
        values = dict(attrs)
        if values.get("id"):
            self.anchors.add(values["id"])
        if tag == "a" and values.get("href"):
            self.links.append(urlsplit(values["href"]))


def inside(root: Path, path: Path) -> Path | None:
    """Путь внутри папки прогона или None, если он выходит за её пределы."""
    target = (root / path).resolve()
    return target if target.is_relative_to(root) else None


def document_quality(root: Path, docs: dict, ops: list[dict], process: dict) -> dict:
    """Качество документов A5: целостность файлов, заполненность форм и совпадение с маршрутом."""
    files = docs.get("files", [])
    expected_kinds = {"МК", "ОК ТК", "A07_02", "Вопросы технологу", "Сводка исходных данных", "HTML-комплект"}
    kinds = {item["kind"] for item in files}
    op_map = {op["seq"]: op for op in ops}
    checked_cards = {
        card["card_id"]: card
        for card in (
            *process.get("op_cards", []),
            *process.get("blocked_cards", []),
            process.get("inspection_card") or {},
        )
        if card.get("card_id")
    }
    intact, fields, matches, links, readable = [], [], [], [], []
    for item in files:
        path = inside(root, Path(item["path"]))
        exists = bool(path and path.is_file())
        intact.append(exists and hashlib.sha256(path.read_bytes()).hexdigest() == item.get("sha256"))
        if not exists:
            readable.append(False)
            continue
        if path.suffix == ".html":
            page = PageLinks()
            page.feed(path.read_text(encoding="utf-8"))
            for href in page.links:
                target = inside(root, path.parent / unquote(href.path)) if href.path else None
                if not href.scheme and not href.netloc:
                    links.append(
                        unquote(href.fragment) in page.anchors if not href.path else bool(target and target.is_file())
                    )
            readable.append(bool(page.anchors))
        if path.suffix != ".docx":
            continue
        try:
            doc = Document(path)
        except (BadZipFile, PackageNotFoundError, ValueError, XMLSyntaxError):
            readable.append(False)
            continue
        readable.append(True)
        kind = item["kind"]
        if kind not in {"МК", "ОК", "ОК-заглушка", "ОК ТК", "A07_02"}:
            continue
        if not doc.tables:
            fields.append(False)
            continue
        for row in list(doc.tables[0].rows)[1:]:
            text = [cell.paragraphs[0].text.strip() for cell in row.cells]
            fields.extend(bool(value and "_" * 6 not in value) for value in text)
            if kind == "МК" and len(text) >= 4:
                op = op_map.get(text[0])
                matches.append(bool(op) and text[3] == (op.get("machine_id") or "не назначен"))
        card = checked_cards.get(item.get("card_id"))
        if card:
            header = next((p.text for p in doc.paragraphs if "№ операции" in p.text), "")
            op = op_map.get(card["seq"], {})
            machine = op.get("machine_id")
            matches.append(
                bool(re.search(rf"(?<!\w){re.escape(card['seq'])}(?!\d)", header))
                and (not machine or bool(re.search(rf"\b{re.escape(machine)}\b", header)))
            )
    expected_cards = set(checked_cards)
    rendered = {file.get("card_id") for file in files}
    return {
        "files": len(files),
        "file_integrity": fraction(sum(intact), len(intact)),
        "readable_files": fraction(sum(readable), len(readable)),
        "required_document_kinds": fraction(len(kinds & expected_kinds), len(expected_kinds)),
        "cards_present": fraction(len(rendered & expected_cards), len(expected_cards)),
        "table_fields_filled": fraction(sum(fields), len(fields)),
        "operation_number_and_machine_matches": fraction(sum(matches), len(matches)),
        "html_links_resolve": fraction(sum(links), len(links)),
        "reported_links_ok": docs.get("links_ok"),
    }


def inspect_run(path: Path, *, reference: dict | None = None, reviews: dict | None = None) -> dict:
    """Метрики одного прогона по агентам: время, запросы LLM, качество и сверка с эталоном."""
    path = participant_path(path)
    manifest = json_optional(path / "manifest.json")
    if not manifest:
        raise ValueError(f"Не найден manifest.json: {path}")
    reference, reviews = reference or {}, reviews or {}
    timing = json_optional(path / "timing.json")
    events = (
        [json.loads(line) for line in (path / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        if (path / "events.jsonl").is_file()
        else []
    )
    envelopes = {agent: json_optional(path / filename) for agent, filename in FILES.items()}
    payloads = {agent: item.get("payload", {}) for agent, item in envelopes.items()}
    checks = json_optional(path / "invariants.json")
    questions_path = path / "questions.json"
    questions = json_optional(questions_path)
    readiness = manifest.get("readiness")
    check_map = {item["check_id"]: item for item in checks}
    all_invariants = bool(check_map) and all(item["ok"] for item in check_map.values())
    agents = {}
    for agent in AGENT_NAMES:
        agent_events = [item for item in events if item["agent"] == agent]
        phases = [item for item in timing.get("stages", []) if item["stage"] == agent]
        agents[agent] = {
            "result_saved": bool(payloads[agent]),
            "local_attempts": len(phases),
            "local_failures": sum(item["status"] == "error" for item in phases),
            "local_wall_ms": sum(item["wall_ms"] for item in phases) if phases else None,
            "thread_cpu_ms": sum(item["thread_cpu_ms"] for item in phases) if phases else None,
            "result_sources": sorted({item["kind"] for item in agent_events if item["kind"] in FINISHED_EVENTS}),
            "api": api_metrics(agent_events, reviews.get(agent)),
        }

    rules = payloads["A1"].get("rules", [])
    rule_ids = {rule["rule_id"] for rule in rules}
    source_sha = manifest.get("input_hashes", {}).get("A04")
    expected_rules = reference.get("required_rule_ids")
    agents["A1"]["quality"] = {
        "applicable_rules": len(rule_ids),
        "not_applicable_rules": len(payloads["A1"].get("not_applicable", [])),
        "unencoded_rules": len(payloads["A1"].get("unencoded", [])),
        "source_refs_match_input": fraction(
            sum(
                rule["source"].get("row_key") == rule["rule_id"] and rule["source"].get("sha256") == source_sha
                for rule in rules
            ),
            len(rules),
        ),
        "reference_coverage": None
        if expected_rules is None
        else fraction(len(set(expected_rules) & rule_ids), len(set(expected_rules))),
    }
    agents["A2"]["quality"] = geometry_quality(payloads["A2"], reference.get("geometry"))
    route = payloads["A3"]
    ops = route.get("ops", [])
    op_keys = {op["key"]: op for op in ops}
    op_assigned = [op for op in ops if op.get("machine_id")]
    blocked = [op for op in ops if op["status"] == "blocked"]
    blocked_with_reason = sum(bool(op.get("reason_code")) for op in blocked)
    expected_ops = reference.get("operations", {})
    expected_machines = [
        key in op_keys
        and op_keys[key]["status"] == rule.get("status", op_keys[key]["status"])
        and ("allowed_machines" not in rule or op_keys[key].get("machine_id") in rule["allowed_machines"])
        for key, rule in expected_ops.items()
    ]
    forbidden = set(reference.get("forbidden_machines", []))
    forbidden_used = sorted({op["machine_id"] for op in op_assigned} & forbidden)
    eligible = check_map.get("machine_eligible")
    diff = json_optional(path / "diff.json")
    # Сравниваем смысл маршрутов, включая причины блокировки и нормы, вместе с порядком.
    signature = [
        {
            key: op.get(key)
            for key in (
                "key",
                "op_code",
                "features",
                "requirement_ids",
                "machine_id",
                "status",
                "setup_id",
                "reason_code",
                "t_batch",
            )
        }
        for op in ops
    ]
    agents["A3"]["quality"] = {
        "ops": len(ops),
        "assigned": len(op_assigned),
        "eligible_assignments": fraction(len(op_assigned) - len(set(eligible["details"])), len(op_assigned))
        if eligible is not None
        else None,
        "blocked_explained": fraction(blocked_with_reason, len(blocked)),
        "transfers": sum(op["op_code"] == "OP15" for op in ops),
        "iterations": route.get("iteration"),
        "planned_batch_minutes": route.get("total_planned_minutes"),
        "reference_assignments": fraction(sum(expected_machines), len(expected_machines)),
        "forbidden_machines_used": forbidden_used,
        "rerun_changes": None
        if not diff
        else {
            "reassignments": sum("machine_id" in item["changes"] for item in diff["changed"]),
            "operations_added": len(diff["added"]),
            "operations_removed": len(diff["removed"]),
            "operations_blocked": len(diff["blocked"]),
            "batch_minutes": diff["total_minutes"],
        },
        "route_signature": hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest() if ops else None,
    }

    process = payloads["A4"]
    coverage = process.get("coverage", {})
    lines = (process.get("inspection_card") or {}).get("lines", [])
    inspected = {line["requirement_id"] for line in lines}
    feasibility = {}
    for candidate in process.get("feasibility_table", []):
        if candidate.get("chosen"):
            for item in candidate.get("checks", []):
                feasibility.setdefault(item["check"], []).append(item["ok"])
    agents["A4"]["quality"] = {
        "inspection_coverage": fraction(len(inspected & coverage.keys()), len(coverage)),
        "instrument_checks": fraction(
            sum(line.get("instrument_ok") is True for line in lines),
            sum(line.get("instrument_ok") is not None for line in lines),
        ),
        "chosen_setup_checks": {key: fraction(sum(flags), len(flags)) for key, flags in sorted(feasibility.items())},
        "replans": sum(item["agent"] == "A4" and item["kind"] == "replan" for item in events),
        "modes_within_machine_limits": check_map.get("mode_within_machine_limits", {}).get("ok"),
        "cards_match_route": check_map.get("process_matches_route", {}).get("ok"),
    }
    agents["A5"]["quality"] = document_quality(path, payloads["A5"], ops, process)
    input_sources = manifest.get("input_hashes", {})
    expected_doc_sources = {input_sources[name] for name in ("A07_01", "A07_02", "order") if name in input_sources}
    doc_sources = {source.get("sha256") for source in envelopes["A5"].get("sources", [])}
    agents["A5"]["quality"]["source_refs_match_input"] = fraction(
        len(doc_sources & expected_doc_sources),
        len(expected_doc_sources),
    )
    agents["A6"]["quality"] = {
        "evaluation": payloads["A6"].get("metrics") or None,
        "baselines": payloads["A6"].get("baselines") or None,
        "data_type": payloads["A6"].get("data_type"),
        "forecasts": len(payloads["A6"].get("forecasts", [])),
    }
    status = manifest["status"]
    expected_status = reference.get("status")
    ok = all_invariants and (
        status in OK_STATUSES or (status == "blocked" and bool(blocked) and blocked_with_reason == len(blocked))
    )
    expected_ok = (
        None
        if expected_status is None and not expected_ops and not forbidden
        else ((expected_status is None or status == expected_status) and all(expected_machines) and not forbidden_used)
    )
    input_identity = [
        input_sources,
        manifest.get("as_of"),
        manifest.get("plugins"),
        {key: value.get("sha256") for key, value in manifest.get("reports", {}).items()},
    ]
    return {
        "run_dir": str(path),
        "status": status,
        "validated": ok,
        "route_matches_reference": expected_ok,
        "readiness": readiness,
        "questions_by_severity": (
            dict(Counter(question["severity"] for question in questions)) if questions_path.is_file() else None
        ),
        "phase": "rerun" if manifest.get("reused_from") else "run",
        "base_run_dir": manifest.get("reused_from"),
        "part_id": json_optional(path / "00_kit.json").get("order", {}).get("part_id"),
        "input_signature": hashlib.sha256(json.dumps(input_identity, sort_keys=True).encode()).hexdigest(),
        "llm_settings": manifest.get("llm"),
        "timing": {k: v for k, v in timing.items() if k != "stages"},
        "api": api_metrics(events),
        "agents": agents,
    }


def read_run(path: Path, reference: dict, reviews: dict | None = None) -> dict:
    """Метрики прогона со сверкой по эталону его детали и этапа (запуск или пересчёт)."""
    path = participant_path(path)
    manifest = json_optional(path / "manifest.json")
    part = json_optional(path / "00_kit.json").get("order", {}).get("part_id")
    phase = "rerun" if manifest.get("reused_from") else "run"
    return inspect_run(path, reference=reference.get(part, {}).get(phase), reviews=(reviews or {}).get(path.name))


def percentile(values: list[float], p: float) -> float | None:
    """Перцентиль по ближайшему рангу; пустой список — None."""
    if not values:
        return None
    order = sorted(values)
    return order[max(0, math.ceil(len(order) * p) - 1)]


def distribution(values) -> dict:
    """Число известных значений, медиана и 95-й перцентиль."""
    points = [value for value in values if value is not None]
    return {"n": len(points), "p50": percentile(points, 0.50), "p95": percentile(points, 0.95)}


def route_repeats(rows: list[dict], *, across_profiles: bool = False) -> list[dict]:
    """Совпадают ли маршруты у повторов с одинаковыми входами."""
    groups = {}
    for row in rows:
        quality = row["agents"]["A3"]["quality"]
        key = (row["part_id"], row["phase"], row["input_signature"])
        groups.setdefault(key, []).append((row.get("profile", "saved"), quality["route_signature"]))
    result = []
    for (part, phase, identity), samples in groups.items():
        profiles, signatures = zip(*samples, strict=True)
        if len(samples) > 1 and (not across_profiles or len(set(profiles)) > 1):
            result.append(
                {
                    "part_id": part,
                    "phase": phase,
                    "input_signature": identity,
                    "profiles": sorted(set(profiles)),
                    "runs": len(samples),
                    "identical": len(set(signatures)) == 1 and signatures[0] is not None,
                }
            )
    return result


def summarize(rows: list[dict]) -> dict:
    """Сводные метрики группы прогонов одного профиля и этапа."""
    readiness = [row["readiness"] for row in rows if row.get("readiness")]
    questions = [row["questions_by_severity"] for row in rows if row.get("questions_by_severity") is not None]
    wall = [row.get("command_wall_ms", row["timing"].get("wall_ms")) for row in rows]
    wall = [value for value in wall if value is not None]
    agents = {}
    for agent in AGENT_NAMES:
        items = [row["agents"][agent] for row in rows]
        calls = [item["api"] for item in items]
        attempts = sum(item["local_attempts"] for item in items)
        api_count = sum(item["calls"] for item in calls)
        accepted = sum(item["accepted"]["passed"] for item in calls)
        agents[agent] = {
            "results_saved": fraction(sum(item["result_saved"] for item in items), len(items)),
            "local_success": fraction(attempts - sum(item["local_failures"] for item in items), attempts),
            "reuse": fraction(sum("cache_hit" in item["result_sources"] for item in items), len(items)),
            "stage_wall_ms": distribution(item["local_wall_ms"] for item in items),
            "thread_cpu_ms": distribution(item["thread_cpu_ms"] for item in items),
            "api_ms": distribution(ms for item in calls for ms in item["durations_ms"]),
            "api_calls": api_count,
            "api_acceptance": fraction(accepted, api_count),
            "api_fallback": fraction(sum(item["fallback"]["passed"] for item in calls), api_count),
            "api_reuse": sum(item["reused"] for item in calls),
            "tokens_per_run": distribution(item["tokens_total"] for item in calls),
            "expert_acceptance": fraction(
                sum(item["expert_review_pass"] is True for item in calls),
                sum(item["expert_review_pass"] is not None for item in calls),
            ),
        }

    return {
        "runs": len(rows),
        "validated": fraction(sum(row["validated"] for row in rows), len(rows)),
        "route_reference_pass": fraction(
            sum(row["route_matches_reference"] is True for row in rows),
            sum(row["route_matches_reference"] is not None for row in rows),
        ),
        "statuses": dict(Counter(row["status"] for row in rows)),
        "route_reproducibility": route_repeats(rows),
        "readiness": {
            "observed": len(readiness),
            "statuses": dict(Counter(item["status"] for item in readiness)),
            "reasons_by_run": dict(
                Counter(code for item in readiness for code in {reason["code"] for reason in item["reasons"]})
            ),
        },
        "questions": {
            "observed": len(questions),
            "runs_with_questions": fraction(sum(bool(item) for item in questions), len(questions)),
            "per_run": distribution(sum(item.values()) for item in questions),
            "by_severity": {
                severity: sum(item.get(severity, 0) for item in questions)
                for severity in sorted({severity for item in questions for severity in item})
            },
        },
        "wall_ms": {**distribution(wall), "mean": mean(wall) if wall else None},
        "process_cpu_ms": distribution(row["timing"].get("process_cpu_ms") for row in rows),
        "process_peak_rss_bytes": distribution(row["timing"].get("process_peak_rss_bytes") for row in rows),
        "time_to_route_ms": distribution(row["timing"].get("milestones_ms", {}).get("verified_route") for row in rows),
        "time_to_documents_ms": distribution(
            row["timing"].get("milestones_ms", {}).get("documents_saved") for row in rows
        ),
        "time_to_explanations_ms": distribution(
            row["timing"].get("milestones_ms", {}).get("explanations_finished") for row in rows
        ),
        "tokens_per_run": distribution(row["api"]["tokens_total"] for row in rows),
        "agents": agents,
    }


def write_report(destination: Path, rows: list[dict], failures: list[dict] | None = None) -> None:
    """Пишет metrics.json, metrics.csv и agent_metrics.csv."""
    destination.mkdir(parents=True, exist_ok=True)
    grouped = {}
    paired = {}
    by_dir = {row["run_dir"]: row for row in rows}
    for row in rows:
        profile = row.get("profile", "saved")
        key = f"{profile}:{row['phase']}"
        grouped.setdefault(key, []).append(row)
        base = by_dir.get(row["base_run_dir"])
        if base is not None:
            base_tokens, rerun_tokens = base["api"]["tokens_total"], row["api"]["tokens_total"]
            before = base.get("command_wall_ms", base["timing"].get("wall_ms"))
            after = row.get("command_wall_ms", row["timing"].get("wall_ms"))
            paired.setdefault(profile, []).append(
                {
                    "tokens_total": base_tokens - rerun_tokens
                    if base_tokens is not None and rerun_tokens is not None
                    else None,
                    "speedup": before / after if before is not None and after else None,
                }
            )
    (destination / "metrics.json").write_text(
        json.dumps(
            {
                "summary": {key: summarize(items) for key, items in grouped.items()},
                "rerun_comparison": {
                    profile: {key: distribution(item[key] for item in pairs) for key in ("speedup", "tokens_total")}
                    for profile, pairs in paired.items()
                },
                "routes_across_profiles": route_repeats(rows, across_profiles=True),
                "failures": failures or [],
                "runs": rows,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    with (destination / "metrics.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "profile",
                "phase",
                "run_dir",
                "part_id",
                "status",
                "validated",
                "wall_ms",
                "route_ms",
                "documents_ms",
                "api_calls",
                "tokens",
            ]
        )
        for row in rows:
            clock, api = row["timing"], row["api"]
            milestones = clock.get("milestones_ms", {})
            writer.writerow(
                [
                    row.get("profile", "saved"),
                    row["phase"],
                    row["run_dir"],
                    row["part_id"],
                    row["status"],
                    row["validated"],
                    row.get("command_wall_ms", clock.get("wall_ms")),
                    milestones.get("verified_route"),
                    milestones.get("documents_saved"),
                    api["calls"],
                    api["tokens_total"],
                ]
            )
    with (destination / "agent_metrics.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "profile",
                "phase",
                "part_id",
                "run_dir",
                "agent",
                "result_saved",
                "attempts",
                "failures",
                "stage_wall_ms",
                "thread_cpu_ms",
                "sources",
                "models",
                "api_calls",
                "api_ms",
                "accepted",
                "fallback",
                "api_reuse",
                *TOKEN_KEYS,
                "expert_review_pass",
            ]
        )
        for row in rows:
            for name, stage in row["agents"].items():
                api = stage["api"]
                tokens = api["tokens"] or {}
                writer.writerow(
                    [
                        row.get("profile", "saved"),
                        row["phase"],
                        row["part_id"],
                        row["run_dir"],
                        name,
                        stage["result_saved"],
                        stage["local_attempts"],
                        stage["local_failures"],
                        stage["local_wall_ms"],
                        stage["thread_cpu_ms"],
                        ",".join(stage["result_sources"]),
                        ",".join(api["models"]),
                        api["calls"],
                        sum(api["durations_ms"]) if api["durations_ms"] else None,
                        api["accepted"]["passed"],
                        api["fallback"]["passed"],
                        api["reused"],
                        *(tokens.get(key) for key in TOKEN_KEYS),
                        api["expert_review_pass"],
                    ]
                )


def main() -> int:
    """Точка входа: измеряет указанные папки прогонов."""
    parser = argparse.ArgumentParser(description="Измерить сохранённые прогоны CNC Plan")
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--reviews", type=Path)
    args = parser.parse_args()
    try:
        reference, reviews = map(load_config, (args.reference, args.reviews))
        rows = [read_run(path, reference, reviews) for path in args.runs]
        write_report(participant_path(args.out), rows)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(args.out / "metrics.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
