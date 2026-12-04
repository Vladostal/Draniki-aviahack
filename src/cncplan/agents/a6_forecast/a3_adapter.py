"""Как А3 читает результат А6 (U03: доступность -> применимость -> риск). ПРИМЕР/ЧЕРНОВИК для согласования.

Вызывать только на станках, уже прошедших доступность и технологическую применимость.
`risk=None` не считается нулевым риском: такой станок идёт последним среди допустимых и сопровождается вопросом.
"""
from __future__ import annotations

from dataclasses import dataclass

from cncplan.contracts.forecast import ForecastReport, MachineForecast

_ORDER = {"low": 0, "medium": 1, "unknown": 2, "high": 3}


@dataclass
class RiskChoice:
    machine_id: str | None
    risk_effect: str
    excluded_high: list[str]


def _key(f: MachineForecast):
    return (_ORDER[f.level], f.risk if f.risk is not None else 2.0, f.machine_id)


def choose_machine(applicable: list[str], report: ForecastReport) -> RiskChoice:
    """Выбор среди равноприменимых станков.

    1. high исключается, если есть замена с иным уровнем; 2. из оставшихся — наименьший уровень, затем риск;
    3. станок без оценки (unknown) выбирается только если лучше нет — тогда в risk_effect есть оговорка."""
    by = {f.machine_id: f for f in report.forecasts}
    cands = [by[m] for m in applicable if m in by]
    if not cands:
        return RiskChoice(None, "нет прогноза риска для применимых станков", [])
    non_high = [f for f in cands if f.level != "high"]
    pool = non_high or cands
    excluded = [f.machine_id for f in cands if f.level == "high"] if non_high else []
    best = min(pool, key=_key)
    if best.risk is None:
        text = f"{best.machine_id}: риск не определён ({best.status}), альтернатив с оценкой нет — вопрос технологу"
    else:
        text = f"{best.machine_id}: риск {best.risk:.3f} ({best.level})"
        if excluded:
            text = f"{', '.join(excluded)} high — исключён; " + text
        elif len(cands) > 1:
            text = "риск сравнён, выбран наименьший: " + text
    return RiskChoice(best.machine_id, text, excluded)
