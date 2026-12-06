"""Причинные признаки: для момента t используются только строки с timestamp <= t.

Абсолютная наработка в признаки не входит — только приращение за 24 ч.
"""

from __future__ import annotations

import numpy as np

from .load import HOUR, Series

CAP_H = 336.0  # потолок «часов с последнего события», 14 суток
MIN_SLOPE_PTS = 3

BASE_FEATURES = [
    "vib",
    "temp",
    "load",
    "warn",
    "vib_max_24h",
    "vib_mean_12h",
    "vib_mean_24h",
    "vib_slope_24h",
    "vib_delta_12h",
    "temp_mean_24h",
    "temp_slope_24h",
    "load_mean_24h",
    "warn_sum_12h",
    "warn_sum_24h",
    "vib_ratio_7d",
    "share_run_24h",
    "share_idle_24h",
    "share_stop_24h",
    "hours_since_failure",
    "hours_since_maint",
    "d_hours_24h",
]
RU = {
    "vib": "вибрация RMS, текущая",
    "temp": "температура шпинделя, текущая",
    "load": "нагрузка шпинделя, текущая",
    "warn": "предупреждения, текущие",
    "vib_max_24h": "вибрация, максимум за 24 ч",
    "vib_mean_12h": "вибрация, среднее за 12 ч",
    "vib_mean_24h": "вибрация, среднее за 24 ч",
    "vib_slope_24h": "вибрация, наклон за 24 ч",
    "vib_delta_12h": "вибрация, изменение за 12 ч",
    "temp_mean_24h": "температура, среднее за 24 ч",
    "temp_slope_24h": "температура, наклон за 24 ч",
    "load_mean_24h": "нагрузка, среднее за 24 ч",
    "warn_sum_12h": "предупреждения, сумма за 12 ч",
    "warn_sum_24h": "предупреждения, сумма за 24 ч",
    "vib_ratio_7d": "вибрация к медиане за 7 сут",
    "share_run_24h": "доля RUN за 24 ч",
    "share_idle_24h": "доля IDLE за 24 ч",
    "share_stop_24h": "доля ТО и прочих остановок за 24 ч",
    "hours_since_failure": "часов с последнего отказа",
    "hours_since_maint": "часов с последнего планового ТО",
    "d_hours_24h": "прирост наработки за 24 ч",
}


def feature_names(machines: list[str]) -> list[str]:
    """Имена признаков: базовые и индикаторы станков machine_<id>."""
    return BASE_FEATURES + [f"machine_{m}" for m in machines]


def _slope_per_h(ts: np.ndarray, y: np.ndarray) -> float:
    """Наклон линейного тренда за час; NaN, если точек меньше MIN_SLOPE_PTS."""
    if len(ts) < MIN_SLOPE_PTS:
        return float("nan")
    x = (ts - ts[-1]) / HOUR
    return float(np.polyfit(x, y, 1)[0])


def _since(state: list[str], ts: np.ndarray, t: int, target: str) -> float:
    """Часов с последней строки в состоянии target (не больше CAP_H)."""
    for j in range(len(state) - 1, -1, -1):
        if state[j] == target:
            return min((t - int(ts[j])) / HOUR, CAP_H)
    return CAP_H


def features_at(s: Series, t: int, machines: list[str]) -> tuple[np.ndarray | None, list[str]]:
    """Вектор признаков станка на момент t. (None, [причина]) — если истории мало.

    Флаги: operating_hours_reset (счётчик уменьшился в окне 24 ч), nan_features:N.
    """
    idx = int(np.searchsorted(s.ts, t, side="right")) - 1
    if idx < 0:
        return None, ["insufficient_history"]
    # Дальше работаем ТОЛЬКО со срезом [:idx+1] — будущие строки физически недоступны.
    ts, vib, temp, load, warn, hrs = (a[: idx + 1] for a in (s.ts, s.vib, s.temp, s.load, s.warn, s.hours))
    state = s.state[: idx + 1]
    assert ts[-1] <= t
    flags: list[str] = []
    anchor24 = int(np.searchsorted(ts, t - 24 * HOUR, side="right")) - 1
    if anchor24 < 0:
        return None, ["insufficient_history"]

    def win(h):
        """Индекс первой строки окна (t-h, t]."""
        return int(np.searchsorted(ts, t - h * HOUR, side="right"))

    lo24, lo12, lo7d = win(24), win(12), win(7 * 24)
    a12 = int(np.searchsorted(ts, t - 12 * HOUR, side="right")) - 1
    med7 = float(np.median(vib[lo7d:]))
    w24 = state[lo24:]
    n24 = max(len(w24), 1)

    # приращение наработки; уменьшение счётчика в окне — сброс, приращение = NaN
    seg = hrs[anchor24:]
    if np.any(np.diff(seg) < 0):
        d_hours = float("nan")
        flags.append("operating_hours_reset")
    else:
        d_hours = float(seg[-1] - seg[0])

    v = {
        "vib": vib[-1],
        "temp": temp[-1],
        "load": load[-1],
        "warn": warn[-1],
        "vib_max_24h": vib[lo24:].max(),
        "vib_mean_12h": vib[lo12:].mean(),
        "vib_mean_24h": vib[lo24:].mean(),
        "vib_slope_24h": _slope_per_h(ts[lo24:], vib[lo24:]),
        "vib_delta_12h": float(vib[-1] - vib[a12]) if a12 >= 0 else float("nan"),
        "temp_mean_24h": temp[lo24:].mean(),
        "temp_slope_24h": _slope_per_h(ts[lo24:], temp[lo24:]),
        "load_mean_24h": load[lo24:].mean(),
        "warn_sum_12h": warn[lo12:].sum(),
        "warn_sum_24h": warn[lo24:].sum(),
        "vib_ratio_7d": float(vib[-1] / med7) if med7 > 0 else float("nan"),
        "share_run_24h": w24.count("RUN") / n24,
        "share_idle_24h": w24.count("IDLE") / n24,
        "share_stop_24h": (w24.count("OTHER_STOP") + w24.count("PLANNED_MAINT")) / n24,
        "hours_since_failure": _since(state, ts, t, "FAILURE"),
        "hours_since_maint": _since(state, ts, t, "PLANNED_MAINT"),
        "d_hours_24h": d_hours,
    }
    x = np.array([v[k] for k in BASE_FEATURES] + [1.0 if s.machine_id == m else 0.0 for m in machines], float)
    n_nan = int(np.isnan(x).sum())
    if n_nan:
        flags.append(f"nan_features:{n_nan}")
    return x, flags
