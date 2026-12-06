"""Проекции STEP и геометрическое сопоставление обрабатываемых граней с элементами A2."""

from dataclasses import dataclass, replace
from functools import cached_property
from itertools import pairwise
from math import dist, isclose, pi
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse, BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp_Face
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt, gp_Vec
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID, TopAbs_WIRE
from OCP.TopoDS import TopoDS, TopoDS_Face, TopoDS_Shape

from cncplan.agents.a2_geometry.brep import (
    AXES,
    GEOMETRY_TOLERANCE_MM,
    Bounds,
    Surface,
    near,
    read_solid,
    subshapes,
    surface_info,
    volume,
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
    side: int = 1
    fill: bool = True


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


def outward(face, axis: int) -> float:
    """Компонента ориентированной нормали плоской грани."""
    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(TopoDS.Face_s(face)).Normal(0, 0, point, normal)
    return normal.Coord()[axis]


def exterior(rings: tuple[Curve, ...]) -> Curve:
    """Выбирает единственный внешний контур, проверяя вложенность остальных проводов."""
    if not rings:
        raise SketchUnavailable("В поперечном сечении STEP нет внешнего контура.")
    outer = max(rings, key=lambda ring: abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise(ring))))
    for ring in rings:
        if ring is outer:
            continue
        x, y = ring[0]
        cross = sum(
            x < x1 + (y - y1) * (x2 - x1) / (y2 - y1) for (x1, y1), (x2, y2) in pairwise(outer) if (y1 > y) != (y2 > y)
        )
        if cross % 2 == 0:
            raise SketchUnavailable("В поперечном сечении STEP несколько внешних контуров.")
    return outer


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
            (bounds.lower, bounds.upper, part.lower),
            (bounds.upper, bounds.lower, part.upper),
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
        self.set_bounds()

    def set_bounds(self) -> None:
        """Фиксирует систему координат A2 относительно габарита."""
        absolute = Bounds.of(self.solid)
        self.origin = absolute.lower
        self.part = absolute.relative_to(self.origin)

    @cached_property
    def faces(self) -> tuple[tuple[TopoDS_Shape, Surface], ...]:
        """Описания граней без присвоения номеров, зависящих от их порядка в STEP."""
        return tuple((face, surface_info(face, self.origin)) for face in subshapes(self.solid, TopAbs_FACE))

    @cached_property
    def top(self) -> tuple[Curve, ...]:
        """Видимые контуры при наблюдении с +Z."""
        return self.visible(1)

    @cached_property
    def bottom(self) -> tuple[Curve, ...]:
        """Видимые контуры при наблюдении со стороны базы A."""
        return self.visible(-1)

    def visible(self, side: int) -> tuple[Curve, ...]:
        """Ортогональный вид, ось X направлена вправо на обеих сторонах."""
        algo = HLRBRep_Algo()
        algo.Add(self.solid, 0)
        x, y, z = self.origin
        if side < 0:
            y += self.part.upper[1]
        algo.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, side), gp_Dir(1, 0, 0))))
        algo.Update()
        algo.Hide()
        shape = HLRBRep_HLRToShape(algo).VCompound()
        if shape.IsNull() or not (visible := curves(shape, lambda point: point[:2])):
            raise SketchUnavailable("В STEP отсутствуют видимые контуры при выбранной проекции.")
        return visible

    def plan_point(self, point, side: int) -> Point2D:
        """Положение точки на плане с учётом разворота детали."""
        x, y = point[0] - self.origin[0], point[1] - self.origin[1]
        return x, y if side > 0 else self.part.upper[1] - y

    def section(self, shape, axis: int, cut: float) -> tuple[Curve, ...]:
        """Разрез вертикальной плоскостью с горизонтальной осью X или Y."""
        return self.slice(shape, 1 - axis, cut, (axis, 2))

    def intersect(self, shape, normal: int, cut: float) -> BRepAlgoAPI_Section:
        """Пересекает геометрию координатной плоскостью, сохраняя связь рёбер с гранями."""
        point = list(self.origin)
        point[normal] += cut
        section = BRepAlgoAPI_Section(
            shape,
            gp_Pln(gp_Pnt(*point), gp_Dir(*(float(i == normal) for i in range(3)))),
        )
        if not section.IsDone():
            raise SketchUnavailable("Не удалось построить CAD-разрез выбранного элемента.")
        return section

    def slice(self, shape, normal: int, cut: float, axes: tuple[int, int]) -> tuple[Curve, ...]:
        """Возвращает рёбра CAD-разреза в координатах двух осей."""
        section = self.intersect(shape, normal, cut)
        a, b = axes
        return curves(section.Shape(), lambda p: (p[a] - self.origin[a], p[b] - self.origin[b]))

    def face_outlines(self, face, side: int) -> tuple[Curve, ...]:
        """Внешний и внутренние провода реальной поверхности в плане."""
        return tuple(
            closed_outline(curves(wire, lambda p: self.plan_point(p, side))) for wire in subshapes(face, TopAbs_WIRE)
        )

    def overview(self) -> FeatureViews:
        """Общий вид и характерный разрез без произвольного выделения граней."""
        cut = self.part.upper[1] / 2
        return FeatureViews(self.part, 0, cut, self.top, (), self.section(self.solid, 0, cut), ())

    def face_view(self, side: int) -> FeatureViews:
        """Показывает все реальные участки габаритной плоскости нужного установа."""
        level = self.part.upper[2] if side > 0 else 0
        faces = [
            (face, info)
            for face, info in self.faces
            if info.kind == "plane"
            and info.axis == 2
            and near(info.bounds.lower[2], level)
            and outward(face, 2) * side > 0
        ]
        if not faces:
            raise SketchUnavailable("В STEP не найдена плоскость выбранного установа.")
        outlines = tuple(line for face, _ in faces for line in self.face_outlines(face, side))
        for _, info in sorted(faces, key=lambda pair: pair[1].bounds.size()[1], reverse=True):
            cut = info.bounds.center()["y"]
            machined = tuple(line for face, _ in faces for line in self.section(face, 0, cut))
            if machined:
                return FeatureViews(
                    self.part,
                    0,
                    cut,
                    self.top if side > 0 else self.bottom,
                    outlines,
                    self.section(self.solid, 0, cut),
                    machined,
                    side=side,
                )
        raise SketchUnavailable("Разрез не подтвердил обрабатываемую плоскость.")

    def contour(self) -> FeatureViews:
        """Берёт внешний контур STEP в поперечном сечении тела, исключая внутренние провода."""
        level = self.part.upper[2] / 2
        section = self.intersect(self.solid, 2, level)
        edges = [
            (edge, line)
            for edge in subshapes(section.Shape(), TopAbs_EDGE)
            for line in curves(edge, lambda p: self.plan_point(p, 1))
        ]
        rings = closed_outlines(tuple(line for _, line in edges))
        outer = exterior(rings)
        boundary = set(outer)
        skin = []
        for edge, line in edges:
            face = TopoDS_Face()
            if (
                boundary.issuperset(line)
                and section.HasAncestorFaceOn1(edge, face)
                and not any(face.IsSame(item) for item in skin)
            ):
                skin.append(face)
        view = self.overview()
        marks = tuple(line for face in skin for line in self.section(face, view.axis, view.cut))
        return replace(view, outlines=(outer,), machined=marks, fill=False)

    def side_datum(self, axis: int) -> FeatureViews:
        """Находит плоские участки боковой базы и показывает их проекцию и разрез."""
        faces = [
            (face, info)
            for face, info in self.faces
            if info.kind == "plane"
            and info.axis == axis
            and near(info.bounds.lower[axis], 0)
            and outward(face, axis) < 0
        ]
        for _, info in sorted(faces, key=lambda pair: pair[1].bounds.size()[1 - axis], reverse=True):
            cut = info.bounds.center()[AXES[1 - axis]]
            marks = tuple(line for face, _ in faces for line in self.section(face, axis, cut))
            if marks:
                outline = tuple(line for face, _ in faces for line in curves(face, lambda p: self.plan_point(p, 1)))
                section = self.section(self.solid, axis, cut)
                return FeatureViews(info.bounds, axis, cut, self.top, outline, section, marks, fill=False)
        raise SketchUnavailable("В разрезе не подтверждена боковая база STEP.")

    def marked_edge(self, point: tuple[float, float, float]) -> FeatureViews:
        """Находит единственное ребро STEP в заданной точке кромки из A02."""
        shifted = (value + base for value, base in zip(point, self.origin, strict=True))
        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*shifted)).Vertex()
        found = []
        for edge in subshapes(self.solid, TopAbs_EDGE):
            if any(edge.IsSame(item) for item in found):
                continue
            distance = BRepExtrema_DistShapeShape(vertex, edge)
            if distance.IsDone() and near(distance.Value(), 0):
                found.append(edge)
        if len(found) != 1:
            raise SketchUnavailable("В заданной точке нет единственного ребра STEP.")
        (edge,) = found
        view = self.overview()
        side = -1 if point[2] < self.part.upper[2] / 2 else 1
        marks = curves(edge, lambda p: self.plan_point(p, side))
        if not marks:
            raise SketchUnavailable("Кромка вырождается в точку на выбранном плане.")
        return replace(view, top=self.top if side > 0 else self.bottom, outlines=marks, side=side, fill=False)

    def vertical_walls(self, floor, bounds: Bounds, entry: float) -> list[tuple[TopoDS_Shape, Surface]]:
        """Стенки на наружных рёбрах дна, ограниченные профилем элемента и высотой обработки."""
        edges = tuple(subshapes(BRepTools.OuterWire_s(TopoDS.Face_s(floor)), TopAbs_EDGE))
        walls = []
        low, high = sorted((bounds.lower[2], entry))
        for face, info in self.faces:
            box = info.bounds
            vertical = (info.kind == "plane" and info.axis in (0, 1)) or (
                info.kind == "cylinder" and info.axis == 2 and info.inward
            )
            if not (vertical and near(box.lower[2], low) and near(box.upper[2], high)):
                continue
            if any(
                box.lower[i] < bounds.lower[i] - GEOMETRY_TOLERANCE_MM
                or box.upper[i] > bounds.upper[i] + GEOMETRY_TOLERANCE_MM
                for i in (0, 1)
            ):
                continue
            if any(edge.IsSame(base) for edge in subshapes(face, TopAbs_EDGE) for base in edges):
                walls.append((face, info))
        wall_edges = [edge for face, _ in walls for edge in subshapes(face, TopAbs_EDGE)]
        for edge in edges:
            box = Bounds.of(edge).relative_to(self.origin)
            open_side = any(
                near(box.lower[i], side) and near(box.upper[i], side)
                for i in (0, 1)
                for side in (self.part.lower[i], self.part.upper[i])
            )
            adjacent = sum(edge.IsSame(wall_edge) for wall_edge in wall_edges)
            if not open_side and adjacent != 1:
                raise SketchUnavailable("Ребро дна не имеет однозначной примыкающей стенки обработки.")
        return walls

    def flat(self, feature: Feature) -> FeatureViews:
        """Сопоставляет карман или уступ с одним действительным дном и его стенками."""
        side = -1 if feature.kind == "bottom_step" else 1
        if feature.access_dirs != ["+Z" if side > 0 else "-Z"] or not {"x", "y", "z"} <= feature.position.keys():
            raise SketchUnavailable("Для плоского элемента не подтверждена сторона доступа по Z.")
        dimensions = {"width_x", "length_y", "depth"}
        if feature.kind in {"step", "bottom_step"}:
            dimensions.add("width")
        if not dimensions <= feature.dims.keys():
            raise SketchUnavailable("В результате A2 отсутствуют размеры профиля.")
        floor_height = feature.position["z"]
        entry = floor_height + side * feature.dims["depth"]
        if not near(entry, self.part.upper[2] if side > 0 else 0):
            raise SketchUnavailable("Глубина элемента не отсчитывается от входной плоскости STEP.")
        candidates = []
        for face, info in self.faces:
            box = info.bounds
            if not (
                info.kind == "plane"
                and info.axis == 2
                and near(box.lower[2], floor_height)
                and outward(face, 2) * side > 0
                and near(box.size()[0], feature.dims["width_x"])
                and near(box.size()[1], feature.dims["length_y"])
            ):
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
        walls = self.vertical_walls(floor, box, entry)
        wall_views = [view for face, _ in walls if (view := self.section(face, axis, cut))]
        floor_view = self.section(floor, axis, cut)
        expected = 2 if feature.kind == "pocket" else 1
        if not floor_view or len(wall_views) != expected:
            raise SketchUnavailable("Разрез не подтвердил дно и ожидаемое количество стенок профиля.")
        if radius := feature.dims.get("corner_radius"):
            rounded = [info.radius for _, info in walls if info.kind == "cylinder"]
            if not rounded or not all(near(value, radius) for value in rounded):
                raise SketchUnavailable("На стенках STEP не удалось подтвердить радиус скругления.")
        return FeatureViews(
            box,
            axis,
            cut,
            self.top if side > 0 else self.bottom,
            self.face_outlines(floor, side),
            self.section(self.solid, axis, cut),
            (*floor_view, *(edge for view in wall_views for edge in view)),
            wall_at,
            side,
        )

    def bore(self, feature: Feature, preliminary: float | None = None) -> FeatureViews:
        """Показывает действительные стенки отверстия или воспроизводит подготовительный диаметр."""
        if (
            set(feature.access_dirs) != {"+Z", "-Z"}
            or not {"x", "y", "z"} <= feature.position.keys()
            or not {"dia", "depth"} <= feature.dims.keys()
        ):
            raise SketchUnavailable("В A2 не подтверждено прямое сквозное отверстие по оси Z.")
        x, y, low = (feature.position[key] for key in AXES)
        high, radius = low + feature.dims["depth"], feature.dims["dia"] / 2
        if not near(low, 0) or not near(high, self.part.upper[2]):
            raise SketchUnavailable("Для отверстия не подтверждён выход на обе габаритные плоскости.")
        face, box = self.cylindrical_face(x, y, radius, high, side=1)
        if not near(box.lower[2], low):
            coaxial_lower = any(
                info.kind == "cylinder"
                and info.axis == 2
                and info.inward
                and info.radius > radius
                and near(info.center[0], x)
                and near(info.center[1], y)
                and near(info.bounds.lower[2], low)
                and near(info.bounds.upper[2], box.lower[2])
                for _, info in self.faces
            )
            if not coaxial_lower:
                raise SketchUnavailable("Не подтверждён выход цилиндра в соосную нижнюю ступень.")
        if preliminary is not None:
            view = self.preliminary_shape(x, y, box, radius, preliminary / 2)
            altered = feature.model_copy(update={"dims": feature.dims | {"dia": preliminary}})
            return view.bore(altered)
        return self.round_view(face, box, y, side=1)

    def cylindrical_face(self, x, y, radius, entry, side: int) -> tuple[TopoDS_Shape, Bounds]:
        """Проверяет центр, вход и полный габарит реальной цилиндрической грани."""
        boundary = 1 if side > 0 else 0
        candidates = [
            (face, info.bounds)
            for face, info in self.faces
            if info.kind == "cylinder"
            and info.axis == 2
            and info.inward
            and near(info.radius, radius)
            and near(info.center[0], x)
            and near(info.center[1], y)
            and near((info.bounds.lower, info.bounds.upper)[boundary][2], entry)
            and all(near(width, 2 * radius) for width in info.bounds.size()[:2])
        ]
        if len(candidates) != 1:
            raise SketchUnavailable("Не найдена единственная полноценная цилиндрическая грань по оси и диаметру.")
        return candidates[0]

    def round_view(self, face, box: Bounds, y: float, side: int, shoulder=()) -> FeatureViews:
        """Строит контур входа и подтверждает обе стенки на осевом разрезе."""
        low, high = box.lower[2], box.upper[2]
        entry = high if side > 0 else low
        rim = []
        for edge in subshapes(face, TopAbs_EDGE):
            edge_box = Bounds.of(edge).relative_to(self.origin)
            if near(edge_box.lower[2], entry) and near(edge_box.upper[2], entry):
                rim.extend(curves(edge, lambda p: self.plan_point(p, side)))
        outline = closed_outline(tuple(rim))
        walls = self.section(face, 0, y)
        if len(walls) != 2 or not all(
            near(min(p[1] for p in line), low) and near(max(p[1] for p in line), high) for line in walls
        ):
            raise SketchUnavailable("На осевом разрезе не подтверждены обе непрерывные стенки отверстия.")
        return FeatureViews(
            box,
            0,
            y,
            self.top if side > 0 else self.bottom,
            (outline,),
            self.section(self.solid, 0, y),
            (*walls, *shoulder),
            side=side,
        )

    def counterbore(self, feature: Feature) -> FeatureViews:
        """Показывает цилиндр и кольцевую площадку ступени, открытой со стороны базы A."""
        if (
            feature.access_dirs != ["-Z"]
            or not {"x", "y", "z"} <= feature.position.keys()
            or not {"dia", "depth"} <= feature.dims.keys()
            or not near(feature.position["z"], 0)
        ):
            raise SketchUnavailable("В A2 не подтверждён вход цековки со стороны базы A.")
        x, y = feature.position["x"], feature.position["y"]
        radius = feature.dims["dia"] / 2
        face, box = self.cylindrical_face(x, y, radius, 0, side=-1)
        high = box.upper[2]
        if not near(high, feature.dims["depth"]):
            raise SketchUnavailable("Глубина нижней ступени расходится с длиной цилиндрической грани STEP.")
        edges = tuple(subshapes(face, TopAbs_EDGE))
        shoulders = [
            shoulder
            for shoulder, info in self.faces
            if info.kind == "plane"
            and info.axis == 2
            and near(info.bounds.lower[2], high)
            and outward(shoulder, 2) < 0
            and all(near(a, b) for a, b in zip(info.bounds.lower[:2], box.lower[:2], strict=True))
            and all(near(a, b) for a, b in zip(info.bounds.upper[:2], box.upper[:2], strict=True))
            and any(edge.IsSame(rim) for edge in subshapes(shoulder, TopAbs_EDGE) for rim in edges)
        ]
        if len(shoulders) != 1 or not (shoulder_lines := self.section(shoulders[0], 0, y)):
            raise SketchUnavailable("Не подтверждена кольцевая площадка нижней ступени.")
        view = self.round_view(face, box, y, -1, shoulder_lines)
        return replace(view, outlines=self.face_outlines(shoulders[0], -1))

    def preliminary_shape(self, x, y, box: Bounds, finished: float, preliminary: float) -> "StepViews":
        """Восстанавливает припуск в проверенном цилиндре из STEP и диаметра сверла."""
        if not 0 < preliminary < finished:
            raise SketchUnavailable("Диаметр подготовительного сверла не оставляет припуска.")
        length = box.size()[2]
        axis = gp_Ax2(gp_Pnt(self.origin[0] + x, self.origin[1] + y, self.origin[2] + box.lower[2]), gp_Dir(0, 0, 1))
        finished_void = BRepPrimAPI_MakeCylinder(axis, finished, length).Shape()
        drilled_void = BRepPrimAPI_MakeCylinder(axis, preliminary, length).Shape()
        stock = BRepAlgoAPI_Cut(finished_void, drilled_void)
        if not stock.IsDone():
            raise SketchUnavailable("Не удалось построить припуск под развёртывание.")
        result = BRepAlgoAPI_Fuse(self.solid, stock.Shape())
        solids = list(subshapes(result.Shape(), TopAbs_SOLID)) if result.IsDone() else []
        expected = pi * (finished**2 - preliminary**2) * length
        if len(solids) != 1 or not isclose(volume(solids[0]) - volume(self.solid), expected, rel_tol=1e-5):
            raise SketchUnavailable("Промежуточный цилиндр не удалось достоверно восстановить из STEP.")
        view = StepViews.__new__(StepViews)
        view.solid = solids[0]
        view.set_bounds()
        return view
