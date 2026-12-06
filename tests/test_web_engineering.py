"""Инженерные данные и телеметрия прогона для веб-интерфейса (web/engineering.py).

Прогоны строятся на реальных комплектах NP-03 и NP-01 во временных папках pytest; изменённые копии
справочников внутри них — SYNTHETIC-модификации для проверки, а не данные кейса.
"""

import http.client
import json
import math
import shutil
import threading
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path

import pytest

from cncplan.cli import main
from cncplan.io.kit_loader import read_table
from cncplan.web.engineering import engineering, telemetry
from cncplan.web.server import WebServer

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
KITS = {"NP-03": DATA / "Команда_3", "NP-01": DATA / "Команда_1"}
ENGINEERING_KEYS = [
    "order",
    "code_sha256",
    "geometry",
    "requirements",
    "ops",
    "assumptions",
    "feasibility",
    "inspection",
    "rules",
    "machines",
    "tooling",
    "modes",
    "forecast",
]
SOURCE_KEYS = {"table", "file", "row", "column"}


def cli(*args: str) -> dict:
    """Запускает CLI в процессе теста и возвращает JSON из stdout."""
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(arg) for arg in args])
    assert code == 0, err.getvalue()
    return json.loads(out.getvalue())


def envelope(run_dir: Path, name: str) -> dict:
    """Payload конверта агента из папки прогона."""
    return json.loads((run_dir / name).read_text(encoding="utf-8"))["payload"]


def input_rows(run_dir: Path, key: str) -> list[dict[str, str]]:
    """Строки снимка входного справочника прогона."""
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    return read_table(run_dir / manifest["input_snapshots"][key])[1]


@pytest.fixture(scope="module")
def run_dirs(tmp_path_factory) -> dict[str, Path]:
    """Базовые прогоны NP-03 и NP-01 и перезапуск NP-03 с недоступным M02."""
    root = tmp_path_factory.mktemp("engineering_runs")
    dirs = {
        part: Path(cli("run", "--kit", kit, "--llm", "none", "--output", root)["run_dir"]) for part, kit in KITS.items()
    }
    dirs["rerun"] = Path(
        cli("rerun", "--base", dirs["NP-03"], "--set", "A05_01.M02.available=no", "--llm", "none")["run_dir"]
    )
    return dirs


@pytest.fixture(scope="module", params=list(KITS))
def case(request, run_dirs) -> tuple[Path, dict]:
    """Папка прогона и его инженерные данные; тесты повторяются на двух деталях."""
    run_dir = run_dirs[request.param]
    return run_dir, engineering(run_dir)


def check_source(source: dict) -> None:
    """Источник числа: справочник, имя файла без пути, строка и столбец."""
    assert set(source) == SOURCE_KEYS
    assert source["table"] and source["file"] and "/" not in source["file"] and "\\" not in source["file"]


def check_quantity(quantity: dict) -> None:
    """Число с единицей, правилом и источниками."""
    assert set(quantity) == {"value", "unit", "derivation", "sources"}
    assert isinstance(quantity["value"], (int, float)) and isinstance(quantity["unit"], str)
    for source in quantity["sources"]:
        check_source(source)


def test_top_level_and_order(case):
    """Ключи ответа по интерфейсу Engineering; задание и хэш кода из файлов прогона; без абсолютных путей."""
    run_dir, data = case
    assert list(data) == ENGINEERING_KEYS
    kit = json.loads((run_dir / "00_kit.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert data["order"]["part_id"] == kit["order"]["part_id"]
    assert data["order"]["batch_size"] == kit["order"]["batch_size"]
    assert data["order"]["as_of"] == manifest["as_of"]
    assert set(data["order"]["blank"]) == {"x", "y", "z"}
    assert data["code_sha256"] == manifest["code_sha256"]
    dumped = json.dumps(data, ensure_ascii=False)
    assert str(run_dir) not in dumped and str(DATA) not in dumped


def test_ops_match_route(case):
    """Операции — маршрут A3 по порядку, слитый с картами A4; нормы времени с источниками."""
    run_dir, data = case
    route = envelope(run_dir, "03_route.json")["ops"]
    process = envelope(run_dir, "04_process.json")
    cards = {card["seq"]: card for card in process["op_cards"]}
    assert [(op["seq"], op["op_code"], op["machine_id"], op["status"]) for op in data["ops"]] == [
        (op["seq"], op["op_code"], op["machine_id"], op["status"]) for op in route
    ]
    for op, source in zip(data["ops"], route, strict=True):
        assert op["key"] == source["key"] and op["features"] == source["features"]
        assert op["requirement_ids"] == source["requirement_ids"] and op["t_batch"] == source["t_batch"]
        assert op["t_pz"]["value"] == source["t_pz"] and op["t_sht"]["value"] == source["t_sht"]
        check_quantity(op["t_pz"])
        check_quantity(op["t_sht"])
        assert len(op["candidates"]) == len(source["candidates"])
        assert set(source["decision"]["rule_ids"]) <= set(op["rules"]) and len(op["rules"]) == len(set(op["rules"]))
        card = cards.get(op["seq"])
        if card is not None:
            assert op["card_id"] == card["card_id"] and op["setup_text"] == card["setup_text"]
            assert [tr["tid"] for tr in op["transitions"]] == [tr["tid"] for tr in card["transitions"]]
            assert op["t_pz"]["sources"], "норма времени карты без источника"
    inspection = process["inspection_card"]
    control = next(op for op in data["ops"] if op["seq"] == inspection["seq"])
    assert control["card_id"] == inspection["card_id"] and control["transitions"] == []


def test_modes_have_range_sources_and_derived(case):
    """Режимы: выбранное значение внутри диапазона A06_02 и предела станка, источники, vc и подача на оборот."""
    run_dir, data = case
    modes = {row["cutting_resource_id"]: row for row in input_rows(run_dir, "A06_02")}
    tools = {row["resource_id"]: row for row in input_rows(run_dir, "A06_01")}
    machines = {row["machine_id"]: row for row in input_rows(run_dir, "A05_01")}
    seen = 0
    for op in data["ops"]:
        for transition in op["transitions"]:
            mode = transition["mode"]
            if mode is None:
                continue
            seen += 1
            row = modes[mode["cutting_resource_id"]]
            assert mode["range"]["n"] == [float(row["n_min_rpm"]), float(row["n_max_rpm"])]
            assert mode["range"]["F"] == [float(row["feed_min_mm_min"]), float(row["feed_max_mm_min"])]
            assert mode["range"]["n_limit"] == float(machines[op["machine_id"]]["max_spindle_rpm"])
            assert mode["range"]["F_limit"] == float(machines[op["machine_id"]]["max_feed_mm_min"])
            low, high = mode["range"]["n"]
            assert low <= mode["n"]["value"] <= min(high, mode["range"]["n_limit"])
            for name in ("n", "F"):
                check_quantity(mode[name])
                assert {(s["table"], s["row"]) for s in mode[name]["sources"]} >= {
                    ("A06_02", mode["cutting_resource_id"])
                }
                assert all(source["column"] for source in mode[name]["sources"])
            diameter = float(tools[transition["tool_id"]]["diameter_mm"])
            vc, f_rev = mode["derived"]["vc"], mode["derived"]["f_rev"]
            assert vc["value"] == round(math.pi * diameter * mode["n"]["value"] / 1000, 1) and vc["unit"] == "м/мин"
            assert f_rev["value"] == round(mode["F"]["value"] / mode["n"]["value"], 3) and f_rev["unit"] == "мм/об"
            assert "расчёт" in vc["derivation"] and "расчёт" in f_rev["derivation"]
            assert vc["sources"][0] == {
                "table": "A06_01",
                "file": vc["sources"][0]["file"],
                "row": transition["tool_id"],
                "column": "diameter_mm",
            }
    assert seen, "в прогоне нет переходов с режимами"


def test_requirements_cover_a02(case):
    """Требования — все строки A02; покрытие как в 04_process.json; связь с элементом STEP и операциями."""
    run_dir, data = case
    rows = input_rows(run_dir, "A02")
    coverage = envelope(run_dir, "04_process.json")["coverage"]
    route = envelope(run_dir, "03_route.json")["ops"]
    links = envelope(run_dir, "02_geometry.json")["links"]
    assert [item["requirement_id"] for item in data["requirements"]] == [row["requirement_id"] for row in rows]
    for item, row in zip(data["requirements"], rows, strict=True):
        assert item["nominal"] == row["nominal_or_limit"] and item["lower"] == row["lower_deviation"]
        assert item["parameter"] == row["parameter"] and item["bases"] == [
            b for b in row["reference_bases"].split("|") if b
        ]
        assert item["coverage"] == coverage.get(item["requirement_id"], [])
        assert item["ops"] == [op["seq"] for op in route if item["requirement_id"] in op["requirement_ids"]]
    by_requirement = {rid: link["fid"] for link in links for rid in link["requirement_ids"]}
    for item in data["requirements"]:
        if item["requirement_id"] in by_requirement:
            assert item["fid"] == by_requirement[item["requirement_id"]]


def test_geometry_features(case):
    """Элементы STEP со связями A02 и позициями маршрута."""
    run_dir, data = case
    geometry = envelope(run_dir, "02_geometry.json")
    route = envelope(run_dir, "03_route.json")["ops"]
    assert data["geometry"]["bbox"] == geometry["bbox"] and set(data["geometry"]["datum"]) >= {"A", "B", "C", "method"}
    assert [feature["fid"] for feature in data["geometry"]["features"]] == [f["fid"] for f in geometry["features"]]
    links = {link["fid"]: link for link in geometry["links"]}
    for feature in data["geometry"]["features"]:
        assert feature["ops"] == [op["seq"] for op in route if feature["fid"] in op["features"]]
        assert feature["element_id"] == links.get(feature["fid"], {}).get("element_id")


def test_feasibility_inspection_rules(case):
    """Матрица выполнимости, ОК техконтроля и правила A04 — как в файлах A4 и A1."""
    run_dir, data = case
    process = envelope(run_dir, "04_process.json")
    table = process["feasibility_table"]
    assert [(c["seq"], c["machine_id"], c["chosen"], c["verdict"]) for c in data["feasibility"]] == [
        (c["seq"], c["machine_id"], c["chosen"], c["verdict"]) for c in table
    ]
    assert all(
        set(check) == {"check", "ok", "reason_code", "text", "elements", "fids"}
        for cell in data["feasibility"]
        for check in cell["checks"]
    )
    chosen = {cell["seq"]: cell["machine_id"] for cell in data["feasibility"] if cell["chosen"]}
    machines = {op["seq"]: op["machine_id"] for op in data["ops"]}
    assert chosen and all(machines[seq] == machine for seq, machine in chosen.items())
    card = process["inspection_card"]
    assert data["inspection"]["card_id"] == card["card_id"] and len(data["inspection"]["lines"]) == len(card["lines"])
    for line in data["inspection"]["lines"]:
        assert line["instrument_ok"] in (True, False, None) and line["requirement_id"]
        for source in line["sources"]:
            check_source(source)
    check_quantity(data["inspection"]["t_pz"])
    assert data["inspection"]["rules"]
    norms = envelope(run_dir, "01_norms.json")["rules"]
    assert [rule["rule_id"] for rule in data["rules"]] == [rule["rule_id"] for rule in norms]
    applied = {rule["rule_id"]: rule["ops"] for rule in data["rules"]}
    for op in data["ops"]:
        for rule_id in op["rules"]:
            assert rule_id not in applied or op["seq"] in applied[rule_id]


def test_passports_and_forecast(case):
    """Паспорта станков, оснастка и режимы — все строки справочников; сведения о модели A6."""
    run_dir, data = case
    machines = input_rows(run_dir, "A05_01")
    assert [m["id"] for m in data["machines"]] == [row["machine_id"] for row in machines]
    first, row = data["machines"][0], machines[0]
    assert first["capacity"] == {axis: float(row[f"capacity_{axis}_mm"]) for axis in "xyz"}
    assert first["operation_ids"] == row["operation_ids"].split("|") and first["available"] is (
        row["available"] == "yes"
    )
    assert [t["id"] for t in data["tooling"]] == [r["resource_id"] for r in input_rows(run_dir, "A06_01")]
    assert [m["id"] for m in data["modes"]] == [r["cutting_resource_id"] for r in input_rows(run_dir, "A06_02")]
    forecast = envelope(run_dir, "06_forecast.json")
    assert data["forecast"]["split"] == forecast["split"]
    assert data["forecast"]["model"]["n_features"] == len(forecast["inference_model"]["features"])
    assert data["forecast"]["thresholds"]["high"] == forecast["levels"]["inference_model"]["high"]
    assert data["forecast"]["metrics"]["pr_auc"] == forecast["metrics"]["pr_auc"]
    assert all(not isinstance(value, (list, dict)) for value in data["forecast"]["metrics"].values())
    assert set(data["forecast"]["baselines"]) == set(forecast["baselines"])
    assert isinstance(data["forecast"]["data_quality"]["duplicates"], int)


def test_rerun_reads_changed_table(run_dirs):
    """Перезапуск: паспорт станка читается из изменённой копии A05_01, источники называют справочник."""
    data = engineering(run_dirs["rerun"])
    available = {machine["id"]: machine["available"] for machine in data["machines"]}
    assert available["M02"] is False and available["M01"] is True
    tables = {source["table"] for op in data["ops"] for source in op["sources"]}
    assert "A05_01" in tables and all("/" not in table for table in tables)


def test_telemetry_not_after_as_of(case):
    """Телеметрия: точки и события не позже момента прогноза, по возрастанию времени; days обрезает начало."""
    run_dir, data = case
    full = telemetry(run_dir)
    as_of = datetime.fromisoformat(full["as_of"])
    assert full["as_of"] == data["order"]["as_of"] and full["data_type"] == "SYNTHETIC"
    rows = input_rows(run_dir, "A08")
    assert set(full["machines"]) == {row["machine_id"] for row in rows}
    kept = sum(len(machine["points"]) for machine in full["machines"].values())
    assert kept == sum(datetime.fromisoformat(row["timestamp"]) <= as_of for row in rows) < len(rows)
    for machine in full["machines"].values():
        stamps = [datetime.fromisoformat(point["t"]) for point in machine["points"]]
        assert stamps == sorted(stamps) and stamps[-1] <= as_of
        assert set(machine["points"][0]) == {"t", "state", "hours", "load", "temp", "vib", "warn"}
        for event in machine["events"]:
            assert set(event) == {"id", "start", "end", "type", "cause"}
            assert datetime.fromisoformat(event["start"]) <= as_of
            assert event["end"] is None or datetime.fromisoformat(event["end"]) <= as_of
    recent = telemetry(run_dir, days=14)
    for machine_id, machine in recent["machines"].items():
        assert datetime.fromisoformat(machine["points"][0]["t"]) >= as_of - timedelta(days=14)
        assert machine["points"][-1] == full["machines"][machine_id]["points"][-1]
        assert len(machine["points"]) < len(full["machines"][machine_id]["points"])


def test_event_end_after_as_of_is_hidden(run_dirs, tmp_path):
    """Событие, начавшееся до момента прогноза и ещё не закончившееся, отдаётся без конца."""
    run_dir = tmp_path / "moved"
    shutil.copytree(run_dirs["NP-03"], run_dir)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    events = input_rows(run_dir, "A09")
    target = next(row for row in events if row["ended_at"] > row["started_at"])
    start, end = datetime.fromisoformat(target["started_at"]), datetime.fromisoformat(target["ended_at"])
    manifest["as_of"] = (start + (end - start) / 2).isoformat()
    (run_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    data = telemetry(run_dir)
    found = [
        event
        for machine in data["machines"].values()
        for event in machine["events"]
        if event["id"] == target["event_id"]
    ]
    assert found and found[0]["end"] is None


def test_broken_files_do_not_break(run_dirs, tmp_path):
    """Битые и отсутствующие файлы прогона: ответ строится, части — None или []."""
    broken = tmp_path / "broken"
    shutil.copytree(run_dirs["NP-03"], broken)
    (broken / "02_geometry.json").write_text("{недописан", encoding="utf-8")
    (broken / "04_process.json").unlink()
    (broken / "06_forecast.json").write_text(json.dumps({"payload": {"levels": 5, "model": "x"}}), encoding="utf-8")
    (broken / "01_norms.json").write_text(json.dumps({"payload": {"rules": "нет"}}), encoding="utf-8")
    data = engineering(broken)
    assert list(data) == ENGINEERING_KEYS
    assert data["geometry"] is None and data["inspection"] is None and data["feasibility"] == []
    assert data["forecast"] is None and data["rules"] == []
    # Маршрут и A02 целы: операции есть (без карт), требования без покрытия.
    assert data["ops"] and all(op["transitions"] == [] and op["card_id"] is None for op in data["ops"])
    assert all(op["t_pz"]["unit"] == "мин" for op in data["ops"])
    assert data["requirements"] and all(item["coverage"] == [] and item["fid"] is None for item in data["requirements"])

    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "manifest.json").write_text("[]", encoding="utf-8")
    data = engineering(empty)
    assert list(data) == ENGINEERING_KEYS and data["order"] is None and data["ops"] == [] and data["machines"] == []
    assert telemetry(empty) == {"as_of": None, "data_type": None, "machines": {}}


def test_http(run_dirs):
    """Эндпоинты сервера: 200 с теми же данными, 404 для неизвестного прогона, 400 для неверного days."""
    run_dir = run_dirs["NP-03"]
    server = WebServer(("127.0.0.1", 0), run_dir.parent)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(path: str):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
        connection.request("GET", path)
        response = connection.getresponse()
        body = json.loads(response.read().decode("utf-8"))
        connection.close()
        return response.status, body

    try:
        status, data = get(f"/api/runs/{run_dir.name}/engineering")
        assert status == 200 and data == json.loads(json.dumps(engineering(run_dir)))
        status, data = get(f"/api/runs/{run_dir.name}/telemetry")
        assert status == 200 and data == json.loads(json.dumps(telemetry(run_dir)))
        status, recent = get(f"/api/runs/{run_dir.name}/telemetry?days=7")
        assert status == 200 and recent == json.loads(json.dumps(telemetry(run_dir, 7)))
        assert get("/api/runs/nope/engineering")[0] == 404
        assert get("/api/runs/nope/telemetry")[0] == 404
        status, error = get(f"/api/runs/{run_dir.name}/telemetry?days=abc")
        assert status == 400 and "error" in error
    finally:
        server.shutdown()
        server.server_close()
