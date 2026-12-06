"""Показатели заводского пилота (scripts/pilot_metrics.py) на SYNTHETIC-журналах."""

from scripts.pilot_metrics import Pilot, measure


def test_pilot_counts_spent_time_on_fallback_and_rejected_attempt():
    """Время ручной доработки и отклонённой попытки входит в затраты на принятый комплект."""
    pilot = Pilot.model_validate(
        {
            "data_type": "SYNTHETIC",
            "economics": {
                "labor_rub_per_hour": 120,
                "monthly_accepted": {"rerun": 10},
                "monthly_fixed_rub": 100,
                "setup_rub": 200,
            },
            "cases": [
                {
                    "id": "accepted",
                    "phase": "rerun",
                    "eligible": True,
                    "manual": {"accepted": True, "active_minutes": 60, "elapsed_minutes": 90, "variable_cost_rub": 0},
                    "cncplan": {
                        "accepted": True,
                        "active_minutes": 20,
                        "elapsed_minutes": 45,
                        "variable_cost_rub": 2,
                        "manual_fallback": True,
                        "readiness": "ready",
                        "draft_review": "critical_changes",
                    },
                },
                {
                    "id": "rejected",
                    "phase": "rerun",
                    "eligible": True,
                    "manual": {"accepted": False, "active_minutes": 30, "elapsed_minutes": 45, "variable_cost_rub": 0},
                    "cncplan": {
                        "accepted": False,
                        "active_minutes": 10,
                        "elapsed_minutes": 20,
                        "variable_cost_rub": 3,
                        "manual_fallback": False,
                        "readiness": "blocked",
                        "draft_review": "no_draft",
                    },
                },
                {"id": "unsupported", "phase": "rerun", "eligible": False},
            ],
        }
    )

    report = measure(pilot)
    rerun = report["phases"]["rerun"]
    assert rerun["eligible"]["rate"] == 2 / 3
    assert rerun["manual_fallback"]["rate"] == 0.5
    assert rerun["draft_review_coverage"]["rate"] == 0.5
    assert rerun["critical_false_ready"]["rate"] == 1
    assert rerun["paired"]["both_accepted"] == 1
    assert rerun["paired"]["median_active_minutes_saved"] == 40
    assert rerun["cncplan"]["cost_rub_per_accepted_before_fixed"] == 65
    assert report["scenario"]["monthly_capacity_hours_saved"] == 10
    assert report["scenario"]["first_year_valued_effect_rub"] == 12400


def test_missing_cost_and_pairs_are_not_zero():
    """Нет стоимости или парных замеров — показатель None, а не ноль."""
    report = measure(
        Pilot.model_validate(
            {
                "data_type": "SYNTHETIC",
                "economics": {"labor_rub_per_hour": 120, "monthly_accepted": {"run": 2}},
                "cases": [
                    {
                        "id": "unpaired",
                        "phase": "run",
                        "eligible": True,
                        "cncplan": {
                            "accepted": True,
                            "active_minutes": 20,
                            "elapsed_minutes": 45,
                            "manual_fallback": False,
                        },
                    }
                ],
            }
        )
    )

    assert report["phases"]["run"]["cncplan"]["cost_rub_per_accepted_before_fixed"] is None
    assert report["phases"]["run"]["critical_false_ready"]["rate"] is None
    assert report["phases"]["run"]["paired"]["median_active_minutes_saved"] is None
    assert report["scenario"] is None
