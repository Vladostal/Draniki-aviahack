"""Массовый пересчёт после отказа станка: все детали цеха без этого станка и какие из них под угрозой.

Для каждой детали (комплекты из data/ и загруженные) берётся последний завершённый базовый прогон
(если его нет — сначала обычный расчёт) и запускается тот же rerun, что и для одной детали:
`--set A05_01.<станок>.available=no`. Агенты и их логику пересчёт не меняет — только перебирает детали.

Итог по детали (verdict):
  unaffected — маршрут детали не использовал станок, без него ничего не меняется;
  moved      — операции перенесены на другие станки, техпроцесс выпускается;
  threat     — деталь под угрозой: есть операции, которые без станка не выполнить (blocked),
               или техпроцесс не выпускается (готовность blocked);
  no_machine — станка нет в справочнике A05_01 детали;
  error      — расчёт не выполнен (текст ошибки в reason).

Состояние пересчёта сохраняется в runs/fleet/<id>.json: его видно и после перезапуска сервера.
"""

import json
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from cncplan.io.kit_loader import load_kit, read_table
from cncplan.orchestrator.runner import code_hash

from .jobs import Job, JobConflict, JobManager
from .summary import read_json, run_dirs

# Допустимое обозначение станка в запросе.
MACHINE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
FLEET_ID = re.compile(r"^[0-9a-f]{12}$")
# Как часто проверять фоновую задачу расчёта, с.
POLL_S = 0.5


def latest_base(runs_root: Path, kit_path: Path) -> Path | None:
    """Последний завершённый базовый прогон комплекта (без изменений условий) этой же версией кода.

    Прогон прежней версии не подходит: пересчёт без станка идёт новым кодом, и сравнение смешало бы
    отказ станка с правками программы. Тогда базовый прогон считается заново.
    """
    target = kit_path.resolve()
    current = code_hash()
    for run_dir in run_dirs(runs_root):
        manifest = read_json(run_dir / "manifest.json", {}) or {}
        if manifest.get("code_sha256") != current:
            continue
        if manifest.get("reused_from") or manifest.get("changes") or manifest.get("documents_from"):
            continue
        if manifest.get("status") not in {"complete", "blocked"} or not manifest.get("kit"):
            continue
        if Path(manifest["kit"]).resolve() == target:
            return run_dir
    return None


def route_ops(run_dir: Path) -> list[dict]:
    """Операции итогового маршрута прогона (03_route.json)."""
    route = read_json(run_dir / "03_route.json", {}) or {}
    return list((route.get("payload") or {}).get("ops") or [])


def planned_minutes(run_dir: Path) -> float | None:
    """Плановое время партии по маршруту, мин; None, если есть заблокированные операции (время неполное)."""
    payload = (read_json(run_dir / "03_route.json", {}) or {}).get("payload") or {}
    if any(op.get("status") == "blocked" for op in payload.get("ops") or []):
        return None
    return payload.get("total_planned_minutes")


def machine_state(kit_path: Path, machine: str) -> str | None:
    """Доступность станка в A05_01 комплекта: "yes", "no" или None, если станка нет."""
    kit = load_kit(kit_path)
    _, rows = read_table(kit.path("A05_01"))
    for row in rows:
        if row.get("machine_id") == machine:
            return (row.get("available") or "").strip()
    return None


def label(op: dict) -> str:
    """Операция для текста: номер и название."""
    return f"{op.get('seq') or op.get('key')} {op.get('name') or ''}".strip()


def verdict(machine: str, base: Path, after: Path) -> dict:
    """Сравнение маршрутов до и после отказа станка: итог, перенесённые и заблокированные операции."""
    before = {op["key"]: op for op in route_ops(base)}
    used = [op for op in before.values() if op.get("machine_id") == machine]
    ops = route_ops(after)
    # Под угрозой из-за отказа — только операции, которые в базовом прогоне не были заблокированы
    blocked_before = {key for key, op in before.items() if op.get("status") == "blocked"}
    blocked = [op for op in ops if op.get("status") == "blocked" and op["key"] not in blocked_before]
    manifest = read_json(after / "manifest.json", {}) or {}
    readiness = (manifest.get("readiness") or {}).get("status")
    base_manifest = read_json(base / "manifest.json", {}) or {}
    base_readiness = (base_manifest.get("readiness") or {}).get("status")
    moved = [
        {"op": label(op), "from": machine, "to": op.get("machine_id")}
        for op in ops
        if op["key"] in before and before[op["key"]].get("machine_id") == machine and op.get("status") != "blocked"
    ]
    if (
        blocked
        or (readiness == "blocked" and base_readiness != "blocked")
        or manifest.get("status") in {"failed", "invalid"}
    ):
        kind = "threat"
        reason = (
            "Без станка не выполнить: " + "; ".join(label(op) for op in blocked)
            if blocked
            else "Техпроцесс не выпускается: готовность blocked"
        )
    elif used:
        kind = "moved"
        targets = sorted({item["to"] for item in moved if item["to"]})
        reason = f"{len(moved)} операц. перенесено на {', '.join(targets) or 'другие станки'}"
    else:
        kind = "unaffected"
        reason = "Маршрут не использовал станок"
    if blocked_before:
        earlier = [
            f"{label(before[key])} ({before[key].get('reason_code') or 'причина в вопросах'})"
            for key in sorted(blocked_before)
        ]
        reason += "; ещё до отказа заблокированы: " + "; ".join(earlier)
    return {
        "verdict": kind,
        "reason": reason,
        "used_ops": [label(op) for op in used],
        "moved": moved,
        "blocked": [{"op": label(op), "why": op.get("reason_code") or ""} for op in blocked],
        "readiness": readiness,
        "minutes_before": planned_minutes(base),
        "minutes_after": planned_minutes(after),
    }


class FleetManager:
    """Запускает массовый пересчёт в фоне и хранит его состояние в runs/fleet."""

    def __init__(self, jobs: JobManager, runs_root: Path, kits: Callable[[], list[dict]]) -> None:
        """kits — функция без аргументов, возвращающая список комплектов как GET /api/kits."""
        self.jobs = jobs
        self.runs_root = runs_root
        self.folder = runs_root / "fleet"
        self.kits = kits
        self.lock = threading.Lock()
        self.active: str | None = None

    def path(self, fleet_id: str) -> Path:
        """Файл состояния пересчёта."""
        return self.folder / f"{fleet_id}.json"

    def save(self, state: dict) -> None:
        """Записывает состояние атомарно (через временный файл)."""
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.path(state["id"])
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(target)

    def get(self, fleet_id: str) -> dict | None:
        """Состояние пересчёта или None."""
        if not FLEET_ID.match(fleet_id):
            return None
        state = read_json(self.path(fleet_id))
        if isinstance(state, dict) and state.get("state") == "running" and self.active != fleet_id:
            # Сервер перезапускался посреди пересчёта: задача прервана
            state["state"] = "stopped"
        return state

    def latest(self) -> dict | None:
        """Последний пересчёт (для показа после перезагрузки страницы)."""
        if not self.folder.is_dir():
            return None
        files = sorted(self.folder.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        return self.get(files[0].stem) if files else None

    def start(self, machine: str) -> dict:
        """Начинает пересчёт всех деталей без станка; второй одновременно не запускается."""
        if not MACHINE_ID.match(machine):
            raise ValueError(f"Некорректное обозначение станка: {machine!r}")
        with self.lock:
            if self.active is not None:
                raise JobConflict("Массовый пересчёт уже идёт; дождитесь его завершения")
            kits = self.kits()
            state = {
                "id": uuid4().hex[:12],
                "machine": machine,
                "state": "running",
                "started": datetime.now().astimezone().isoformat(timespec="seconds"),
                "finished": None,
                "items": [
                    {
                        "kit": kit["id"],
                        "label": kit.get("label") or kit["id"],
                        "part": kit.get("part"),
                        "path": kit["path"],
                        "state": "queued",
                        "verdict": None,
                        "reason": "",
                        "base": None,
                        "run": None,
                    }
                    for kit in kits
                ],
            }
            self.active = state["id"]
            self.save(state)
        threading.Thread(target=self.work, args=(state,), daemon=True).start()
        return state

    def wait(self, job: Job) -> Job:
        """Ждёт завершения фоновой задачи расчёта."""
        while job.state == "running":
            time.sleep(POLL_S)
        return job

    def work(self, state: dict) -> None:
        """Перебирает детали по одной: базовый прогон (если нужен) → rerun без станка → итог."""
        machine = state["machine"]
        try:
            for item in state["items"]:
                item["state"] = "running"
                self.save(state)
                try:
                    item.update(self.one(item, machine))
                except (JobConflict, OSError, ValueError, KeyError) as error:
                    item.update(verdict="error", reason=str(error))
                item["state"] = "done"
                self.save(state)
        finally:
            state["state"] = "done"
            state["finished"] = datetime.now().astimezone().isoformat(timespec="seconds")
            self.save(state)
            with self.lock:
                self.active = None

    def one(self, item: dict, machine: str) -> dict:
        """Пересчёт одной детали без станка."""
        kit_path = Path(item["path"])
        available = machine_state(kit_path, machine)
        if available is None:
            return {"verdict": "no_machine", "reason": f"Станка {machine} нет в A05_01 детали"}
        base = latest_base(self.runs_root, kit_path)
        if base is None:
            job = self.wait(self.jobs.start_run(kit_path, None))
            if job.state != "done" or job.run_id is None:
                raise ValueError(f"Базовый расчёт не выполнен: {job.error or 'нет прогона'}")
            base = self.runs_root / job.run_id
        result = {"base": base.name}
        if available == "no":
            # Станок уже выключен в базовом прогоне: сам базовый прогон и есть расчёт без него
            return result | verdict(machine, base, base) | {"run": base.name}
        job = self.wait(self.jobs.start_rerun(base.name, [f"A05_01.{machine}.available=no"], [], None))
        if job.state != "done" or job.run_id is None:
            raise ValueError(f"Пересчёт не выполнен: {job.error or 'нет прогона'}")
        after = self.runs_root / job.run_id
        return result | {"run": job.run_id} | verdict(machine, base, after)
