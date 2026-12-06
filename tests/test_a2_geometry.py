"""Проверяет извлечение и передачу геометрии реальных и учебных STEP.

Все модификации деталей в тестах помечены SYNTHETIC: их STEP и строки A02 строятся
во временной папке pytest из учебных комплектов NP-01…NP-04.
"""

import ast
import csv
import json
import shutil
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopoDS import TopoDS_Compound

from cncplan.agents.a2_geometry.agent import analyze_kit
from cncplan.agents.a2_geometry.brep import extract_geometry, read_solid, subshapes
from cncplan.agents.a2_geometry.matching import match
from cncplan.cli import main
from cncplan.io.kit_loader import load_kit, rows_by, source_ref
from cncplan.orchestrator.checks import check_geometry

ROOT = Path(__file__).resolve().parents[1]
KITS = ROOT / "data" / "03_Новые_детали_и_чертежи"
COMMON = KITS / "00_Общие_материалы"
A2_SOURCES = ROOT / "src" / "cncplan" / "agents" / "a2_geometry"
BASE_ELEMENTS = {"H01", "H02", "H03", "H04", "P01", "S01"}


def linked_features(report):
    """Элемент STEP по обозначению A02 (для обозначений с одной связью)."""
    features = {feature.fid: feature for feature in report.features}
    return {link.element_id: features[link.fid] for link in report.links}


def write_step(shape, path: Path) -> None:
    """Записывает форму OCC в STEP."""
    writer = STEPControl_Writer()
    assert writer.Transfer(shape, STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone


def cylinder(x, y, z, radius, height):
    """Цилиндр с осью +Z от точки (x, y, z)."""
    axis = gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1))
    return BRepPrimAPI_MakeCylinder(axis, radius, height).Shape()


def synthetic_kit(tmp_path: Path, team: int, change, rows=()):
    """SYNTHETIC: копия комплекта с изменённым STEP (change(тело, базовый отчёт)) и строками A02.

    Координаты нового элемента берутся из базового отчёта A2 этой детали, а не задаются числами NP-03.
    """
    source = KITS / f"Команда_{team}"
    kit = load_kit(source)
    base = analyze_kit(kit).payload
    folder = tmp_path / f"SYNTHETIC_Команда_{team}"
    shutil.copytree(source, folder)
    solid, _ = read_solid(kit.path("step"))
    write_step(change(solid, base), folder / kit.path("step").name)
    if rows:
        columns = list(kit.requirements["RQ-01"])
        template = dict.fromkeys(columns, "")
        extra = [template | {"part_id": kit.order.part_id, "note": "SYNTHETIC"} | row for row in rows]
        path = folder / kit.path("A02").name
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(list(kit.requirements.values()) + extra)
    return folder, load_kit(folder, COMMON), base


def cut(solid, tool):
    """Вычитает инструмент из тела."""
    return BRepAlgoAPI_Cut(solid, tool).Shape()


def chamfer_on_precise_hole(solid, base):
    """Фаска 1×45° на входе отверстия H04 сверху (зенковка конусом)."""
    hole = linked_features(base)["H04"]
    radius, top = hole.dims["dia"] / 2, base.bbox.z
    axis = gp_Ax2(gp_Pnt(hole.position["x"], hole.position["y"], top - 1), gp_Dir(0, 0, 1))
    return cut(solid, BRepPrimAPI_MakeCone(axis, radius, radius + 2, 2).Shape())


def hole_in_pocket(solid, base, diameter=4):
    """Сквозное отверстие из дна кармана P01 вниз."""
    pocket = linked_features(base)["P01"]
    return cut(solid, cylinder(pocket.position["x"], pocket.position["y"], -1, diameter / 2, base.bbox.z + 2))


def bottom_step(solid, base):
    """Нижний уступ 8×2 мм по всей длине Y у торца X=0."""
    return cut(solid, BRepPrimAPI_MakeBox(gp_Pnt(-1, -1, -1), 9, base.bbox.y + 2, 3).Shape())


def edge_chamfer(solid, base):
    """Фаска 1×45° по верхнему ребру y=0 вдоль X (проходит и через уступ S01)."""
    top = base.bbox.z
    polygon = BRepBuilderAPI_MakePolygon(gp_Pnt(-1, 0, top - 1), gp_Pnt(-1, 0, top + 1), gp_Pnt(-1, 2, top + 1), True)
    face = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()
    return cut(solid, BRepPrimAPI_MakePrism(face, gp_Vec(base.bbox.x + 2, 0, 0)).Shape())


def boss_on_top(solid, base):
    """Цилиндрическая бобышка Ø6 высотой 3 над верхом, между карманом и краем Y."""
    pocket = linked_features(base)["P01"]
    y = (pocket.position["y"] + pocket.dims["length_y"] / 2 + base.bbox.y) / 2
    boss = cylinder(pocket.position["x"], y, base.bbox.z - 0.5, 3, 3.5)
    return next(subshapes(BRepAlgoAPI_Fuse(solid, boss).Shape(), TopAbs_SOLID))


@pytest.mark.parametrize("team", [1, 2, 3, 4])
def test_extracts_and_matches_training_parts(team):
    """Выданные детали NP-01…NP-04: габарит, отверстия, карман и уступ совпадают с A02."""
    kit = load_kit(KITS / f"Команда_{team}")
    output = analyze_kit(kit)
    report = output.payload
    check_geometry(kit, report)
    assert output.agent == "A2"
    assert report.units == "mm"
    assert report.bbox.model_dump() == pytest.approx(
        {
            axis: float(kit.requirements[key]["nominal_or_limit"])
            for axis, key in zip("xyz", ("RQ-06", "RQ-07", "RQ-08"), strict=True)
        }
    )
    assert 0 < report.volume_mm3 < report.bbox.x * report.bbox.y * report.bbox.z
    assert not output.questions
    assert not report.unmatched_features
    assert not report.unmatched_requirements

    features = linked_features(report)
    assert set(features) == BASE_ELEMENTS
    for key in ("RQ-16", "RQ-19", "RQ-22", "RQ-25"):
        row = kit.requirements[key]
        hole = features[row["element_id"]]
        assert hole.kind == "through_hole"
        assert set(hole.access_dirs) == {"+Z", "-Z"}
        assert hole.dims == pytest.approx({"dia": float(row["nominal_or_limit"]), "depth": report.bbox.z})
        assert (hole.position["x"], hole.position["y"]) == pytest.approx((float(row["x_mm"]), float(row["y_mm"])))
    precise_hole = next(link for link in report.links if link.element_id == "H04")
    assert precise_hole.requirement_ids == ["RQ-25", "RQ-26", "RQ-27", "RQ-28"]
    assert precise_hole.residual_mm == pytest.approx(0)
    assert precise_hole.method == "type+coordinates+dimensions"
    pocket = features["P01"]
    assert pocket.kind == "pocket" and pocket.access_dirs == ["+Z"]
    assert pocket.dims == pytest.approx(
        {
            name: float(kit.requirements[key]["nominal_or_limit"])
            for name, key in zip(
                ("width_x", "length_y", "depth", "corner_radius"),
                ("RQ-09", "RQ-10", "RQ-11", "RQ-14"),
                strict=True,
            )
        }
    )
    step = features["S01"]
    assert step.kind == "step" and step.access_dirs == ["+Z"]
    assert step.dims["width"] == pytest.approx(float(kit.requirements["RQ-29"]["nominal_or_limit"]))
    assert step.dims["depth"] == pytest.approx(float(kit.requirements["RQ-30"]["nominal_or_limit"]))


def test_a2_runs_as_builtin_adapter(tmp_path, capsys):
    """Полный прогон CLI: A2 сохраняет геометрию без вопросов, A3 строит операции по ней."""
    folder = KITS / "Команда_3"
    status = main(["run", "--kit", str(folder), "--output", str(tmp_path / "runs"), "--llm", "none"])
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
    """Два обозначения A02 на одно отверстие: связь не создаётся, причина названа."""
    kit = load_kit(KITS / "Команда_3")
    geometry = extract_geometry(kit.path("step"))
    (bore,) = [element for element in geometry.elements if element.dims.get("dia") == pytest.approx(10)]
    precise_hole = kit.requirements["RQ-25"]
    # SYNTHETIC: два разных обозначения A02 претендуют на одно отверстие.
    duplicate = dict(precise_hole, requirement_id="RQ-SYNTHETIC", element_id="H-SYNTHETIC")
    result = match(
        {"F01": bore},
        {"RQ-25": precise_hole, "RQ-SYNTHETIC": duplicate},
        geometry.part,
    )
    assert not result.links
    assert result.unmatched_features == ["F01"]
    assert result.unmatched_requirements == ["RQ-25", "RQ-SYNTHETIC"]
    assert "нескольким" in result.reasons["H04"]


def test_synthetic_bottom_counterbore_and_unrecognized_cut(tmp_path):
    """Нижняя цековка распознаётся, коническая полость остаётся нераспознанной."""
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
    write_step(part, step_path)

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
    (question,) = output.questions
    assert question.qid == f"A2-{unknown.fid}"
    # Вопрос говорит, где элемент: центр, габарит и доступ в координатах детали.
    assert "центр X35 Y26" in question.text and "доступ +Z" in question.text
    assert question.what_to_clarify and question.default_assumed


@pytest.mark.parametrize("team", [1, 2, 3, 4])
@pytest.mark.parametrize(
    "change, new_kind",
    [
        (chamfer_on_precise_hole, "chamfer"),
        (hole_in_pocket, "through_hole"),
        (bottom_step, "bottom_step"),
        (edge_chamfer, "chamfer"),
        (boss_on_top, "boss"),
    ],
)
def test_synthetic_extra_element_keeps_known_elements(tmp_path, team, change, new_kind):
    """Новый элемент рядом с известным не стирает H01–H04, P01, S01 и сам не теряется."""
    _, kit, base = synthetic_kit(tmp_path, team, change)
    output = analyze_kit(kit)
    report = output.payload
    check_geometry(kit, report)
    assert {link.element_id for link in report.links} >= BASE_ELEMENTS
    old = {link.element_id: next(f for f in base.features if f.fid == link.fid) for link in base.links}
    for element_id, feature in linked_features(report).items():
        assert feature.kind == old[element_id].kind
        assert feature.dims == pytest.approx(old[element_id].dims)
    (extra,) = [feature for feature in report.features if feature.fid in report.unmatched_features]
    assert extra.kind == new_kind
    # Несвязанный элемент всегда доходит до технолога вопросом с координатами.
    (question,) = [q for q in output.questions if q.qid == f"A2-{extra.fid}"]
    assert "центр X" in question.text and "габарит" in question.text


@pytest.mark.parametrize("team", [1, 3])
def test_synthetic_chamfer_rows_link_to_chamfer_and_hole_stays(tmp_path, team):
    """Строка «Фаска» того же обозначения H04 связывается с конусом, отверстие — со своими строками."""
    kit = load_kit(KITS / f"Команда_{team}")
    hole_row = kit.requirements["RQ-25"]
    rows = [
        {
            "requirement_id": "RQ-SYN-1",
            "element_id": hole_row["element_id"],
            "feature_type": "Фаска",
            "locator": "Вход отверстия сверху",
            "x_mm": hole_row["x_mm"],
            "y_mm": hole_row["y_mm"],
            "z_mm": hole_row["z_mm"],
            "parameter": "Размер_фаски",
            "nominal_or_limit": "1",
            "lower_deviation": "-0.2",
            "upper_deviation": "0.2",
            "unit": "mm",
        }
    ]
    _, synthetic, _ = synthetic_kit(tmp_path, team, chamfer_on_precise_hole, rows)
    output = analyze_kit(synthetic)
    report = output.payload
    check_geometry(synthetic, report)
    kinds = {feature.fid: feature.kind for feature in report.features}
    h04 = {kinds[link.fid]: link.requirement_ids for link in report.links if link.element_id == "H04"}
    assert h04 == {"through_hole": ["RQ-25", "RQ-26", "RQ-27", "RQ-28"], "chamfer": ["RQ-SYN-1"]}
    assert not output.questions


@pytest.mark.parametrize(("diameter", "expected"), [(6.6, "ready"), (4, "blocked")])
def test_synthetic_hole_in_pocket_links_and_routes(tmp_path, capsys, diameter, expected):
    """SYNTHETIC: новое отверстие доходит до ОК ТК, в маршрут попадает при наличии совместимого инструмента."""
    kit = load_kit(KITS / "Команда_3")
    x, y = (kit.requirements[key]["nominal_or_limit"] for key in ("RQ-12", "RQ-13"))
    common = {
        "element_id": "H05",
        "feature_type": "Сквозное отверстие",
        "locator": "В дне кармана",
        "x_mm": x,
        "y_mm": y,
        "unit": "mm",
        "lower_deviation": "-0.15",
        "upper_deviation": "0.15",
        "measurement_id": kit.requirements["RQ-16"]["measurement_id"],
    }
    rows = [
        common | {"requirement_id": "RQ-SYN-1", "parameter": "Диаметр", "nominal_or_limit": str(diameter)},
        common | {"requirement_id": "RQ-SYN-2", "parameter": "X_оси", "nominal_or_limit": x},
        common | {"requirement_id": "RQ-SYN-3", "parameter": "Y_оси", "nominal_or_limit": y},
    ]
    folder, synthetic, base = synthetic_kit(
        tmp_path, 3, lambda solid, base: hole_in_pocket(solid, base, diameter), rows
    )
    output = analyze_kit(synthetic)
    features = linked_features(output.payload)
    assert BASE_ELEMENTS | {"H05"} == set(features)
    pocket_depth = linked_features(base)["P01"].dims["depth"]
    assert features["H05"].dims == pytest.approx({"dia": diameter, "depth": base.bbox.z - pocket_depth})
    assert not output.questions

    status = main(
        [
            "run",
            "--kit",
            str(folder),
            "--common",
            str(COMMON),
            "--output",
            str(tmp_path / "runs"),
            "--llm",
            "none",
            "--require-ready",
        ]
    )
    console = capsys.readouterr()
    result = json.loads(console.out)
    assert result["readiness"]["status"] == expected, console.err
    assert status == (0 if expected == "ready" else 3), console.err
    run = Path(result["run_dir"])
    route = json.loads((run / "03_route.json").read_text(encoding="utf-8"))
    operations = {op["op_code"]: op for op in route["payload"]["ops"] if op["op_code"]}
    assert "RQ-09" in operations["OP30"]["requirement_ids"]
    new_hole = next(link.fid for link in output.payload.links if link.element_id == "H05")
    operation = next(op for op in route["payload"]["ops"] if new_hole in op["features"])
    process = json.loads((run / "04_process.json").read_text(encoding="utf-8"))["payload"]
    control = [line for line in process["inspection_card"]["lines"] if line["requirement_id"].startswith("RQ-SYN")]
    assert len(control) == 3 and all(line["instrument_ok"] for line in control)
    if expected == "ready":
        assert operation["op_code"] == "OP40" and operation["status"] == "planned"
        assert any(
            "RQ-SYN-1" in tr["requirement_refs"]
            for card in process["op_cards"]
            if card["op_code"] == "OP40"
            for tr in card["transitions"]
        )
    else:
        assert operation["status"] == "blocked" and operation["reason_code"] == "NO_TOOL_FOR_DIA"


def test_synthetic_unmatched_requirement_question_names_rows(tmp_path):
    """Строка A02 без элемента STEP → вопрос с её id, параметром и причиной."""
    rows = [
        {
            "requirement_id": "RQ-SYN-1",
            "element_id": "K01",
            "feature_type": "Паз",
            "locator": "SYNTHETIC: паза в модели нет",
            "x_mm": "5",
            "y_mm": "5",
            "parameter": "Ширина_X",
            "nominal_or_limit": "6",
            "unit": "mm",
        }
    ]
    _, synthetic, _ = synthetic_kit(tmp_path, 3, lambda solid, base: solid, rows)
    output = analyze_kit(synthetic)
    assert output.payload.unmatched_requirements == ["RQ-SYN-1"]
    (question,) = output.questions
    assert question.qid == "A2-A02-K01"
    assert "RQ-SYN-1 Ширина_X 6" in question.text and "«Паз»" in question.text
    assert "slot" in question.text


def test_unreadable_step_names_file_and_reason(tmp_path):
    """Битый или отсутствующий STEP: ошибка называет файл и причину."""
    broken = tmp_path / "SYNTHETIC_broken.step"
    broken.write_text("ISO-10303-21;\nэто не STEP\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"SYNTHETIC_broken\.step"):
        extract_geometry(broken)
    with pytest.raises(ValueError, match="не найден"):
        extract_geometry(tmp_path / "SYNTHETIC_missing.step")


def test_synthetic_extra_solid_becomes_note(tmp_path):
    """Лишнее тело в STEP не роняет A2: разбирается наибольшее, остальное — замечание."""
    kit = load_kit(KITS / "Команда_3")
    solid, _ = read_solid(kit.path("step"))
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, solid)
    builder.Add(compound, BRepPrimAPI_MakeBox(gp_Pnt(500, 500, 500), 5, 5, 5).Shape())
    path = tmp_path / "SYNTHETIC_two_solids.step"
    write_step(compound, path)
    geometry = extract_geometry(path)
    assert len(geometry.elements) == 6
    assert any("2 твёрдых тела" in note for note in geometry.notes)


def free_side_hole(base, through: bool):
    """Боковое отверстие из базового отчёта: глухое вдоль +X от B или сквозное вдоль Y.

    Возвращает (точка входа, направление оси, радиус, глубина, ось): место выбирается так, чтобы
    не задеть отверстия H01…H04 и карман P01 базовой детали.
    """
    features = linked_features(base)
    holes = [features[name] for name in ("H01", "H02", "H03", "H04")]
    first = min(holes, key=lambda hole: hole.position["x"])
    edge = first.position["x"] - first.dims["dia"] / 2
    z = base.bbox.z / 2
    if not through:
        return (0.0, base.bbox.y / 2, z), (1, 0, 0), 2.5, round(edge / 2, 1), "x"
    pocket = features["P01"]
    right = first.position["x"] + first.dims["dia"] / 2
    x = (right + pocket.position["x"] - pocket.dims["width_x"] / 2) / 2
    return (round(x, 1), 0.0, z), (0, 1, 0), 2.0, base.bbox.y, "y"


@pytest.mark.parametrize("team", [1, 2, 3, 4])
@pytest.mark.parametrize("through", [False, True])
def test_synthetic_side_hole_is_recognized_and_linked(tmp_path, team, through):
    """Отверстие с осью X или Y распознаётся как отверстие с боковым доступом и связывается с A02."""
    base = analyze_kit(load_kit(KITS / f"Команда_{team}")).payload
    start, direction, radius, depth, axis = free_side_hole(base, through)

    def drill(solid, base):
        """SYNTHETIC: боковое отверстие с запасом 1 мм снаружи детали (у сквозного — с обеих сторон)."""
        entry = [value - d for value, d in zip(start, direction, strict=True)]
        ax = gp_Ax2(gp_Pnt(*entry), gp_Dir(*direction))
        length = depth + (2 if through else 1)
        return cut(solid, BRepPrimAPI_MakeCylinder(ax, radius, length).Shape())

    common = {
        "element_id": "H05",
        "feature_type": "Сквозное отверстие" if through else "Глухое отверстие",
        "locator": f"SYNTHETIC: ось параллельна {axis.upper()}",
        "x_mm": f"{start[0]:g}",
        "y_mm": f"{start[1]:g}",
        "z_mm": f"{start[2]:g}",
        "unit": "mm",
    }
    rows = [
        common | {"requirement_id": "RQ-SYN-1", "parameter": "Диаметр", "nominal_or_limit": f"{2 * radius:g}"},
        common | {"requirement_id": "RQ-SYN-2", "parameter": "Глубина", "nominal_or_limit": f"{depth:g}"},
        common | {"requirement_id": "RQ-SYN-3", "parameter": "Z_оси", "nominal_or_limit": f"{start[2]:g}"},
    ]
    _, kit, _ = synthetic_kit(tmp_path, team, drill, rows)
    output = analyze_kit(kit)
    report = output.payload
    check_geometry(kit, report)
    features = linked_features(report)
    assert BASE_ELEMENTS | {"H05"} == set(features)
    hole = features["H05"]
    letter = axis.upper()
    assert hole.kind == ("through_hole" if through else "blind_hole")
    assert set(hole.access_dirs) == ({f"+{letter}", f"-{letter}"} if through else {f"-{letter}"})
    assert hole.dims == pytest.approx({"dia": 2 * radius, "depth": depth})
    assert hole.position == pytest.approx(dict(zip("xyz", start, strict=True)))
    link = next(link for link in report.links if link.element_id == "H05")
    assert link.requirement_ids == ["RQ-SYN-1", "RQ-SYN-2", "RQ-SYN-3"]
    assert link.residual_mm == pytest.approx(0)
    assert not output.questions


@pytest.mark.parametrize("team", [1, 2, 3, 4])
@pytest.mark.parametrize("extra_depth", [-1, 1])
def test_synthetic_slot_through_step_keeps_step_whole(tmp_path, team, extra_depth):
    """Паз вдоль X через уступ S01 (мельче или глубже уступа) не дробит уступ и сам — один slot."""
    base = analyze_kit(load_kit(KITS / f"Команда_{team}")).payload
    features = linked_features(base)
    step = features["S01"]
    holes = [features[name] for name in ("H01", "H02", "H03", "H04")]
    # SYNTHETIC: паз между отверстиями и краем Y, по всей длине X.
    y0 = max(hole.position["y"] + hole.dims["dia"] / 2 for hole in holes) + 1
    y1 = base.bbox.y - 1
    depth = step.dims["depth"] + extra_depth

    def mill(solid, base):
        """SYNTHETIC: паз с запасом 1 мм за торцами детали."""
        box = BRepPrimAPI_MakeBox(gp_Pnt(-1, y0, base.bbox.z - depth), base.bbox.x + 2, y1 - y0, depth + 1)
        return cut(solid, box.Shape())

    rows = [
        {
            "requirement_id": "RQ-SYN-1",
            "element_id": "K01",
            "feature_type": "Паз",
            "locator": "SYNTHETIC: паз вдоль X через уступ",
            "y_mm": f"{(y0 + y1) / 2:g}",
            "parameter": "Глубина",
            "nominal_or_limit": f"{depth:g}",
            "unit": "mm",
        }
    ]
    _, kit, _ = synthetic_kit(tmp_path, team, mill, rows)
    output = analyze_kit(kit)
    report = output.payload
    check_geometry(kit, report)
    linked = linked_features(report)
    assert BASE_ELEMENTS | {"K01"} == set(linked)
    # Уступ остаётся одним элементом с прежними размерами и связью с A02.
    assert linked["S01"].kind == "step"
    assert linked["S01"].dims == pytest.approx(step.dims)
    assert linked["S01"].position == pytest.approx(step.position)
    slot = linked["K01"]
    assert slot.kind == "slot" and slot.access_dirs == ["+Z"]
    # Мельче уступа паз кончается у его стенки, глубже — идёт по всей длине детали.
    length = base.bbox.x - (step.dims["width"] if extra_depth < 0 else 0)
    assert slot.dims["depth"] == pytest.approx(depth)
    assert slot.dims["width"] == pytest.approx(y1 - y0)
    assert slot.dims["length"] == pytest.approx(length)
    assert len(report.features) == len(base.features) + 1
    assert not output.questions


def test_a2_package_init_has_only_docstring_and_all_code_is_documented():
    """Правила проекта: в __init__.py только докстринг; у функций и классов A2 — русские докстринги."""
    init = ast.parse((A2_SOURCES / "__init__.py").read_text(encoding="utf-8"))
    assert len(init.body) == 1 and ast.get_docstring(init)
    for path in A2_SOURCES.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert ast.get_docstring(tree), path.name
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                doc = ast.get_docstring(node) or ""
                assert any("а" <= ch.lower() <= "я" for ch in doc), f"{path.name}:{node.name}"
