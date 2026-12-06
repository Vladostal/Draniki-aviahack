"""SYNTHETIC: демо-деталь NP-D1 (scripts/make_demo_part.py) считается всеми агентами без блокировок.

Деталь непохожа на выданные NP-01…NP-04: два кармана, семь отверстий (два точных Ø10), уступ и
ступень снизу (OP70 с переустановом). Проверяем, что генератор и файлы в data/ согласованы и что
весь конвейер проходит на стандартном цехе.
"""

import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from cncplan.cli import main
from cncplan.orchestrator.kit_check import check_kit

DEMO = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи" / "Демо_NP-D1_SYNTHETIC"


def test_demo_files_are_marked_and_consistent():
    """Файлы помечены SYNTHETIC; требования CSV сходятся с моделью STEP."""
    assert all(
        "SYNTHETIC" in row for row in (DEMO / "NP-D1_Требования.csv").read_text(encoding="utf-8-sig").splitlines()[1:]
    )
    assert "SYNTHETIC" in (DEMO / "NP-D1_Задание.csv").read_text(encoding="utf-8-sig")
    result = check_kit(DEMO)
    assert result["ok"] and not result["findings"], result["findings"]


def test_demo_part_full_run(tmp_path):
    """Все шесть агентов: 11 элементов связаны, все операции запланированы, есть OP70 снизу."""
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(["run", "--kit", str(DEMO), "--llm", "none", "--output", str(tmp_path)])
    assert code == 0, err.getvalue()
    result = json.loads(out.getvalue())
    assert result["status"] == "complete"
    run_dir = Path(result["run_dir"])
    geometry = json.loads((run_dir / "02_geometry.json").read_text(encoding="utf-8"))["payload"]
    assert len(geometry["features"]) == 11
    assert not geometry["unmatched_features"] and not geometry["unmatched_requirements"]
    ops = json.loads((run_dir / "03_route.json").read_text(encoding="utf-8"))["payload"]["ops"]
    assert all(op["status"] == "planned" for op in ops)
    assert {"OP30", "OP40", "OP50", "OP60", "OP70", "OP25"} <= {op["op_code"] for op in ops}
    assert result["readiness"]["status"] in {"ready", "review_required"}
