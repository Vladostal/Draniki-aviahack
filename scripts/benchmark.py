"""Запускает CLI на одинаковых комплектах и сравнивает профили моделей."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns

from cncplan.io.kit_loader import participant_path
from cncplan.llm.provider import API_KEYS, read_llm_environment

if __package__:
    from .benchmark_summary import write_summary
    from .measure_run import load_config, read_run, write_report
else:
    from benchmark_summary import write_summary
    from measure_run import load_config, read_run, write_report


@dataclass(frozen=True)
class Profile:
    """Профиль запуска: флаги CLI и верхняя оценка запросов LLM на один прогон."""

    name: str
    flags: list[str]
    max_calls_per_run: int
    provider_override: str | None = None
    api_provider: str | None = None


def profile(value: str) -> Profile:
    """Разбирает аргумент --profile: offline, qwen, qwen-a6 или профиль Claude с моделями."""
    if value == "offline":
        return Profile(value, ["--llm", "none"], 0)
    if value == "qwen":
        return Profile(value, ["--llm", "qwen"], 3, api_provider="qwen")
    if value == "qwen-a6":
        return Profile(value, ["--forecast-provider", "qwen"], 1, "none", api_provider="qwen")
    name, separator, models = value.partition("=")
    models = [model.strip() for model in models.split(",")]
    if not separator or not name or name == "offline" or ":" in name or len(models) > 3 or not all(models):
        raise argparse.ArgumentTypeError(
            "Укажите offline, qwen, qwen-a6, имя=модель_A6 или имя=модель_A1,модель_A3[,модель_A6]"
        )
    if len(models) == 1:
        return Profile(
            name,
            ["--forecast-model", models[0], "--forecast-provider", "anthropic"],
            1,
            "none",
            api_provider="anthropic",
        )
    flags = ["--llm", "anthropic"]
    for flag, model in zip(("--norms-model", "--route-model", "--forecast-model"), models, strict=False):
        flags.extend((flag, model))
    return Profile(name, flags, 3, api_provider="anthropic")


def main() -> int:
    """Прогоняет комплекты по профилям, пишет metrics.json и краткий отчёт."""
    parser = argparse.ArgumentParser(description="Бенчмарк цепочки из шести агентов CNC Plan")
    parser.add_argument("--kit", action="append", required=True, type=Path)
    parser.add_argument("--common", type=Path)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument(
        "--profile",
        type=profile,
        action="append",
        metavar="ПРОФИЛЬ",
        help=(
            "offline, qwen, qwen-a6 или профиль Claude в формате имя=модель_A6 либо имя=модель_A1,модель_A3[,модель_A6]"
        ),
    )
    parser.add_argument(
        "--max-api-calls", type=int, help="Остановиться до запуска, если план может превысить лимит запросов LLM"
    )
    parser.add_argument("--rerun-set", action="append", default=[])
    parser.add_argument("--rerun-change", action="append", default=[], type=Path)
    parser.add_argument(
        "--refresh-forecast-explanation", action="store_true", help="При rerun замерить свежий вызов LLM для A6"
    )
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--out", type=Path, help="Новая папка отчёта, по умолчанию runs/benchmark-*")
    args = parser.parse_args()
    profiles = args.profile or [profile("offline")]
    if args.repeat < 1 or len({config.name for config in profiles}) != len(profiles):
        parser.error("Число повторов должно быть положительным, имена профилей должны быть уникальными")
    phases = 2 if args.rerun_set or args.rerun_change else 1
    max_calls = len(args.kit) * args.repeat * phases * sum(config.max_calls_per_run for config in profiles)
    if args.max_api_calls is not None and max_calls > args.max_api_calls:
        parser.error(f"Верхняя оценка запросов LLM — {max_calls}, заданный лимит — {args.max_api_calls}")
    env_settings = read_llm_environment()
    for config in profiles:
        if config.api_provider and not env_settings[key_name := API_KEYS[config.api_provider]]:
            parser.error(f"Для профиля {config.name} нужен {key_name} в окружении или в .env")
    try:
        reference = load_config(args.reference)
        kits = [participant_path(kit) for kit in args.kit]
        common = ["--common", str(participant_path(args.common))] if args.common else []
        edit_flags = [flag for value in args.rerun_set for flag in ("--set", value)]
        edit_flags += [flag for path in args.rerun_change for flag in ("--change", str(participant_path(path)))]
        if args.refresh_forecast_explanation and edit_flags:
            edit_flags.append("--refresh-forecast-explanation")
        output = participant_path(args.out or Path("runs"))
        if args.out:
            output.mkdir(parents=True)
        else:
            output.mkdir(parents=True, exist_ok=True)
            output = Path(tempfile.mkdtemp(prefix="benchmark-", dir=output))
    except (OSError, ValueError) as error:
        parser.error(str(error))

    rows, failures = [], []
    runs = output / "runs"
    runs.mkdir()

    def execute(command: list[str], context: dict, env: dict[str, str] | None) -> dict | None:
        """Запускает одну команду CLI и добавляет строку замера или запись об ошибке."""
        previous = set(runs.iterdir())
        started = perf_counter_ns()
        result = subprocess.run(
            [sys.executable, "-m", "cncplan", *command, "--output", str(runs)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            env=env,
        )
        elapsed = round((perf_counter_ns() - started) / 1_000_000, 3)
        try:
            info = json.loads(result.stdout)
            run_path = Path(info["run_dir"])
        except (KeyError, ValueError, OSError, TypeError) as error:
            message = result.stderr.strip() or str(error)
            failures.append(context | {"exit_code": result.returncode, "error": message, "command_wall_ms": elapsed})
            print(f"{context['profile']} {context['phase']} {context['kit']}: {message}", file=sys.stderr)
            # При ошибке CLI может сохранить манифест и метрики API без итоговой строки в stdout.
            saved = [path for path in set(runs.iterdir()) - previous if (path / "manifest.json").is_file()]
            if len(saved) != 1:
                return None
            run_path = saved[0]
        row = read_run(run_path, reference)
        row.update(context, command_wall_ms=elapsed, exit_code=result.returncode)
        rows.append(row)
        print(
            f"{row['profile']} {row['phase']} #{row['repeat']} {row['part_id']}: {row['status']}, {elapsed:.0f} мс",
            file=sys.stderr,
        )
        return row

    limit = "выключен" if args.max_api_calls is None else str(args.max_api_calls)
    print(f"Верхняя оценка запросов LLM — {max_calls}. Заданный лимит — {limit}.", file=sys.stderr)
    # Профили чередуются внутри повтора, чтобы снизить влияние нагрузки на сравнение.
    for kit in kits:
        for repeat in range(1, args.repeat + 1):
            for config in profiles:
                env = (
                    os.environ | {"CNCPLAN_LLM_PROVIDER": config.provider_override}
                    if config.provider_override
                    else None
                )
                context = {"profile": config.name, "kit": str(kit), "repeat": repeat}
                base = execute(["run", "--kit", str(kit), *common, *config.flags], context | {"phase": "run"}, env)
                if not edit_flags or base is None or base["exit_code"]:
                    continue
                execute(
                    ["rerun", "--base", base["run_dir"], *edit_flags],
                    context
                    | {
                        "phase": "rerun",
                        "refresh_forecast_explanation": args.refresh_forecast_explanation,
                    },
                    env,
                )
    write_report(output, rows, failures)
    exit_code = int(bool(failures) or any(row["exit_code"] for row in rows))
    write_summary(output, exit_code=exit_code)
    print(output / "metrics.json")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
