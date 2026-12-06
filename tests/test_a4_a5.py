"""A4 (переходы, режимы, контроль) и A5 (документы) на комплектах NP-01…NP-04.

Геометрию считает настоящий A2. Прогноз A6 — учебный, помечен SYNTHETIC.
"""

import json
import re
from pathlib import Path

import pytest
from docx import Document

from cncplan.agents.a6_forecast.agent import forecast_kit
from cncplan.cli import main
from cncplan.contracts.common import Question
from cncplan.io.kit_loader import load_kit

ROOT = Path(__file__).resolve().parents[1]
KITS = ROOT / "data" / "03_Новые_детали_и_чертежи"
AGENTS = [
    "--agent",
    "A2=cncplan.agents.a2_geometry.agent:run",
    "--agent",
    "A4=cncplan.agents.a4_process.agent:run",
    "--agent",
    "A5=cncplan.agents.a5_docs.agent:run",
]


def synthetic_forecast(
    tmp_path: Path, kit_dir: Path, machines=(("M01", 0.05, "low"), ("M02", 0.2, "medium"), ("M03", 0.8, "high"))
) -> Path:
    """Минимальный внешний JSON прогноза (только machine_id, as_of, risk, level), SYNTHETIC."""
    kit = load_kit(kit_dir)
    path = tmp_path / "forecast.json"
    path.write_text(
        json.dumps(
            {
                "data_type": "SYNTHETIC",
                "forecasts": [
                    {"machine_id": m, "as_of": kit.order.as_of.isoformat(), "risk": r, "level": lvl}
                    for m, r, lvl in machines
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def real_forecast(tmp_path: Path, kit_dir: Path, edit=None) -> Path:
    """Настоящий Envelope A6 на момент Задания; `edit` правит его копию (SYNTHETIC-модификация)."""
    kit = load_kit(kit_dir)
    envelope = forecast_kit(kit, kit.order.as_of)
    if edit is not None:
        edit(envelope)
    path = tmp_path / "forecast_a6.json"
    path.write_text(envelope.model_dump_json(), encoding="utf-8")
    return path


def docx_text(path: Path) -> str:
    """Весь текст DOCX: абзацы и ячейки таблиц."""
    doc = Document(path)
    cells = [cell.text for table in doc.tables for row in table.rows for cell in row.cells]
    return "\n".join([p.text for p in doc.paragraphs] + cells)


def empty_cells(path: Path) -> list[str]:
    """Адреса пустых ячеек таблиц DOCX."""
    doc = Document(path)
    return [
        f"T{t}R{r}C{c}"
        for t, table in enumerate(doc.tables)
        for r, row in enumerate(table.rows)
        for c, cell in enumerate(row.cells)
        if not cell.text.strip()
    ]


def run_kit(tmp_path, capsys, kit_dir: Path, forecast: Path | None = None) -> Path:
    """Полный прогон комплекта с A2, A4, A5; прогноз — минимальный SYNTHETIC JSON или переданный."""
    forecast = forecast or synthetic_forecast(tmp_path, kit_dir)
    status = main(
        [
            "run",
            "--kit",
            str(kit_dir),
            "--forecast",
            str(forecast),
            "--llm",
            "none",
            "--output",
            str(tmp_path / "runs"),
            *AGENTS,
        ]
    )
    captured = capsys.readouterr()
    assert status == 0, captured.err
    result = json.loads(captured.out)
    assert result["status"] == "complete"
    return Path(result["run_dir"])


def payload(run_dir: Path, name: str) -> dict:
    """payload сохранённого результата агента."""
    return json.loads((run_dir / name).read_text(encoding="utf-8"))["payload"]


@pytest.mark.parametrize("team", [1, 2, 3, 4])
def test_full_kit_on_every_part(tmp_path, capsys, team):
    """Комплект NP-0x: режимы в пределах, ОК ТК по A02, документы связаны, минимальный прогноз не роняет A5."""
    kit_dir = KITS / f"Команда_{team}"
    run_dir = run_kit(tmp_path, capsys, kit_dir)
    kit = load_kit(kit_dir)
    assert all(check["ok"] for check in json.loads((run_dir / "invariants.json").read_text()))
    process = payload(run_dir, "04_process.json")
    route = payload(run_dir, "03_route.json")
    assert process["infeasible"] == [] and process["blocked_cards"] == []

    # Каждый режим лежит в A06_02 ∩ пределы станка A05_01 (Н4-3).
    for card in process["op_cards"]:
        machine = kit.machines[card["machine"]]
        for tr in card["transitions"]:
            mode = tr["mode"]
            if mode is None:
                assert not kit.transitions[tr["tid"]]["cutting_resource_id"]
                continue
            row = kit.modes[mode["cutting_resource_id"]]
            assert (
                float(row["n_min_rpm"]) <= mode["n"]["value"] <= min(float(row["n_max_rpm"]), machine.max_spindle_rpm)
            )
            assert (
                float(row["feed_min_mm_min"])
                <= mode["F"]["value"]
                <= min(float(row["feed_max_mm_min"]), machine.max_feed_mm_min)
            )
            if mode["ap"]:
                assert mode["ap"]["value"] <= float(row["ap_max_mm"])
            assert mode["n"]["sources"], "у числа должен быть источник"

    # ОК ТК: каждая строка A02 → строка карты; точное отверстие с пределами и средством.
    lines = process["inspection_card"]["lines"]
    assert [line["requirement_id"] for line in lines] == list(kit.requirements)
    precise = [line for line in lines if line["parameter"] == "Диаметр" and line["upper"] - line["lower"] < 0.05]
    assert precise and all(line["instrument_ok"] for line in precise)
    assert all(line["result"] == "Подлежит измерению" for line in lines if line["lower"] or line["upper"])

    # Требование печатается в операции, которая формирует размер последней.
    for rq, refs in process["coverage"].items():
        assert any(ref.startswith("ОК-ТК-") for ref in refs), rq

    # Документы: МК связана с ОК по номерам, файлы на месте.
    docs = payload(run_dir, "05_docs.json")
    assert docs["links_ok"]
    names = {Path(item["path"]).name for item in docs["files"]}
    for card in process["op_cards"]:
        assert f"{card['card_id']}_{card['op_code']}.docx" in names
    mk = Document(run_dir / "out" / "МК.docx")
    rows = mk.tables[0].rows[1:]
    assert len(rows) == len(route["ops"])
    assert "DEMO-00" not in "\n".join(p.text for p in mk.paragraphs)
    html = (run_dir / "out" / "Комплект_ТД.html").read_text(encoding="utf-8")
    for card in process["op_cards"]:
        assert f'id="{card["card_id"]}"' in html and f'href="#{card["card_id"]}"' in html

    # Минимальный внешний JSON (risk, level): A07_02 печатается без пустых граф, недостающее — «не передано».
    a07 = run_dir / "out" / "Сводка_прогноза_A07_02.docx"
    assert not empty_cells(a07)
    assert "не передано A6" in docx_text(a07)
    assert not empty_cells(run_dir / "out" / "Сводка_исходных_данных.docx")


def test_reamed_hole_chain_np03(tmp_path, capsys):
    """Цепочка П5: развёртывание → переход → инструмент → режим → контроль."""
    run_dir = run_kit(tmp_path, capsys, KITS / "Команда_3")
    kit = load_kit(KITS / "Команда_3")
    process = payload(run_dir, "04_process.json")
    reaming = next(
        card for card in process["op_cards"] if any("разверн" in tr["text"].casefold() for tr in card["transitions"])
    )
    tr = reaming["transitions"][0]
    mode_row = kit.modes[tr["mode"]["cutting_resource_id"]]
    assert tr["tool_id"] == mode_row["tool_id"] == kit.transitions[tr["tid"]]["tool_id"]
    assert tr["mode"]["policy"] == "finish"
    diameter = next(rq for rq in tr["requirement_refs"] if kit.requirements[rq]["parameter"] == "Диаметр")
    line = next(line for line in process["inspection_card"]["lines"] if line["requirement_id"] == diameter)
    assert line["instrument_id"] == kit.requirements[diameter]["measurement_id"]
    assert "10,000–10,015" in line["criterion_text"]
    assert f"п.{line['line_no']}" in tr["control_text"]
    # Предварительное сверление не получает итоговый размер развёртки.
    drilling = next(
        card for card in process["op_cards"] if card["seq"] < reaming["seq"] and diameter in card["requirement_ids"]
    )
    assert all(diameter not in t["requirement_refs"] for t in drilling["transitions"])
    files = payload(run_dir, "05_docs.json")["files"]
    sketch = next(item for item in files if item["kind"] == "КЭ")
    pdf = run_dir / sketch["path"]
    assert pdf.read_bytes().startswith(b"%PDF-") and sketch["card_id"] == reaming["card_id"]
    operation_card = next(run_dir.joinpath("out").glob(f"{reaming['card_id']}_*.docx"))
    assert any(rel.target_ref == pdf.name for rel in Document(operation_card).part.rels.values() if rel.is_external)
    assert f'href="{pdf.name}"' in (pdf.parent / "Комплект_ТД.html").read_text(encoding="utf-8")


def test_machine_removal_keeps_documents(tmp_path, capsys):
    """И2/И3: станок снят → карты пересобраны; оба фрезерных сняты → заглушки и вопросы."""
    run_dir = run_kit(tmp_path, capsys, KITS / "Команда_3")
    assert main(["rerun", "--base", str(run_dir), "--set", "A05_01.M01.available=no"]) == 0
    second = Path(json.loads(capsys.readouterr().out)["run_dir"])
    cards = payload(second, "04_process.json")["op_cards"]
    assert cards and all(card["machine"] != "M01" for card in cards)
    assert "M01" not in {
        row.cells[3].text.split("\n")[0] for row in Document(second / "out" / "МК.docx").tables[0].rows[1:]
    }

    assert main(["rerun", "--base", str(second), "--set", "A05_01.M02.available=no"]) == 0
    third = json.loads(capsys.readouterr().out)
    assert third["status"] == "blocked"
    third_dir = Path(third["run_dir"])
    blocked = payload(third_dir, "04_process.json")["blocked_cards"]
    assert blocked
    docs = payload(third_dir, "05_docs.json")
    names = {Path(item["path"]).name for item in docs["files"]}
    assert all(f"{card['card_id']}_ЗАБЛОКИРОВАНО.docx" in names for card in blocked)
    mk_text = "\n".join(
        cell.text for row in Document(third_dir / "out" / "МК.docx").tables[0].rows for cell in row.cells
    )
    assert "ЗАБЛОКИРОВАНО" in mk_text
    questions = Document(third_dir / "out" / "Вопросы_технологу.docx").tables[0]
    assert any(row.cells[2].text == "блокирует" for row in questions.rows[1:])

    # Коды причин не попадают в документы; сводка показывает изменённые условия «было → стало».
    out = third_dir / "out"
    codes = re.compile(r"\b(NOT_AVAILABLE|NOT_ALLOWED_A05|NO_APPLICABLE_MACHINE|ACTIVE_FAILURE|BANNED_BY_A4)\b")
    for name in [
        "МК.docx",
        "Сводка_прогноза_A07_02.docx",
        "Сводка_исходных_данных.docx",
        *(f"{card['card_id']}_ЗАБЛОКИРОВАНО.docx" for card in blocked),
    ]:
        text = docx_text(out / name)
        assert not codes.search(text), (name, codes.search(text))
        assert "None" not in text, name
    summary = docx_text(out / "Сводка_исходных_данных.docx")
    assert "Изменённые условия" in summary and "A05_01.M02.available" in summary
    assert "Ограничения решения и что проверить технологу" in summary

    # ОК, которую A4 выпустил условной (базы в заблокированных операциях), в МК тоже «условно».
    conditional = [
        card for card in payload(third_dir, "04_process.json")["op_cards"] if card["status"] == "conditional"
    ]
    assert conditional
    mk_rows = {row.cells[0].text.split("\n")[0]: row for row in Document(out / "МК.docx").tables[0].rows[1:]}
    assert all("условно" in mk_rows[card["seq"]].cells[3].text for card in conditional)


def test_a07_02_on_real_a6_report(tmp_path, capsys):
    """М1–М3: A07_02 на настоящем отчёте A6 — модель, метрика, уровни, признаки, SYNTHETIC, малые риски."""
    kit_dir = KITS / "Команда_3"
    run_dir = run_kit(tmp_path, capsys, kit_dir, real_forecast(tmp_path, kit_dir))
    forecast = payload(run_dir, "06_forecast.json")
    path = run_dir / "out" / "Сводка_прогноза_A07_02.docx"
    text = docx_text(path)
    assert forecast["inference_model"]["name"] in text
    assert forecast["inference_model"]["model_hash"][:12] in text
    assert "Average Precision" in text and "уровень угадывания" in text
    assert "Границы уровней риска" in text and "≤ высокий" in text
    labels = [factor["label_ru"] for item in forecast["forecasts"] for factor in item["top_factors"]]
    assert labels and all(label in text for label in labels)
    assert "SYNTHETIC" in text
    assert "не передано" not in text
    assert not empty_cells(path)
    if any(0 < (item["risk"] or 1) < 0.001 for item in forecast["forecasts"]):
        assert "0.000" not in text and "e-0" in text
    summary = docx_text(run_dir / "out" / "Сводка_исходных_данных.docx")
    assert "Ограничения решения и что проверить технологу" in summary and "SYNTHETIC" in summary
    assert not empty_cells(run_dir / "out" / "Сводка_исходных_данных.docx")


def test_a6_questions_reach_documents(tmp_path, capsys):
    """Вопросы A6 (payload.questions и вопрос станка в отказе) не роняют A5 и попадают в документы.

    Прогноз — настоящий отчёт A6 с SYNTHETIC-модификацией: второй станок со шпинделем объявлен в отказе.
    """
    kit_dir = KITS / "Команда_3"
    failed = load_kit(kit_dir).machine_tool_ids()[1]

    def edit(envelope):
        """SYNTHETIC: станок в отказе на момент прогноза и вопрос A6 о сбросе наработки."""
        report = envelope.payload
        for item in report.forecasts:
            if item.machine_id == failed:
                item.risk, item.level, item.status = None, "unknown", "in_failure"
                item.top_factors, item.data_flags = [], ["in_failure_at_as_of"]
                item.question = f"{failed}: отказ активен на момент прогноза (SYNTHETIC)."
        question = Question(
            qid="A6-RESET-SYNTHETIC",
            origin_agent="A6",
            severity="warn",
            text="Наработка уменьшилась на стыке истории (SYNTHETIC).",
            what_to_clarify="Подтвердить замену счётчика",
            default_assumed="Приращение — пропуск",
        )
        report.questions = [question]
        envelope.questions = [question]

    run_dir = run_kit(tmp_path, capsys, kit_dir, real_forecast(tmp_path, kit_dir, edit))
    questions = Document(run_dir / "out" / "Вопросы_технологу.docx").tables[0].rows[1:]
    texts = [row.cells[3].text for row in questions]
    assert texts.count("Наработка уменьшилась на стыке истории (SYNTHETIC).") == 1
    machine_row = next(row for row in questions if failed in row.cells[3].text and "отказ" in row.cells[3].text)
    assert machine_row.cells[4].text != "—"
    assert failed in machine_row.cells[5].text and machine_row.cells[6].text
    a07 = docx_text(run_dir / "out" / "Сводка_прогноза_A07_02.docx")
    assert "отказ активен" in a07 and "in_failure_at_as_of" not in a07


def test_no_part_or_shop_ids_in_a4_a5_code():
    """Н1-3: ни одного ID детали, станка, инструмента или режима в коде A4/A5."""
    pattern = re.compile(r"\b(H0\d|P0\d|S0\d|RQ-\d+|NP-0\d|E01|M0\d|T0\d|FX0\d|INS-0\d|RES_[A-Z]+|AH0\d|Q01|LOG01)\b")
    offenders = []
    for package in ("a4_process", "a5_docs"):
        for path in (ROOT / "src" / "cncplan" / "agents" / package).glob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert not offenders, offenders


def test_every_reason_code_has_russian_text():
    """Каждый код причины, который порождают A3, A4 и раннер, есть в REASON_RU (документы без кодов)."""
    from cncplan.agents.a5_docs.content import REASON_RU

    src = ROOT / "src" / "cncplan"
    files = [
        src / "agents" / "a3_route.py",
        src / "orchestrator" / "runner.py",
        *(src / "agents" / "a4_process").glob("*.py"),
    ]
    literal = re.compile(r"\"([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\"")
    table = re.compile(r"A\d\d_\d\d")
    not_reasons = {"ANTHROPIC_API_KEY"}  # имя переменной окружения в раннере, не код причины
    codes = {
        code
        for path in files
        for code in literal.findall(path.read_text(encoding="utf-8"))
        if not table.fullmatch(code)
    } - not_reasons
    assert {"NOT_IN_A05_01", "UNLINKED_REQUIREMENT", "REPLAN_LIMIT", "RPM_RANGE_EMPTY"} <= codes
    assert not codes - REASON_RU.keys(), sorted(codes - REASON_RU.keys())
    assert "замены нет" not in REASON_RU["HIGH_RISK"]
    assert all(name in REASON_RU["RESOURCE_MISSING"] for name in ("A05_03", "A06_01", "A06_02"))


def test_split_position_and_blocked_inspection_in_documents(tmp_path, capsys, monkeypatch):
    """SYNTHETIC: A4 отказывает одному элементу многоэлементной операции на любом станке.

    A3 выделяет элемент в позицию без кода операции; документы печатают заглушку с причиной
    по-русски, без «None» в именах файлов и текстах. Затем недоступно рабочее место OP80:
    ОК ТК остаётся одной картой со статусом «заблокирована», отдельной заглушки нет.
    """
    module = tmp_path / "syn_a4_partial.py"
    module.write_text(
        '"""SYNTHETIC: настоящий A4 плюс отказ одному элементу (fid) многоэлементной операции."""\n'
        "from cncplan.agents.a4_process.agent import run as real_run\n"
        "from cncplan.contracts.route import Infeasibility\n\n"
        "TARGET = []\n\n\n"
        "def check(ctx):\n"
        '    """Отказ TOOL_DIA_GT_WIDTH для выбранного элемента на любом назначенном станке."""\n'
        "    envelope = real_run(ctx)\n"
        '    ops = ctx.results["A3"].payload.ops\n'
        "    if not TARGET:\n"
        "        TARGET.append(next(op.features[-1] for op in ops if op.op_code and len(op.features) > 1))\n"
        '    extra = [Infeasibility(op_code=op.op_code, machine_id=op.machine_id, reason_code="TOOL_DIA_GT_WIDTH",\n'
        '                           features=TARGET[:], text="SYNTHETIC: элемент уже инструмента")\n'
        "             for op in ops if TARGET[0] in op.features and op.machine_id and op.op_code]\n"
        "    envelope.payload.infeasible.extend(extra)\n"
        "    envelope.payload.refusal_log = [*envelope.payload.refusal_log,\n"
        '                                    *(item.model_dump(mode="json") for item in extra)]\n'
        "    return envelope\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    kit_dir = KITS / "Команда_3"
    agents = [*AGENTS[:2], "--agent", "A4=syn_a4_partial:check", *AGENTS[4:]]
    assert (
        main(
            [
                "run",
                "--kit",
                str(kit_dir),
                "--forecast",
                str(synthetic_forecast(tmp_path, kit_dir)),
                "--llm",
                "none",
                "--output",
                str(tmp_path / "runs"),
                *agents,
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    run_dir = Path(result["run_dir"])
    assert result["status"] == "blocked"
    route = payload(run_dir, "03_route.json")
    split = next(op for op in route["ops"] if op["op_code"] is None)
    assert split["status"] == "blocked" and len(split["features"]) == 1
    stub = next(card for card in payload(run_dir, "04_process.json")["blocked_cards"] if card["seq"] == split["seq"])
    assert stub["op_code"] is None and "TOOL_DIA_GT_WIDTH" in stub["block_reason"]
    docs = payload(run_dir, "05_docs.json")
    assert docs["links_ok"]
    names = [Path(item["path"]).name for item in docs["files"]]
    assert f"{stub['card_id']}_ЗАБЛОКИРОВАНО.docx" in names and not any("None" in name for name in names)
    codes = re.compile(r"\b(TOOL_DIA_GT_WIDTH|REJECTED_BY_A4|NOT_AVAILABLE|MACHINE_UNAVAILABLE)\b")
    for name in [f"{stub['card_id']}_ЗАБЛОКИРОВАНО.docx", "МК.docx"]:
        text = docx_text(run_dir / "out" / name)
        assert "None" not in text and not codes.search(text), name
    assert "диаметр инструмента больше ширины элемента" in docx_text(
        run_dir / "out" / f"{stub['card_id']}_ЗАБЛОКИРОВАНО.docx"
    )

    # Рабочее место контроля недоступно: одна ОК ТК «заблокирована», без отдельной заглушки OP80.
    inspection = next(op for op in route["ops"] if op["op_code"] == "OP80")
    assert main(["rerun", "--base", str(run_dir), "--set", f"A05_01.{inspection['machine_id']}.available=no"]) == 0
    second = Path(json.loads(capsys.readouterr().out)["run_dir"])
    process = payload(second, "04_process.json")
    tk = process["inspection_card"]
    assert tk["status"] == "blocked"
    assert not [card for card in process["blocked_cards"] if card["op_code"] == "OP80"]
    docs = payload(second, "05_docs.json")
    assert docs["links_ok"]
    names = [Path(item["path"]).name for item in docs["files"]]
    assert [name for name in names if name.startswith(tk["card_id"])] == [f"{tk['card_id']}_OP80.docx"]
    mk = docx_text(second / "out" / "МК.docx")
    assert f"{tk['card_id']} (заблокирована)" in mk
    tk_text = docx_text(second / "out" / f"{tk['card_id']}_OP80.docx")
    assert "ЗАБЛОКИРОВАНА" in tk_text and "None" not in tk_text and not codes.search(tk_text)
    for card in process["op_cards"]:
        text = docx_text(second / "out" / f"{card['card_id']}_{card['op_code']}.docx")
        assert not codes.search(text), card["card_id"]
    html = (second / "out" / "Комплект_ТД.html").read_text(encoding="utf-8")
    assert f'href="#{tk["card_id"]}"' in html and "— ЗАБЛОКИРОВАНО" in html


def test_new_reason_codes_have_russian_text():
    """Коды причин пределов станка и пустых диапазонов A06_02 переведены (A3 вводит их по мере готовности)."""
    from cncplan.agents.a5_docs.content import REASON_RU, humanize

    for code in ("MODE_RANGE_EMPTY", "RPM_LIMIT_MISSING", "FEED_LIMIT_MISSING", "FEED_RANGE_EMPTY"):
        assert code in REASON_RU and not re.search(r"[A-Z]{3,}_", REASON_RU[code])
        assert code not in humanize(f"Причина {code}.")
    assert "минимальная подача" in REASON_RU["FEED_RANGE_EMPTY"]


def test_a07_02_undefined_metric_and_split_periods():
    """Метрика без отказов в периоде проверки — «не определена» с пояснением A6, а не «не передано A6»;
    периоды обучения и проверки печатаются раздельно (SYNTHETIC-правка настоящего отчёта A6)."""
    from types import SimpleNamespace

    from cncplan.agents.a5_docs.content import metrics_note, period_note

    kit_dir = KITS / "Команда_3"
    kit = load_kit(kit_dir)
    report = forecast_kit(kit, kit.order.as_of).payload
    normal = period_note(SimpleNamespace(forecast=report))
    training, _, checking = normal.partition(" Проверка: ")
    assert "Обучение: период" in training and "валидац" not in training and "объём" in training
    assert checking.startswith("период t ≥") and "объём" in checking

    note = "в периоде проверки нет ни одного отказа: AP и ROC-AUC не определены (SYNTHETIC)"
    report = report.model_copy(deep=True)
    report.metrics.update({"pr_auc": None, "roc_auc": None, "pr_auc_note": note, "n_val_pos": 0, "events_val": 0})
    report.baselines = {name: {**b, "average_precision": None} for name, b in (report.baselines or {}).items()}
    text = metrics_note(SimpleNamespace(forecast=report))
    assert "не передано" not in text and note in text and "не определен" in text

    report.metrics = {"not_validated": "нет периода проверки (SYNTHETIC)"}
    text = metrics_note(SimpleNamespace(forecast=report))
    assert text == "Метрика проверки не рассчитана: нет периода проверки (SYNTHETIC)."


def test_change_rows_print_rows_as_text():
    """Удалённая и добавленная строка справочника печатаются текстом «поле=значение», без Python-словаря."""
    from types import SimpleNamespace

    from cncplan.agents.a5_docs.render_docx import change_rows

    changes = [
        {"table": "A05_01", "key": "X9", "op": "drop", "old": {"machine_id": "X9", "available": "yes"}},
        {"table": "A06_01", "key": "Y9", "op": "add", "value": {"tool_id": "Y9", "dia_mm": "4"}},
        {"table": "A05_01", "key": "X8", "field": "available", "op": "set", "old": "yes", "value": "no"},
    ]
    rows = [[text for text, _ in row] for row in change_rows(SimpleNamespace(manifest={"changes": changes}))]
    assert rows[0] == ["A05_01.X9", "строка X9: machine_id=X9; available=yes", "удалена строка X9"]
    assert rows[1] == ["A06_01.Y9", "строки не было", "добавлена строка Y9: tool_id=Y9; dia_mm=4"]
    assert rows[2] == ["A05_01.X8.available", "yes", "no"]
    assert not any("{" in cell for row in rows for cell in row)


def test_summary_limitations_cover_all_areas(tmp_path, capsys):
    """З4: «Ограничения» говорят, что проверить по геометрии, маршруту, режимам и контролю;
    в документах нет английских ключей размеров и статусов A6; после --drop строка печатается текстом."""
    kit_dir = KITS / "Команда_3"
    run_dir = run_kit(tmp_path, capsys, kit_dir, real_forecast(tmp_path, kit_dir))
    table = next(
        t
        for t in Document(run_dir / "out" / "Сводка_исходных_данных.docx").tables
        if t.rows[0].cells[1].text.startswith("Ограничение")
    )
    section = "\n".join(row.cells[1].text for row in table.rows[1:])
    for area in ("Геометрия:", "Маршрут:", "Режимы:", "Контроль:"):
        assert area in section, area
    assert "calc_time" not in section and "ended_at" not in section
    out = run_dir / "out"
    for name in ["МК.docx", "Сводка_исходных_данных.docx", "Сводка_прогноза_A07_02.docx", "Вопросы_технологу.docx"]:
        text = docx_text(out / name)
        assert not re.search(r"\b(length_y|width_x|corner_radius|in_failure|insufficient_data)\b", text), name

    dropped = load_kit(kit_dir).machine_tool_ids()[1]
    assert main(["rerun", "--base", str(run_dir), "--drop", f"A05_01.{dropped}"]) == 0
    second = Path(json.loads(capsys.readouterr().out)["run_dir"])
    summary = docx_text(second / "out" / "Сводка_исходных_данных.docx")
    assert f"удалена строка {dropped}" in summary and "{'" not in summary


def test_sketch_font_search_covers_macos_and_windows(monkeypatch, tmp_path):
    """Шрифт карты эскизов ищется в папках macOS и Windows, переменная окружения — первой."""
    from cncplan.agents.a5_docs.sketch import font_candidates

    custom = tmp_path / "custom.ttf"
    monkeypatch.setenv("CNCPLAN_SKETCH_FONT", str(custom))
    monkeypatch.setenv("WINDIR", "D:/Win")
    paths = [path.as_posix() for path in font_candidates()]
    assert paths[0] == custom.as_posix()
    assert "/System/Library/Fonts/Supplemental/Arial.ttf" in paths
    assert "D:/Win/Fonts/arial.ttf" in paths
