"""Загрузка A08/A09 по правилу U06 и отсечка по as_of.

Все моменты времени хранятся как целые секунды Unix-эпохи, полученные из
timezone-aware ISO-строк (наивное время — ошибка, U06 требует +03:00).
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

TZ = timezone(timedelta(hours=3))  # UTC+03:00 по U06
HOUR = 3600
HORIZON_H = 24

STATES = ("RUN", "IDLE", "FAILURE", "PLANNED_MAINT", "OTHER_STOP")
EVENT_TYPES = ("FAILURE", "PLANNED_MAINT", "OTHER_STOP")
A08_COLS = (
    "machine_id",
    "timestamp",
    "state",
    "operating_hours_h",
    "spindle_load_pct",
    "spindle_temp_c",
    "vibration_rms_mm_s",
    "warning_count",
)


def parse_ts(value: str | datetime) -> int:
    """ISO-время с часовым поясом -> секунды эпохи. Наивное время отвергается."""
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).strip())
    if dt.tzinfo is None:
        raise ValueError(f"Время без часового пояса (нужно +03:00 по U06): {value!r}")
    return int(dt.timestamp())


def fmt_ts(sec: int) -> str:
    """Секунды эпохи -> ISO с +03:00."""
    return datetime.fromtimestamp(sec, TZ).isoformat()


def sha256_file(path: Path) -> str:
    """SHA-256 файла: фиксирует, на каких именно данных посчитан прогноз."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_u06(path: Path) -> list[dict]:
    """CSV: UTF-8 с BOM, запятая."""
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@dataclass
class Series:
    """Телеметрия одного станка, отсортированная по времени."""

    machine_id: str
    ts: np.ndarray  # int64, секунды
    state: list[str]
    hours: np.ndarray  # наработка operating_hours_h, ч
    load: np.ndarray
    temp: np.ndarray
    vib: np.ndarray
    warn: np.ndarray

    def __len__(self) -> int:
        """Число строк телеметрии станка."""
        return len(self.ts)


@dataclass(frozen=True)
class Event:
    """Событие журнала A09 (FAILURE, PLANNED_MAINT или OTHER_STOP)."""

    event_id: str
    machine_id: str
    start: int
    end: int | None  # None — событие не завершено на момент as_of
    type: str


@dataclass
class Telemetry:
    """Набор нормализованных строк A08 всех станков."""

    rows: list[dict] = field(default_factory=list)  # нормализованные строки A08

    def series(self) -> dict[str, Series]:
        """Раскладывает строки по станкам и сортирует каждую серию по времени."""
        import numpy as np

        out: dict[str, Series] = {}
        by: dict[str, list[dict]] = {}
        for r in self.rows:
            by.setdefault(r["machine_id"], []).append(r)
        for m, rs in sorted(by.items()):
            rs = sorted(rs, key=lambda r: r["ts"])
            out[m] = Series(
                m,
                np.array([r["ts"] for r in rs], dtype=np.int64),
                [r["state"] for r in rs],
                np.array([r["hours"] for r in rs], float),
                np.array([r["load"] for r in rs], float),
                np.array([r["temp"] for r in rs], float),
                np.array([r["vib"] for r in rs], float),
                np.array([r["warn"] for r in rs], float),
            )
        return out


def read_a08(path: Path) -> list[dict]:
    """A08 -> список нормализованных строк (с ts в секундах)."""
    rows = []
    for i, r in enumerate(read_u06(path), start=2):
        miss = [c for c in A08_COLS if c not in r]
        if miss:
            raise ValueError(f"{path}: нет колонок {miss}")
        if r["state"] not in STATES:
            raise ValueError(f"{path}:{i}: неизвестное состояние {r['state']!r}")
        rows.append(
            {
                "machine_id": r["machine_id"],
                "ts": parse_ts(r["timestamp"]),
                "state": r["state"],
                "hours": float(r["operating_hours_h"]),
                "load": float(r["spindle_load_pct"]),
                "temp": float(r["spindle_temp_c"]),
                "vib": float(r["vibration_rms_mm_s"]),
                "warn": float(r["warning_count"]),
                "src": f"{Path(path).name}:{i}",
            }
        )
    return rows


def read_a09(path: Path) -> list[Event]:
    """A09 -> события; пустой ended_at означает «ещё идёт»."""
    ev = []
    for i, r in enumerate(read_u06(path), start=2):
        if r["event_type"] not in EVENT_TYPES:
            raise ValueError(f"{path}:{i}: неизвестный тип события {r['event_type']!r}")
        end = parse_ts(r["ended_at"]) if (r.get("ended_at") or "").strip() else None
        ev.append(Event(r["event_id"], r["machine_id"], parse_ts(r["started_at"]), end, r["event_type"]))
    return ev


def cut_rows(rows: list[dict], as_of: int) -> list[dict]:
    """Отсечка A08: оставляем timestamp <= as_of (U09)."""
    return [r for r in rows if r["ts"] <= as_of]


def cut_events(events: list[Event], as_of: int) -> list[Event]:
    """Отсечка A09: событие с started_at > as_of отбрасывается; ended_at > as_of скрывается (None),
    потому что на момент as_of конец события неизвестен."""
    out = []
    for e in events:
        if e.start > as_of:
            continue
        end = e.end if (e.end is not None and e.end <= as_of) else None
        out.append(Event(e.event_id, e.machine_id, e.start, end, e.type))
    return out


def active_failure_id(events: list[Event], machine: str, as_of: int) -> str | None:
    """Возвращает номер события A09 для отказа, активного на момент прогноза."""
    for event in events:
        if (
            event.type == "FAILURE"
            and event.machine_id == machine
            and event.start <= as_of
            and (event.end is None or as_of < event.end)
        ):
            return event.event_id
    return None


def machine_ids(*paths: Path) -> set[str]:
    """Станки, у которых есть строки в файлах формата A08."""
    return {r["machine_id"] for path in paths for r in read_u06(path)}


def data_types(*paths: Path) -> str | None:
    """Значения столбца data_type (U06) во входных файлах: «SYNTHETIC» или перечень через «|».

    None — столбца нет ни в одном файле, происхождение данных не указано.
    """
    values = {(r.get("data_type") or "").strip() for path in paths for r in read_u06(path) if "data_type" in r}
    values.discard("")
    return "|".join(sorted(values)) or None
