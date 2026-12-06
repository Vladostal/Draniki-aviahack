<p align="center">
  <img src="docs/images/logo.png" width="112" height="112" alt="Знак проекта: фреза над стопкой пластин детали">
</p>

<h1 align="center">Draniki</h1>

<p align="center">
  <strong>Шесть агентов превращают STEP-модель и требования в учебный техпроцесс для станков с ЧПУ. У каждого числа в картах есть источник.</strong>
</p>

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.12-3776ab?style=flat&logo=python&logoColor=white" alt="Python 3.12"></a>
  <a href="https://dev.opencascade.org/"><img src="https://img.shields.io/badge/Open%20CASCADE-7.9-1d6fa5?style=flat" alt="Open CASCADE 7.9 (OCP)"></a>
  <a href="https://numpy.org/"><img src="https://img.shields.io/badge/NumPy-2-013243?style=flat&logo=numpy&logoColor=white" alt="NumPy 2"></a>
  <a href="https://scikit-learn.org/"><img src="https://img.shields.io/badge/scikit--learn-1.9-f7931e?style=flat&logo=scikitlearn&logoColor=white" alt="scikit-learn 1.9"></a>
  <a href="https://docs.pydantic.dev/"><img src="https://img.shields.io/badge/pydantic-2-e92063?style=flat&logo=pydantic&logoColor=white" alt="pydantic 2"></a>
  <a href="https://python-docx.readthedocs.io/"><img src="https://img.shields.io/badge/python--docx-1.2-2b579a?style=flat" alt="python-docx 1.2"></a>
  <a href="https://react.dev/"><img src="https://img.shields.io/badge/React-19-149eca?style=flat&logo=react&logoColor=white" alt="React 19"></a>
  <a href="https://www.typescriptlang.org/"><img src="https://img.shields.io/badge/TypeScript-7-3178c6?style=flat&logo=typescript&logoColor=white" alt="TypeScript 7"></a>
  <a href="https://threejs.org/"><img src="https://img.shields.io/badge/three.js-0.187-000000?style=flat&logo=threedotjs&logoColor=white" alt="three.js 0.187"></a>
  <a href="https://vite.dev/"><img src="https://img.shields.io/badge/Vite-8-646cff?style=flat&logo=vite&logoColor=white" alt="Vite 8"></a>
  <a href="tests"><img src="https://img.shields.io/badge/тесты-598-2e9e6a?style=flat&logo=pytest&logoColor=white" alt="598 тестов: 442 pytest и 156 vitest"></a>
</p>

<p align="center">
  <a href="#быстрый-запуск">Быстрый запуск</a> ·
  <a href="#агенты">Агенты</a> ·
  <a href="#сценарий-защиты">Сценарий защиты</a> ·
  <a href="docs/GUIDE.md">Подробное руководство</a> ·
  <a href="docs/ARCHITECTURE.md">Архитектура</a> ·
  <a href="docs/MATH_ARCHITECTURE.md">Математика</a>
</p>

---

Хакатон Т1 «Мультиагентная разработка технологического процесса на станках с ЧПУ», **Команда 3**, деталь NP-03. Программа получает STEP-модель детали, CSV с требованиями и справочники цеха. Она выпускает маршрутную карту (МК), операционные карты (ОК), отдельную карту технического контроля (ОК ТК), сводку исходных данных, прогноз отказов станков (форма A07_02) и вопросы технологу. Расчёт работает офлайн и без LLM, языковая модель пишет только пояснения.

Сайт для жюри: <http://84.201.174.97/>

![Экран «Маршрут»: дерево детали и техпроцесса, 3D-модель из STEP, таблица операций со станками, временем и риском отказа](docs/images/route.png)

## Возможности

- **Геометрия из STEP:** Open CASCADE вычитает деталь из её габаритного бокса и классифицирует полости: отверстия, карман, уступ, цековку, паз, фаску. Каждый элемент связывается со строками требований по виду, координатам и размерам.
- **Маршрут по правилу U03:** станок выбирается по порядку «доступность → применимость → риск». У каждого кандидата в `03_route.json` записан вердикт с причиной.
- **Цикл A3 ⇄ A4:** если переход нельзя выполнить на станке (нет инструмента, режим вне пределов), A4 возвращает операцию в A3, и маршрут строится заново, не более 5 итераций.
- **Прогноз отказов M01/M02/M03 на 24 ч:** логистическая регрессия на A08/A09 со строгим разбиением по времени (U08–U10). Признаки берутся только из данных, доступных на момент прогноза.
- **Прослеживаемость:** под каждым числом в картах напечатаны файл, строка и столбец. В JSON у каждого значения есть `sources` с sha256 и `derivation`.
- **Пересчёт после изменения условий:** `rerun` переиспользует неизменённые результаты A2 и A6 и строит `diff.md`. Условие можно задать флагом, CSV или письмом в свободной форме, которое проверяет код-предохранитель.
- **Веб-интерфейс:** живой ход агентов, 3D-модель по операциям, варианты снятия блокировки, массовый пересчёт деталей при отказе станка, помощник технолога, анализ вибраций шпинделя по ГОСТ.

<details>
<summary>Пересчёт после отключения станка M02 и вибрации шпинделя</summary>

![Вкладка «Изменения»: M02 выключен, 8 операций перешли на M01, время партии 545,6 мин без изменений](docs/images/changes.png)

![Разбор записей осциллографа: виброускорение, виброскорость и спектр по четырём состояниям фрезы](docs/img/vibration_decoded_overview.png)

</details>

## Результат на NP-03

| Что | Значение |
|---|---|
| Операций в маршруте | 10, время партии из 24 шт. — 545,6 мин |
| Требований A02, закрытых картами | 30 из 30, у каждого строка в ОК ТК |
| Проверки согласованности прогона | 6 из 6 |
| Прогноз отказов на 28.11.2026 09:00 | M01, M02, M03 — уровень `low`, M02 выбран за меньший риск |
| Качество модели на проверке после 19.11.2026 | PR-AUC 1,00 против 0,79 у правила по предупреждениям; 4 отказа из 4 |
| Пересчёт без M02 | 8 операций переходят на M01, время партии то же, A2 и A6 берутся из базового прогона |
| Время расчёта | около 10 с без LLM на сервере с 2 ядрами |

Данные A08/A09 помечены `SYNTHETIC`, а в периоде проверки всего 4 отказа. Поэтому метрики модели подтверждают работу пайплайна, но не качество на реальных станках. Подробный разбор приведён в [docs/A6_FORECAST.md](docs/A6_FORECAST.md).

## Быстрый запуск

Нужен [uv](https://docs.astral.sh/uv/). Python 3.12 и зависимости берутся из `.python-version` и `uv.lock`.

```bash
uv sync --locked --python 3.12
uv run --locked cncplan run --kit "data/03_Новые_детали_и_чертежи/Команда_3"
uv run --locked python -m cncplan.web --port 8765      # интерфейс на http://127.0.0.1:8765
```

Входная папка `--kit` содержит `*.step`, `*Требования*.csv` и `*Задание*.docx`. Справочники A04–A09 ищутся в `00_Общие_материалы` рядом с ней. Каждый прогон сохраняется в `runs/<время>-<хеш>/`: JSON всех агентов, журнал `events.jsonl`, `manifest.json` с sha256 входов и документы в `out/`. Для пояснений LLM скопируйте `.env.example` в `.env`: подходит любой OpenAI-совместимый сервер (сервер МАИ) или Claude, `--llm none` отключает LLM полностью.

```bash
uv run --locked pytest -q
```

## Агенты

```mermaid
flowchart LR
    kit[("STEP · A02 · задание<br>справочники A04–A09")] --> A1 & A2 & A6
    A1["A1 Нормативы"] --> A3
    A2["A2 Геометрия"] --> A3
    A6["A6 ML-прогноз"] --> A3
    A3["A3 Маршрут"] -->|"операции и станки"| A4["A4 Переходы"]
    A4 -->|"невыполнимо: replan"| A3
    A4 --> A5["A5 Документы"]
    A5 --> out[("МК · ОК · ОК ТК<br>A07_02 · вопросы")]
```

| Агент | Что делает | Модуль |
|---|---|---|
| A1 Нормативы | выбирает применимые пункты A04 и объясняет применимость | `agents/a1_norms.py` |
| A2 Геометрия | извлекает габариты и элементы из B-rep, связывает их со строками A02 | `agents/a2_geometry/` |
| A6 ML | считает риск отказа станков на 24 ч по A08 и A09 | `agents/a6_forecast/` |
| A3 Маршрут | задаёт операции и порядок, выбирает станок по U03, считает Тпз и Тшт | `agents/a3_route.py` |
| A4 Переходы | подбирает инструмент, оснастку, режимы в пределах A06_02 и станка, строит контроль | `agents/a4_process/` |
| A5 Документы | заполняет формы A07, собирает сводки и HTML-комплект | `agents/a5_docs/` |

Агенты обмениваются только типизированными контрактами из `src/cncplan/contracts/`. Оркестратор находится в `src/cncplan/orchestrator/runner.py`. Геометрию, совместимость и режимы определяет код, риск считает модель, а LLM получает готовые факты. Ответ с числом вне этих фактов отклоняется.

## Сценарий защиты

```bash
uv run --locked cncplan run --kit "<комплект жюри>" --allow-control-kit --llm none
uv run --locked cncplan rerun --base runs/<id> --set A05_01.M02.available=no
uv run --locked cncplan diff runs/<до> runs/<после>
```

| Команда | Что делает |
|---|---|
| `run` | все шесть агентов на комплекте |
| `doctor` | проверка комплекта без расчёта |
| `rerun` | пересчёт после изменения: `--set`, `--drop`, `--change файл`, `--as-of`, `--telemetry` |
| `diff` | сравнение двух прогонов: станки, блокировки, карты, вопросы, прогноз, время |
| `sketch` | карта эскизов по выбранной операции готового прогона |

Флаги, состав `runs/`, бенчмарки и публичный сервер описаны в [подробном руководстве](docs/GUIDE.md).

## Структура

```
src/cncplan/
  agents/        A1–A6
  contracts/     контракты агентов (pydantic)
  orchestrator/  раннер, проверки, diff, пробные пересчёты
  vibro/         декодер DAT осциллографа и анализ вибраций
  web/           сервер интерфейса и публичный режим
frontend/        React + TypeScript + three.js
tests/           pytest на NP-01…NP-04 и синтетических деталях
docs/            руководство, архитектура, математика, ML, форматы входа
deploy/          выкладка на сервер: systemd, nginx, HTTPS
```

## Ограничения

- A2 распознаёт отверстия, карман с плоским дном, уступы, цековку, паз, фаску и выступ. Остальные поверхности получают статус `unknown` и порождают вопрос технологу.
- Глухие и боковые отверстия, пазы и фаски получают блокировку с причиной: в справочниках нет подходящих операций.
- Режимы учебные: значение внутри диапазона A06_02 выбирается по политике, а не по расчёту `vc` и `fz`. Это допущение вынесено в вопрос технологу.
- ML-модель обучена на синтетике. Уровни риска ранжируют станки, вероятности не калиброваны.

Полный список с указанием, что проверить технологу, приведён в [docs/GUIDE.md, раздел 7](docs/GUIDE.md#7-ограничения-решения-и-что-проверить-технологу).

---

<p align="center">
  Команда 3 · <a href="https://github.com/Vladostal">Vladostal</a> · <a href="https://github.com/denispvx">denispvx</a> · <a href="https://github.com/Bezriska">Bezriska</a> · <a href="https://github.com/RyabchunovAlexander">RyabchunovAlexander</a>
</p>
