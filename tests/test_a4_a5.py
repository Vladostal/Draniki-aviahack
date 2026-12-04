"""A4 (переходы, режимы, контроль) и A5 (документы) на комплектах NP-01…NP-04.

Геометрию считает настоящий A2. Прогноз A6 — учебный, помечен SYNTHETIC.
"""

import json
import re
from pathlib import Path

import pytest
from docx import Document

from cncplan.cli import main
from cncplan.io.kit_loader import load_kit

ROOT = Path(__file__).resolve().parents[1]
KITS = ROOT / "data" / "03_Новые_детали_и_чертежи"
AGENTS = [
    "--agent", "A2=cncplan.agents.a2_geometry:run",
    "--agent", "A4=cncplan.agents.a4_process.agent:run",
    "--agent", "A5=cncplan.agents.a5_docs.agent:run",
]


def synthetic_forecast(tmp_path: Path, kit_dir: Path) -> Path:
    kit = load_kit(kit_dir)
    path = tmp_path / "forecast.json"
    path.write_text(json.dumps({"data_type": "SYNTHETIC", "forecasts": [
        {"machine_id": m, "as_of": kit.order.as_of.isoformat(), "risk": r, "level": lvl}
        for m, r, lvl in (("M01", 0.05, "low"), ("M02", 0.2, "medium"), ("M03", 0.8, "high"))
    ]}, ensure_ascii=False), encoding="utf-8")
    return path


def run_kit(tmp_path, capsys, kit_dir: Path) -> Path:
    forecast = synthetic_forecast(tmp_path, kit_dir)
    status = main(["run", "--kit", str(kit_dir), "--forecast", str(forecast), "--llm", "none",
                   "--output", str(tmp_path / "runs"), *AGENTS])
    captured = capsys.readouterr()
    assert status == 0, captured.err
    result = json.loads(captured.out)
    assert result["status"] == "complete"
    return Path(result["run_dir"])


def payload(run_dir: Path, name: str) -> dict:
    return json.loads((run_dir / name).read_text(encoding="utf-8"))["payload"]


@pytest.mark.parametrize("team", [1, 2, 3, 4])
def test_full_kit_on_every_part(tmp_path, capsys, team):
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
            assert float(row["n_min_rpm"]) <= mode["n"]["value"] <= min(float(row["n_max_rpm"]), machine.max_spindle_rpm)
            assert float(row["feed_min_mm_min"]) <= mode["F"]["value"] <= min(
                float(row["feed_max_mm_min"]), machine.max_feed_mm_min)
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


def test_reamed_hole_chain_np03(tmp_path, capsys):
    """Цепочка П5: развёртывание → переход → инструмент → режим → контроль."""
    run_dir = run_kit(tmp_path, capsys, KITS / "Команда_3")
    kit = load_kit(KITS / "Команда_3")
    process = payload(run_dir, "04_process.json")
    reaming = next(card for card in process["op_cards"]
                   if any("разверн" in tr["text"].casefold() for tr in card["transitions"]))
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
    drilling = next(card for card in process["op_cards"] if card["seq"] < reaming["seq"]
                    and diameter in card["requirement_ids"])
    assert all(diameter not in t["requirement_refs"] for t in drilling["transitions"])


def test_machine_removal_keeps_documents(tmp_path, capsys):
    """И2/И3: станок снят → карты пересобраны; оба фрезерных сняты → заглушки и вопросы."""
    run_dir = run_kit(tmp_path, capsys, KITS / "Команда_3")
    assert main(["rerun", "--base", str(run_dir), "--set", "A05_01.M01.available=no"]) == 0
    second = Path(json.loads(capsys.readouterr().out)["run_dir"])
    cards = payload(second, "04_process.json")["op_cards"]
    assert cards and all(card["machine"] != "M01" for card in cards)
    assert "M01" not in {row.cells[3].text.split("\n")[0] for row in Document(second / "out" / "МК.docx").tables[0].rows[1:]}

    assert main(["rerun", "--base", str(second), "--set", "A05_01.M02.available=no"]) == 0
    third = json.loads(capsys.readouterr().out)
    assert third["status"] == "blocked"
    third_dir = Path(third["run_dir"])
    blocked = payload(third_dir, "04_process.json")["blocked_cards"]
    assert blocked
    docs = payload(third_dir, "05_docs.json")
    names = {Path(item["path"]).name for item in docs["files"]}
    assert all(f"{card['card_id']}_ЗАБЛОКИРОВАНО.docx" in names for card in blocked)
    mk_text = "\n".join(cell.text for row in Document(third_dir / "out" / "МК.docx").tables[0].rows for cell in row.cells)
    assert "ЗАБЛОКИРОВАНО" in mk_text
    questions = Document(third_dir / "out" / "Вопросы_технологу.docx").tables[0]
    assert any(row.cells[2].text == "блокирует" for row in questions.rows[1:])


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
