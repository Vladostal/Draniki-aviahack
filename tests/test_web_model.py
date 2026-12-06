"""3D-модель для веб-интерфейса: сетка из STEP совпадает с разбором A2, шаги анимации — с маршрутом A3.

Перезапуски с недоступными станками — SYNTHETIC-изменения справочника A05_01 для проверки блокировок.
"""

import http.client
import json
import threading
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from math import isclose, prod
from pathlib import Path
from urllib.parse import quote

import pytest

from cncplan.agents.a2_geometry.agent import analyze_kit
from cncplan.cli import main
from cncplan.io.kit_loader import load_kit
from cncplan.web.model3d import kit_model, run_model
from cncplan.web.server import WebServer

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
TEAMS = ["Команда_1", "Команда_2", "Команда_3", "Команда_4"]


def cli(*args) -> dict:
    """CLI в процессе теста; возвращает JSON из stdout."""
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(arg) for arg in args])
    assert code == 0, err.getvalue()
    return json.loads(out.getvalue())


def mesh_volume(mesh: dict) -> float:
    """Объём замкнутой сетки по формуле дивергенции; положителен, только если нормали смотрят наружу."""
    p, idx = mesh["positions"], mesh["indices"]
    total = 0.0
    for i in range(0, len(idx), 3):
        a, b, c = (p[3 * k : 3 * k + 3] for k in idx[i : i + 3])
        total += (
            a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])
        )
    return total / 6


@pytest.mark.parametrize("team", TEAMS)
def test_kit_model_matches_a2(team):
    """Элементы модели те же, что у A2; объём сетки детали и снимаемых объёмов сходится с габаритом."""
    kit = load_kit(DATA / team)
    report = analyze_kit(kit).payload
    model = kit_model(DATA / team)
    assert [(f["fid"], f["kind"]) for f in model["features"]] == [(f.fid, f.kind) for f in report.features]
    assert model["bbox"] == {"x": report.bbox.x, "y": report.bbox.y, "z": report.bbox.z}
    part = mesh_volume(model["part"])
    assert isclose(part, report.volume_mm3, rel_tol=0.02)
    removed = sum(mesh_volume(f["mesh"]) for f in model["features"] if f["mesh"])
    assert isclose(part + removed, prod(model["bbox"].values()), rel_tol=0.02)
    # Деталь в системе баз A/B/C: нижний угол габарита в нуле, заготовка вокруг детали
    xs, ys, zs = (model["part"]["positions"][axis::3] for axis in range(3))
    assert min(xs) == pytest.approx(0, abs=1e-3) and min(zs) == pytest.approx(0, abs=1e-3)
    assert max(xs) == pytest.approx(report.bbox.x, abs=1e-3) and max(ys) == pytest.approx(report.bbox.y, abs=1e-3)
    blank = model["blank"]
    assert blank["size"] == kit.order.blank.model_dump()
    assert all(origin <= 0 for origin in blank["origin"])


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """NP-03: базовый прогон и перезапуск без M01 и M02 (часть операций блокируется)."""
    root = tmp_path_factory.mktemp("model_runs")
    base = Path(cli("run", "--kit", DATA / "Команда_3", "--llm", "none", "--output", root)["run_dir"])
    blocked = Path(
        cli(
            "rerun",
            "--base",
            base,
            "--set",
            "A05_01.M01.available=no",
            "--set",
            "A05_01.M02.available=no",
            "--llm",
            "none",
        )["run_dir"]
    )
    return root, base, blocked


def test_run_steps_follow_route(runs):
    """Каждый элемент снимается ровно один раз, припуск — по всем трём осям, порядок — как в маршруте."""
    _, base, _ = runs
    model = run_model(base)
    route = json.loads((base / "03_route.json").read_text(encoding="utf-8"))["payload"]["ops"]
    assert [s["seq"] for s in model["steps"]] == [op["seq"] for op in route]
    cut = [fid for step in model["steps"] for fid in step["cut"]]
    assert sorted(cut) == sorted(f["fid"] for f in model["features"])
    assert sorted(axis for step in model["steps"] for axis in step["axes"]) == ["x", "y", "z"]
    # Вид шага — по данным: снимает материал, проходит по готовому, кромки, контроль, перемещение
    kinds = {step["kind"] for step in model["steps"]}
    assert {"cut", "finish", "edges", "inspect", "move"} <= kinds
    assert all(step["kind"] == "cut" for step in model["steps"] if step["cut"] or step["axes"])
    # Элемент из двух операций (сверление, затем развёртывание) снимается первой из них
    twice = [fid for fid in cut if sum(fid in s["features"] for s in model["steps"]) > 1]
    for fid in twice:
        first = next(s for s in model["steps"] if fid in s["features"])
        assert fid in first["cut"]


def test_blocked_steps_keep_material(runs):
    """Заблокированная операция ничего не снимает: элементы и припуск остаются на детали."""
    _, _, blocked = runs
    steps = run_model(blocked)["steps"]
    stuck = [s for s in steps if s["status"] == "blocked"]
    assert stuck, "SYNTHETIC: без M01 и M02 часть операций должна блокироваться"
    assert all(not s["cut"] and not s["axes"] and s["kind"] == "blocked" for s in stuck)


def test_model_api(runs):
    """GET /api/kits/<id>/model и /api/runs/<id>/model отдают JSON; неизвестный комплект — ошибка."""
    root, base, _ = runs
    server = WebServer(("127.0.0.1", 0), root, DATA)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:

        def get(path: str):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=60)
            conn.request("GET", path)
            response = conn.getresponse()
            return response.status, json.loads(response.read())

        status, kit = get(f"/api/kits/{quote('Команда_3')}/model")
        assert status == 200 and kit["steps"] == [] and kit["part"]["indices"]
        status, run = get(f"/api/runs/{base.name}/model")
        assert status == 200 and run["steps"] and run["sha256"] == kit["sha256"]
        status, error = get("/api/kits/missing/model")
        assert status == 400 and "error" in error
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("change", ["bottom_step", "boss_on_top", "edge_chamfer", "hole_in_pocket"])
def test_kit_model_on_synthetic_extra_element(tmp_path, change):
    """SYNTHETIC: деталь с дополнительным элементом (как у контрольной детали) — модель сходится с A2 и габаритом.

    Изменения STEP — те же, что в тестах A2 (tests/test_a2_geometry.py). Комплект лежит отдельно от
    общих справочников: модели нужны только STEP и задание.
    """
    import test_a2_geometry as a2

    folder, kit, _ = a2.synthetic_kit(tmp_path, 3, getattr(a2, change))
    report = analyze_kit(kit).payload
    model = kit_model(folder)
    assert [(f["fid"], f["kind"]) for f in model["features"]] == [(f.fid, f.kind) for f in report.features]
    part = mesh_volume(model["part"])
    removed = sum(mesh_volume(f["mesh"]) for f in model["features"] if f["mesh"])
    assert isclose(part, report.volume_mm3, rel_tol=0.02)
    assert isclose(part + removed, prod(model["bbox"].values()), rel_tol=0.02)
