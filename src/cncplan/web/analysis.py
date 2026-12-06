"""Фоновые разборы прогона пробными пересчётами (orchestrator/trials.py) для веб-интерфейса.

Два вида разбора:
  unblock      — как снять блокировку: проверенные пересчётом изменения условий и действия в цехе;
  alternatives — до трёх других выполнимых маршрутов и почему выбран текущий.

Разбор идёт в потоке (пробные пересчёты — отдельные процессы CLI), состояние и итог хранятся в
runs/analysis/<прогон>.<вид>.json: повторный запрос того же прогона отдаётся с диска, после перезапуска
сервера тоже. Одновременно идут не больше двух разборов, второй запрос того же разбора возвращает идущий.
"""

import json
import threading
from pathlib import Path

from cncplan.orchestrator import trials

from .summary import read_json

KINDS = {"unblock": trials.unblock, "alternatives": trials.alternatives}


class AnalysisManager:
    """Запускает разборы прогонов и отвечает об их состоянии."""

    def __init__(self, runs_root: Path, repo_root: Path) -> None:
        """runs_root — папка прогонов; repo_root — рабочий каталог процессов пробного пересчёта."""
        self.folder = runs_root / "analysis"
        self.repo_root = repo_root
        self.lock = threading.Lock()
        self.running: set[tuple[str, str]] = set()
        self.slots = threading.Semaphore(2)

    def path(self, run_id: str, kind: str) -> Path:
        """Файл итога разбора."""
        return self.folder / f"{run_id}.{kind}.json"

    def get(self, run_dir: Path, kind: str) -> dict:
        """Состояние разбора: running, done (с result), failed (с error) или none — ещё не запускался."""
        with self.lock:
            if (run_dir.name, kind) in self.running:
                return {"state": "running", "kind": kind, "run": run_dir.name}
        saved = read_json(self.path(run_dir.name, kind))
        if isinstance(saved, dict):
            return saved
        return {"state": "none", "kind": kind, "run": run_dir.name}

    def start(self, run_dir: Path, kind: str) -> dict:
        """Запускает разбор, если он ещё не готов и не идёт; возвращает состояние."""
        if kind not in KINDS:
            raise ValueError(f"Неизвестный разбор: {kind}")
        current = self.get(run_dir, kind)
        if current["state"] in {"running", "done"}:
            return current
        with self.lock:
            key = (run_dir.name, kind)
            if key in self.running:
                return {"state": "running", "kind": kind, "run": run_dir.name}
            self.running.add(key)
        threading.Thread(target=self.work, args=(run_dir, kind), daemon=True).start()
        return {"state": "running", "kind": kind, "run": run_dir.name}

    def work(self, run_dir: Path, kind: str) -> None:
        """Выполняет разбор и сохраняет итог (или причину сбоя)."""
        try:
            with self.slots:
                result = KINDS[kind](run_dir, self.repo_root)
            state = {"state": "done", "kind": kind, "run": run_dir.name, "result": result}
        except Exception as error:
            # Любой сбой разбора показывается в окне, а не роняет поток сервера
            state = {"state": "failed", "kind": kind, "run": run_dir.name, "error": str(error)[:400]}
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.path(run_dir.name, kind)
        draft = target.with_suffix(".tmp")
        draft.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        draft.replace(target)
        with self.lock:
            self.running.discard((run_dir.name, kind))
