"""Измеряет полости и уступы по геометрии одного тела STEP.

Полость — это тело «габаритный параллелепипед минус деталь». Сначала каждую
полость пробуем распознать целиком. Если в ней слились соседние элементы
(отверстие в дне кармана, фаска у уступа, бобышка сверху), полость режется
плоскостями её внутренних граней и части распознаются по отдельности.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from math import isclose, pi, prod, tan
from pathlib import Path

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Splitter
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp, BRepGProp_Face
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE, TopAbs_ShapeEnum, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.TopTools import TopTools_ListOfShape

GEOMETRY_TOLERANCE_MM = 1e-5
# Плоскость разреза должна отстоять от края части хотя бы на эту величину, иначе режем «вхолостую».
SPLIT_MARGIN_MM = 1e-3
# Предел вложенности разрезов одной полости: защита от бесконечного деления.
MAX_SPLIT_DEPTH = 8
AXES = ("x", "y", "z")
SIDES = ("+X", "-X", "+Y", "-Y")
Point = tuple[float, float, float]


def near(left: float, right: float) -> bool:
    """Сравнивает две длины с геометрическим допуском."""
    return abs(left - right) <= GEOMETRY_TOLERANCE_MM


@dataclass(frozen=True)
class Bounds:
    """Габаритный прямоугольный параллелепипед: нижний и верхний углы."""

    lower: Point
    upper: Point

    @classmethod
    def of(cls, shape: TopoDS_Shape) -> "Bounds":
        """Точный габарит формы OCC."""
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        x0, y0, z0, x1, y1, z1 = box.Get()
        return cls((x0, y0, z0), (x1, y1, z1))

    def size(self) -> Point:
        """Размеры по осям X, Y, Z."""
        x, y, z = (high - low for low, high in zip(self.lower, self.upper))
        return x, y, z

    def center(self) -> dict[str, float]:
        """Центр габарита по осям."""
        return {axis: (lo + hi) / 2 for axis, lo, hi in zip(AXES, self.lower, self.upper)}

    def relative_to(self, origin: Point) -> "Bounds":
        """Переводит габарит в систему координат с началом в origin."""
        x0, y0, z0 = (a - b for a, b in zip(self.lower, origin))
        x1, y1, z1 = (a - b for a, b in zip(self.upper, origin))
        return Bounds((x0, y0, z0), (x1, y1, z1))

    def union(self, other: "Bounds") -> "Bounds":
        """Общий габарит двух параллелепипедов."""
        x0, y0, z0 = (min(a, b) for a, b in zip(self.lower, other.lower))
        x1, y1, z1 = (max(a, b) for a, b in zip(self.upper, other.upper))
        return Bounds((x0, y0, z0), (x1, y1, z1))


@dataclass(frozen=True)
class Surface:
    """Грань полости: тип поверхности, габарит и параметры оси.

    Для конуса radius — радиус на нижнем краю грани, radius_top — на верхнем.
    inward=True у цилиндра, если материал детали внутри цилиндра (бобышка), а не снаружи (отверстие).
    """

    kind: str
    bounds: Bounds
    axis: int | None
    center: Point | None = None
    radius: float | None = None
    radius_top: float | None = None
    normal: Point | None = None
    inward: bool = False


@dataclass(frozen=True)
class Element:
    """Распознанный элемент: вид, размеры, положение, стороны доступа, габарит и состав граней."""

    kind: str
    dims: dict[str, float]
    position: dict[str, float]
    access_dirs: tuple[str, ...]
    bounds: Bounds
    faces: str = ""


@dataclass
class StepGeometry:
    """Результат разбора STEP: габарит детали, её объём, элементы и замечания для вопросов."""

    part: Bounds
    volume: float
    elements: list[Element]
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Band:
    """Участок соосной группы по высоте: цилиндр (радиусы равны) или конус."""

    low: float
    high: float
    r_low: float
    r_high: float

    @property
    def is_cylinder(self) -> bool:
        """Цилиндрический ли участок."""
        return near(self.r_low, self.r_high)

    def volume(self) -> float:
        """Объём усечённого конуса (для цилиндра — объём цилиндра)."""
        return pi * (self.high - self.low) / 3 * (
            self.r_low**2 + self.r_low * self.r_high + self.r_high**2
        )


def subshapes(shape: TopoDS_Shape, kind: TopAbs_ShapeEnum) -> Iterator[TopoDS_Shape]:
    """Перебирает вложенные формы заданного типа (грани, тела)."""
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


def volume(shape: TopoDS_Shape) -> float:
    """Объём тела в единицах STEP (после перевода — мм³)."""
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def read_solid(path: Path) -> tuple[TopoDS_Shape, list[str]]:
    """Читает STEP в миллиметрах и возвращает тело детали и замечания о качестве модели."""
    if not path.is_file():
        raise ValueError(f"A2: файл STEP {path.name} не найден ({path})")
    try:
        reader = STEPControl_Reader()
        status = reader.ReadFile(str(path))
        if status != IFSelect_RetDone:
            raise ValueError(
                f"A2: не удалось прочитать STEP {path.name}: статус чтения {status.name}"
            )
        reader.SetSystemLengthUnit(1.0)
        if reader.TransferRoots() == 0:
            raise ValueError(f"A2: в {path.name} нет геометрии для импорта")
        solids = list(subshapes(reader.OneShape(), TopAbs_SOLID))
    except ValueError:
        raise
    except Exception as error:
        raise ValueError(f"A2: ошибка чтения STEP {path.name}: {error}") from error
    if not solids:
        raise ValueError(f"A2: в {path.name} нет твёрдого тела (только поверхности или каркас)")

    notes = []
    solid = max(solids, key=volume)
    if len(solids) > 1:
        notes.append(
            f"В {path.name} {len(solids)} твёрдых тела; разобрано самое большое по объёму, "
            "остальные не учтены."
        )
    if not BRepCheck_Analyzer(solid).IsValid():
        notes.append(f"Тело в {path.name} не прошло проверку BRepCheck; размеры могут быть неточны.")
    return solid, notes


def principal_axis(direction: Point) -> int | None:
    """Номер оси X/Y/Z, вдоль которой направлен вектор, или None для наклонного."""
    return next(
        (
            i
            for i in range(3)
            if all(near(abs(value), float(j == i)) for j, value in enumerate(direction))
        ),
        None,
    )


def is_inward(face, surface: BRepAdaptor_Surface, axis_point: Point, axis: int) -> bool:
    """Проверяет, смотрит ли нормаль полости на ось цилиндра (материал внутри — бобышка)."""
    u = (surface.FirstUParameter() + surface.LastUParameter()) / 2
    v = (surface.FirstVParameter() + surface.LastVParameter()) / 2
    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(u, v, point, normal)
    radial = [value - base for value, base in zip(point.Coord(), axis_point)]
    radial[axis] = 0.0
    return sum(r * n for r, n in zip(radial, normal.Coord())) < 0


def surface_info(shape: TopoDS_Shape, origin: Point) -> Surface:
    """Описывает грань: плоскость, цилиндр, конус или другая поверхность."""
    face = TopoDS.Face_s(shape)
    surface = BRepAdaptor_Surface(face)
    bounds = Bounds.of(face).relative_to(origin)
    kind = surface.GetType()
    if kind == GeomAbs_Plane:
        direction = surface.Plane().Axis().Direction().Coord()
        return Surface("plane", bounds, principal_axis(direction), normal=direction)
    if kind == GeomAbs_Cylinder:
        cylinder = surface.Cylinder()
        axis = principal_axis(cylinder.Axis().Direction().Coord())
        location = cylinder.Location().Coord()
        center = tuple(value - base for value, base in zip(location, origin))
        inward = axis is not None and is_inward(face, surface, location, axis)
        return Surface("cylinder", bounds, axis, center, cylinder.Radius(), inward=inward)
    if kind == GeomAbs_Cone:
        cone = surface.Cone()
        direction = cone.Axis().Direction().Coord()
        axis = principal_axis(direction)
        location = cone.Location().Coord()
        center = tuple(value - base for value, base in zip(location, origin))
        if axis is None:
            return Surface("cone", bounds, None, center)

        def radius_at(level: float) -> float:
            """Радиус конуса на высоте level вдоль его оси."""
            step = (level - center[axis]) / direction[axis]
            return cone.RefRadius() + step * tan(cone.SemiAngle())

        return Surface(
            "cone", bounds, axis, center,
            radius_at(bounds.lower[axis]), radius_at(bounds.upper[axis]),
        )
    return Surface("other", bounds, None)


def describe_faces(surfaces: list[Surface]) -> str:
    """Короткое описание состава граней для вопроса технологу."""
    counts: dict[str, int] = {}
    for face in surfaces:
        if face.kind == "plane":
            name = "плоскость" if face.axis is not None else "наклонная плоскость"
        elif face.kind == "cylinder":
            name = f"{'выступающий ' if face.inward else ''}цилиндр R{face.radius:g}"
        elif face.kind == "cone":
            name = "конус"
        else:
            name = "поверхность сложной формы"
        counts[name] = counts.get(name, 0) + 1
    return ", ".join(f"{name} ×{count}" for name, count in counts.items())


def openings(surfaces: list[Surface], part_size: Point) -> tuple[str, ...]:
    """Ищет грани полости, открытые на плоскости внешнего параллелепипеда."""
    return tuple(
        sign + axis.upper()
        for i, axis in enumerate(AXES)
        for sign, coordinate in (("+", part_size[i]), ("-", 0.0))
        if any(
            face.kind == "plane"
            and face.axis == i
            and near(face.bounds.lower[i], coordinate)
            for face in surfaces
        )
    )


def merge_bands(rounds: list[Surface], axis: int = 2) -> list[Band]:
    """Склеивает грани одного цилиндра или конуса, разрезанные швом STEP, в участки вдоль оси axis."""
    bands: list[Band] = []
    for face in sorted(rounds, key=lambda face: (face.radius, face.bounds.lower[axis])):
        low, high = face.bounds.lower[axis], face.bounds.upper[axis]
        r_low = face.radius
        r_high = face.radius if face.kind == "cylinder" else face.radius_top
        for index, band in enumerate(bands):
            if near(band.r_low, r_low) and near(band.r_high, r_high):
                bands[index] = Band(min(low, band.low), max(high, band.high), r_low, r_high)
                break
        else:
            bands.append(Band(low, high, r_low, r_high))
    return bands


def round_elements(
    bounds: Bounds,
    surfaces: list[Surface],
    access: tuple[str, ...],
    void_volume: float,
) -> list[Element]:
    """Распознаёт соосную группу: отверстие, цековки (ступени) и фаски-конусы.

    Ось группы — общая координатная ось X, Y или Z её граней; доступ должен быть вдоль этой оси.
    Ниже «z» — координата вдоль оси группы, «x, y» — две другие координаты её центра.
    """
    rounds = [face for face in surfaces if face.kind in {"cylinder", "cone"}]
    if not rounds or rounds[0].axis is None:
        return []
    axis = rounds[0].axis
    letter = AXES[axis].upper()
    if not access or any(direction[-1] != letter for direction in access):
        return []
    if any(
        face.axis != axis or face.kind not in {"plane", "cylinder", "cone"} or face.inward
        for face in surfaces
    ):
        return []
    across = [i for i in range(3) if i != axis]
    x, y = (rounds[0].center[i] for i in across)
    if any(
        not near(face.center[across[0]], x) or not near(face.center[across[1]], y)
        for face in rounds
    ):
        return []

    def place(along: float) -> dict[str, float]:
        """Точка на оси группы: координата along вдоль оси, остальные — центр."""
        point = dict(zip((AXES[i] for i in across), (x, y)))
        point[AXES[axis]] = along
        return {name: point[name] for name in AXES}

    def box(radius: float, low: float, high: float) -> Bounds:
        """Габарит участка радиусом radius от low до high вдоль оси группы."""
        lower, upper = [0.0] * 3, [0.0] * 3
        for i, center in zip(across, (x, y)):
            lower[i], upper[i] = center - radius, center + radius
        lower[axis], upper[axis] = low, high
        return Bounds(tuple(lower), tuple(upper))

    bands = sorted(merge_bands(rounds, axis), key=lambda band: band.low)
    z0, z1 = bounds.lower[axis], bounds.upper[axis]
    if not near(bands[0].low, z0) or not near(bands[-1].high, z1):
        return []
    if any(not near(below.high, above.low) for below, above in zip(bands, bands[1:])):
        return []
    if not isclose(void_volume, sum(band.volume() for band in bands), rel_tol=1e-6):
        return []
    cylinders = [band for band in bands if band.is_cylinder]
    if not cylinders:
        return []

    # Самый узкий цилиндр — само отверстие; оно проходит всю высоту группы.
    core = min(cylinders, key=lambda band: band.r_low)
    radius = core.r_low
    # Конус уже отверстия — вершина сверла у дна глухого отверстия: в глубину не входит.
    tips = [band for band in bands if min(band.r_low, band.r_high) < radius - GEOMETRY_TOLERANCE_MM]
    if tips:
        z0 = min(band.low for band in bands if band not in tips)
        z1 = max(band.high for band in bands if band not in tips)
    through = f"+{letter}" in access and f"-{letter}" in access
    hole_bounds = bounds if len(bands) == 1 else box(radius, z0, z1)
    dims = {"dia": 2 * radius, "depth": z1 - z0}
    if tips:
        dims["tip_depth"] = sum(band.high - band.low for band in tips)
    result = [
        Element(
            "through_hole" if through else "blind_hole",
            dims,
            place(z0),
            access,
            hole_bounds,
        )
    ]
    for band in bands:
        if band is core or band in tips:
            continue
        side = ("+" if band.low >= core.high - GEOMETRY_TOLERANCE_MM else "-") + letter
        outer = max(band.r_low, band.r_high)
        band_bounds = box(outer, band.low, band.high)
        if band.is_cylinder:
            if side not in access:
                return []
            result.append(
                Element(
                    "counterbore",
                    {"dia": 2 * outer, "depth": band.high - band.low},
                    place(band.low),
                    (side,),
                    band_bounds,
                )
            )
        else:
            # Конус, расширяющийся от отверстия к торцу, — фаска (зенковка) на входе.
            result.append(
                Element(
                    "chamfer",
                    {
                        "dia": 2 * outer,
                        "size": abs(band.r_high - band.r_low),
                        "depth": band.high - band.low,
                    },
                    place(band.high if side.startswith("+") else band.low),
                    (side,),
                    band_bounds,
                )
            )
    return result


def flat_element(
    bounds: Bounds, surfaces: list[Surface], access: tuple[str, ...]
) -> Element | None:
    """Распознаёт полость с плоским дном и вертикальными стенками: карман, уступ, паз."""
    axial = tuple(direction for direction in access if direction.endswith("Z"))
    if len(axial) != 1:
        return None
    z0, z1 = bounds.lower[2], bounds.upper[2]
    for face in surfaces:
        if face.kind == "plane" and face.axis == 2:
            if not any(near(face.bounds.lower[2], z) for z in (z0, z1)):
                return None
        elif not (
            (face.kind == "plane" and face.axis in (0, 1))
            or (face.kind == "cylinder" and face.axis == 2 and not face.inward)
        ):
            return None
    floor = z0 if axial == ("+Z",) else z1
    if not any(
        face.kind == "plane" and face.axis == 2 and near(face.bounds.lower[2], floor)
        for face in surfaces
    ):
        return None

    x_size, y_size, depth = bounds.size()
    dims = {"width_x": x_size, "length_y": y_size, "depth": depth}
    position = bounds.center()
    position["z"] = floor
    side_openings = [direction for direction in access if not direction.endswith("Z")]
    if not side_openings:
        radii = [face.radius for face in surfaces if face.kind == "cylinder"]
        if radii and all(near(radius, radii[0]) for radius in radii):
            dims["corner_radius"] = radii[0]
        return Element("pocket", dims, position, axial, bounds)

    # У продольного уступа сквозное открытие вдоль уступа и одна внутренняя стенка поперёк.
    single_sides = [
        side
        for side in side_openings
        if sum(s[1] == side[1] for s in side_openings) == 1
    ]
    if not single_sides and len(side_openings) == 2:
        # Паз: открыт с двух противоположных торцов одной оси, стенки по другой оси.
        along = AXES.index(side_openings[0][1].lower())
        across = 1 - along
        dims["width"] = bounds.size()[across]
        dims["length"] = bounds.size()[along]
        return Element("slot", dims, position, axial, bounds)
    if len(single_sides) != 1:
        return None
    side = single_sides[0]
    index = AXES.index(side[1].lower())
    dims["width"] = bounds.size()[index]
    position[AXES[index]] = (bounds.lower if side.startswith("+") else bounds.upper)[
        index
    ]
    kind = "step" if axial == ("+Z",) else "bottom_step"
    return Element(kind, dims, position, axial, bounds)


def on_bounds(face: Surface, bounds: Bounds) -> bool:
    """Лежит ли плоская грань на одной из шести плоскостей габарита части."""
    if face.kind != "plane" or face.axis is None:
        return False
    i = face.axis
    return near(face.bounds.lower[i], bounds.lower[i]) or near(face.bounds.lower[i], bounds.upper[i])


def edge_chamfer(
    bounds: Bounds, surfaces: list[Surface], access: tuple[str, ...], void_volume: float
) -> Element | None:
    """Распознаёт фаску по ребру: треугольная призма из одной наклонной грани и граней габарита."""
    inclined = [face for face in surfaces if face.kind == "plane" and face.axis is None]
    if len(inclined) != 1 or any(
        face.kind != "plane" or (face.axis is not None and not on_bounds(face, bounds))
        for face in surfaces
    ):
        return None
    normal = inclined[0].normal
    along = [i for i in range(3) if abs(normal[i]) <= GEOMETRY_TOLERANCE_MM]
    if len(along) != 1:
        return None
    sizes = bounds.size()
    legs = [sizes[i] for i in range(3) if i != along[0]]
    if not isclose(void_volume, sizes[along[0]] * legs[0] * legs[1] / 2, rel_tol=1e-6):
        return None
    dims = {"length": sizes[along[0]], "size": max(legs)}
    dims |= {f"leg_{AXES[i]}": sizes[i] for i in range(3) if i != along[0]}
    return Element("chamfer", dims, bounds.center(), access, bounds)


def boss_elements(
    bounds: Bounds, surfaces: list[Surface], access: tuple[str, ...]
) -> list[Element]:
    """Распознаёт выступы над основной плоскостью: полость открыта со всех четырёх боков."""
    axial = tuple(direction for direction in access if direction.endswith("Z"))
    if not set(SIDES) <= set(access) or len(axial) != 1:
        return []
    inner = [face for face in surfaces if not on_bounds(face, bounds)]
    if not inner:
        return []
    result = []
    rest = []
    groups: dict[tuple[float, float, float], Bounds] = {}
    for face in inner:
        if face.kind == "cylinder" and face.axis == 2 and face.inward:
            key = tuple(round(value, 4) for value in (face.center[0], face.center[1], face.radius))
            groups[key] = groups[key].union(face.bounds) if key in groups else face.bounds
        else:
            rest.append(face)
    for (x, y, radius), extent in groups.items():
        low, high = extent.lower[2], extent.upper[2]
        result.append(
            Element(
                "boss",
                {"dia": 2 * radius, "height": high - low},
                {"x": x, "y": y, "z": low if axial == ("+Z",) else high},
                axial,
                extent,
                describe_faces(inner),
            )
        )
    if rest:
        extent = rest[0].bounds
        for face in rest[1:]:
            extent = extent.union(face.bounds)
        width_x, length_y, height = extent.size()
        position = extent.center()
        position["z"] = extent.lower[2] if axial == ("+Z",) else extent.upper[2]
        result.append(
            Element(
                "boss",
                {"width_x": width_x, "length_y": length_y, "height": height},
                position,
                axial,
                extent,
                describe_faces(rest),
            )
        )
    return result


def unknown_element(
    bounds: Bounds, surfaces: list[Surface], access: tuple[str, ...]
) -> Element:
    """Нераспознанная полость: габарит, центр, доступ и состав граней — для вопроса технологу."""
    dims = dict(zip(("width_x", "length_y", "depth"), bounds.size()))
    return Element("unknown", dims, bounds.center(), access, bounds, describe_faces(surfaces))


def split_levels(bounds: Bounds, surfaces: list[Surface]) -> list[tuple[int, float]]:
    """Уровни внутренних плоских граней, по которым можно разрезать полость (сначала Z сверху вниз)."""
    levels = set()
    for face in surfaces:
        if face.kind != "plane" or face.axis is None:
            continue
        i = face.axis
        coordinate = round(face.bounds.lower[i], 6)
        if bounds.lower[i] + SPLIT_MARGIN_MM < coordinate < bounds.upper[i] - SPLIT_MARGIN_MM:
            levels.add((i, coordinate))
    return sorted(levels, key=lambda level: (-level[0] if level[0] == 2 else level[0], -level[1]))


def split(shape: TopoDS_Shape, axis: int, coordinate: float) -> list[TopoDS_Shape]:
    """Режет тело плоскостью «ось = coordinate» (координаты STEP) и возвращает части."""
    box = Bounds.of(shape)
    point = list(box.center().values())
    point[axis] = coordinate
    direction = [0.0, 0.0, 0.0]
    direction[axis] = 1.0
    half = 1.0 + max(box.size())
    plane = gp_Pln(gp_Pnt(*point), gp_Dir(*direction))
    tool = BRepBuilderAPI_MakeFace(plane, -half, half, -half, half).Face()
    splitter = BRepAlgoAPI_Splitter()
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(shape)
    tools.Append(tool)
    splitter.SetArguments(arguments)
    splitter.SetTools(tools)
    splitter.Build()
    if not splitter.IsDone():
        return [shape]
    pieces = list(subshapes(splitter.Shape(), TopAbs_SOLID))
    # Части должны в сумме дать исходный объём, иначе разрез считаем неудачным.
    if not isclose(sum(volume(piece) for piece in pieces), volume(shape), rel_tol=1e-6):
        return [shape]
    return pieces


def covers_xy(outer: Bounds, inner: Bounds, axis: int = 2) -> bool:
    """Накрывает ли габарит outer габарит inner в сечении поперёк оси axis (по умолчанию — в плане XY).

    Доступ передаётся только от широкой части к узкой: отверстие в дне кармана открыто
    вверх через карман, но карман не становится открытым вниз через это отверстие.
    """
    return all(
        outer.lower[i] - SPLIT_MARGIN_MM <= inner.lower[i]
        and inner.upper[i] <= outer.upper[i] + SPLIT_MARGIN_MM
        for i in range(3)
        if i != axis
    )


Hint = tuple[str, float]


def with_hints(
    access: tuple[str, ...], bounds: Bounds, hints: frozenset[Hint]
) -> tuple[str, ...]:
    """Добавляет к доступу направления, открытые через разрез в соседнюю открытую часть.

    Подсказка (направление, уровень) действует, если грань части с этой стороны лежит на уровне разреза.
    """
    extra = set()
    for direction, level in hints:
        i = AXES.index(direction[1].lower())
        if near((bounds.upper if direction[0] == "+" else bounds.lower)[i], level):
            extra.add(direction)
    return access + tuple(
        direction for direction in ("+Z", "-Z", *SIDES) if direction in extra - set(access)
    )


def classify(
    void: TopoDS_Shape,
    origin: Point,
    part_size: Point,
    hints: frozenset[Hint] = frozenset(),
    depth: int = 0,
) -> list[Element]:
    """Распознаёт полость целиком, иначе режет её по внутренним граням и распознаёт части."""
    bounds = Bounds.of(void).relative_to(origin)
    surfaces = [surface_info(face, origin) for face in subshapes(void, TopAbs_FACE)]
    access = with_hints(openings(surfaces, part_size), bounds, hints)
    void_volume = volume(void)
    if found := round_elements(bounds, surfaces, access, void_volume):
        return found
    if flat := flat_element(bounds, surfaces, access):
        return [flat]

    if depth < MAX_SPLIT_DEPTH:
        for axis, level in split_levels(bounds, surfaces):
            pieces = split(void, axis, level + origin[axis])
            if len(pieces) < 2:
                continue
            found = [
                element
                for piece, piece_hints in piece_hints(pieces, origin, part_size, hints, axis, level)
                for element in classify(piece, origin, part_size, piece_hints, depth + 1)
            ]
            # Если ни одна часть не распознана, технологу понятнее одна целая полость, чем обрезки.
            if any(element.kind != "unknown" for element in found):
                return found
            break

    if chamfer := edge_chamfer(bounds, surfaces, access, void_volume):
        return [chamfer]
    if bosses := boss_elements(bounds, surfaces, access):
        return bosses
    return [unknown_element(bounds, surfaces, access)]


def piece_hints(
    pieces: list[TopoDS_Shape],
    origin: Point,
    part_size: Point,
    hints: frozenset[Hint],
    axis: int,
    level: float,
) -> list[tuple[TopoDS_Shape, frozenset[Hint]]]:
    """Передаёт частям доступ через разрез от соседних частей, открытых наружу.

    Разрез по Z передаёт ±Z (отверстие в дне кармана открыто вверх через карман), разрез по X/Y —
    боковое открытие ±X/±Y (паз, выходящий в открытый уступ, открыт с этого торца через уступ).
    Доступ получает только часть, сечение которой соседняя часть накрывает целиком.
    """
    info = []
    for piece in pieces:
        bounds = Bounds.of(piece).relative_to(origin)
        surfaces = [surface_info(face, origin) for face in subshapes(piece, TopAbs_FACE)]
        info.append((piece, bounds, with_hints(openings(surfaces, part_size), bounds, hints)))
    letter = AXES[axis].upper()
    result = []
    for piece, bounds, _ in info:
        extra = set(hints)
        for _, other, other_access in info:
            if not covers_xy(other, bounds, axis):
                continue
            if (
                near(bounds.upper[axis], level)
                and near(other.lower[axis], level)
                and f"+{letter}" in other_access
            ):
                extra.add((f"+{letter}", level))
            if (
                near(bounds.lower[axis], level)
                and near(other.upper[axis], level)
                and f"-{letter}" in other_access
            ):
                extra.add((f"-{letter}", level))
        result.append((piece, frozenset(extra)))
    return result


FLAT_KINDS = {"pocket", "step", "bottom_step", "slot"}


def merge_stacked(elements: list[Element]) -> list[Element]:
    """Склеивает части одного плоского элемента, разрезанные по высоте при делении полости.

    Две части одного вида и доступа ±Z склеиваются, если стыкуются по Z, а дальняя от открытой
    стороны (с дном) накрывает в плане ближнюю. Элемент не может расширяться от входа к дну, поэтому
    более узкая верхняя часть означает, что её остаток забрал соседний элемент (уступ, через который
    проходит паз). Ступенчатые элементы, сужающиеся к дну, не склеиваются.
    """
    result = list(elements)
    merged = True
    while merged:
        merged = False
        for deep in result:
            if deep.kind not in FLAT_KINDS or deep.access_dirs not in (("+Z",), ("-Z",)):
                continue
            up = deep.access_dirs == ("+Z",)
            for near_piece in result:
                if (
                    near_piece is deep
                    or near_piece.kind != deep.kind
                    or near_piece.access_dirs != deep.access_dirs
                    or not covers_xy(deep.bounds, near_piece.bounds)
                    or not near(
                        deep.bounds.upper[2] if up else deep.bounds.lower[2],
                        near_piece.bounds.lower[2] if up else near_piece.bounds.upper[2],
                    )
                ):
                    continue
                lower, upper = list(deep.bounds.lower), list(deep.bounds.upper)
                if up:
                    upper[2] = near_piece.bounds.upper[2]
                else:
                    lower[2] = near_piece.bounds.lower[2]
                bounds = Bounds(tuple(lower), tuple(upper))
                whole = Element(
                    deep.kind,
                    deep.dims | {"depth": upper[2] - lower[2]},
                    deep.position,
                    deep.access_dirs,
                    bounds,
                    deep.faces,
                )
                result = [e for e in result if e is not deep and e is not near_piece] + [whole]
                merged = True
                break
            if merged:
                break
    return result


def extract_geometry(path: Path) -> StepGeometry:
    """Читает STEP, выделяет полости и распознаёт в них элементы."""
    shape, notes = read_solid(path)
    part = Bounds.of(shape)
    part_volume = volume(shape)
    if part_volume <= 0 or min(part.size()) <= GEOMETRY_TOLERANCE_MM:
        raise ValueError(f"A2: вырожденное тело STEP {path.name}: объём {part_volume:g} мм³")
    box = BRepPrimAPI_MakeBox(gp_Pnt(*part.lower), gp_Pnt(*part.upper)).Shape()
    cut = BRepAlgoAPI_Cut(box, shape)
    if not cut.IsDone():
        raise ValueError(
            f"A2: не удалось выделить полости STEP {path.name}: булева операция OCC не выполнена"
        )

    voids = list(subshapes(cut.Shape(), TopAbs_SOLID))
    if not isclose(
        part_volume + sum(volume(void) for void in voids), prod(part.size()), rel_tol=1e-6
    ):
        notes.append(
            f"Объёмы детали и полостей в {path.name} не сходятся с габаритом; "
            "часть элементов может быть пропущена."
        )
    elements = []
    for void in voids:
        try:
            elements.extend(merge_stacked(classify(void, part.lower, part.size())))
        except Exception as error:
            # Сбой OCC на одной полости не должен терять её молча: отдаём её как нераспознанную.
            bounds = Bounds.of(void).relative_to(part.lower)
            elements.append(unknown_element(bounds, [], ()))
            notes.append(f"Полость {bounds.center()} не разобрана из-за ошибки OCC: {error}")
    elements.sort(
        key=lambda element: (element.kind, element.bounds.lower, element.bounds.upper)
    )
    return StepGeometry(part, part_volume, elements, notes)
