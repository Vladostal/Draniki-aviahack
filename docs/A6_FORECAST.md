# А6 v0 — прогноз риска отказа (R2)

Запуск (из корня репозитория):
```
uv run python scripts/run_a6.py                       # NP-03: as_of 2026-11-28T09:00+03:00
uv run python scripts/run_a6.py --as-of <ISO+03:00> [--new-readings new_A08.csv] [--out runs/a6] [--llm anthropic]
uv run pytest tests/test_a6_forecast.py
```
Результаты в `runs/a6/`: `06_forecast.json` (Envelope + ForecastReport), `a07_02_rows.csv`, `a6_metrics_report.md`.

* Код: `src/cncplan/agents/a6_forecast/` (load, labels, features, gaps, model, evaluate, pipeline, report, a3_adapter, llm_text).
* Контракт-черновик: `src/cncplan/contracts/forecast.py` (ждёт согласования с R5).
* А3 читает `forecasts[i].level / risk / status`; `risk=None` ≠ безопасно. Пример логики — `a3_adapter.choose_machine`.
* A07_02: станок, горизонт, риск/уровень, ключевые признаки — из `forecasts`; «влияние на рекомендацию» — из `decision.risk_effect` А3.
* LLM (необязательно, только Anthropic Claude, модель `claude-sonnet-5-5` или `A6_LLM_MODEL`): пересказывает готовые числа
  с фильтром фактов; риск и выбор станка она не считает. По умолчанию выключена, всё работает офлайн.
