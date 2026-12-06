"""Сравнивает пределы цикла A3↔A4 на комплектах участника и синтетических отказах."""

import argparse
import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from cncplan.agents.a2_geometry.agent import analyze_kit
from cncplan.agents.a4_process import agent as a4
from cncplan.agents.a6_forecast.agent import forecast_kit
from cncplan.cli import main as cncplan
from cncplan.contracts.route import Infeasibility
from cncplan.io.kit_loader import load_kit, participant_path
from cncplan.orchestrator import runner

if __package__:
    from .measure_run import fraction, percentile
else:
    from measure_run import fraction, percentile


CAPS = (1, 2, 3, 4, 5, 8)
STRESS = {
    "synthetic_1": ("OP25",),
    "synthetic_4": ("OP25", "OP30", "OP40", "OP75"),
}
TITLES = {
    "regular": "Обычные прогоны",
    "synthetic_1": "SYNTHETIC — один отказ A4",
    "synthetic_4": "SYNTHETIC — четыре последовательных отказа A4",
}


def prepare(folder: Path, common: Path, destination: Path) -> tuple[str, list[str]]:
    """Один раз рассчитывает неизменные для сравнения результаты A2 и A6."""
    kit = load_kit(folder, common)
    destination.mkdir(parents=True)
    geometry, forecast = destination / "geometry.json", destination / "forecast.json"
    runner.save(geometry, analyze_kit(kit))
    runner.save(forecast, forecast_kit(kit, kit.order.as_of))
    return kit.order.part_id, [
        "--kit",
        str(kit.folder),
        "--common",
        str(kit.common),
        "--geometry",
        str(geometry),
        "--forecast",
        str(forecast),
    ]


def with_refusals(codes):
    """Добавляет к настоящему A4 один заданный отказ на поисковую итерацию."""
    original = a4.run

    def run(ctx):
        """Вызывает настоящий A4 и добавляет синтетический отказ текущей итерации."""
        envelope = original(ctx)
        route = ctx.results["A3"].payload
        if route.iteration > len(codes):
            return envelope
        code = codes[route.iteration - 1]
        operation = next((op for op in route.ops if op.op_code == code and op.machine_id), None)
        if operation is not None and not any(
            item.op_code == code and item.machine_id == operation.machine_id for item in envelope.payload.infeasible
        ):
            refusal = Infeasibility(
                op_code=code,
                machine_id=operation.machine_id,
                reason_code="SYNTHETIC",
                text="Синтетический отказ текущего станка для испытания лимита.",
            )
            envelope.payload.infeasible.append(refusal)
            envelope.payload.refusal_log.append(refusal.model_dump(mode="json"))
        return envelope

    return run


def read_json(path: Path) -> dict:
    """Читает JSON-артефакт прогона."""
    return json.loads(path.read_text(encoding="utf-8"))


def measure(command: list[str], output: Path, *, scenario: str, part: str, cap: int, repeat: int) -> dict:
    """Выполняет обычный CLI и извлекает измерения из артефактов прогона."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with patch.object(runner, "MAX_ITERATIONS", cap), redirect_stdout(stdout), redirect_stderr(stderr):
        exit_code = cncplan([*command, "--llm", "none", "--output", str(output)])
    row = {
        "scenario": scenario,
        "part_id": part,
        "cap": cap,
        "repeat": repeat,
        "phase": command[0],
        "exit_code": exit_code,
        "run_dir": None,
        "status": "failed",
        "full_route": False,
        "limit_hit": False,
        "iterations": None,
        "a3_a4_wall_ms": None,
    }
    try:
        result = json.loads(stdout.getvalue())
        path = Path(result["run_dir"])
        route = read_json(path / "03_route.json")["payload"]
        checks = read_json(path / "invariants.json")
        timing = read_json(path / "timing.json")
        events = [json.loads(line) for line in (path / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    except (OSError, KeyError, ValueError) as error:
        row["error"] = stderr.getvalue().strip() or str(error)
        return row
    stages = [stage["wall_ms"] for stage in timing["stages"] if stage["stage"] in {"A3", "A4"}]
    row.update(
        run_dir=str(path),
        status=result["status"],
        full_route=result["status"] == "complete" and bool(checks) and all(check["ok"] for check in checks),
        limit_hit=any(event["kind"] == "replan_limit" for event in events),
        iterations=route["iteration"],
        a3_a4_wall_ms=sum(stages) if stages else None,
        blocked_ops=sum(op["status"] == "blocked" for op in route["ops"]),
        synthetic_refusals=sum(
            refusal["reason_code"] == "SYNTHETIC" for event in events for refusal in event.get("refusals", [])
        ),
    )
    return row


def recommend_cap(groups: dict, caps: list[int], failures: int) -> dict:
    """Ищет минимальный лимит с лучшим результатом в каждой группе."""
    if failures or not groups or any(len({row["runs"] for row in entries}) != 1 for entries in groups.values()):
        return {"status": "incomplete", "cap": None, "equivalent_caps": []}
    if len(caps) < 2:
        return {"status": "single_cap", "cap": None, "equivalent_caps": []}

    def quality(row):
        """Ключ качества: больше полных маршрутов, меньше блокировок по лимиту."""
        return row["full_routes"]["passed"], -row["limit_hits"]["passed"]

    candidates = set(caps)
    for entries in groups.values():
        best = max(map(quality, entries))
        candidates.intersection_update(row["cap"] for row in entries if quality(row) == best)
    if not candidates:
        return {"status": "tradeoff", "cap": None, "equivalent_caps": []}
    return {"status": "selected", "cap": min(candidates), "equivalent_caps": sorted(candidates)}


def recommendation_lines(recommendation: dict, groups: dict) -> list[str]:
    """Объясняет выбор лимита в начале отчёта."""
    cap = recommendation["cap"]
    if cap is None:
        reasons = {
            "incomplete": "Для рекомендации нужны сопоставимые прогоны без ошибок выполнения.",
            "single_cap": "Проверен один лимит. Для выбора сравните хотя бы два.",
            "tradeoff": "Лучшие результаты в разных группах дали разные лимиты.",
        }
        return ["## Рекомендуемый лимит", "", reasons[recommendation["status"]], ""]

    def share(metric):
        """Доля в виде «**n/N (p%)**» для отчёта."""
        percent = f"{metric['rate'] * 100:.2f}".rstrip("0").rstrip(".").replace(".", ",")
        return f"**{metric['passed']}/{metric['total']} ({percent}%)**"

    lines = [
        f"## Оптимальный лимит итераций — {cap}",
        "",
        f"По **доле полных маршрутов, прошедших проверки**, и **доле блокировок по лимиту** "
        f"оптимальный вариант среди проверенных — **{cap}**. При равной доле полных маршрутов выигрывает "
        "вариант с меньшей долей блокировок по лимиту. Из вариантов с лучшими показателями во всех группах "
        "выбран наименьший лимит.",
        "",
    ]
    measured_caps = {row["cap"] for entries in groups.values() for row in entries}
    lower = max((value for value in measured_caps if value < cap), default=None)
    if lower is not None:
        lines += [f"**Что изменилось при переходе с {lower} на {cap}**", ""]
        for scenario, entries in groups.items():
            previous = next(row for row in entries if row["cap"] == lower)
            selected = next(row for row in entries if row["cap"] == cap)
            if (previous["full_routes"], previous["limit_hits"]) != (selected["full_routes"], selected["limit_hits"]):
                lines.append(
                    f"- {TITLES[scenario]}. Полные маршруты — с {share(previous['full_routes'])} "
                    f"до {share(selected['full_routes'])}. Блокировки по лимиту — с "
                    f"{share(previous['limit_hits'])} до {share(selected['limit_hits'])}."
                )
        lines.append("")
    equivalents = recommendation["equivalent_caps"]
    if len(equivalents) > 1:
        larger = ", ".join(str(value) for value in equivalents if value != cap)
        lines += [f"При большем лимите ({larger}) обе метрики совпали с результатом при **{cap}** во всех группах.", ""]
    lines += [f"**Время цикла при лимите {cap}**", ""]
    for scenario, entries in groups.items():
        selected = next(row for row in entries if row["cap"] == cap)
        value = selected["p95_a3_a4_ms"]
        if value is not None:
            lines.append(f"- {TITLES[scenario]} — p95 {value:.2f} мс (n={selected['timed_runs']}).")
    return [*lines, ""]


def write_report(destination: Path, rows: list[dict], caps: list[int]) -> None:
    """Сохраняет разбор по каждому лимиту с отдельным знаменателем для каждой группы."""
    groups = {}
    lines = [
        "# Бенчмарк лимита цикла A3 ↔ A4",
        "",
        "Полный маршрут — статус `complete` и успех всех проверок. "
        "Лимит учитывается по событию `replan_limit`. Время — сумма этапов A3 и A4, "
        "включая заключительный вызов A4 после блокировки. p95 — ближайший верхний ранг.",
        "",
        "Обычные прогоны включают базовый запуск и пересчёт после отключения M02. "
        "Входные результаты A2 и A6 фиксируются для сравнения лимитов. "
        "Отказы в стресс-сценариях заданы искусственно.",
        "",
    ]
    for scenario, title in TITLES.items():
        if not any(row["scenario"] == scenario for row in rows):
            continue
        entries = []
        lines += [
            f"## {title}",
            "",
            "| Лимит | Прогоны | Полные маршруты | Достигли лимита | p95 A3+A4, мс |",
            "|---:|---:|---:|---:|---:|",
        ]
        for cap in caps:
            subset = [row for row in rows if row["scenario"] == scenario and row["cap"] == cap]
            full = fraction(sum(row["full_route"] for row in subset), len(subset))
            hits = fraction(sum(row["limit_hit"] for row in subset), len(subset))
            times = [row["a3_a4_wall_ms"] for row in subset if row["a3_a4_wall_ms"] is not None]
            p95 = percentile(times, 0.95)
            entries.append(
                {
                    "cap": cap,
                    "runs": len(subset),
                    "full_routes": full,
                    "limit_hits": hits,
                    "timed_runs": len(times),
                    "p95_a3_a4_ms": p95,
                }
            )
            p95_text = f"{p95:.2f} (n={len(times)})" if p95 is not None else "—"
            lines.append(
                f"| {cap} | {len(subset)} | {full['passed']}/{full['total']} ({full['rate']:.1%}) | "
                f"{hits['passed']}/{hits['total']} ({hits['rate']:.1%}) | {p95_text} |"
            )
        groups[scenario] = entries
        lines.append("")
    failures = sum(row["exit_code"] != 0 or bool(row.get("error")) for row in rows)
    recommendation = recommend_cap(groups, caps, failures)
    lines[2:2] = recommendation_lines(recommendation, groups)
    lines += [f"Ошибок выполнения — **{failures}**.", "", "[Все измерения в JSON](results.json)", ""]
    runner.save(
        destination / "results.json",
        {"recommendation": recommendation, "summary": groups, "runs": rows, "failures": failures},
    )
    (destination / "summary.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    """Прогоняет комплекты при каждом лимите и пишет summary.md с рекомендацией."""
    parser = argparse.ArgumentParser(description="Офлайн-бенчмарк лимита цикла A3↔A4")
    parser.add_argument("--kit", action="append", type=Path, default=[])
    parser.add_argument("--common", required=True, type=Path)
    parser.add_argument("--stress-kit", type=Path, help="NP-03 для управляемых последовательных отказов A4")
    parser.add_argument("--cap", action="append", type=int, help="Лимит итераций. Флаг можно повторить")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    caps = sorted(set(args.cap or CAPS))
    if not (args.kit or args.stress_kit) or args.repeat < 1 or caps[0] < 1:
        parser.error("Укажите --kit или --stress-kit и положительные --repeat и --cap")
    destination = participant_path(args.out)
    try:
        destination.mkdir(parents=True)
        folders = list(
            dict.fromkeys(
                participant_path(path) for path in [*args.kit, *([args.stress_kit] if args.stress_kit else [])]
            )
        )
        prepared = {
            folder: prepare(folder, args.common, destination / "setup" / str(index))
            for index, folder in enumerate(folders, start=1)
        }
    except (OSError, ValueError) as error:
        parser.error(str(error))

    rows = []
    output = destination / "runs"
    for repeat in range(1, args.repeat + 1):
        for cap in caps:
            previous_rows = len(rows)
            for folder in args.kit:
                part, flags = prepared[participant_path(folder)]
                base = measure(["run", *flags], output, scenario="regular", part=part, cap=cap, repeat=repeat)
                rows.append(base)
                if base["exit_code"] == 0 and base["run_dir"]:
                    rows.append(
                        measure(
                            ["rerun", "--base", base["run_dir"], "--set", "A05_01.M02.available=no"],
                            output,
                            scenario="regular",
                            part=part,
                            cap=cap,
                            repeat=repeat,
                        )
                    )
                else:
                    rows.append(
                        base
                        | {
                            "phase": "rerun",
                            "status": "skipped",
                            "run_dir": None,
                            "full_route": False,
                            "limit_hit": False,
                            "iterations": None,
                            "a3_a4_wall_ms": None,
                            "blocked_ops": None,
                            "synthetic_refusals": None,
                            "error": "Пересчёт пропущен из-за ошибки базового прогона.",
                        }
                    )
            if args.stress_kit:
                part, flags = prepared[participant_path(args.stress_kit)]
                for scenario, codes in STRESS.items():
                    with patch.object(a4, "run", with_refusals(codes)):
                        sample = measure(["run", *flags], output, scenario=scenario, part=part, cap=cap, repeat=repeat)
                    expected = min(cap, len(codes))
                    if not sample.get("error") and sample["synthetic_refusals"] != expected:
                        sample["error"] = f"В стресс-сценарии ожидалось {expected} синтетических отказов."
                        sample["full_route"] = False
                    rows.append(sample)
            print(f"Лимит {cap}, повтор {repeat} — {len(rows) - previous_rows} прогонов", file=sys.stderr, flush=True)
    write_report(destination, rows, caps)
    print(destination / "summary.md")
    return int(any(row["exit_code"] or row.get("error") for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
