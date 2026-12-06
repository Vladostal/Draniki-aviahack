"""Пробные пересчёты: как снять блокировку и другие выполнимые маршруты (orchestrator/trials.py, web/analysis.py).

Комплект NP-03 и справочники — выданные. Выключенные станки и урезанная рабочая зона — SYNTHETIC-изменения
условий для проверки, как и в сценарии защиты.
"""

import json
import time
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import pytest
import test_web as tw

from cncplan.cli import main
from cncplan.orchestrator.trials import alternatives, unblock

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "data" / "03_Новые_детали_и_чертежи" / "Команда_3"


def cli(*args) -> dict:
    """CLI без LLM: JSON ответа."""
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(arg) for arg in args])
    assert code in (0, 1), err.getvalue()
    return json.loads(out.getvalue())


@pytest.fixture(scope="module")
def base(tmp_path_factory) -> Path:
    """Базовый прогон NP-03."""
    root = tmp_path_factory.mktemp("runs")
    return Path(cli("run", "--kit", KIT, "--llm", "none", "--sketch", "none", "--output", root)["run_dir"])


def rerun(base: Path, *sets: str) -> Path:
    """Перезапуск с изменениями в папке рядом с базовым прогоном."""
    args = [item for value in sets for item in ("--set", value)]
    return Path(
        cli("rerun", "--base", base, *args, "--llm", "none", "--sketch", "none", "--output", base.parent)["run_dir"]
    )


def test_unblock_after_both_mills_removed(base):
    """M01 и M02 выключены: фрезерование заблокировано.

    Отмена любого из изменений снимает блокировку (проверено пересчётом).
    """
    blocked = rerun(base, "A05_01.M01.available=no", "A05_01.M02.available=no")
    result = unblock(blocked, ROOT)
    assert result["blocked"]
    solving = [option for option in result["options"] if option["solves"]]
    assert {option["text"] for option in solving} == {
        "Отменить изменение: A05_01 M01.available: «yes» → «no»",
        "Отменить изменение: A05_01 M02.available: «yes» → «no»",
    }
    # Станок, выключенный изменением, второй раз как «вернуть в работу» не предлагается
    assert not any(option["text"].startswith("Вернуть станок") for option in result["options"])
    assert all(option["verified"] and not option["still_blocked"] for option in solving)


def test_unblock_by_work_envelope(base):
    """M01 выключен, у M02 урезана зона по X: среди решений — зона M02 не меньше заготовки, с числами из задания."""
    blocked = rerun(base, "A05_01.M01.available=no", "A05_01.M02.capacity_x_mm=50")
    result = unblock(blocked, ROOT)
    envelope = [option for option in result["options"] if option["text"].startswith("Рабочая зона M02")]
    assert envelope and envelope[0]["solves"]
    blank_x = json.loads((blocked / "00_kit.json").read_text(encoding="utf-8"))["order"]["blank"]["x"]
    assert envelope[0]["changes"] == [
        {"table": "A05_01", "key": "M02", "field": "capacity_x_mm", "value": f"{blank_x:g}", "op": "set"}
    ]


def test_no_blocking_nothing_to_unblock(base):
    """Без заблокированных операций разбирать нечего."""
    assert unblock(base, ROOT) == {"run": base.name, "blocked": [], "options": [], "actions": []}


def test_alternatives_are_verified_routes(base):
    """Другие маршруты NP-03: каждый без блокировок, отличается станками, с причиной выбора текущего по U03."""
    result = alternatives(base, ROOT)
    assert 1 <= len(result["variants"]) <= 3
    signatures = {tuple((op["key"], op["machine"]) for op in result["current"]["ops"])}
    for variant in result["variants"]:
        assert all(op["status"] != "blocked" for op in variant["ops"])
        signature = tuple((op["key"], op["machine"]) for op in variant["ops"])
        assert signature not in signatures
        signatures.add(signature)
        difference = variant["first_difference"]
        assert difference["current"] != difference["variant"] and "U03" in difference["why_current"]


def test_analysis_api(base):
    """HTTP: POST запускает разбор в фоне, GET отдаёт состояние и итог; неизвестный прогон — 404."""
    server = tw.serve(base.parent)
    try:
        assert tw.get_json(server, f"/api/runs/{base.name}/unblock")[1]["state"] == "none"
        status, _, payload = tw.request(server, "POST", f"/api/runs/{base.name}/unblock", {})
        assert status == 202 and json.loads(payload)["state"] in {"running", "done"}
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            state = tw.get_json(server, f"/api/runs/{base.name}/unblock")[1]
            if state["state"] != "running":
                break
            time.sleep(0.2)
        assert state["state"] == "done" and state["result"]["blocked"] == []
        assert tw.request(server, "POST", "/api/runs/20991231T000000-deadbeef/alternatives", {})[0] == 404
    finally:
        server.shutdown()
        server.server_close()
