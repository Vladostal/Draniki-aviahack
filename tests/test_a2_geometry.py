"""Проверяет извлечение и передачу геометрии реальных и учебных STEP."""

import csv
import json
from pathlib import Path

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

from cncplan.agents.a2_geometry import analyze_kit
from cncplan.agents.a2_geometry.brep import extract_geometry
from cncplan.agents.a2_geometry.matching import match
from cncplan.cli import main
from cncplan.io.kit_loader import load_kit, rows_by, source_ref
from cncplan.orchestrator.checks import check_geometry

KITS = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"


def linked_features(report):
    features = {feature.fid: feature for feature in report.features}
    return {link.element_id: features[link.fid] for link in report.links}


@pytest.mark.parametrize("team", [1, 2, 3, 4])
def test_extracts_and_matches_training_parts(team):
    kit = load_kit(KITS / f"Команда_{team}")
    output = analyze_kit(kit)
    report = output.payload
    check_geometry(kit, report)
    assert output.agent == "A2"
    assert report.units == "mm"
    assert report.bbox.model_dump() == pytest.approx(
        {
            axis: float(kit.requirements[key]["nominal_or_limit"])
            for axis, key in zip("xyz", ("RQ-06", "RQ-07", "RQ-08"))
        }
    )
    assert 0 < report.volume_mm3 < report.bbox.x * report.bbox.y * report.bbox.z
    assert not output.questions
    assert not report.unmatched_features
    assert not report.unmatched_requirements

    features = linked_features(report)
    assert set(features) == {"H01", "H02", "H03", "H04", "P01", "S01"}
    for key in ("RQ-16", "RQ-19", "RQ-22", "RQ-25"):
        row = kit.requirements[key]
        hole = features[row["element_id"]]
        assert hole.kind == "through_hole"
        assert set(hole.access_dirs) == {"+Z", "-Z"}
        assert hole.dims == pytest.approx(
            {"dia": float(row["nominal_or_limit"]), "depth": report.bbox.z}
        )
        assert (hole.position["x"], hole.position["y"]) == pytest.approx(
            (float(row["x_mm"]), float(row["y_mm"]))
        )
    precise_hole = next(link for link in report.links if link.element_id == "H04")
    assert precise_hole.requirement_ids == ["RQ-25", "RQ-26", "RQ-27", "RQ-28"]
    assert precise_hole.residual_mm == pytest.approx(0)
    pocket = features["P01"]
    assert pocket.kind == "pocket" and pocket.access_dirs == ["+Z"]
    assert pocket.dims == pytest.approx(
        {
            name: float(kit.requirements[key]["nominal_or_limit"])
            for name, key in zip(
                ("width_x", "length_y", "depth", "corner_radius"),
                ("RQ-09", "RQ-10", "RQ-11", "RQ-14"),
            )
        }
    )
    step = features["S01"]
    assert step.kind == "step" and step.access_dirs == ["+Z"]
    assert step.dims["width"] == pytest.approx(
        float(kit.requirements["RQ-29"]["nominal_or_limit"])
    )
    assert step.dims["depth"] == pytest.approx(
        float(kit.requirements["RQ-30"]["nominal_or_limit"])
    )


def test_a2_runs_as_plugin_without_geometry_json(tmp_path, capsys):
    folder = KITS / "Команда_3"
    kit = load_kit(folder)
    forecast = tmp_path / "SYNTHETIC_forecast.json"
    forecast.write_text(
        json.dumps(
            {
                "data_type": "SYNTHETIC",
                "forecasts": [
                    {
                        "machine_id": machine,
                        "as_of": kit.order.as_of.isoformat(),
                        "risk": 0.1,
                    }
                    for machine in ("M01", "M02", "M03")
                ],
            }
        ),
        encoding="utf-8",
    )
    status = main(
        [
            "run",
            "--kit",
            str(folder),
            "--agent",
            "A2=cncplan.agents.a2_geometry:run",
            "--forecast",
            str(forecast),
            "--output",
            str(tmp_path / "runs"),
            "--llm",
            "none",
        ]
    )
    console = capsys.readouterr()
    assert status == 0, console.err
    run = Path(json.loads(console.out)["run_dir"])
    geometry = json.loads((run / "02_geometry.json").read_text(encoding="utf-8"))
    route = json.loads((run / "03_route.json").read_text(encoding="utf-8"))
    assert geometry["agent"] == "A2"
    assert not geometry["questions"]
    operations = {op["op_code"]: op for op in route["payload"]["ops"]}
    assert {"OP25", "OP30", "OP40", "OP50", "OP60"} <= operations.keys()
    assert "RQ-25" in operations["OP60"]["requirement_ids"]


def test_synthetic_ambiguous_requirements_stay_unmatched():
    kit = load_kit(KITS / "Команда_3")
    part, _, elements = extract_geometry(kit.path("step"))
    (bore,) = [
        element for element in elements if element.dims.get("dia") == pytest.approx(10)
    ]
    precise_hole = kit.requirements["RQ-25"]
    # SYNTHETIC: два разных обозначения A02 претендуют на одно отверстие.
    duplicate = dict(
        precise_hole, requirement_id="RQ-SYNTHETIC", element_id="H-SYNTHETIC"
    )
    links, _, features, requirements = match(
        {"F01": bore},
        {"RQ-25": precise_hole, "RQ-SYNTHETIC": duplicate},
        part,
    )
    assert not links
    assert features == ["F01"]
    assert requirements == ["RQ-25", "RQ-SYNTHETIC"]


def test_synthetic_bottom_counterbore_and_unrecognized_cut(tmp_path):
    kit = load_kit(KITS / "Команда_3")
    # SYNTHETIC: смещённая планка с нижней цековкой и конической полостью.
    blank = BRepPrimAPI_MakeBox(gp_Pnt(40, 70, 100), 52, 40, 12).Shape()
    axis = gp_Ax2(gp_Pnt(51, 85, 99), gp_Dir(0, 0, 1))
    hole = BRepPrimAPI_MakeCylinder(axis, 3.3, 14).Shape()
    recess = BRepPrimAPI_MakeCylinder(axis, 5.5, 4).Shape()
    cone_axis = gp_Ax2(gp_Pnt(75, 96, 108), gp_Dir(0, 0, 1))
    cone = BRepPrimAPI_MakeCone(cone_axis, 2, 4, 5).Shape()
    part = BRepAlgoAPI_Cut(blank, hole).Shape()
    part = BRepAlgoAPI_Cut(part, recess).Shape()
    part = BRepAlgoAPI_Cut(part, cone).Shape()
    step_path = tmp_path / "SYNTHETIC_counterbore.step"
    writer = STEPControl_Writer()
    assert writer.Transfer(part, STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(step_path)) == IFSelect_RetDone

    rows = [
        dict(
            kit.requirements["RQ-16"],
            part_id="SYNTHETIC",
            x_mm="11",
            y_mm="15",
            z_mm="12",
        ),
        dict(
            kit.requirements["RQ-16"],
            requirement_id="RQ-31",
            part_id="SYNTHETIC",
            element_id="C01",
            feature_type="Цилиндрическая ступень",
            nominal_or_limit="11",
            x_mm="11",
            y_mm="15",
            z_mm="0",
        ),
        dict(
            kit.requirements["RQ-30"],
            requirement_id="RQ-32",
            part_id="SYNTHETIC",
            element_id="C01",
            feature_type="Цилиндрическая ступень",
            parameter="Глубина_от_A",
            nominal_or_limit="3",
            x_mm="11",
            y_mm="15",
            z_mm="3",
        ),
    ]
    requirement_path = tmp_path / "SYNTHETIC_Требования.csv"
    with requirement_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    synthetic = kit.model_copy(
        update={
            "files": {
                **kit.files,
                "step": source_ref(step_path),
                "A02": source_ref(requirement_path),
            },
            "requirements": rows_by(requirement_path, "requirement_id"),
            "order": kit.order.model_copy(update={"part_id": "SYNTHETIC"}),
        }
    )
    output = analyze_kit(synthetic)
    report = output.payload
    check_geometry(synthetic, report)
    features = linked_features(report)
    assert set(features) == {"H01", "C01"}
    assert features["H01"].dims == pytest.approx({"dia": 6.6, "depth": 12})
    stepped_hole = features["C01"]
    assert stepped_hole.kind == "counterbore" and stepped_hole.access_dirs == ["-Z"]
    assert stepped_hole.dims == pytest.approx({"dia": 11, "depth": 3})
    assert stepped_hole.position == pytest.approx({"x": 11, "y": 15, "z": 0})
    assert report.datum["translation"] == pytest.approx([-40, -70, -100])
    assert not report.unmatched_requirements
    (unknown,) = [feature for feature in report.features if feature.kind == "unknown"]
    assert unknown.access_dirs == ["+Z"]
    assert report.unmatched_features == [unknown.fid]
    assert [question.qid for question in output.questions] == [f"A2-{unknown.fid}"]
