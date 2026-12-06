"""Фоновые задачи веб-интерфейса: `cncplan run` и `cncplan rerun` в отдельном процессе.

Задача хранится только в памяти сервера. Пока процесс идёт, папка нового прогона находится как
появившаяся после старта подпапка runs-root с events.jsonl; события читаются из неё на каждом
запросе (живой прогресс). Папка засчитывается задаче, только если её manifest.json совпадает
с задачей: для run — тот же комплект и пустой reused_from, для rerun — reused_from = базовый прогон.
После завершения идентификатор прогона берётся из JSON в stdout CLI.
"""

import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from .events import enrich_events
from .summary import read_events, read_json

# Сколько последних символов stderr показывать.
STDERR_TAIL_CHARS = 4000



def web_llm() -> str:
    """Режим пояснений агентов для расчётов из интерфейса: CNCPLAN_LLM_PROVIDER из окружения или .env.

    Не задан — без LLM (быстро и офлайн). Сервер МАИ или Claude недоступен — агенты пишут пояснение по шаблону,
    расчёт от этого не зависит (provider.py).
    """
    from cncplan.llm.provider import LLM_PROVIDERS, read_llm_environment

    mode = read_llm_environment()["CNCPLAN_LLM_PROVIDER"].lower()
    return mode if mode in LLM_PROVIDERS else "none"

class JobConflict(Exception):
    """Для того же комплекта (run) или того же базового прогона (rerun) уже идёт другая задача."""


@dataclass
class Job:
    """Состояние одного запуска CLI."""

    job_id: str
    kind: str
    command: list[str]
    snapshot: set[str]
    base: str | None = None
    kit_path: str | None = None
    state: str = "running"
    run_id: str | None = None
    error: str | None = None
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    stderr: deque = field(default_factory=lambda: deque(maxlen=400))
    stdout: str = ""

    def elapsed(self) -> float:
        """Секунды от старта до завершения (или до текущего момента)."""
        return round((self.finished or time.monotonic()) - self.started, 2)

    def stderr_tail(self) -> str:
        """Последние строки stderr процесса."""
        return "".join(self.stderr)[-STDERR_TAIL_CHARS:]


def same_path(first: str | None, second: str | None) -> bool:
    """Два пути указывают на одну папку (после resolve); пустой путь не совпадает ни с чем."""
    if not first or not second:
        return False
    try:
        return Path(first).resolve() == Path(second).resolve()
    except (OSError, RuntimeError):
        return False


class JobManager:
    """Запускает CLI в фоне и отвечает о ходе работы."""

    def __init__(self, runs_root: Path, repo_root: Path) -> None:
        """runs_root — папка прогонов, repo_root — рабочий каталог процесса CLI."""
        self.runs_root = runs_root
        self.repo_root = repo_root
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()

    def environment(self) -> dict[str, str]:
        """Окружение процесса: численные библиотеки в один поток (детерминизм A6), вывод в UTF-8."""
        env = dict(os.environ)
        env.update({"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8"})
        return env

    def existing_runs(self) -> set[str]:
        """Имена подпапок runs-root на момент старта задачи."""
        if not self.runs_root.is_dir():
            return set()
        return {path.name for path in self.runs_root.iterdir() if path.is_dir()}

    def start_run(self, kit: Path, as_of: str | None) -> Job:
        """Полный прогон комплекта; пояснения агентов — в режиме из .env (web_llm)."""
        args = ["run", "--kit", str(kit), "--llm", web_llm(), "--output", str(self.runs_root)]
        if as_of:
            args += ["--as-of", as_of]
        return self.start("run", args, kit_path=str(kit))

    def start_rerun(self, base: str, sets: list[str], drops: list[str], as_of: str | None) -> Job:
        """Перезапуск той же версией с изменёнными условиями (LLM выключена)."""
        args = ["rerun", "--base", str(self.runs_root / base), "--output", str(self.runs_root)]
        for value in sets:
            args += ["--set", value]
        for value in drops:
            args += ["--drop", value]
        if as_of:
            args += ["--as-of", as_of]
        args += ["--llm", web_llm()]
        return self.start("rerun", args, base=base)

    def start_intake(self, base: str, document: Path) -> Job:
        """Документ с изменением условий: приёмщик читает его, проверяет изменения и запускает тот же rerun."""
        args = ["intake", "--base", str(self.runs_root / base), "--doc", str(document),
                "--output", str(self.runs_root), "--llm", web_llm()]
        return self.start("rerun", args, base=base)

    def running_twin(self, kind: str, command: list[str], base: str | None, kit_path: str | None) -> Job | None:
        """Идущая задача того же комплекта (run) или того же базового прогона (rerun).

        Такая же команда (двойной клик «Запустить») — возвращаем уже идущую задачу. Другая команда
        для того же комплекта или базы — JobConflict: иначе папки двух прогонов не различить.
        Вызывается под self.lock.
        """
        for other in self.jobs.values():
            if other.state != "running" or other.kind != kind:
                continue
            same = (other.base == base) if kind == "rerun" else same_path(other.kit_path, kit_path)
            if not same:
                continue
            if other.command == command:
                return other
            what = f"базового прогона {base}" if kind == "rerun" else "этого комплекта"
            raise JobConflict(f"Для {what} уже идёт расчёт (задача {other.job_id}); дождитесь его завершения")
        return None

    def start(self, kind: str, args: list[str], base: str | None = None, kit_path: str | None = None) -> Job:
        """Запускает `python -m cncplan.cli <args>` (без оболочки) и следит за ним в потоке."""
        self.runs_root.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, "-m", "cncplan.cli", *args]
        with self.lock:
            twin = self.running_twin(kind, command, base, kit_path)
            if twin is not None:
                return twin
            job = Job(job_id=uuid4().hex[:12], kind=kind, command=command, snapshot=self.existing_runs(),
                      base=base, kit_path=kit_path)
            # Процесс стартует под замком: вторая задача того же комплекта не проскочит между проверкой и запуском.
            process = subprocess.Popen(
                command, cwd=self.repo_root, env=self.environment(), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
            )
            self.jobs[job.job_id] = job
        reader = threading.Thread(target=self.read_stderr, args=(job, process), daemon=True)
        reader.start()
        threading.Thread(target=self.wait, args=(job, process, reader), daemon=True).start()
        return job

    @staticmethod
    def read_stderr(job: Job, process: subprocess.Popen) -> None:
        """Копит stderr построчно, чтобы хвост был виден ещё до завершения."""
        for line in process.stderr:
            job.stderr.append(line)

    def wait(self, job: Job, process: subprocess.Popen, reader: threading.Thread) -> None:
        """Ждёт завершения процесса и фиксирует итог задачи."""
        job.stdout = process.stdout.read()
        code = process.wait()
        # stderr дочитывается в своём потоке: ждём его, чтобы текст ошибки был полным.
        reader.join(timeout=5)
        try:
            result = json.loads(job.stdout) if job.stdout.strip() else None
        except ValueError:
            result = None
        with self.lock:
            if isinstance(result, dict) and result.get("run_dir") and code in (0, 1):
                job.run_id = Path(result["run_dir"]).name
                job.state = "done"
            else:
                # Папка, найденная во время расчёта, могла оказаться чужой: перепроверяем по manifest.
                if job.run_id is not None and not self.owns(job, self.runs_root / job.run_id):
                    job.run_id = None
                self.detect_run(job)
                job.state = "failed"
                job.error = job.stderr_tail().strip() or f"Процесс завершился с кодом {code}"
            job.finished = time.monotonic()

    def detect_run(self, job: Job) -> None:
        """Находит папку прогона задачи: новая подпапка runs-root с events.jsonl, не занятая другой задачей."""
        if job.run_id is not None or not self.runs_root.is_dir():
            return
        taken = {other.run_id for other in self.jobs.values() if other is not job and other.run_id}
        for path in sorted(self.runs_root.iterdir(), key=lambda item: item.name):
            if not path.is_dir() or path.name in job.snapshot or path.name in taken:
                continue
            if not (path / "events.jsonl").is_file() or not self.owns(job, path):
                continue
            job.run_id = path.name
            return

    def kit_busy(self, folder: Path) -> bool:
        """Идёт расчёт комплекта из этой папки: её нельзя удалять, пока процесс читает файлы."""
        target = Path(folder).resolve()
        with self.lock:
            return any(job.state == "running" and job.kit_path and Path(job.kit_path).resolve() == target
                       for job in self.jobs.values())

    @staticmethod
    def owns(job: Job, path: Path) -> bool:
        """Папка прогона принадлежит задаче по manifest.json; нечитаемый manifest — пока нет."""
        manifest = read_json(path / "manifest.json")
        if not isinstance(manifest, dict):
            return False
        reused = manifest.get("reused_from")
        if job.kind == "rerun":
            return bool(reused) and Path(reused).name == job.base
        return not reused and same_path(manifest.get("kit"), job.kit_path)

    def status(self, job_id: str) -> dict | None:
        """Состояние задачи для GET /api/jobs/<id> или None, если задачи нет."""
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                return None
            if job.state == "running":
                self.detect_run(job)
            run_id = job.run_id
        events = []
        if run_id is not None:
            run_dir = self.runs_root / run_id
            events = enrich_events(run_dir, read_events(run_dir))
        return {
            "job_id": job.job_id, "kind": job.kind, "state": job.state, "run_id": run_id, "events": events,
            "elapsed_s": job.elapsed(), "error": job.error, "stderr_tail": job.stderr_tail(),
        }
