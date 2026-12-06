"""SYNTHETIC: демо-деталь NP-D1, заметно непохожая на выданные NP-01…NP-04.

Выданные детали — одна и та же планка (карман, четыре отверстия, уступ). NP-D1 крупнее и сложнее:
два кармана разного размера, пять сквозных отверстий Ø6.6, два точных отверстия Ø10 с Ra 1.6,
продольный уступ и цилиндрическая ступень снизу (цековка соосно H01): она требует переустанова
и операции OP70, которой нет ни у одной выданной детали. Партия больше — 60 шт.

Деталь не из кейса: все размеры заданы здесь, в таблицах ниже, и помечены SYNTHETIC в файлах.
Цех и справочники — стандартные (00_Общие_материалы), элементы подобраны под его инструмент:
фреза Ø8 (радиус кармана не меньше 4), сверло Ø6.6, сверло Ø9.8 + развёртка Ø10, вылет до 23 мм.

Запуск (перезаписывает папку комплекта):
    uv run --locked python scripts/make_demo_part.py
"""

import csv
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Line
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data" / "03_Новые_детали_и_чертежи" / "Демо_NP-D1_SYNTHETIC"
PART = "NP-D1"

# Габарит детали X × Y × Z, мм (X до 150: штангенциркуль INS-01 0…150 мм); заготовка — с припуском
# по 3 мм на сторону в плане и 2 мм по высоте.
SIZE = (140.0, 100.0, 20.0)
BLANK = (146, 106, 24)
# Карманы: обозначение, центр X, Y, ширина X, длина Y, глубина от верха, радиус скруглений.
POCKETS = (
    ("P01", 40.0, 55.0, 60.0, 40.0, 6.0, 5.0),
    ("P02", 100.0, 70.0, 30.0, 24.0, 4.0, 6.0),
)
# Сквозные отверстия Ø6.6: обозначение, X, Y.
HOLES = (("H01", 12.0, 12.0), ("H02", 12.0, 88.0), ("H03", 70.0, 12.0), ("H05", 120.0, 12.0), ("H06", 120.0, 88.0))
# Точные отверстия Ø10 (развёртка) с Ra 1.6: обозначение, X, Y.
PRECISE = (("H04", 95.0, 32.0), ("H07", 40.0, 88.0))
# Продольный уступ у торца Xmax по всей длине Y: ширина от торца, глубина от верха.
STEP_WIDTH, STEP_DEPTH = 8.0, 4.0
# Цилиндрическая ступень снизу соосно H01: диаметр, глубина от плоскости A.
COUNTERBORE = ("C01", "H01", 11.0, 3.0)


def cylinder(x: float, y: float, z: float, radius: float, height: float):
    """Цилиндр с осью +Z от точки (x, y, z)."""
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1)), radius, height).Shape()


def pocket_tool(cx: float, cy: float, width: float, length: float, depth: float, radius: float):
    """Тело кармана: призма со скруглёнными вертикальными рёбрами, выходит выше верха детали."""
    top = SIZE[2]
    box = BRepPrimAPI_MakeBox(gp_Pnt(cx - width / 2, cy - length / 2, top - depth), width, length, depth + 2).Shape()
    fillet = BRepFilletAPI_MakeFillet(box)
    explorer = TopExp_Explorer(box, TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() == GeomAbs_Line and abs(curve.Line().Direction().Z()) > 0.99:
            fillet.Add(radius, edge)
        explorer.Next()
    return fillet.Shape()


def build_shape():
    """Тело детали: заготовка-параллелепипед минус карманы, уступ, отверстия и ступень снизу."""
    x, y, z = SIZE
    shape = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), x, y, z).Shape()
    tools = [pocket_tool(cx, cy, w, length, d, r) for _, cx, cy, w, length, d, r in POCKETS]
    tools.append(
        BRepPrimAPI_MakeBox(gp_Pnt(x - STEP_WIDTH, -1, z - STEP_DEPTH), STEP_WIDTH + 1, y + 2, STEP_DEPTH + 1).Shape()
    )
    tools += [cylinder(hx, hy, -1, 3.3, z + 2) for _, hx, hy in HOLES]
    tools += [cylinder(hx, hy, -1, 5.0, z + 2) for _, hx, hy in PRECISE]
    _, axis, diameter, depth = COUNTERBORE
    ax, ay = next((hx, hy) for name, hx, hy in HOLES if name == axis)
    tools.append(cylinder(ax, ay, -1, diameter / 2, depth + 1))
    for tool in tools:
        shape = BRepAlgoAPI_Cut(shape, tool).Shape()
    return shape


def requirements() -> list[dict[str, str]]:
    """Строки A02: базы, габарит, карманы, отверстия, уступ, ступень снизу."""
    x, y, z = SIZE
    rows: list[dict[str, str]] = []

    def add(element, feature, locator, at, parameter, nominal, low="", high="", unit="mm", bases="", tool="INS-03"):
        """Добавляет строку A02; координата None остаётся пустой ячейкой."""
        px, py, pz = (("" if value is None else f"{value:g}") for value in at)
        rows.append(
            {
                "requirement_id": f"RQ-{len(rows) + 1:02d}",
                "part_id": PART,
                "element_id": element,
                "feature_type": feature,
                "locator": locator,
                "x_mm": px,
                "y_mm": py,
                "z_mm": pz,
                "parameter": parameter,
                "nominal_or_limit": nominal,
                "lower_deviation": low,
                "upper_deviation": high,
                "unit": unit,
                "reference_bases": bases,
                "measurement_id": tool,
                "note": "SYNTHETIC: демо-деталь",
            }
        )

    add("A", "Базовая поверхность", "Нижняя плоскость z=0", (None, None, 0), "Обозначение базы", "A", unit="")
    add(
        "B",
        "Базовая поверхность",
        "Боковая плоскость x=0",
        (0, None, None),
        "Обозначение базы",
        "B",
        unit="",
        bases="A",
    )
    add(
        "C",
        "Базовая поверхность",
        "Боковая плоскость y=0",
        (None, 0, None),
        "Обозначение базы",
        "C",
        unit="",
        bases="A|B",
    )
    add("A", "Допуск формы", "Нижняя плоскость z=0", (None, None, 0), "Плоскостность_макс", "0.1")
    add("A", "Шероховатость", "Нижняя плоскость z=0", (None, None, 0), "Ra_макс", "3.2", unit="um", tool="INS-05")
    add("E01", "Габарит", "Внешний контур", (x, None, None), "Габарит_X", f"{x:g}", "-0.15", "0.15", tool="INS-01")
    add("E01", "Габарит", "Внешний контур", (None, y, None), "Габарит_Y", f"{y:g}", "-0.15", "0.15", tool="INS-01")
    add("E01", "Габарит", "Внешний контур", (None, None, z), "Толщина_Z", f"{z:g}", "-0.1", "0.1", tool="INS-02")
    for name, cx, cy, width, length, depth, radius in POCKETS:
        at = (cx, cy, z - depth)
        locator = "Открыт сверху, дно плоское"
        add(name, "Глухой карман", locator, at, "Ширина_X", f"{width:g}", "-0.1", "0.1", bases="A|B|C")
        add(name, "Глухой карман", locator, at, "Длина_Y", f"{length:g}", "-0.1", "0.1", bases="A|B|C")
        add(name, "Глухой карман", locator, at, "Глубина_от_верха", f"{depth:g}", "-0.1", "0.1", bases="A")
        add(name, "Глухой карман", locator, at, "X_центра", f"{cx:g}", "-0.15", "0.15", bases="B")
        add(name, "Глухой карман", locator, at, "Y_центра", f"{cy:g}", "-0.15", "0.15", bases="C")
        add(name, "Глухой карман", locator, at, "Радиус_скруглений", f"{radius:g}", "-0.2", "0.2")
        add(name, "Шероховатость", locator, at, "Ra_макс", "3.2", unit="um", tool="INS-05")
    locator = "Ось параллельна Z. Координаты центра на верхней плоскости"
    for name, hx, hy in HOLES:
        at = (hx, hy, z)
        add(name, "Сквозное отверстие", locator, at, "Диаметр", "6.6", "-0.1", "0.1")
        add(name, "Сквозное отверстие", locator, at, "X_оси", f"{hx:g}", "-0.15", "0.15", bases="B")
        add(name, "Сквозное отверстие", locator, at, "Y_оси", f"{hy:g}", "-0.15", "0.15", bases="C")
    for name, hx, hy in PRECISE:
        at = (hx, hy, z)
        add(name, "Сквозное отверстие", locator, at, "Диаметр", "10.0", "0", "0.015", tool="INS-04")
        add(name, "Сквозное отверстие", locator, at, "X_оси", f"{hx:g}", "-0.1", "0.1", bases="B")
        add(name, "Сквозное отверстие", locator, at, "Y_оси", f"{hy:g}", "-0.1", "0.1", bases="C")
        add(name, "Шероховатость", "Цилиндрическая поверхность", at, "Ra_макс", "1.6", unit="um", tool="INS-05")
    at = (x - STEP_WIDTH, None, z - STEP_DEPTH)
    locator = "По всей длине Y на верхней стороне у торца Xmax"
    add("S01", "Продольный уступ", locator, at, "Ширина_от_торца_Xmax", f"{STEP_WIDTH:g}", "-0.1", "0.1", bases="A|B")
    add("S01", "Продольный уступ", locator, at, "Глубина_от_верха", f"{STEP_DEPTH:g}", "-0.1", "0.1", bases="A|B")
    name, axis, diameter, depth = COUNTERBORE
    ax, ay = next((hx, hy) for hole, hx, hy in HOLES if hole == axis)
    locator = f"Снизу, со стороны A, соосно {axis}"
    add(name, "Цилиндрическая ступень", locator, (ax, ay, 0), "Диаметр", f"{diameter:g}", "-0.1", "0.1", bases="A")
    add(
        name, "Цилиндрическая ступень", locator, (ax, ay, depth), "Глубина_от_A", f"{depth:g}", "-0.1", "0.1", bases="A"
    )
    return rows


def write_csv(path: Path, rows: list[list[str]] | list[dict[str, str]]) -> None:
    """CSV по U06: UTF-8 с BOM, разделитель «,»."""
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        if rows and isinstance(rows[0], dict):
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        else:
            csv.writer(stream).writerows(rows)


def main() -> None:
    """Пишет STEP, требования A02 и производственное задание демо-детали."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    writer = STEPControl_Writer()
    if writer.Transfer(build_shape(), STEPControl_AsIs) != IFSelect_RetDone:
        raise RuntimeError("STEP не сформирован")
    if writer.Write(str(FOLDER / f"{PART}.step")) != IFSelect_RetDone:
        raise RuntimeError("STEP не записан")
    write_csv(FOLDER / f"{PART}_Требования.csv", requirements())
    x, y, z = SIZE
    write_csv(
        FOLDER / f"{PART}_Задание.csv",
        [
            ["Параметр", "Значение"],
            ["Деталь", f"{PART} · Корпус-плита приспособления (SYNTHETIC, демо)"],
            ["Материал", "EN AW-6082 T6"],
            ["Заготовка", f"Плита {BLANK[0]} × {BLANK[1]} × {BLANK[2]} мм"],
            ["Габариты детали", f"{x:g} × {y:g} × {z:g} мм"],
            ["Партия", "60 шт."],
            [
                "Элементы",
                "Два кармана, семь сквозных отверстий (два точных Ø10), продольный уступ, ступень снизу соосно H01.",
            ],
            ["Оснащение и режимы", "Справочники A05 и A06 в папке «00_Общие_материалы»."],
            ["Момент прогноза", "28.11.2026 09:00 мск. Горизонт — 24 часа."],
        ],
    )
    print(FOLDER)


if __name__ == "__main__":
    main()
