"""CLI А6: uv run python scripts/run_a6.py [--as-of ...] [--out runs/a6]."""
from __future__ import annotations

import argparse
from pathlib import Path

from .pipeline import DEFAULT_AS_OF_NP03, DEFAULT_SPLIT, run_a6
from .report import write_outputs

ML_DIR = Path("data/03_Новые_детали_и_чертежи/00_Общие_материалы/04_Данные_ML")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="А6: риск отказа M01–M03 на 24 ч")
    p.add_argument("--a08", type=Path, default=ML_DIR / "!A08_История_показаний.csv")
    p.add_argument("--a09", type=Path, default=ML_DIR / "!A09_Журнал_событий.csv")
    p.add_argument("--as-of", default=DEFAULT_AS_OF_NP03, help="момент прогноза, ISO с +03:00 (NP-03 из Задания)")
    p.add_argument("--split", default=DEFAULT_SPLIT)
    p.add_argument("--new-readings", type=Path, help="файл новых показаний в формате A08")
    p.add_argument("--out", type=Path, default=Path("runs/a6"))
    p.add_argument("--llm", choices=["none", "anthropic"], default="none",
                   help="anthropic: пояснения для A07_02 через Claude (нужен ANTHROPIC_API_KEY); по умолчанию офлайн")
    a = p.parse_args(argv)
    rep = run_a6(a.a08, a.a09, a.as_of, a.split, a.new_readings)
    explain = None
    if a.llm == "anthropic":
        from .llm_text import explain_with_anthropic
        explain = explain_with_anthropic(rep)
    paths = write_outputs(rep, a.out, explain)
    for f in rep.forecasts:
        print(f"{f.machine_id}  risk={f.risk}  level={f.level}  status={f.status}  as_of={f.as_of}  horizon_end={f.horizon_end}")
    print("metrics: AP=%s prior=%s events=%s false/wk=%s" % (
        rep.metrics.get("pr_auc"), rep.metrics.get("pr_auc_prior"), rep.metrics.get("event_recall_high"),
        rep.metrics.get("false_high_per_machine_week")))
    print("files:", *(str(v) for v in paths.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
