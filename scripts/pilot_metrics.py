"""Считает показатели заводского пилота по журналу ручных и парных замеров."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool

Phase = Literal["run", "rerun"]
Nonnegative = Annotated[FiniteFloat, Field(ge=0)]
Review = Literal["accepted_clean", "critical_changes", "critical_rejection", "no_draft"]


class Trial(BaseModel):
    """Замер работы до принятия комплекта либо до установленного срока оценки."""

    model_config = ConfigDict(extra="forbid")

    accepted: StrictBool
    active_minutes: Nonnegative
    elapsed_minutes: Nonnegative
    variable_cost_rub: Nonnegative | None = None


class AssistedTrial(Trial):
    """Результат программы и решение технолога по первому черновику."""

    manual_fallback: StrictBool
    readiness: Literal["ready", "review_required", "blocked", "not_evaluated", "invalid"] | None = None
    draft_review: Review | None = None


class Case(BaseModel):
    """Сопоставимое задание с результатами обоих способов или одного из них."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    phase: Phase
    eligible: StrictBool
    manual: Trial | None = None
    cncplan: AssistedTrial | None = None


class Economics(BaseModel):
    """Заводская ставка и сценарий месячного объёма принятых комплектов."""

    model_config = ConfigDict(extra="forbid")

    labor_rub_per_hour: Nonnegative
    monthly_accepted: dict[Phase, Nonnegative] = Field(default_factory=dict)
    monthly_fixed_rub: Nonnegative | None = None
    setup_rub: Nonnegative | None = None


class Pilot(BaseModel):
    """В журнале смешиваются только данные одного происхождения."""

    model_config = ConfigDict(extra="forbid")

    data_type: Literal["ACTUAL", "SYNTHETIC"]
    cases: list[Case] = Field(min_length=1)
    economics: Economics | None = None


def rate(count: int, total: int) -> dict:
    """Доля: число, всего и отношение (None при пустой выборке)."""
    return {"count": count, "total": total, "rate": count / total if total else None}


def trial_metrics(trials: list[Trial], economics: Economics | None) -> dict:
    """Доля принятых комплектов, активное время и стоимость на один принятый комплект."""
    accepted = sum(trial.accepted for trial in trials)
    active = sum(trial.active_minutes for trial in trials)
    variable = [trial.variable_cost_rub for trial in trials]
    cost = None
    if accepted and economics is not None and all(value is not None for value in variable):
        cost = (active / 60 * economics.labor_rub_per_hour + sum(variable)) / accepted
    return {
        "accepted": rate(accepted, len(trials)),
        "active_minutes_per_accepted": active / accepted if accepted else None,
        "cost_rub_per_accepted_before_fixed": cost,
    }


def phase_metrics(cases: list[Case], economics: Economics | None) -> dict:
    """Показатели этапа (запуск или пересчёт): охват, первый проход, ручной и парный замеры."""
    eligible = [case for case in cases if case.eligible]
    manual = [case.manual for case in eligible if case.manual is not None]
    assisted = [case.cncplan for case in eligible if case.cncplan is not None]
    pairs = [(case.manual, case.cncplan) for case in eligible if case.manual is not None and case.cncplan is not None]
    complete = [(before, after) for before, after in pairs if before.accepted and after.accepted]
    paired_before = trial_metrics([before for before, _ in pairs], economics)
    paired_after = trial_metrics([after for _, after in pairs], economics)
    reviewed = [trial for trial in assisted if trial.draft_review not in {None, "no_draft"}]
    reviewed_ready = [trial for trial in reviewed if trial.readiness == "ready"]
    return {
        "eligible": rate(len(eligible), len(cases)),
        "coverage": rate(len(assisted), len(eligible)),
        "manual_fallback": rate(sum(trial.manual_fallback for trial in assisted), len(assisted)),
        "first_pass": rate(sum(trial.draft_review == "accepted_clean" for trial in reviewed), len(reviewed)),
        "draft_review_coverage": rate(len(reviewed), len(assisted)),
        "critical_false_ready": rate(
            sum(trial.draft_review != "accepted_clean" for trial in reviewed_ready), len(reviewed_ready)
        ),
        "manual": trial_metrics(manual, economics),
        "cncplan": trial_metrics(assisted, economics),
        "paired": {
            "attempted": len(pairs),
            "both_accepted": len(complete),
            "manual": paired_before,
            "cncplan": paired_after,
            "median_active_minutes_saved": (
                median(before.active_minutes - after.active_minutes for before, after in complete) if complete else None
            ),
            "median_elapsed_minutes_saved": (
                median(before.elapsed_minutes - after.elapsed_minutes for before, after in complete)
                if complete
                else None
            ),
        },
    }


def scenario(phases: dict, economics: Economics | None) -> dict | None:
    """Месячный и годовой эффект по заданным объёмам; None, если данных для расчёта не хватает."""
    if economics is None or not economics.monthly_accepted:
        return None
    monthly_hours, monthly_value = 0.0, 0.0
    missing_cost = False
    for phase, volume in economics.monthly_accepted.items():
        if volume == 0:
            continue
        comparison = phases[phase]["paired"]
        before, after = comparison["manual"], comparison["cncplan"]
        before_minutes, after_minutes = before["active_minutes_per_accepted"], after["active_minutes_per_accepted"]
        if before_minutes is None or after_minutes is None:
            return None
        monthly_hours += volume * (before_minutes - after_minutes) / 60
        before_cost = before["cost_rub_per_accepted_before_fixed"]
        after_cost = after["cost_rub_per_accepted_before_fixed"]
        if before_cost is None or after_cost is None:
            missing_cost = True
        else:
            monthly_value += volume * (before_cost - after_cost)
    fixed = economics.monthly_fixed_rub
    monthly_net = monthly_value - fixed if not missing_cost and fixed is not None else None
    setup = economics.setup_rub
    return {
        "monthly_accepted": economics.monthly_accepted,
        "monthly_capacity_hours_saved": monthly_hours,
        "monthly_valued_effect_before_fixed_rub": None if missing_cost else monthly_value,
        "monthly_valued_effect_after_fixed_rub": monthly_net,
        "first_year_valued_effect_rub": 12 * monthly_net - setup
        if monthly_net is not None and setup is not None
        else None,
    }


def measure(pilot: Pilot) -> dict:
    """Проверяет уникальность пар id и phase и считает показатели обоих этапов."""
    keys = {(case.id, case.phase) for case in pilot.cases}
    if len(keys) != len(pilot.cases):
        raise ValueError("Повторяется пара id и phase.")
    phases = {
        phase: phase_metrics([case for case in pilot.cases if case.phase == phase], pilot.economics)
        for phase in ("run", "rerun")
    }
    return {"data_type": pilot.data_type, "phases": phases, "scenario": scenario(phases, pilot.economics)}


def main() -> None:
    """Точка входа: читает журнал пилота и выводит отчёт JSON."""
    parser = argparse.ArgumentParser(description="Собрать KPI из журнала заводского пилота CNC Plan.")
    parser.add_argument("input", type=Path, help="Журнал замеров в JSON")
    parser.add_argument("--out", type=Path, help="Путь к отчёту JSON. По умолчанию выводится в терминал")
    args = parser.parse_args()
    try:
        report = measure(Pilot.model_validate_json(args.input.read_text(encoding="utf-8-sig")))
        content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(content + "\n", encoding="utf-8")
        else:
            print(content)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
