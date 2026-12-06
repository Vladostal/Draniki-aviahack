"""Доступность КЭ и схем на всех операциях справочника, включая SYNTHETIC нижнюю сторону."""

from pathlib import Path

import pytest
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE
from test_a2_geometry import COMMON, bottom_step, cut, cylinder, linked_features, synthetic_kit
from test_rerun import DATA, KIT, cli, read_json
from test_sketch_cards import assert_links, load_docs, run_kit

from cncplan.agents.a5_docs.sketch import SUPPORTED, eligible
from cncplan.agents.a5_docs.sketch_geometry import SketchUnavailable


@pytest.mark.parametrize("team", [1, 2, 3, 4])
def test_select_each_routed_operation(tmp_path, team):
    """Каждый номер из реальной МК выбираем вручную, включая оба служебных типа."""
    kit = DATA / f"Команда_{team}"
    run, _ = run_kit(kit, tmp_path / "base", "auto")
    route = read_json(run / "03_route.json")["payload"]["ops"]
    assert {op["op_code"] for op in route} == SUPPORTED - {"OP70"}
    for op in route:
        status, result, err = cli("sketch", "--base", run, "--op", op["seq"], "--output", tmp_path / "release")
        assert status == 0, err
        release = Path(result["run_dir"])
        pdf = release / result["sketch"]["path"]
        assert result["sketch"]["target"]["op_code"] == op["op_code"]
        if op["op_code"] in {"OP15", "OP80"}:
            report = read_json(release / "05_docs.json")["payload"]
            reference = result["sketch"]["card_id"]
            docx = Document(pdf.parent / ("МК.docx" if op["op_code"] == "OP15" else f"{reference}_OP80.docx"))
            assert pdf.read_bytes().startswith(b"%PDF-")
            assert report["links_ok"]
            assert any(
                rel.target_ref == pdf.name
                for rel in docx.part.rels.values()
                if rel.reltype == RELATIONSHIP_TYPE.HYPERLINK
            )
            assert f'href="{pdf.name}"' in (pdf.parent / "Комплект_ТД.html").read_text(encoding="utf-8")
        else:
            assert_links(release, result["sketch"])


def test_manufacturing_operations_use_distinct_geometry(tmp_path):
    """Два установа, наружный провод и промежуточный цилиндр по A06."""
    run, _ = run_kit(KIT, tmp_path, "auto")
    d = load_docs(run)
    operations = {op.op_code: op.seq for op in d.route.ops}
    first, second = eligible(d, operations["OP10"], None)[0].pages
    assert (first.views.side, second.views.side) == (-1, 1)
    assert set(first.dimensions) == {"flatness", "roughness"}
    assert second.dimensions["part_z"].value == "16 ±0,1"
    assert all({z for _, z in edge} == {0} for edge in first.views.machined)
    assert all({z for _, z in edge} == {16} for edge in second.views.machined)
    (contour,) = eligible(d, operations["OP20"], None)[0].pages
    assert not contour.views.fill and len(contour.views.outlines) == 1
    assert set(contour.dimensions) == {"part_x", "part_y"}
    (prepared,) = eligible(d, operations["OP50"], None)[0].pages
    assert prepared.views.bounds.size()[0] == pytest.approx(9.8)
    assert prepared.dimensions["dia"].requirement_id == "A06_01 T04"
    assert prepared.dimensions["allowance"].value == "0,1"
    (finish,) = eligible(d, operations["OP60"], None)[0].pages
    assert finish.views.bounds.size()[0] == pytest.approx(10)
    (deburr,) = eligible(d, operations["OP75"], None)[0].pages
    assert "не заданы" in deburr.note and not deburr.views.outlines


def synthetic_lower_kit(tmp_path):
    """Учебная деталь с реальной добавленной нижней цековкой, соосной с H01."""

    def modify(solid, base):
        hole = linked_features(base)["H01"]
        return cut(solid, cylinder(hole.position["x"], hole.position["y"], -1, 5.5, 4))

    return synthetic_kit(
        tmp_path,
        3,
        modify,
        rows=(
            {
                "requirement_id": "RQ-SYNTHETIC-31",
                "element_id": "CB-SYNTHETIC",
                "feature_type": "Нижняя цековка",
                "locator": "Со стороны базы A, соосно H01",
                "x_mm": "15",
                "y_mm": "13",
                "z_mm": "0",
                "parameter": "Диаметр",
                "nominal_or_limit": "11",
                "lower_deviation": "-0.1",
                "upper_deviation": "0.1",
                "unit": "mm",
                "measurement_id": "INS-03",
            },
            {
                "requirement_id": "RQ-SYNTHETIC-32",
                "element_id": "CB-SYNTHETIC",
                "feature_type": "Нижняя цековка",
                "locator": "Со стороны базы A, соосно H01",
                "x_mm": "15",
                "y_mm": "13",
                "z_mm": "3",
                "parameter": "Глубина_от_A",
                "nominal_or_limit": "3",
                "lower_deviation": "-0.1",
                "upper_deviation": "0.1",
                "unit": "mm",
                "reference_bases": "A",
                "measurement_id": "INS-03",
            },
        ),
    )


def test_synthetic_counterbore_full_route_and_lower_projection(tmp_path):
    """Новая соосная ступень меняет настоящий STEP и попадает в OP70 после переустановки."""
    detail, _, _ = synthetic_lower_kit(tmp_path)
    status, result, err = cli(
        "run", "--kit", detail, "--common", COMMON, "--llm", "none", "--sketch", "auto", "--output", tmp_path / "runs"
    )
    assert status == 0, err
    run = Path(result["run_dir"])
    route = read_json(run / "03_route.json")["payload"]["ops"]
    op = next(item for item in route if item["op_code"] == "OP70")
    assert op["status"] == "planned", op
    code, result, err = cli("sketch", "--base", run, "--op", op["seq"], "--output", tmp_path / "release")
    assert code == 0, err
    assert_links(Path(result["run_dir"]), result["sketch"])

    from cncplan.agents.a5_docs.sketch_geometry import StepViews
    from cncplan.contracts.geometry import Feature

    view = StepViews(next(detail.glob("*.step")))
    feature = Feature.model_validate(
        next(f for f in read_json(run / "02_geometry.json")["payload"]["features"] if f["kind"] == "counterbore")
    )
    section = view.counterbore(feature)
    assert section.side == -1 and len(section.machined) == 4
    assert len(section.outlines) == 2
    assert all(0 <= z <= 3 for edge in section.machined for _, z in edge)


def test_synthetic_bottom_step_tracks_the_real_lower_wall(tmp_path):
    """Изменённый нижний уступ сопоставляется с плоскостью с нормалью −Z."""
    from cncplan.agents.a2_geometry.brep import extract_geometry
    from cncplan.agents.a5_docs.sketch_geometry import StepViews
    from cncplan.contracts.geometry import Feature

    detail, k, _ = synthetic_kit(tmp_path, 3, bottom_step)
    element = next(e for e in extract_geometry(k.path("step")).elements if e.kind == "bottom_step")
    feature = Feature(
        fid="SYNTHETIC",
        kind=element.kind,
        dims=element.dims,
        position=element.position,
        access_dirs=list(element.access_dirs),
    )
    views = StepViews(next(detail.glob("*.step")))
    section = views.flat(feature)
    assert section.side == -1 and len(section.machined) == 2
    assert section.wall_at == 8
    feature.access_dirs = ["+Z"]
    with pytest.raises(SketchUnavailable, match="сторона доступа"):
        views.flat(feature)


def test_marks_only_an_edge_explicitly_named_in_the_transition(tmp_path):
    """Указанная в A02 и подтверждённая ОК кромка выделяется по реальному ребру."""
    run, _ = run_kit(KIT, tmp_path, "auto")
    d = load_docs(run)
    op = next(item for item in d.route.ops if item.op_code == "OP75")
    card = d.card_of(op.seq)
    rid = "RQ-SYNTHETIC"
    d.kit.requirements[rid] = {
        "element_id": "Кромка-учебная",
        "feature_type": "Обрабатываемая кромка",
        "x_mm": "25",
        "y_mm": "0",
        "z_mm": str(d.geometry.bbox.z),
    }
    op.requirement_ids = card.requirement_ids = card.transitions[0].requirement_refs = [rid]
    (page,) = eligible(d, op.seq, None)[0].pages
    assert page.views.outlines == (((0, 0), (96, 0)),)
    assert rid in page.note
    d.kit.requirements[rid]["x_mm"] = "0"
    with pytest.raises(SketchUnavailable, match="нет единственного ребра"):
        eligible(d, op.seq, None)
