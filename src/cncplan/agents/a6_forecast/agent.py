"""Адаптер A6 для раннера: `cncplan.agents.a6_forecast.agent:run`.

Все входные данные берутся только из комплекта ctx.kit: A08, A09, новые показания (telemetry),
список станков из A05_01 и момент прогноза из Задания (ctx.as_of). LLM здесь не вызывается.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from cncplan.contracts.common import Envelope
from cncplan.contracts.forecast import ForecastReport
from cncplan.io.kit_loader import Kit

from .load import machine_ids
from .report import envelope, write_outputs

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext


def telemetry_files(kit: Kit) -> list[Path]:
    """Файлы показаний комплекта: история A08 и, если переданы, новые показания."""
    return [kit.path("A08")] + ([kit.path("telemetry")] if "telemetry" in kit.files else [])


def forecast_machines(kit: Kit) -> list[str]:
    """Станки для прогноза: станки со шпинделем из A05_01 и станки из телеметрии, известные комплекту."""
    seen = machine_ids(*telemetry_files(kit))
    return sorted(set(kit.machine_tool_ids()) | (seen & kit.machines.keys()))


def forecast_kit(kit: Kit, as_of: datetime | str) -> Envelope[ForecastReport]:
    """Прогноз по комплекту на момент as_of; sources — A08, A09 и новые показания из kit.files."""
    from .pipeline import run_a6

    rep = run_a6(kit.path("A08"), kit.path("A09"), as_of, forecast_machines(kit),
                 new_readings=kit.path("telemetry") if "telemetry" in kit.files else None,
                 calc_time=datetime.now(timezone.utc))
    keys = ["A08", "A09"] + (["telemetry"] if "telemetry" in kit.files else [])
    return envelope(rep, [kit.files[key].model_copy() for key in keys])


def run(ctx: "RunContext") -> Envelope[ForecastReport]:
    """Входная точка A6: прогноз на ctx.as_of; отчёт по метрикам и строки A07_02 — в run_dir/a6."""
    env = forecast_kit(ctx.kit, ctx.as_of)
    write_outputs(env, ctx.run_dir / "a6")
    return env
