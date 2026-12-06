"""Монотонное время прогона и CPU-время потока каждого этапа."""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Lock
from time import perf_counter_ns, process_time_ns, thread_time_ns

try:
    import resource
except ImportError:  # Windows: модуля resource нет, пиковая память не измеряется
    resource = None


def milliseconds(start: int, end: int) -> float:
    """Интервал между отметками perf_counter_ns в миллисекундах (три знака)."""
    return round((end - start) / 1_000_000, 3)


class RunTiming:
    """Замер прогона: этапы агентов (время и CPU потока), промежуточные отметки и пиковая память."""

    def __init__(self) -> None:
        """Отсчёт идёт от создания объекта: стенное время и CPU процесса."""
        self.start = perf_counter_ns()
        self.cpu_start = process_time_ns()
        self.stages: list[dict] = []
        self.milestones: dict[str, float] = {}
        self._lock = Lock()

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        """Замеряет этап name; сбой внутри записывается как status = error и пробрасывается дальше."""
        start, cpu_start = perf_counter_ns(), thread_time_ns()
        status = "ok"
        try:
            yield
        except BaseException:
            status = "error"
            raise
        finally:
            end, cpu_end = perf_counter_ns(), thread_time_ns()
            with self._lock:
                self.stages.append(
                    {
                        "stage": name,
                        "status": status,
                        "start_ms": milliseconds(self.start, start),
                        "wall_ms": milliseconds(start, end),
                        "thread_cpu_ms": milliseconds(cpu_start, cpu_end),
                    }
                )

    def mark(self, name: str) -> None:
        """Отметка «сколько прошло от старта прогона» под именем name."""
        self.milestones[name] = milliseconds(self.start, perf_counter_ns())

    def snapshot(self) -> dict:
        """Итог замера для timing.json; этапы по времени начала."""
        peak_rss = None
        if resource is not None and sys.platform in {"darwin", "linux"}:
            raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            peak_rss = raw if sys.platform == "darwin" else raw * 1024
        return {
            "wall_ms": milliseconds(self.start, perf_counter_ns()),
            "process_cpu_ms": milliseconds(self.cpu_start, process_time_ns()),
            "process_peak_rss_bytes": peak_rss,
            "milestones_ms": self.milestones,
            "stages": sorted(self.stages, key=lambda stage: stage["start_ms"]),
        }
