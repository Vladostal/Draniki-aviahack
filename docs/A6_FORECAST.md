# A6 — прогноз риска отказа станков на 24 ч

## Запуск

В общем прогоне A6 запускается встроенным адаптером `cncplan.agents.a6_forecast.agent:run` (по умолчанию, флаги не нужны):

```bash
uv run --locked cncplan run --kit "data/03_Новые_детали_и_чертежи/Команда_3" --llm none
```

Готовый `06_forecast.json` можно подставить флагом `--forecast`, другой адаптер — `--agent A6=модуль:функция` (необязательное переопределение).

Адаптер берёт всё из комплекта (`ctx.kit`), поэтому изменения условий (rerun) видны автоматически:
- A08 и A09 — `kit.path("A08")`, `kit.path("A09")`; новые показания — `kit.path("telemetry")`, если переданы;
- момент прогноза — `ctx.as_of` (из Задания или `--as-of` раннера);
- станки — станки со шпинделем из A05_01 (`kit.machine_tool_ids()`) плюс станки из телеметрии, которые есть в A05_01.

Отдельный запуск (тот же результат, что у адаптера):

```bash
uv run --locked python scripts/run_a6.py --kit "data/03_Новые_детали_и_чертежи/Команда_3" [--telemetry new_A08.csv] [--as-of <ISO+03:00>] [--out runs/a6]
uv run --locked python -m cncplan.agents.a6_forecast --a08 A08.csv --a09 A09.csv --as-of <ISO+03:00> [--machines M01,M02] [--split <ISO+03:00>] [--out runs/a6]
uv run --locked pytest -q tests/test_a6_forecast.py
```

`scripts/run_a6.py` и `python -m cncplan.agents.a6_forecast` — одна и та же программа. При настроенном Qwen отдельный запуск добавляет пояснения к оценкам в `a07_02_rows.csv`. Провайдер выбирается через `--llm` или `CNCPLAN_LLM_PROVIDER`. Общий раннер записывает одно пояснение по всем станкам в `06_forecast.qwen.json` (или `06_forecast.anthropic.json` для Claude) и учитывает расход API в `events.jsonl`. При `rerun` совпадение провайдера, модели и запроса позволяет взять успешное пояснение из базового прогона. Для выбора модели задайте `QWEN_MODEL` или `A6_LLM_MODEL` для Claude. Для офлайн-запуска укажите `--llm none`.

Значений по умолчанию под конкретную деталь нет: без `--kit` момент прогноза обязателен.
Граница проверки U09 по умолчанию 19.11.2026 00:00 мск (`pipeline.DEFAULT_SPLIT`), метрики и разбиение NP-03 — в `a6_metrics_report.md`.
В `--out` пишутся `06_forecast.json` (Envelope: agent `A6`, version, payload, questions, sources),
`a07_02_rows.csv` и `a6_metrics_report.md`. Файл `06_forecast.json` принимает `cncplan run --forecast`.
Внутри прогона те же файлы лежат в `runs/<id>/a6/`.

## Код

`src/cncplan/agents/a6_forecast/`: `load` (U06, отсечка по as_of, data_type), `labels` (U08), `features`
(признаки только по строкам ≤ t), `gaps` (дубли, разрывы шага, сброс наработки), `model` (разбиение U09,
расширяющийся CV с очисткой окон, логрегрессия, пороги уровней), `evaluate` (метрики, бейзлайны),
`pipeline` (`run_a6`), `report` (Envelope, A07_02, отчёт), `agent` (адаптер раннера), `llm_text`
(пояснения доступны при настроенном ключе).

## Что выдаёт

- `forecasts`: по каждому станку `risk` (0–1), `level` (low/medium/high/unknown), `status`
  (ok / in_failure / insufficient_data), `top_factors`, `data_flags`, `question`.
  `risk = None` не означает «безопасно»: A3 считает такой станок unknown.
- `questions`: вопросы технологу (`Question`, qid `A6-<станок>-<код>` или `A6-MODEL-<код>`), те же — в `Envelope.questions`.
- `data_type`: значения столбца `data_type` из A08/A09 (сейчас `SYNTHETIC`).
- `levels.summary`: границы уровней текстом и фактическая доля отказов в каждом уровне на периоде проверки — для A07_02.
- `metrics`: AP, ROC-AUC, Brier, найденные отказы, ложные тревоги на периоде проверки; `null` с пояснением, если метрика не определена.

## Крайние случаи

| Ситуация | Что делает A6 |
|---|---|
| Отказ активен на as_of | `in_failure`, risk None, вопрос `IN_FAILURE` с номером события A09 |
| У станка нет показаний или они старше 6 ч | `insufficient_data`, вопрос `NO_TELEMETRY` / `STALE_TELEMETRY` |
| Станок есть в A05_01, но не в истории | прогноз с флагом `machine_not_in_training`, вопрос `NOT_IN_TRAINING` |
| Станок есть в телеметрии, но не в A05_01 | прогноза нет, станок в `data_quality.machines_without_forecast` |
| as_of раньше границы 19.11 или мало отказов в истории | модель не проверена: все станки `insufficient_data`, вопрос `A6-MODEL-NOT_VALIDATED` |
| В периоде проверки нет отказов | AP и ROC-AUC = null, пояснение в `metrics.pr_auc_note`; прогноз выдаётся |
| Наработка уменьшилась (стык истории и новых показаний) | разрыв ряда наработки в `data_quality.operating_hours_resets`, прирост через стык = пропуск, вопрос `HOURS_RESET` |
| Мало отказов в OOF или совпали пороги | `levels.*.degenerate = true`, вопрос `A6-MODEL-LEVELS` |

## Как риск влияет на выбор станка

Выбор станка делает только A3 (`agents/a3_route.py`: `machine_conflict`, `assignments`) по порядку U03:
сначала исключаются недоступные, неприменимые, не вмещающие деталь станки и станки с активным отказом,
затем среди оставшихся минимизируются число операций на уровне high, сумма уровней, число переносов между
станками и сумма рисков. Риск сравнивается только между вариантами, прошедшими доступность и применимость.
Демонстрационные моменты (проверены на NP-03): 2026-11-20T15:00+03:00 — M01 high (риск 1.000),
2026-11-20T18:00+03:00 — M01 в отказе (событие E032, `in_failure`, вопрос технологу).
Их можно подать в `cncplan rerun --base <прогон> --as-of <момент>`.

LLM в расчёте риска и выборе станка не участвует; всё работает офлайн.
