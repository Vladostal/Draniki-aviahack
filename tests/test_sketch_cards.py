"""Карты эскизов на настоящих STEP и при SYNTHETIC-изменениях условий."""

from hashlib import sha256
from pathlib import Path

import pytest
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE
from test_rerun import DATA, KIT, cli, read_json

from cncplan.agents.a5_docs import content
from cncplan.agents.a5_docs.sketch import eligible
from cncplan.agents.a5_docs.sketch_geometry import SketchUnavailable, StepViews
from cncplan.io.kit_loader import load_kit
from cncplan.orchestrator.runner import FILES, RunContext, load_envelope


@pytest.fixture(scope="module")
def auto_run(tmp_path_factory):
    """Базовый офлайн-прогон всех шести агентов на NP-03."""
    return run_kit(KIT, tmp_path_factory.mktemp("np03"), "auto")


def run_kit(kit, out, mode):
    """Запускает полный сценарий, возвращает папку прогона и результат выпуска."""
    code, result, err = cli("run", "--kit", kit, "--llm", "none", "--sketch", mode, "--output", out)
    assert code == 0, err
    return Path(result["run_dir"]), result["sketch"]


def load_docs(run, kit_dir=KIT):
    """Собирает входы A5 из сохранённых результатов итоговой итерации."""
    kit = load_kit(kit_dir)
    results = {agent: load_envelope(run / filename, agent) for agent, filename in FILES.items() if agent != "A5"}
    return content.load(RunContext(kit, kit.order.as_of, run, results))


def assert_links(run, sketch):
    """МК, ОК и HTML указывают на выпущенный файл; контрольный хеш совпадает."""
    pdf = run / sketch["path"]
    assert pdf.read_bytes().startswith(b"%PDF-")
    docx = Document(pdf.parent / f"{sketch['card_id']}_{sketch['target']['op_code']}.docx")
    links = [rel.target_ref for rel in docx.part.rels.values() if rel.reltype == RELATIONSHIP_TYPE.HYPERLINK]
    assert links == [pdf.name]
    mk = Document(pdf.parent / "МК.docx")
    assert any(
        row.cells[0].text.splitlines()[0] == sketch["seq"] and sketch["card_id"] in row.cells[-1].text
        for row in mk.tables[0].rows[1:]
    )
    html = (pdf.parent / "Комплект_ТД.html").read_text(encoding="utf-8")
    assert f'href="#{sketch["card_id"]}"' in html and f'href="{pdf.name}"' in html
    report = read_json(run / "05_docs.json")["payload"]
    assert report["links_ok"] and report["sketch"] == sketch
    (entry,) = [item for item in report["files"] if item["kind"] == "КЭ"]
    assert entry["path"] == sketch["path"] and entry["sha256"] == sha256(pdf.read_bytes()).hexdigest()


def test_auto_pocket_from_np03(auto_run):
    """Автовыбор кармана: профиль разреза и размеры взяты из STEP и A02."""
    run, result = auto_run
    assert result["seq"] == "040" and result["target"]["op_code"] == "OP30"
    assert_links(run, result)
    d = load_docs(run)
    sketch = eligible(d, "auto", None)[0]
    (page,) = sketch.pages
    assert page.views.bounds.lower == (30, 23, 11)
    assert page.views.bounds.upper == (74, 51, 11)
    assert len(page.views.machined) == 3
    assert {tuple(sorted({point[1] for point in edge})) for edge in page.views.machined} == {(11,), (11, 16)}
    assert page.dimensions["width_x"].value == "44 ±0,1"
    assert page.dimensions["depth"].requirement_id == "RQ-11"
    assert page.dimensions["corner_radius"].value == "5 ±0,2"


def test_manual_step_on_another_part(tmp_path):
    """Явный номер операции на NP-02, размеры и реальные стенка и дно другого STEP."""
    kit = DATA / "Команда_2"
    run, result = run_kit(kit, tmp_path, "30")
    assert result["seq"] == "030" and result["target"]["op_code"] == "OP25"
    assert_links(run, result)
    (page,) = eligible(load_docs(run, kit), "030", None)[0].pages
    assert page.views.wall_at == 101
    assert len(page.views.machined) == 2
    assert page.dimensions["width"].value == "7 ±0,1"
    assert page.dimensions["depth"].value == "2 ±0,1"


@pytest.mark.parametrize(
    ("seq", "code", "qty", "diameter"),
    [
        ("050", "OP40", 3, "6,6 ±0,1"),
        ("070", "OP60", 1, "10 (0 / +0,015)"),
    ],
)
def test_common_bore_views(auto_run, tmp_path, seq, code, qty, diameter):
    """Сверление и развёртывание: фактические цилиндры по отдельности и допуски готовых отверстий."""
    base, _ = auto_run
    status, result, err = cli("sketch", "--base", base, "--op", seq, "--output", tmp_path)
    assert status == 0, err
    assert result["sketch"]["target"]["op_code"] == code
    assert_links(Path(result["run_dir"]), result["sketch"])
    d = load_docs(base)
    sketch = eligible(d, seq, None)[0]
    assert len(sketch.pages) == qty
    for page in sketch.pages:
        assert page.dimensions["dia"].value == diameter
        assert len(page.views.machined) == 2
        assert len(page.views.outlines) == 1
        for wall in page.views.machined:
            assert {z for _, z in wall} == {0, 16}
        assert sorted({x for wall in page.views.machined for x, _ in wall}) == [
            page.views.bounds.lower[0],
            page.views.bounds.upper[0],
        ]


def test_face_order_and_ambiguity(auto_run):
    """Переупорядочение граней сохраняет выделение, повтор кандидата вызывает отказ."""
    d = load_docs(auto_run[0])
    feature = next(feature for feature in d.geometry.features if feature.kind == "pocket")
    geometry = StepViews(d.kit.path("step"))
    first = geometry.flat(feature)
    geometry.faces = geometry.faces[::-1]
    second = geometry.flat(feature)
    assert first.bounds == second.bounds and set(first.machined) == set(second.machined)
    floor = next(face for face in geometry.faces if face[1].bounds == first.bounds)
    geometry.faces = (*geometry.faces, floor)
    with pytest.raises(SketchUnavailable, match="однозначно"):
        geometry.flat(feature)


def test_refusals_do_not_link_to_nonexistent_sketch(auto_run, tmp_path):
    """Нет файла и ссылок для отсутствующей или заблокированной операции."""
    base, _ = auto_run
    code, result, err = cli("sketch", "--base", base, "--op", "999", "--output", tmp_path)
    assert code == 2 and "нет однозначной" in err
    out = Path(result["run_dir"]) / "out"
    assert not list(out.glob("KE-*.pdf"))
    assert 'href="KE-' not in (out / "Комплект_ТД.html").read_text(encoding="utf-8")
    d = load_docs(base)
    op = next(op for op in d.route.ops if op.op_code == "OP30")
    op.status, op.reason_code = "blocked", "SYNTHETIC"
    with pytest.raises(SketchUnavailable, match="заблокирована"):
        eligible(d, op.seq, None)
    d.route.ops = [operation for operation in d.route.ops if operation.op_code in {"OP15", "OP80"}]
    with pytest.raises(SketchUnavailable, match="нет операций"):
        eligible(d, "auto", None)


def test_release_only_documents_keeps_base(auto_run, tmp_path):
    """Повторный выпуск A5 в соседний каталог без пересчёта и изменения исходной папки."""
    base, original = auto_run
    before = {path: sha256(path.read_bytes()).hexdigest() for path in base.rglob("*") if path.is_file()}
    code, result, err = cli("sketch", "--base", base, "--op", "30", "--output", tmp_path)
    assert code == 0, err
    release = Path(result["run_dir"])
    manifest = read_json(release / "manifest.json")
    assert manifest["documents_from"] == str(base)
    assert manifest["outputs"] == {"A5": "05_docs.json"}
    assert result["sketch"]["target"]["op_code"] == "OP25"
    assert_links(release, result["sketch"])
    assert read_json(base / "manifest.json")["sketch_result"] == original
    assert {path: sha256(path.read_bytes()).hexdigest() for path in base.rglob("*") if path.is_file()} == before


def test_manual_selection_tracks_renumbering(auto_run):
    """SYNTHETIC-перенумерация не позволяет выпустить эскиз другой операции со старым номером."""
    base, result = auto_run
    d = load_docs(base)
    pocket = next(op for op in d.route.ops if op.op_code == "OP30")
    other = next(op for op in d.route.ops if op.op_code == "OP25")
    old, new = pocket.seq, other.seq
    pocket_card, other_card = d.card_of(old), d.card_of(new)
    pocket.seq, other.seq = new, old
    pocket_card.seq, other_card.seq = new, old
    pocket_card.card_id, other_card.card_id = other_card.card_id, pocket_card.card_id
    assert eligible(d, "previous", result["target"])[0].card.seq == new
    assert eligible(d, old, None)[0].target["op_code"] == "OP25"


def test_rerun_manual_selection_auto_regenerates_links(auto_run, tmp_path):
    """SYNTHETIC-изменение доступности станка пересчитывает ОК и формирует КЭ заново."""
    base, _ = auto_run
    code, selected, err = cli(
        "rerun", "--base", base, "--set", "order.batch_size=11", "--sketch", "030", "--output", tmp_path / "manual"
    )
    assert code == 0, err
    manual = Path(selected["run_dir"])
    op = next(op for op in read_json(manual / "03_route.json")["payload"]["ops"] if op["op_code"] == "OP25")
    code, changed, err = cli(
        "rerun", "--base", manual, "--set", f"A05_01.{op['machine_id']}.available=no", "--output", tmp_path / "change"
    )
    assert code == 0, err
    rerun = Path(changed["run_dir"])
    assert changed["sketch"]["target"] == selected["sketch"]["target"]
    assert_links(rerun, changed["sketch"])
    assert len(list((rerun / "out").glob("KE-*.pdf"))) == 1


def test_rerun_renumbers_and_removes_obsolete_links(auto_run, tmp_path):
    """SYNTHETIC-ограничение станков даёт OP15 и новый номер; блокировка убирает КЭ."""
    base, _ = auto_run
    manual, first = run_kit(KIT, tmp_path / "manual", "040")
    route = read_json(manual / "03_route.json")["payload"]["ops"]
    current = next(op["machine_id"] for op in route if op["op_code"] == "OP25")
    alternate = next(machine for machine in ("M01", "M02") if machine != current)
    code, changed, err = cli(
        "rerun",
        "--base",
        manual,
        "--set",
        f"A05_02.OP20.machine_ids={alternate}",
        "--set",
        f"A05_02.OP25.machine_ids={current}",
        "--output",
        tmp_path / "renumber",
    )
    assert code == 0, err
    run = Path(changed["run_dir"])
    result = changed["sketch"]
    assert result["seq"] != first["seq"] and result["target"] == first["target"]
    assert_links(run, result)
    assert not (run / first["path"]).exists()
    assert Path(first["path"]).name not in (run / "out" / "Комплект_ТД.html").read_text(encoding="utf-8")

    code, blocked, err = cli(
        "rerun",
        "--base",
        run,
        "--set",
        f"A05_01.{current}.available=no",
        "--set",
        f"A05_01.{alternate}.available=no",
        "--output",
        tmp_path / "blocked",
    )
    assert code == 0, err
    assert blocked["status"] == "blocked" and blocked["sketch"]["status"] == "unavailable"
    assert "заблокирована" in blocked["sketch"]["reason"]
    out = Path(blocked["run_dir"]) / "out"
    assert not list(out.glob("KE-*.pdf"))
    assert 'href="KE-' not in (out / "Комплект_ТД.html").read_text(encoding="utf-8")
    assert (base / first["path"]).is_file()


def test_rerun_uses_effective_requirements(auto_run, tmp_path):
    """SYNTHETIC-допуск в новой копии A02 обновляет размеры и результат A2."""
    base, original = auto_run
    code, result, err = cli("rerun", "--base", base, "--set", "A02.RQ-09.upper_deviation=0.125", "--output", tmp_path)
    assert code == 0, err
    run = Path(result["run_dir"])
    assert_links(run, result["sketch"])
    assert result["sketch"]["target"] == original["target"]
    assert (run / result["sketch"]["path"]).read_bytes() != (base / original["path"]).read_bytes()
    effective = read_json(run / "00_kit.json")["files"]["A02"]["file"]
    assert (run / "inputs") in Path(effective).parents
    events = (run / "events.jsonl").read_text(encoding="utf-8")
    assert '"agent": "A2", "kind": "recomputed"' in events
