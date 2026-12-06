"""Создаёт два воспроизводимых набора новых показаний A08 для бенчмарка A6."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from random import Random

from cncplan.agents.a6_forecast.gaps import CADENCE_S
from cncplan.agents.a6_forecast.load import A08_COLS, HOUR, fmt_ts, read_a08
from cncplan.io.kit_loader import load_kit, participant_path

POINTS = {"small": 16, "large": 240}


def generate(anchor: dict, index: int, seed: int, points: int) -> list[dict]:
    """Продолжает ряд в исходной каденции с плавным дрейфом у части станков."""
    machine = anchor["machine_id"]
    random = Random(f"{seed}:{machine}")
    hours = anchor["hours"]
    rows = []
    for step in range(1, points + 1):
        working = (step + index) % 8 != 0
        if working:
            hours += random.uniform(0.55, 0.90) * CADENCE_S / HOUR
        drift = step * 0.011 if index % 3 == 1 else 0
        load = min(100, max(0, anchor["load"] + random.uniform(-7, 7))) if working else 0
        temperature = anchor["temp"] + random.uniform(-1.8, 1.8) + 5 * drift - (0 if working else 4)
        vibration = max(0.1, anchor["vib"] + random.uniform(-0.22, 0.22) + drift) if working else 0.4
        warnings = max(0, round(drift + random.uniform(-1, 0.8))) if working else 0
        rows.append(
            {
                "machine_id": machine,
                "timestamp": fmt_ts(anchor["ts"] + step * CADENCE_S),
                "state": "RUN" if working else "IDLE",
                "operating_hours_h": f"{hours:.2f}",
                "spindle_load_pct": f"{load:.2f}",
                "spindle_temp_c": f"{temperature:.2f}",
                "vibration_rms_mm_s": f"{vibration:.2f}",
                "warning_count": warnings,
                "data_type": "SYNTHETIC",
            }
        )
    return rows


def main() -> int:
    """Пишет малый и большой наборы показаний A08 (SYNTHETIC) и паспорт datasets.json."""
    parser = argparse.ArgumentParser(description="Синтетические данные A08 для сравнения объёмов")
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="Новая папка для CSV и паспорта наборов")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    try:
        kit = load_kit(args.kit)
        history = read_a08(kit.path("A08"))
        machines = set(kit.machine_tool_ids())
        latest = {}
        for row in history:
            machine = row["machine_id"]
            if machine in machines and (machine not in latest or row["ts"] > latest[machine]["ts"]):
                latest[machine] = row
        if missing := machines - latest.keys():
            raise ValueError(f"Нет строк A08 для станков {', '.join(sorted(missing))}")
        if not latest:
            raise ValueError("В комплекте нет станков со шпинделем и историей A08")
        out = participant_path(args.out)
        out.mkdir(parents=True)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    series = [
        generate(latest[machine], index, args.seed, max(POINTS.values()))
        for index, machine in enumerate(sorted(latest))
    ]
    scenarios = {}
    for name, points in POINTS.items():
        rows = sorted(
            (row for readings in series for row in readings[:points]),
            key=lambda row: (row["timestamp"], row["machine_id"]),
        )
        path = out / f"A08_SYNTHETIC_{name}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=(*A08_COLS, "data_type"))
            writer.writeheader()
            writer.writerows(rows)
        scenarios[name] = {
            "file": path.name,
            "as_of": rows[-1]["timestamp"],
            "new_rows": len(rows),
            "rows_per_machine": points,
            "history_plus_new_rows": len(history) + len(rows),
        }
        print(f"{path} — {len(rows)} строк, as_of={rows[-1]['timestamp']}")
    info = {
        "data_type": "SYNTHETIC",
        "part_id": kit.order.part_id,
        "seed": args.seed,
        "machines": sorted(latest),
        "base_history_rows": len(history),
        "cadence_hours": CADENCE_S / HOUR,
        "scenarios": scenarios,
    }
    (out / "datasets.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
