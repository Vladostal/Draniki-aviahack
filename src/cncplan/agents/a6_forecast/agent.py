"""Адаптер A6 для раннера: `cncplan.agents.a6_forecast.agent:run`.

Все входные данные берутся только из комплекта ctx.kit: A08, A09, новые показания (telemetry),
список станков из A05_01 и момент прогноза из Задания (ctx.as_of). LLM здесь не вызывается.
"""

from __future__ import annotations

from csv import Error as CSVError
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.forecast import ForecastReport, MachineForecast
from cncplan.io.kit_loader import Kit

from .load import HORIZON_H, HOUR, active_failure_id, data_types, fmt_ts, machine_ids, parse_ts, read_a08, read_a09
from .report import envelope, write_outputs
from .status import STALE_BLOCK_S, failure_status

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext

INPUT_ERRORS = (OSError, ValueError, TypeError, KeyError, CSVError)
FORECAST_INPUTS = {"A08": "a08_sha256", "A09": "a09_sha256", "telemetry": "new_readings_sha256"}


def telemetry_files(kit: Kit) -> list[Path]:
    """Файлы показаний комплекта: история A08 и, если переданы, новые показания."""
    return [kit.path(key) for key in ("A08", "telemetry") if key in kit.files]


def forecast_machines(kit: Kit) -> list[str]:
    """Станки для прогноза: станки со шпинделем из A05_01 и станки из телеметрии, известные комплекту."""
    seen = set()
    for path in telemetry_files(kit):
        try:
            seen.update(machine_ids(path))
        except INPUT_ERRORS:
            # Ошибка чтения показаний обрабатывается при расчёте A6. Список станков берём из A05_01.
            continue
    return sorted(set(kit.machine_tool_ids()) | (seen & kit.machines.keys()))


def unavailable_forecast(kit: Kit, as_of: datetime | str, reason: str) -> Envelope[ForecastReport]:
    """Возвращает подтверждённые отказы и неизвестные риски без обучения модели."""
    at = parse_ts(as_of)
    moment = fmt_ts(at)
    calc = datetime.now(UTC)
    machines = forecast_machines(kit)
    events, latest, input_errors, origins = [], {}, {}, set()
    for key in FORECAST_INPUTS:
        if key not in kit.files:
            continue
        path = kit.path(key)
        try:
            if key == "A09":
                events = read_a09(path)
            else:
                # Новые показания заменяют совпавшую историческую строку.
                for row in read_a08(path):
                    if row["ts"] <= at:
                        order = (row["ts"], key == "telemetry")
                        saved = latest.get(row["machine_id"])
                        if saved is None or order >= saved[0]:
                            latest[row["machine_id"]] = (order, row)
            if origin := data_types(path):
                origins.update(origin.split("|"))
        except INPUT_ERRORS as error:
            input_errors[key] = str(error)

    forecasts = []
    questions = [
        Question(
            qid="A6-MODEL-UNAVAILABLE",
            origin_agent="A6",
            severity="warn",
            text=f"Прогноз риска на {moment} недоступен: {reason}.",
            what_to_clarify="Проверить входы A08/A09 и возможность расчёта прогноза.",
            default_assumed="A3 учитывает подтверждённые отказы, риск остальных станков считается неизвестным.",
        )
    ]
    for machine in machines:
        event_id = active_failure_id(events, machine, at)
        row = latest.get(machine, (None, None))[1]
        if event_id or (row and row["state"] == "FAILURE" and at - row["ts"] <= STALE_BLOCK_S):
            source = f"событие A09 {event_id}" if event_id else f"состояние FAILURE в {row['src']}"
            forecast, question = failure_status(machine, at, calc, source)
            questions.append(question)
        else:
            forecast = MachineForecast(
                machine_id=machine,
                as_of=moment,
                calc_time=calc,
                horizon_end=fmt_ts(at + HORIZON_H * HOUR),
                status="insufficient_data",
                level="unknown",
                data_flags=["forecast_unavailable"],
                question=f"{machine}: риск на 24 ч не рассчитан. {reason}.",
            )
        forecasts.append(forecast)
    inputs = {field: kit.files[key].sha256 for key, field in FORECAST_INPUTS.items() if key in kit.files}
    report = ForecastReport(
        agent="A6",
        as_of=moment,
        data_type="|".join(sorted(origins)) or None,
        forecasts=forecasts,
        questions=questions,
        metrics={"not_validated": reason},
        inputs={"machines": machines, **inputs},
        data_quality={"forecast_unavailable": reason, "input_errors": input_errors},
    )
    return envelope(report, [kit.files[key].model_copy() for key in FORECAST_INPUTS if key in kit.files])


def forecast_kit(kit: Kit, as_of: datetime | str) -> Envelope[ForecastReport]:
    """Прогноз по комплекту на момент as_of; sources — A08, A09 и новые показания из kit.files."""
    if missing := sorted({"A08", "A09"} - kit.files.keys()):
        return unavailable_forecast(kit, as_of, f"в комплекте нет {', '.join(missing)}")
    from .pipeline import run_a6

    rep = run_a6(
        kit.path("A08"),
        kit.path("A09"),
        as_of,
        forecast_machines(kit),
        new_readings=kit.path("telemetry") if "telemetry" in kit.files else None,
        calc_time=datetime.now(UTC),
    )
    keys = ["A08", "A09"] + (["telemetry"] if "telemetry" in kit.files else [])
    return envelope(rep, [kit.files[key].model_copy() for key in keys])


def run(ctx: RunContext) -> Envelope[ForecastReport]:
    """Входная точка A6: прогноз на ctx.as_of; отчёт по метрикам и строки A07_02 — в run_dir/a6."""
    env = forecast_kit(ctx.kit, ctx.as_of)
    write_outputs(env, ctx.run_dir / "a6")
    return env
