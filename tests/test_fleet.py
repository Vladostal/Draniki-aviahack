"""Массовый пересчёт после отказа станка: все детали без станка и какие из них под угрозой.

Комплект NP-03 — выданный; второй комплект — загруженная копия NP-03, где в A05_01 уже выключен M01
(SYNTHETIC-модификация справочника): без M02 ей не на чем фрезеровать.
"""

import json
import shutil
import time
from pathlib import Path

import test_web as tw
import test_web_upload as tu

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"


def wait_fleet(server, fleet_id: str, timeout: float = 600) -> dict:
    """Ждёт окончания массового пересчёта."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _, state = tw.get_json(server, f"/api/fleet/{fleet_id}")
        if state["state"] != "running":
            return state
        time.sleep(0.5)
    raise AssertionError("массовый пересчёт не завершился")


def test_fleet_marks_parts_under_threat(tmp_path):
    """Отказ M02: NP-03 переносится на M01, копия без M01 — под угрозой; станка M99 нет ни у кого."""
    data = tmp_path / "data"
    shutil.copytree(DATA / "Команда_3", data / "Команда_3")
    shutil.copytree(DATA / "00_Общие_материалы", data / "00_Общие_материалы")
    server = tw.serve(tmp_path / "runs", data)
    try:
        status, uploaded = tu.post_kit(server, tu.kit_files(**{"станки.csv": tu.machines_without("M01")}))
        assert status == 201
        status, _, payload = tw.request(server, "POST", "/api/fleet", {"machine": "M02"})
        started = json.loads(payload)
        assert status == 202 and started["state"] == "running" and len(started["items"]) == 2
        status, _, payload = tw.request(server, "POST", "/api/fleet", {"machine": "M02"})
        assert status == 409
        state = wait_fleet(server, started["id"])
        items = {item["kit"]: item for item in state["items"]}
        issued, copy = items["Команда_3"], items[uploaded["id"]]
        assert issued["verdict"] == "moved", issued
        assert issued["used_ops"] and all(move["to"] == "M01" for move in issued["moved"])
        assert copy["verdict"] == "threat" and copy["blocked"], copy
        # Пересчёт — обычные прогоны: базовый и rerun видны в истории
        _, runs = tw.get_json(server, "/api/runs")
        assert {issued["base"], issued["run"], copy["base"], copy["run"]} <= {run["id"] for run in runs}
        _, latest = tw.get_json(server, "/api/fleet")
        assert latest["id"] == state["id"]

        status, _, payload = tw.request(server, "POST", "/api/fleet", {"machine": "M99"})
        state = wait_fleet(server, json.loads(payload)["id"])
        assert {item["verdict"] for item in state["items"]} == {"no_machine"}
        status, _, _ = tw.request(server, "POST", "/api/fleet", {"machine": "M 02; rm"})
        assert status == 400
    finally:
        server.shutdown()
        server.server_close()


def fake_run(path: Path, ops: list[tuple[str, str, str]], readiness: str = "ready") -> Path:
    """SYNTHETIC: папка прогона с маршрутом (ключ, станок, статус) и готовностью."""
    path.mkdir(parents=True)
    route = {
        "payload": {
            "ops": [{"key": k, "seq": k, "name": k, "machine_id": m, "status": s} for k, m, s in ops],
            "total_planned_minutes": 10.0,
        }
    }
    (path / "03_route.json").write_text(json.dumps(route), encoding="utf-8")
    manifest = {"status": "complete", "readiness": {"status": readiness}}
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_verdict_ignores_operations_blocked_before_failure(tmp_path):
    """Операция, заблокированная ещё в базовом прогоне (ошибка данных), не делает деталь «под угрозой»."""
    from cncplan.web.fleet import verdict

    base = fake_run(tmp_path / "base", [("OP10", "M02", "planned"), ("OP60", "M02", "blocked")], "blocked")
    after = fake_run(tmp_path / "after", [("OP10", "M01", "planned"), ("OP60", "M01", "blocked")], "blocked")
    result = verdict("M02", base, after)
    assert result["verdict"] == "moved" and "ещё до отказа" in result["reason"]
    lost = fake_run(tmp_path / "lost", [("OP10", "M02", "blocked"), ("OP60", "M01", "blocked")], "blocked")
    assert verdict("M02", base, lost)["verdict"] == "threat"
    idle = fake_run(tmp_path / "idle", [("OP10", "M01", "planned")])
    assert verdict("M03", idle, idle)["verdict"] == "unaffected"
