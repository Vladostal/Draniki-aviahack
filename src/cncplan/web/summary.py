"""Сводки для веб-интерфейса: комплекты, список прогонов и карточка прогона из его файлов.

Всё читается из папки прогона (manifest.json, events.jsonl, 0x_*.json, diff.json) без пересчёта.
Файлы недописанного или упавшего прогона допустимы: отсутствующие части возвращаются как None/[].
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from cncplan.io.change_applier import AppliedChange, describe
from cncplan.io.kit_loader import COMMON_DIRECTORY, participant_path, read_table

from .events import RESULT_KINDS, enrich_events

# Порядок агентов в карточке прогона: A1, A2, A6 параллельно → A3 ⇄ A4 → A5.
AGENT_ORDER = ("A1", "A2", "A6", "A3", "A4", "A5")
# Виды событий events.jsonl, которыми агент завершает работу (раннер: output/recomputed/cache_hit…).
FINISH_KINDS = {"output", "recomputed", "cache_hit", "external", "replan_limit", "failed"}
# Метрики A6, которые показывает интерфейс.
METRIC_KEYS = ("pr_auc", "pr_auc_prior", "roc_auc", "brier", "events_val", "event_recall_high")
# Имя папки прогона: <время UTC>-<суффикс> (runner.new_run_dir).
RUN_STAMP = re.compile(r"^(\d{8}T\d{6})-")
# Безопасный идентификатор прогона: без разделителей пути.
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")
# Папка с комплектами участников относительно корня репозитория.
KITS_SUBDIR = Path("data") / "03_Новые_детали_и_чертежи"


def read_json(path: Path, default=None):
    """JSON-файл или default, если файла нет или он недописан."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def payload(run_dir: Path, name: str) -> dict | None:
    """Payload конверта агента (01_norms.json, 03_route.json …) или None."""
    envelope = read_json(run_dir / name)
    if not isinstance(envelope, dict):
        return None
    return envelope.get("payload") if isinstance(envelope.get("payload"), dict) else None


def read_events(run_dir: Path) -> list[dict]:
    """События прогона из events.jsonl; недописанная последняя строка пропускается."""
    path = run_dir / "events.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            events.append(record)
    return events


def parse_ts(value: str | None) -> datetime | None:
    """Время ISO из события или None."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def seconds_between(start: str | None, end: str | None, digits: int) -> float | None:
    """Длительность в секундах между двумя метками ISO."""
    first, last = parse_ts(start), parse_ts(end)
    if first is None or last is None:
        return None
    return round((last - first).total_seconds(), digits)


def run_duration(events: list[dict]) -> float | None:
    """Длительность прогона: от первого до последнего события."""
    if not events:
        return None
    return seconds_between(events[0].get("ts"), events[-1].get("ts"), 2)


def run_created(run_id: str, events: list[dict]) -> str | None:
    """Момент создания прогона: из имени папки (UTC), иначе по первому событию."""
    found = RUN_STAMP.match(run_id)
    if found:
        stamp = datetime.strptime(found[1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        return stamp.isoformat()
    return events[0].get("ts") if events else None


def change_texts(manifest: dict) -> list[str]:
    """Изменения условий прогона по-русски (change_applier.describe)."""
    texts = []
    for item in manifest.get("changes") or []:
        try:
            texts.append(describe(AppliedChange.model_validate(item)))
        except ValueError:
            texts.append(f"{item.get('table')} {item.get('key')}.{item.get('field')}")
    return texts


def run_part(run_dir: Path, manifest: dict) -> str | None:
    """Обозначение детали: из задания (00_kit.json), иначе по имени STEP-файла."""
    kit = read_json(run_dir / "00_kit.json", {}) or {}
    part = (kit.get("order") or {}).get("part_id")
    if part:
        return part
    step = ((manifest.get("source_inputs") or {}).get("step") or {}).get("file")
    return Path(step).stem if step else None


def base_id(manifest: dict) -> str | None:
    """Идентификатор базового прогона (для rerun)."""
    reused = manifest.get("reused_from")
    return Path(reused).name if reused else None


def run_dirs(runs_root: Path) -> list[Path]:
    """Папки прогонов (с manifest.json) по убыванию идентификатора."""
    if not runs_root.is_dir():
        return []
    return sorted(
        (path for path in runs_root.iterdir()
         if path.is_dir() and RUN_ID.match(path.name) and (path / "manifest.json").is_file()),
        key=lambda path: path.name, reverse=True,
    )


def list_runs(runs_root: Path) -> list[dict]:
    """Краткий список прогонов для истории."""
    result = []
    for run_dir in run_dirs(runs_root):
        manifest = read_json(run_dir / "manifest.json", {}) or {}
        events = read_events(run_dir)
        result.append({
            "id": run_dir.name, "created": run_created(run_dir.name, events),
            "part": run_part(run_dir, manifest), "status": manifest.get("status"),
            "base": base_id(manifest), "changes": change_texts(manifest),
            "duration_s": run_duration(events), "kit": manifest.get("kit"),
        })
    return result


def agents_timeline(manifest: dict, events: list[dict]) -> list[dict]:
    """Режим, время работы и сводка результата каждого агента по обогащённым событиям.

    Сводка берётся из последнего события результата агента (для A3/A4 — последняя итерация,
    для агента из базового прогона — событие cache_hit).
    """
    modes = manifest.get("agents") or {}
    timeline = []
    for agent in AGENT_ORDER:
        own = [event for event in events if event.get("agent") == agent]
        started = next((event.get("ts") for event in own if event.get("kind") == "started"), None)
        finished = next(
            (event.get("ts") for event in reversed(own) if event.get("kind") in FINISH_KINDS), None,
        )
        result = next(
            (event for event in reversed(own) if event.get("kind") in RESULT_KINDS and event.get("file")), {},
        )
        timeline.append({
            "agent": agent, "mode": modes.get(agent), "started": started, "finished": finished,
            "seconds": seconds_between(started, finished, 3), "summary": result.get("summary"),
            "questions": result.get("questions", 0), "file": result.get("file"),
        })
    return timeline


def route_summary(route: dict | None) -> dict | None:
    """Маршрут «операция → станок» с кандидатами и влиянием риска."""
    if route is None:
        return None
    ops = []
    for op in route.get("ops") or []:
        ops.append({
            "seq": op.get("seq"), "op_code": op.get("op_code"), "name": op.get("name"),
            "machine_id": op.get("machine_id"), "status": op.get("status"), "t_batch": op.get("t_batch"),
            "risk_effect": (op.get("decision") or {}).get("risk_effect"), "reason_code": op.get("reason_code"),
            "candidates": [
                {key: candidate.get(key) for key in ("machine", "verdict", "reason_code", "risk", "level", "detail")}
                for candidate in op.get("candidates") or []
            ],
        })
    return {
        "batch_size": route.get("batch_size"), "total_planned_minutes": route.get("total_planned_minutes"),
        "ops": ops,
    }


def forecast_summary(forecast: dict | None) -> dict | None:
    """Прогноз отказов M01–M03 и метрики модели A6."""
    if forecast is None:
        return None
    metrics = forecast.get("metrics") or {}
    return {
        "data_type": forecast.get("data_type"), "as_of": forecast.get("as_of"),
        "machines": [
            {
                "machine_id": item.get("machine_id"), "risk": item.get("risk"), "level": item.get("level"),
                "status": item.get("status"), "in_failure_at_as_of": bool(item.get("in_failure_at_as_of")),
                "horizon_end": item.get("horizon_end"),
                "top_factors": [
                    {key: factor.get(key) for key in ("feature", "label_ru", "value", "contribution")}
                    for factor in item.get("top_factors") or []
                ],
                # Все признаки (новые прогоны): одинаковые строки на карточках всех станков
                "factors": [
                    {key: factor.get(key) for key in ("feature", "label_ru", "value", "contribution")}
                    for factor in item.get("factors") or []
                ],
            }
            for item in forecast.get("forecasts") or []
        ],
        "metrics": {key: metrics.get(key) for key in METRIC_KEYS},
    }


def questions_summary(run_dir: Path) -> list[dict]:
    """Вопросы технологу из questions.json."""
    keys = ("qid", "origin_agent", "severity", "text", "affected_ops", "what_to_clarify", "default_assumed")
    items = read_json(run_dir / "questions.json", []) or []
    return [{key: item.get(key) for key in keys} for item in items if isinstance(item, dict)]


def doc_url(run_id: str, relative: str) -> str:
    """Адрес файла прогона на сервере."""
    return f"/runs/{run_id}/{relative}"


def docs_summary(run_dir: Path) -> list[dict]:
    """Выпущенные документы; первым — HTML-комплект (Комплект_ТД.html)."""
    docs_payload = payload(run_dir, "05_docs.json")
    if docs_payload is not None:
        files = [
            {"kind": item.get("kind"), "path": item.get("path", ""), "card_id": item.get("card_id")}
            for item in docs_payload.get("files") or []
        ]
    else:
        # A5 не завершился: показываем то, что уже лежит в out/.
        out = run_dir / "out"
        files = [
            {"kind": path.suffix.lstrip(".").upper(), "path": f"out/{path.name}", "card_id": None}
            for path in sorted(out.iterdir()) if path.is_file()
        ] if out.is_dir() else []
    html = [item for item in files if item["path"].endswith(".html")]
    rest = [item for item in files if not item["path"].endswith(".html")]
    result = []
    for index, item in enumerate(html + rest):
        name = Path(item["path"]).name
        kind = "HTML" if index < len(html) else item["kind"]
        result.append({
            "kind": kind, "name": name, "card_id": item["card_id"], "url": doc_url(run_dir.name, item["path"]),
        })
    return result


def a05_01_path(run_dir: Path, manifest: dict) -> Path | None:
    """A05_01 этого прогона: изменённая копия из inputs/ (rerun) или исходный файл комплекта."""
    source = ((manifest.get("source_inputs") or {}).get("A05_01") or {}).get("file")
    if not source:
        return None
    copy = run_dir / "inputs" / Path(source).name
    return copy if copy.is_file() else Path(source)


def machines_summary(run_dir: Path, manifest: dict) -> list[dict]:
    """Все строки A05_01 прогона: станок, модель, тип, доступность."""
    path = a05_01_path(run_dir, manifest)
    if path is None:
        return []
    try:
        _, rows = read_table(path)
    except (OSError, ValueError):
        return []
    return [
        {
            "id": row.get("machine_id"), "model": row.get("model"), "equipment_type": row.get("equipment_type"),
            "available": (row.get("available") or "").strip().casefold() == "yes",
        }
        for row in rows if row.get("machine_id")
    ]


def run_summary(run_dir: Path) -> dict:
    """Карточка прогона для GET /api/runs/<id>."""
    manifest = read_json(run_dir / "manifest.json", {}) or {}
    events = enrich_events(run_dir, read_events(run_dir))
    invariants = read_json(run_dir / "invariants.json", []) or []
    diff = read_json(run_dir / "diff.json")
    return {
        "id": run_dir.name, "part": run_part(run_dir, manifest), "kit": manifest.get("kit"),
        "as_of": manifest.get("as_of"), "status": manifest.get("status"), "base": base_id(manifest),
        "changes": change_texts(manifest), "llm": (manifest.get("llm") or {}).get("provider"),
        "duration_s": run_duration(events), "agents": agents_timeline(manifest, events),
        "route": route_summary(payload(run_dir, "03_route.json")),
        "forecast": forecast_summary(payload(run_dir, "06_forecast.json")),
        "invariants": [
            {"check_id": item.get("check_id"), "ok": item.get("ok"), "details": item.get("details") or []}
            for item in invariants if isinstance(item, dict)
        ],
        "questions": questions_summary(run_dir), "docs": docs_summary(run_dir),
        "machines": machines_summary(run_dir, manifest),
        "diff": diff if isinstance(diff, dict) else None, "events": events,
        "intake": intake_summary(run_dir),
    }


def intake_summary(run_dir: Path) -> dict | None:
    """Разбор документа, по которому пересчитан прогон (intake/intake.json), или None для обычного прогона."""
    from cncplan.intake import notice
    from cncplan.intake.models import IntakeReport

    try:
        report = IntakeReport.model_validate_json((run_dir / "intake" / "intake.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    llm = report.llm
    return {
        "document": report.document, "sha256": report.document_sha256,
        "reader": f"правила и модель {llm.model}" if llm.status == "ok" else "правила",
        "accepted": [
            {"what": notice.what(item), "old": notice.old_text(item),
             "new": notice.cell(item.new) if item.proposal.op == "set" else "", "quote": item.proposal.quote,
             "source": notice.SOURCES[item.proposal.source]}
            for item in report.accepted
        ],
        "rejected": [
            {"what": notice.proposed(item), "reason": item.reason, "quote": item.proposal.quote,
             "source": notice.SOURCES[item.proposal.source]}
            for item in report.rejected
        ],
        "unparsed": report.unparsed, "issues": report.new_issues,
        "notice": f"intake/{notice.NAME}.docx",
    }


def list_kits(data_dir: Path) -> list[dict]:
    """Комплекты участников: подпапки data/03_… кроме общих материалов и путей жюри."""
    if not data_dir.is_dir():
        return []
    kits = []
    for folder in sorted(data_dir.iterdir(), key=lambda path: path.name):
        if not folder.is_dir() or folder.name == COMMON_DIRECTORY or folder.name.startswith("."):
            continue
        try:
            resolved = participant_path(folder)
        except ValueError:
            continue
        steps = sorted(path for path in resolved.iterdir() if path.is_file() and path.suffix.lower() in {".step", ".stp"})
        kits.append({
            "id": folder.name, "label": folder.name, "path": str(resolved),
            "part": steps[0].stem if steps else None,
        })
    return kits
