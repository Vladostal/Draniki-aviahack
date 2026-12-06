"""CLI A6 (отдельный запуск без раннера).

    uv run --locked python -m cncplan.agents.a6_forecast --kit <папка детали> [--telemetry new.csv]
    uv run --locked python -m cncplan.agents.a6_forecast --a08 A08.csv --a09 A09.csv --as-of <ISO+03:00>

С --kit момент прогноза берётся из Задания, A08/A09 и станки — из комплекта (как у раннера).
Без --kit пути и момент обязательны, станки — из --machines или все станки из A08.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from cncplan.contracts.forecast import format_risk
from cncplan.io.kit_loader import load_kit, source_ref
from cncplan.llm.facts import forecast_facts
from cncplan.llm.provider import (
    API_KEYS,
    KEY_NAMES,
    LLM_PROVIDERS,
    QWEN_BASE_URL,
    QWEN_MODEL,
    explain_qwen,
    read_llm_environment,
)

from .agent import forecast_kit
from .load import machine_ids
from .pipeline import DEFAULT_SPLIT, run_a6
from .report import envelope, write_outputs


def parser() -> argparse.ArgumentParser:
    """Аргументы командной строки A6."""
    p = argparse.ArgumentParser(description="A6: риск отказа станков на 24 ч")
    p.add_argument("--kit", type=Path, help="папка детали (как у cncplan run): as_of из Задания, данные из комплекта")
    p.add_argument("--common", type=Path, help="папка общих материалов, если она не рядом с папкой детали")
    p.add_argument(
        "--telemetry", "--new-readings", dest="telemetry", type=Path, help="файл новых показаний в формате A08"
    )
    p.add_argument("--a08", type=Path, help="история показаний A08 (без --kit)")
    p.add_argument("--a09", type=Path, help="журнал событий A09 (без --kit)")
    p.add_argument("--as-of", help="момент прогноза, ISO с +03:00; с --kit переопределяет момент из Задания")
    p.add_argument("--machines", help="станки через запятую (без --kit); по умолчанию — все станки из A08")
    p.add_argument("--split", default=DEFAULT_SPLIT, help="граница основной проверки U09 (без --kit)")
    p.add_argument("--out", type=Path, default=Path("runs/a6"))
    p.add_argument(
        "--llm", choices=LLM_PROVIDERS, help="Режим пояснений для A07_02, по умолчанию из .env или окружения"
    )
    return p


def main(argv=None) -> int:
    """Считает прогноз и пишет 06_forecast.json, a07_02_rows.csv и a6_metrics_report.md в --out."""
    p = parser()
    a = p.parse_args(argv)
    if a.kit:
        kit = load_kit(a.kit, a.common, a.telemetry)
        env = forecast_kit(kit, a.as_of or kit.order.as_of)
    else:
        if not (a.a08 and a.a09 and a.as_of):
            p.error("укажите --kit или все три аргумента --a08, --a09, --as-of")
        files = [a.a08] + ([a.telemetry] if a.telemetry else [])
        machines = a.machines.split(",") if a.machines else sorted(machine_ids(*files))
        rep = run_a6(
            a.a08,
            a.a09,
            a.as_of,
            machines,
            split=a.split,
            new_readings=a.telemetry,
            calc_time=datetime.now(UTC),
        )
        env = envelope(rep, [source_ref(path) for path in [a.a08, a.a09, *files[1:]]])
    rep = env.payload
    explain = None
    env_vars = read_llm_environment()
    mode = a.llm or env_vars["CNCPLAN_LLM_PROVIDER"] or "auto"
    if mode == "auto":
        mode = next((provider for provider in ("anthropic", "qwen") if env_vars[API_KEYS[provider]]), "none")
    if mode in API_KEYS and not env_vars[API_KEYS[mode]]:
        print(
            f"A6: заполните {KEY_NAMES[mode]} для текстового пояснения. Используется локальное пояснение.",
            file=sys.stderr,
        )
    elif mode == "anthropic":
        from anthropic import Anthropic

        from .llm_text import explain_with_anthropic

        with Anthropic(api_key=env_vars["ANTHROPIC_API_KEY"], timeout=20.0, max_retries=0) as client:
            explain = explain_with_anthropic(rep, client=client, model=env_vars["A6_LLM_MODEL"] or None)
    elif mode == "qwen":
        explain = {}
        for facts in forecast_facts(rep)["forecasts"]:
            if facts["risk"] is None:
                continue
            result = explain_qwen(
                env_vars["QWEN_MODEL"] or QWEN_MODEL,
                "Кратко опиши готовую оценку риска и ключевые факторы.",
                facts,
                api_key=env_vars["QWEN_API_KEY"],
                base_url=env_vars["QWEN_BASE_URL"] or QWEN_BASE_URL,
            )
            if result.status == "ok" and result.text:
                explain[facts["machine_id"]] = "[LLM] " + result.text
            else:
                print(
                    f"A6: для {facts['machine_id']} использовано локальное пояснение ({result.reason}).",
                    file=sys.stderr,
                )
    paths = write_outputs(env, a.out, explain)
    for f in rep.forecasts:
        print(
            f"{f.machine_id}  risk={format_risk(f.risk)}  level={f.level}  status={f.status}  "
            f"as_of={f.as_of.isoformat()}  horizon_end={f.horizon_end.isoformat() if f.horizon_end else '—'}"
        )
    print(
        f"metrics: AP={rep.metrics.get('pr_auc')} prior={rep.metrics.get('pr_auc_prior')} "
        f"events={rep.metrics.get('event_recall_high')} "
        f"false/wk={rep.metrics.get('false_high_per_machine_week')}"
    )
    for q in rep.questions:
        print(f"? [{q.qid}] {q.text}")
    print("files:", *(str(v) for v in paths.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
