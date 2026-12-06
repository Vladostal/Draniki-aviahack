"""Сравнивает время полного прогона на плитах разной геометрической сложности."""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import subprocess
import sys
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path
from statistics import median

from OCP.TopAbs import TopAbs_FACE

from cncplan.agents.a2_geometry.brep import read_solid, subshapes
from cncplan.io.kit_loader import load_kit, participant_path, read_table

if __package__:
    from .generate_route_benchmark_data import Part, generate_part
else:
    from generate_route_benchmark_data import Part, generate_part

SEED = 20261205
BOUNDARY_ID = "SYN-MIX-05"
BASE = Part(
    "8 отверстий",
    (140, 110, 16),
    8,
    (
        (20, 18, 6.6),
        (50, 18, 6.6),
        (85, 18, 6.6),
        (116, 18, 6.6),
        (20, 92, 6.6),
        (50, 92, 6.6),
        (85, 92, 6.6),
        (115, 92, 10.0),
    ),
)
WITH_POCKET = replace(BASE, title="+ карман", pocket=(67, 55, 42, 30, 4, 5))
WITH_STEP = replace(WITH_POCKET, title="+ уступ", step=(8, 2))
WITH_COUNTERBORE = replace(WITH_STEP, title="+ цековка снизу", counterbore=(20, 18, 11, 3))
PARTS = {
    "SYN-MIX-01": BASE,
    "SYN-MIX-02": WITH_POCKET,
    "SYN-MIX-03": WITH_STEP,
    "SYN-MIX-04": WITH_COUNTERBORE,
    BOUNDARY_ID: replace(
        WITH_COUNTERBORE, title="+ коническая полость", conical_recess=(112, 55, 2.0, 4.5, 5), expected_status="blocked"
    ),
}


def generate_suite(folder: Path, template_path: Path) -> tuple[dict, Path]:
    """Генерирует комплекты и эталоны для четырёх завершённых маршрутов и одной блокировки."""
    template = load_kit(template_path)
    columns, _ = read_table(template.path("A02"))
    folder.mkdir()
    metadata, reference = {}, {}
    for part_id, part in PARTS.items():
        kit = folder / part_id
        expected = generate_part(kit, part_id, part, columns, template.order.material, template.order.as_of.isoformat())
        shape, notes = read_solid(kit / f"{part_id}.step")
        if notes:
            raise ValueError(f"{part_id}: {' '.join(notes)}")
        reference[part_id] = {"run": expected}
        metadata[part_id] = asdict(part) | {
            "step_faces": sum(1 for _ in subshapes(shape, TopAbs_FACE)),
            "data_type": "SYNTHETIC",
        }
    for filename, data in (("reference.json", reference), ("geometry.json", metadata)):
        (folder / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return metadata, template.common


def run_benchmark(root: Path, common: Path, rounds: list[list[str]]) -> dict:
    """Запускает обычный бенчмарк без LLM в перемешанном порядке."""
    synthetic = root / "synthetic-parts"
    ids = [part for round_ids in rounds for part in round_ids] + [BOUNDARY_ID]
    env = os.environ | {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
    subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("benchmark.py")),
            "--profile",
            "offline",
            "--max-api-calls",
            "0",
            "--common",
            str(common),
            "--reference",
            str(synthetic / "reference.json"),
            "--out",
            str(root / "benchmark"),
            *(arg for part in ids for arg in ("--kit", str(synthetic / part))),
        ],
        check=True,
        env=env,
    )
    return json.loads((root / "benchmark" / "metrics.json").read_text(encoding="utf-8"))


def summarize(data: dict, rounds: list[list[str]], metadata: dict) -> tuple[list[dict], list[dict], list[str]]:
    """Проверяет полноту комплектов и сохраняет блокировку отдельно от замеров."""
    schedule = [(i, part) for i, round_ids in enumerate(rounds, start=1) for part in round_ids]
    schedule.append((1, BOUNDARY_ID))
    runs = data["runs"]
    if data["failures"] or len(runs) != len(schedule):
        raise ValueError("Бенчмарк завершился с ошибками или записал неполный набор прогонов")

    groups = defaultdict(list)
    measurements, boundary_reasons = [], []
    for row, (round_number, part_id) in zip(runs, schedule, strict=True):
        spec = metadata[part_id]
        if (
            row["part_id"] != part_id
            or row["status"] != spec["expected_status"]
            or not row["validated"]
            or not row["route_matches_reference"]
            or row["api"]["calls"] != 0
        ):
            raise ValueError(f"{part_id}: результат прогона не соответствует эталону")
        geometry = row["agents"]["A2"]["quality"]
        counts = [
            geometry[key]
            for key in (
                "reference_detection",
                "reference_type_matches",
                "reference_requirement_links",
                "reference_access_matches",
            )
        ]
        dimensions = geometry["reference_dims"]
        positions = geometry["reference_positions"]
        if (
            any(item["passed"] != item["total"] for item in counts)
            or dimensions["samples"] != dimensions["expected_samples"]
            or dimensions["max_mm"] > 1e-6
            or positions["samples"] != positions["expected_samples"]
            or positions["max_mm"] > 1e-6
        ):
            raise ValueError(f"{part_id}: результаты разбора STEP не совпали с эталоном")
        if part_id == BOUNDARY_ID:
            route = Path(row["run_dir"]) / "03_route.json"
            ops = json.loads(route.read_text(encoding="utf-8"))["payload"]["ops"]
            boundary_reasons = sorted(
                {op["reason_code"] for op in ops if op["status"] == "blocked" and op["reason_code"]}
            )
            if "UNSUPPORTED_FEATURE" not in boundary_reasons:
                raise ValueError(f"{BOUNDARY_ID}: не зафиксирована ожидаемая блокировка конической полости")
            continue
        if geometry["unmatched_requirements"] or row["agents"]["A2"]["local_wall_ms"] is None:
            raise ValueError(f"{part_id}: есть несопоставленные требования или отсутствует тайминг A2")
        measurement = {
            "part_id": part_id,
            "round": round_number,
            "step_faces": spec["step_faces"],
            "operations": row["agents"]["A3"]["quality"]["ops"],
            "pipeline_s": round(row["command_wall_ms"] / 1000, 6),
            "geometry_ms": row["agents"]["A2"]["local_wall_ms"],
        }
        groups[part_id].append(measurement)
        measurements.append(measurement)

    summary = []
    for part_id in sorted(groups):
        group = groups[part_id]
        elapsed = [row["pipeline_s"] for row in group]
        geometry = [row["geometry_ms"] for row in group]
        summary.append(
            {
                "part_id": part_id,
                "title": metadata[part_id]["title"],
                "step_faces": group[0]["step_faces"],
                "operations": group[0]["operations"],
                "runs": len(group),
                "pipeline_median_s": median(elapsed),
                "pipeline_min_s": min(elapsed),
                "pipeline_max_s": max(elapsed),
                "geometry_median_ms": median(geometry),
                "geometry_min_ms": min(geometry),
                "geometry_max_ms": max(geometry),
            }
        )
    return measurements, summary, boundary_reasons


def write_csv(path: Path, rows: list[dict]) -> None:
    """Пишет строки в CSV (UTF-8 с BOM, как во входных таблицах)."""
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_summary(root: Path, summary: list[dict], reasons: list[str]) -> Path:
    """Пишет отчёт с графиком и ссылками на исходные данные."""
    repetitions = summary[0]["runs"]
    lines = [
        "# Время прогона для разной геометрии",
        "",
        f"Четыре синтетические плиты 140 × 110 × 16 мм. Прогонов на вариант — {repetitions}.",
        "У всех восемь одинаковых отверстий. Последовательно добавляются карман, уступ и цековка снизу.",
        "Все шесть агентов работают локально с выключенной LLM. Порядок деталей перемешивается в каждом раунде.",
        "",
        "![Медианы времени полного прогона и этапа A2](geometry-runtime.png)",
        "",
        "| Деталь | Граней STEP | Операций | Полный прогон, медиана | A2, медиана |",
        "|---|---:|---:|---:|---:|",
    ]
    for row in summary:
        elapsed = f"{row['pipeline_median_s']:.3f}".replace(".", ",")
        geometry = f"{row['geometry_median_ms']:.1f}".replace(".", ",")
        lines.append(f"| {row['title']} | {row['step_faces']} | {row['operations']} | {elapsed} с | {geometry} мс |")
    lines += [
        "",
        "Время полного прогона включает запуск CLI и выпуск документов. A2 разбирает STEP и сопоставляет требования.",
        "Треугольники на границах шкалы обозначают замеры вне показанного диапазона. Медианы используют все замеры.",
        "",
        f"Отдельная коническая полость в `{BOUNDARY_ID}` заблокировала маршрут. Коды — "
        + ", ".join(f"`{reason}`" for reason in reasons)
        + ". График сравнивает варианты с завершённым маршрутом.",
        "",
        "[Все замеры](measurements.csv) · [Медианы](summary.csv) · [Метрики пайплайна](benchmark/metrics.json)"
        " · [Синтетические комплекты](synthetic-parts/geometry.json)",
        "",
    ]
    path = root / "summary.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main() -> int:
    """Генерирует синтетические плиты, замеряет прогоны и пишет отчёт с графиком."""
    parser = argparse.ArgumentParser(description="Бенчмарк времени CNC Plan для разной геометрии")
    parser.add_argument(
        "--kit", required=True, type=Path, help="Комплект для формата A02, общих справочников и прогноза"
    )
    parser.add_argument("--repeat", type=int, default=7)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat должен быть положительным")
    try:
        if __package__:
            from .benchmark_geometry_plot import draw_chart
        else:
            from benchmark_geometry_plot import draw_chart
    except ModuleNotFoundError as error:
        if error.name != "matplotlib":
            raise
        parser.error(
            "Для графика нужен Matplotlib. Используйте uv run --locked --group benchmark "
            "или установите matplotlib в окружение."
        )
    try:
        root = participant_path(args.out)
        root.mkdir(parents=True, exist_ok=True)
        metadata, common = generate_suite(root / "synthetic-parts", args.kit)
        eligible = [part for part in PARTS if part != BOUNDARY_ID]
        randomizer = random.Random(SEED)
        rounds = [randomizer.sample(eligible, len(eligible)) for _ in range(args.repeat)]
        data = run_benchmark(root, common, rounds)
        measurements, summary, reasons = summarize(data, rounds, metadata)
        write_csv(root / "measurements.csv", measurements)
        write_csv(root / "summary.csv", summary)
        draw_chart(root / "geometry-runtime.png", metadata, summary, measurements)
        path = write_summary(root, summary, reasons)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(f"Отчёт — {path}")
    print(f"График — {root / 'geometry-runtime.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
