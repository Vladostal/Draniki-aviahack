"""Проекции STEP и геометрическое сопоставление обрабатываемых граней с элементами A2."""

from dataclasses import dataclass
from functools import cached_property
from math import dist
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepGProp import BRepGProp_Face
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt, gp_Vec
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_WIRE
from OCP.TopoDS import TopoDS, TopoDS_Shape

from cncplan.agents.a2_geometry.brep import (
    AXES, GEOMETRY_TOLERANCE_MM, Bounds, Surface, near, read_solid, subshapes, surface_info,
)
from cncplan.contracts.geometry import Feature

Point2D = tuple[float, float]
Curve = tuple[Point2D, ...]


class SketchUnavailable(ValueError):
    """Данных недостаточно для инженерно достоверной карты."""


@dataclass(frozen=True)
class FeatureViews:
    """Выделенные контуры плана и разреза; координаты в системе A2, в мм."""

    bounds: Bounds
    axis: int
    cut: float
    top: tuple[Curve, ...]
    outlines: tuple[Curve, ...]
    section: tuple[Curve, ...]
    machined: tuple[Curve, ...]
    wall_at: float | None = None


def curves(shape, project) -> tuple[Curve, ...]:
    """Дискретизирует реальные рёбра CAD для записи векторных полилиний."""
    result = []
    edges = (shape,) if shape.ShapeType() == TopAbs_EDGE else subshapes(shape, TopAbs_EDGE)
    for edge in edges:
        edge = TopoDS.Edge_s(edge)
        curve = BRepAdaptor_Curve(edge)
        sampler = GCPnts_QuasiUniformDeflection(curve, 0.012)
        if not sampler.IsDone():
            raise SketchUnavailable("Не удалось построить контур ребра STEP.")
        points = tuple(project(sampler.Value(i).Coord()) for i in range(1, sampler.NbPoints() + 1))
        if any(dist(points[0], point) > GEOMETRY_TOLERANCE_MM for point in points[1:]):
            result.append(points)
    return tuple(result)


def closed_outlines(edges: tuple[Curve, ...]) -> tuple[Curve, ...]:
    """Замыкает компоненты CAD-сечения по совпадающим концам рёбер."""
    remaining = list(edges)
    rings = []
    while remaining:
        points = list(remaining.pop())
        while dist(points[0], points[-1]) > GEOMETRY_TOLERANCE_MM:
            continuations = [
                (index, oriented)
                for index, edge in enumerate(remaining)
                for oriented in (edge, edge[::-1])
                if dist(points[-1], oriented[0]) <= GEOMETRY_TOLERANCE_MM
            ]
            if len(continuations) != 1:
                raise SketchUnavailable("Контур CAD разомкнут или имеет неоднозначное продолжение.")
            index, edge = continuations[0]
            remaining.pop(index)
            points.extend(edge[1:])
        rings.append(tuple(points))
    return tuple(rings)


def closed_outline(edges: tuple[Curve, ...]) -> Curve:
    """Подтверждает непрерывный замкнутый периметр одной границы."""
    outlines = closed_outlines(edges)
    if len(outlines) != 1:
        raise SketchUnavailable("Граница обрабатываемой поверхности STEP не образует единственного контура.")
    return outlines[0]


def upward(face) -> bool:
    """Проверяет ориентированную нормаль наружной стороны горизонтальной грани."""
    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(TopoDS.Face_s(face)).Normal(0, 0, point, normal)
    return normal.Z() > 0


def step_wall(bounds: Bounds, feature: Feature, part: Bounds) -> tuple[int, float] | None:
    """Ищет одну внутреннюю стенку, противоположную открытому краю уступа."""
    hits = []
    for axis in (0, 1):
        across = 1 - axis
        if not near(bounds.size()[axis], feature.dims["width"]):
            continue
        if not near(bounds.center()[AXES[across]], feature.position[AXES[across]]):
            continue
        for outside, inside, part_side in (
            (bounds.lower, bounds.upper, part.lower), (bounds.upper, bounds.lower, part.upper),
        ):
            if near(outside[axis], part_side[axis]) and near(inside[axis], feature.position[AXES[axis]]):
                hits.append((axis, inside[axis]))
    return hits[0] if len(hits) == 1 else None


class StepViews:
    """Читает одно тело STEP, строит вид сверху и разрезы в исходной системе детали."""

    def __init__(self, path: Path):
        try:
            self.solid, notes = read_solid(path)
        except ValueError as error:
            raise SketchUnavailable(str(error)) from error
        if notes:
            raise SketchUnavailable(" ".join(notes))
        absolute = Bounds.of(self.solid)
        self.origin = absolute.lower
        self.part = absolute.relative_to(self.origin)

    @cached_property
    def faces(self) -> tuple[tuple[TopoDS_Shape, Surface], ...]:
        """Описания граней без присвоения номеров, зависящих от их порядка в STEP."""
        return tuple(
            (face, surface_info(face, self.origin)) for face in subshapes(self.solid, TopAbs_FACE)
        )

    @cached_property
    def top(self) -> tuple[Curve, ...]:
        """Видимые контуры при наблюдении с +Z."""
        algo = HLRBRep_Algo()
        algo.Add(self.solid, 0)
        algo.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(*self.origin), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0))))
        algo.Update()
        algo.Hide()
        shape = HLRBRep_HLRToShape(algo).VCompound()
        if shape.IsNull() or not (visible := curves(shape, lambda point: point[:2])):
            raise SketchUnavailable("В STEP отсутствуют видимые контуры при проекции с +Z.")
        return visible

    def section(self, shape, axis: int, cut: float) -> tuple[Curve, ...]:
        """Разрез вертикальной плоскостью с горизонтальной осью X или Y."""
        across = 1 - axis
        point = list(self.origin)
        point[across] += cut
        section = BRepAlgoAPI_Section(
            shape, gp_Pln(gp_Pnt(*point), gp_Dir(*(float(i == across) for i in range(3)))),
        )
        if not section.IsDone():
            raise SketchUnavailable("Не удалось построить CAD-разрез выбранного элемента.")
        return curves(section.Shape(), lambda p: (p[axis] - self.origin[axis], p[2] - self.origin[2]))

    def vertical_walls(self, floor, bounds: Bounds, top: float) -> list[tuple[TopoDS_Shape, Surface]]:
        """Стенки на наружных рёбрах дна, ограниченные профилем элемента и высотой обработки."""
        edges = tuple(subshapes(BRepTools.OuterWire_s(TopoDS.Face_s(floor)), TopAbs_EDGE))
        walls = []
        for face, info in self.faces:
            box = info.bounds
            vertical = (info.kind == "plane" and info.axis in (0, 1)) or (
                info.kind == "cylinder" and info.axis == 2 and info.inward
            )
            if not (vertical and near(box.lower[2], bounds.lower[2]) and near(box.upper[2], top)):
                continue
            if any(box.lower[i] < bounds.lower[i] - GEOMETRY_TOLERANCE_MM or
                   box.upper[i] > bounds.upper[i] + GEOMETRY_TOLERANCE_MM for i in (0, 1)):
                continue
            if any(edge.IsSame(base) for edge in subshapes(face, TopAbs_EDGE) for base in edges):
                walls.append((face, info))
        wall_edges = [edge for face, _ in walls for edge in subshapes(face, TopAbs_EDGE)]
        for edge in edges:
            box = Bounds.of(edge).relative_to(self.origin)
            open_side = any(
                near(box.lower[i], side) and near(box.upper[i], side)
                for i in (0, 1) for side in (self.part.lower[i], self.part.upper[i])
            )
            adjacent = sum(edge.IsSame(wall_edge) for wall_edge in wall_edges)
            if not open_side and adjacent != 1:
                raise SketchUnavailable("Ребро дна не имеет однозначной примыкающей стенки обработки.")
        return walls

    def flat(self, feature: Feature) -> FeatureViews:
        """Сопоставляет карман или верхний уступ с одним действительным дном и его стенками."""
        if feature.access_dirs != ["+Z"] or not {"x", "y", "z"} <= feature.position.keys():
            raise SketchUnavailable("Для элемента не подтверждён доступ с верхней стороны +Z.")
        dimensions = {"width_x", "length_y", "depth"}
        if feature.kind == "step":
            dimensions.add("width")
        if not dimensions <= feature.dims.keys():
            raise SketchUnavailable("В результате A2 отсутствуют размеры профиля.")
        floor_height = feature.position["z"]
        top = floor_height + feature.dims["depth"]
        if not near(top, self.part.upper[2]):
            raise SketchUnavailable("Глубина элемента не отсчитывается от верхней плоскости STEP.")
        candidates = []
        for face, info in self.faces:
            box = info.bounds
            if not (info.kind == "plane" and info.axis == 2 and near(box.lower[2], floor_height)
                    and upward(face) and near(box.size()[0], feature.dims["width_x"])
                    and near(box.size()[1], feature.dims["length_y"])):
                continue
            if feature.kind == "pocket":
                if all(near(box.center()[key], feature.position[key]) for key in ("x", "y")):
                    candidates.append((face, box, 0, None))
            elif wall := step_wall(box, feature, self.part):
                candidates.append((face, box, *wall))
        if len(candidates) != 1:
            raise SketchUnavailable("Дно элемента не удалось однозначно связать с плоской гранью STEP.")
        floor, box, axis, wall_at = candidates[0]
        cut = box.center()[AXES[1 - axis]]
        walls = self.vertical_walls(floor, box, top)
        wall_views = [view for face, _ in walls if (view := self.section(face, axis, cut))]
        floor_view = self.section(floor, axis, cut)
        expected = 2 if feature.kind == "pocket" else 1
        if not floor_view or len(wall_views) != expected:
            raise SketchUnavailable("Разрез не подтвердил дно и ожидаемое количество стенок профиля.")
        if radius := feature.dims.get("corner_radius"):
            rounded = [info.radius for _, info in walls if info.kind == "cylinder"]
            if not rounded or not all(near(value, radius) for value in rounded):
                raise SketchUnavailable("На стенках STEP не удалось подтвердить радиус скругления.")
        outlines = tuple(
            closed_outline(curves(wire, lambda p: (p[0] - self.origin[0], p[1] - self.origin[1])))
            for wire in subshapes(floor, TopAbs_WIRE)
        )
        return FeatureViews(
            box, axis, cut, self.top, outlines, self.section(self.solid, axis, cut),
            (*floor_view, *(edge for view in wall_views for edge in view)), wall_at,
        )

    def bore(self, feature: Feature) -> FeatureViews:
        """Находит цельную цилиндрическую стенку сквозного отверстия с входом в верхней плоскости."""
        if (set(feature.access_dirs) != {"+Z", "-Z"} or not {"x", "y", "z"} <= feature.position.keys()
                or not {"dia", "depth"} <= feature.dims.keys()):
            raise SketchUnavailable("В A2 не подтверждено прямое сквозное отверстие по оси Z.")
        x, y, low = (feature.position[key] for key in AXES)
        high, radius = low + feature.dims["depth"], feature.dims["dia"] / 2
        if not near(low, 0) or not near(high, self.part.upper[2]):
            raise SketchUnavailable("Для отверстия не подтверждён выход на обе габаритные плоскости.")
        candidates = [
            (face, info) for face, info in self.faces
            if info.kind == "cylinder" and info.axis == 2 and info.inward and near(info.radius, radius)
            and near(info.center[0], x) and near(info.center[1], y)
            and near(info.bounds.lower[2], low) and near(info.bounds.upper[2], high)
        ]
        if len(candidates) != 1:
            raise SketchUnavailable("Не найдена единственная цилиндрическая грань отверстия по оси, диаметру и глубине.")
        face, info = candidates[0]
        box = info.bounds
        if not all(near(width, 2 * radius) for width in box.size()[:2]):
            raise SketchUnavailable("Цилиндрическая грань не охватывает полное сечение отверстия.")
        rim = []
        for edge in subshapes(face, TopAbs_EDGE):
            edge_box = Bounds.of(edge).relative_to(self.origin)
            if near(edge_box.lower[2], high) and near(edge_box.upper[2], high):
                rim.extend(curves(edge, lambda p: (p[0] - self.origin[0], p[1] - self.origin[1])))
        outline = closed_outline(tuple(rim))
        walls = self.section(face, 0, y)
        if len(walls) != 2 or not all(
            near(min(p[1] for p in side), low) and near(max(p[1] for p in side), high) for side in walls
        ):
            raise SketchUnavailable("На осевом разрезе не подтверждены обе непрерывные стенки отверстия.")
        return FeatureViews(box, 0, y, self.top, (outline,), self.section(self.solid, 0, y), walls)
