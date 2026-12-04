"""Измеряет полости и уступы по геометрии одного тела STEP."""

from collections.abc import Iterator
from dataclasses import dataclass
from math import isclose, pi, prod
from pathlib import Path

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.gp import gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE, TopAbs_ShapeEnum, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape

GEOMETRY_TOLERANCE_MM = 1e-5
AXES = ("x", "y", "z")
Point = tuple[float, float, float]


def near(left: float, right: float) -> bool:
    return abs(left - right) <= GEOMETRY_TOLERANCE_MM


@dataclass(frozen=True)
class Bounds:
    lower: Point
    upper: Point

    @classmethod
    def of(cls, shape: TopoDS_Shape) -> "Bounds":
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        x0, y0, z0, x1, y1, z1 = box.Get()
        return cls((x0, y0, z0), (x1, y1, z1))

    def size(self) -> Point:
        x, y, z = (high - low for low, high in zip(self.lower, self.upper))
        return x, y, z

    def relative_to(self, origin: Point) -> "Bounds":
        x0, y0, z0 = (a - b for a, b in zip(self.lower, origin))
        x1, y1, z1 = (a - b for a, b in zip(self.upper, origin))
        return Bounds((x0, y0, z0), (x1, y1, z1))


@dataclass(frozen=True)
class Surface:
    kind: str
    bounds: Bounds
    axis: int | None
    center: Point | None = None
    radius: float | None = None


@dataclass(frozen=True)
class Element:
    kind: str
    dims: dict[str, float]
    position: dict[str, float]
    access_dirs: tuple[str, ...]
    bounds: Bounds


def subshapes(shape: TopoDS_Shape, kind: TopAbs_ShapeEnum) -> Iterator[TopoDS_Shape]:
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


def read_solid(path: Path) -> TopoDS_Shape:
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError(f"A2: не удалось прочитать STEP {path.name}")
    reader.SetSystemLengthUnit(1.0)
    if reader.TransferRoots() == 0:
        raise ValueError(f"A2: в {path.name} нет геометрии для импорта")
    solids = list(subshapes(reader.OneShape(), TopAbs_SOLID))
    if len(solids) != 1 or not BRepCheck_Analyzer(solids[0]).IsValid():
        raise ValueError(f"A2: в {path.name} ожидалось одно корректное твёрдое тело")
    return solids[0]


def volume(shape: TopoDS_Shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def principal_axis(direction: Point) -> int | None:
    return next(
        (
            i
            for i in range(3)
            if all(near(abs(value), float(j == i)) for j, value in enumerate(direction))
        ),
        None,
    )


def surface_info(shape: TopoDS_Shape, origin: Point) -> Surface:
    face = TopoDS.Face_s(shape)
    surface = BRepAdaptor_Surface(face)
    bounds = Bounds.of(face).relative_to(origin)
    kind = surface.GetType()
    if kind == GeomAbs_Plane:
        axis = principal_axis(surface.Plane().Axis().Direction().Coord())
        return Surface("plane", bounds, axis)
    if kind == GeomAbs_Cylinder:
        cylinder = surface.Cylinder()
        axis = principal_axis(cylinder.Axis().Direction().Coord())
        x, y, z = cylinder.Location().Coord()
        center = (x - origin[0], y - origin[1], z - origin[2])
        return Surface("cylinder", bounds, axis, center, cylinder.Radius())
    return Surface("other", bounds, None)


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


def round_elements(
    bounds: Bounds,
    surfaces: list[Surface],
    access: tuple[str, ...],
    void_volume: float,
) -> list[Element]:
    """Распознаёт цилиндрическое отверстие и соосную цилиндрическую ступень."""
    if not access or any(direction[-1] != "Z" for direction in access):
        return []
    cylinders = [
        face for face in surfaces if face.kind == "cylinder" and face.axis == 2
    ]
    if not cylinders or any(
        face.axis != 2 or face.kind not in {"plane", "cylinder"} for face in surfaces
    ):
        return []
    x, y, _ = cylinders[0].center
    if any(
        not near(face.center[0], x) or not near(face.center[1], y) for face in cylinders
    ):
        return []

    # Шов STEP может делить одну цилиндрическую стенку на несколько граней.
    bands: list[tuple[float, float, float]] = []
    for face in sorted(cylinders, key=lambda face: face.radius):
        low, high = face.bounds.lower[2], face.bounds.upper[2]
        if bands and near(bands[-1][0], face.radius):
            radius, previous_low, previous_high = bands.pop()
            bands.append((radius, min(low, previous_low), max(high, previous_high)))
        else:
            bands.append((face.radius, low, high))
    if len(bands) > 2:
        return []
    by_height = sorted(bands, key=lambda band: band[1])
    if not near(by_height[0][1], bounds.lower[2]) or not near(
        by_height[-1][2], bounds.upper[2]
    ):
        return []
    if len(bands) == 2 and not near(by_height[0][2], by_height[1][1]):
        return []
    expected_volume = sum(pi * radius**2 * (high - low) for radius, low, high in bands)
    if not isclose(void_volume, expected_volume, rel_tol=1e-6):
        return []

    radius, low, high = bands[0]
    through = "+Z" in access and "-Z" in access
    position = {"x": x, "y": y, "z": low}
    if len(bands) == 1:
        kind = "through_hole" if through else "blind_hole"
        return [
            Element(
                kind, {"dia": 2 * radius, "depth": high - low}, position, access, bounds
            )
        ]

    outer_radius, outer_low, outer_high = bands[1]
    side = "+Z" if near(outer_high, bounds.upper[2]) else "-Z"
    if side not in access:
        return []
    counterbore_bounds = Bounds(
        (x - outer_radius, y - outer_radius, outer_low),
        (x + outer_radius, y + outer_radius, outer_high),
    )
    result = [
        Element(
            "counterbore",
            {"dia": 2 * outer_radius, "depth": outer_high - outer_low},
            {"x": x, "y": y, "z": outer_low},
            (side,),
            counterbore_bounds,
        )
    ]
    if through:
        z0, z1 = bounds.lower[2], bounds.upper[2]
        through_bounds = Bounds(
            (x - radius, y - radius, z0), (x + radius, y + radius, z1)
        )
        result.append(
            Element(
                "through_hole",
                {"dia": 2 * radius, "depth": z1 - z0},
                {"x": x, "y": y, "z": z0},
                access,
                through_bounds,
            )
        )
    return result


def flat_element(
    bounds: Bounds, surfaces: list[Surface], access: tuple[str, ...]
) -> Element | None:
    """Распознаёт полость с плоским дном и вертикальными стенками."""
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
            or (face.kind == "cylinder" and face.axis == 2)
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
    position = {
        axis: (lo + hi) / 2 for axis, lo, hi in zip(AXES, bounds.lower, bounds.upper)
    }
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


def extract_geometry(path: Path) -> tuple[Bounds, float, list[Element]]:
    shape = read_solid(path)
    part = Bounds.of(shape)
    part_volume = volume(shape)
    if part_volume <= 0 or min(part.size()) <= GEOMETRY_TOLERANCE_MM:
        raise ValueError(f"A2: вырожденное тело STEP {path.name}")
    box = BRepPrimAPI_MakeBox(gp_Pnt(*part.lower), gp_Pnt(*part.upper)).Shape()
    cut = BRepAlgoAPI_Cut(box, shape)
    if not cut.IsDone():
        raise ValueError(f"A2: не удалось выделить полости STEP {path.name}")

    elements = []
    voids = [(void, volume(void)) for void in subshapes(cut.Shape(), TopAbs_SOLID)]
    if not isclose(
        part_volume + sum(size for _, size in voids), prod(part.size()), rel_tol=1e-6
    ):
        raise ValueError(
            f"A2: объёмы детали и полостей не согласуются с габаритами STEP {path.name}"
        )
    for void, void_volume in voids:
        bounds = Bounds.of(void).relative_to(part.lower)
        surfaces = [
            surface_info(face, part.lower) for face in subshapes(void, TopAbs_FACE)
        ]
        access = openings(surfaces, part.size())
        if round_features := round_elements(bounds, surfaces, access, void_volume):
            elements.extend(round_features)
        elif flat_feature := flat_element(bounds, surfaces, access):
            elements.append(flat_feature)
        else:
            center = {
                axis: (lo + hi) / 2
                for axis, lo, hi in zip(AXES, bounds.lower, bounds.upper)
            }
            dims = dict(zip(("width_x", "length_y", "depth"), bounds.size()))
            elements.append(Element("unknown", dims, center, access, bounds))
    elements.sort(
        key=lambda element: (element.kind, element.bounds.lower, element.bounds.upper)
    )
    return part, part_volume, elements
