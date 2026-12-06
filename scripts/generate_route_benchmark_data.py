"""Генерирует синтетические STEP, требования, задания и эталон для полного прогона."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS

from cncplan.agents.a2_geometry.brep import subshapes
from cncplan.io.kit_loader import load_kit, participant_path, read_table, write_table


@dataclass(frozen=True)
class Part:
    """Параметры синтетической плиты и ожидаемый итог прогона (SYNTHETIC)."""

    title: str
    size: tuple[int, int, int]
    batch: int
    # Отверстия заданы центрами и диаметром, карман — центром, шириной, длиной, глубиной и радиусом.
    holes: tuple[tuple[int, int, float], ...]
    pocket: tuple[int, int, int, int, int, int] | None = None
    step: tuple[int, int] | None = None
    expected_status: str = "complete"
    # Цековка снизу: X, Y, диаметр, глубина. Полость сверху: X, Y, радиусы дна и входа, глубина.
    counterbore: tuple[int, int, float, int] | None = None
    conical_recess: tuple[int, int, float, float, int] | None = None
    # Диаметр точного отверстия (с Ra, под развёртку): у цеха с другой развёрткой он другой.
    precise_dia: float = 10


PARTS = {
    "SYN-01": Part("Планка с тремя отверстиями", (84, 54, 12), 8, ((14, 14, 6.6), (70, 14, 6.6), (42, 40, 6.6))),
    "SYN-02": Part(
        "Плита с карманом и уступом",
        (126, 86, 16),
        24,
        ((16, 16, 6.6), (106, 16, 6.6), (18, 70, 6.6), (108, 70, 10)),
        (61, 43, 34, 24, 4, 5),
        (8, 2),
    ),
    "SYN-03": Part(
        "Многоотверстная плита",
        (162, 112, 18),
        48,
        (
            *((x, y, 6.6) for y in (14, 98) for x in (17, 38, 59, 81, 103, 125, 140)),
            (21, 38, 6.6),
            (140, 38, 6.6),
            (21, 64, 6.6),
            (140, 64, 6.6),
            (145, 82, 10),
        ),
        (80, 55, 58, 34, 5, 6),
        (8, 3),
    ),
    "SYN-04": Part(
        "Плита с отверстием вне справочника оснастки",
        (96, 62, 14),
        12,
        ((18, 18, 6.6), (72, 43, 8)),
        expected_status="blocked",
    ),
}
RERUN_MACHINE = "M02"


def subtract(solid, tool):
    """Вычитает инструмент из заготовки и проверяет результат операции OCC."""
    cut = BRepAlgoAPI_Cut(solid, tool)
    if not cut.IsDone() or cut.Shape().IsNull():
        raise ValueError("Не удалось сформировать элемент STEP")
    return cut.Shape()


def rounded_box(origin, width, length, height, radius):
    """Скругляет вертикальные рёбра инструмента для выборки кармана."""
    box = BRepPrimAPI_MakeBox(origin, width, length, height).Shape()
    fillet = BRepFilletAPI_MakeFillet(box)
    for edge in subshapes(box, TopAbs_EDGE):
        edge = TopoDS.Edge_s(edge)
        curve = BRepAdaptor_Curve(edge)
        if abs(curve.Value(curve.FirstParameter()).Z() - curve.Value(curve.LastParameter()).Z()) > 1e-6:
            fillet.Add(radius, edge)
    fillet.Build()
    if not fillet.IsDone():
        raise ValueError("Не удалось скруглить углы кармана")
    return fillet.Shape()


def generate_part(folder: Path, part_id: str, part: Part, columns: list[str], material: str, as_of: str) -> dict:
    """Пишет три файла комплекта и считает эталон по исходным параметрам конструкции."""
    folder.mkdir()
    width, length, height = part.size
    shape = BRepPrimAPI_MakeBox(width, length, height).Shape()
    requirements, elements = [], {}
    expected_ops = {"OP10", "OP20", "OP40", "OP75", "OP80"}

    def add(element, kind, parameter, nominal, *, lower="-0.1", upper="0.1", unit="mm", sensor="INS-03", **position):
        """Добавляет строку требования в формате A02 с пометкой SYNTHETIC."""
        row = dict.fromkeys(columns, "")
        row.update(
            requirement_id=f"RQ-{len(requirements) + 1:02}",
            part_id=part_id,
            element_id=element,
            feature_type=kind,
            parameter=parameter,
            nominal_or_limit=f"{nominal}",
            lower_deviation=lower,
            upper_deviation=upper,
            unit=unit,
            measurement_id=sensor,
            note="SYNTHETIC",
            **position,
        )
        requirements.append(row)

    for base, axis in zip("ABC", ("z", "x", "y"), strict=True):
        add(base, "Базовая поверхность", "Обозначение базы", base, lower="", upper="", unit="", **{f"{axis}_mm": "0"})
    for axis, size, parameter, tool in zip(
        "xyz", part.size, ("Габарит_X", "Габарит_Y", "Толщина_Z"), ("INS-01", "INS-01", "INS-02"), strict=True
    ):
        add("E01", "Габарит", parameter, size, sensor=tool, **{f"{axis}_mm": str(size)})

    for index, (x, y, diameter) in enumerate(part.holes, start=1):
        element = f"H{index:02}"
        axis = gp_Ax2(gp_Pnt(x, y, -1), gp_Dir(0, 0, 1))
        shape = subtract(shape, BRepPrimAPI_MakeCylinder(axis, diameter / 2, height + 2).Shape())
        position = {"x_mm": str(x), "y_mm": str(y), "z_mm": str(height)}
        hole = "Сквозное отверстие"
        precise = diameter == part.precise_dia
        add(
            element,
            hole,
            "Диаметр",
            f"{diameter:g}",
            lower="0" if precise else "-0.1",
            upper="0.015" if precise else "0.1",
            sensor="INS-04" if precise else "INS-03",
            **position,
        )
        add(element, hole, "X_оси", x, reference_bases="B", **position)
        add(element, hole, "Y_оси", y, reference_bases="C", **position)
        if precise:
            expected_ops.update(("OP50", "OP60"))
            add(element, "Шероховатость", "Ra_макс", 1.6, lower="", upper="", unit="um", sensor="INS-05", **position)
        elements[element] = {
            "kind": "through_hole",
            "access_dirs": ["+Z", "-Z"],
            "dims": {"dia": diameter, "depth": height},
            "position": {"x": x, "y": y},
        }

    if part.pocket:
        x, y, px, py, depth, radius = part.pocket
        shape = subtract(shape, rounded_box(gp_Pnt(x - px / 2, y - py / 2, height - depth), px, py, depth + 1, radius))
        position = {"x_mm": str(x), "y_mm": str(y), "z_mm": str(height - depth)}
        for parameter, nominal in (
            ("Ширина_X", px),
            ("Длина_Y", py),
            ("Глубина_от_верха", depth),
            ("X_центра", x),
            ("Y_центра", y),
            ("Радиус_скруглений", radius),
        ):
            add("P01", "Глухой карман", parameter, nominal, **position)
        elements["P01"] = {
            "kind": "pocket",
            "access_dirs": ["+Z"],
            "dims": {"width_x": px, "length_y": py, "depth": depth, "corner_radius": radius},
            "position": {"x": x, "y": y, "z": height - depth},
        }
        expected_ops.add("OP30")

    if part.step:
        step_width, depth = part.step
        shape = subtract(
            shape,
            BRepPrimAPI_MakeBox(
                gp_Pnt(width - step_width, -1, height - depth), step_width + 1, length + 2, depth + 1
            ).Shape(),
        )
        for parameter, nominal in (("Ширина_от_торца_Xmax", step_width), ("Глубина_от_верха", depth)):
            add(
                "S01",
                "Продольный уступ",
                parameter,
                nominal,
                x_mm=str(width - step_width),
                z_mm=str(height - depth),
                locator="По всей длине Y на верхней стороне у торца Xmax",
            )
        elements["S01"] = {"kind": "step", "access_dirs": ["+Z"], "dims": {"width": step_width, "depth": depth}}
        expected_ops.add("OP25")

    if part.counterbore:
        x, y, diameter, depth = part.counterbore
        axis = gp_Ax2(gp_Pnt(x, y, -1), gp_Dir(0, 0, 1))
        shape = subtract(shape, BRepPrimAPI_MakeCylinder(axis, diameter / 2, depth + 1).Shape())
        position = {"x_mm": str(x), "y_mm": str(y)}
        add("C01", "Цилиндрическая ступень", "Диаметр", diameter, z_mm="0", locator="Цековка со стороны A", **position)
        add("C01", "Цилиндрическая ступень", "Глубина_от_A", depth, z_mm=str(depth), **position)
        elements["C01"] = {
            "kind": "counterbore",
            "access_dirs": ["-Z"],
            "dims": {"dia": diameter, "depth": depth},
            "position": {"x": x, "y": y},
        }
        expected_ops.add("OP70")

    if part.conical_recess:
        x, y, bottom_radius, mouth_radius, depth = part.conical_recess
        axis = gp_Ax2(gp_Pnt(x, y, height - depth), gp_Dir(0, 0, 1))
        tool_radius = mouth_radius + (mouth_radius - bottom_radius) / depth
        shape = subtract(shape, BRepPrimAPI_MakeCone(axis, bottom_radius, tool_radius, depth + 1).Shape())
        add("KON01", "Коническая полость", "Глубина_от_верха", depth, x_mm=str(x), y_mm=str(y), z_mm=str(height))

    writer = STEPControl_Writer()
    step_path = folder / f"{part_id}.step"
    if writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone or writer.Write(str(step_path)) != IFSelect_RetDone:
        raise ValueError(f"Не удалось записать STEP детали {part_id}")
    write_table(folder / f"{part_id}_Требования.csv", columns, requirements)
    document = Document()
    document.add_heading(f"SYNTHETIC — {part_id}. Производственное задание", 0)
    table = document.add_table(rows=0, cols=2)
    for label, value in (
        ("Деталь", f"{part_id} · {part.title}"),
        ("Материал", material),
        ("Заготовка", " × ".join(str(size + 4) for size in part.size) + " мм"),
        ("Габариты детали", " × ".join(map(str, part.size)) + " мм"),
        ("Партия", str(part.batch)),
        ("Момент прогноза", as_of),
        ("Тип данных", "SYNTHETIC"),
    ):
        cells = table.add_row().cells
        cells[0].text, cells[1].text = label, value
    document.save(folder / f"{part_id}_Задание.docx")
    for element, truth in elements.items():
        truth["requirement_ids"] = [row["requirement_id"] for row in requirements if row["element_id"] == element]
    return {
        "status": part.expected_status,
        "operations": {op: {} for op in sorted(expected_ops)},
        "geometry": {"bbox": dict(zip("xyz", part.size, strict=True)), "elements": elements},
    }


def main() -> int:
    """Пишет синтетические комплекты SYN-* и reference.json для бенчмарка маршрутов."""
    parser = argparse.ArgumentParser(description="Синтетические комплекты для оценки полного маршрута")
    parser.add_argument(
        "--kit",
        type=Path,
        required=True,
        help="Комплект участника для общих справочников, формата A02 и момента прогноза",
    )
    parser.add_argument("--out", type=Path, required=True, help="Новая папка для комплектов")
    args = parser.parse_args()
    try:
        template = load_kit(args.kit)
        columns, _ = read_table(template.path("A02"))
        out = participant_path(args.out)
        out.mkdir(parents=True)
        reference = {}
        for part_id, part in PARTS.items():
            expected = generate_part(
                out / part_id, part_id, part, columns, template.order.material, template.order.as_of.isoformat()
            )
            reference[part_id] = {"run": expected, "rerun": expected | {"forbidden_machines": [RERUN_MACHINE]}}
    except (OSError, ValueError) as error:
        parser.error(str(error))
    (out / "reference.json").write_text(json.dumps(reference, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Комплекты: {out}; общие справочники: {template.common}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
