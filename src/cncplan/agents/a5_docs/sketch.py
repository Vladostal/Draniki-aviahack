"""Карта эскизов для чистового отверстия: вид из STEP и пределы годности из A02."""

import os
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from reportlab import rl_config
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from cncplan.agents.a2_geometry.brep import Bounds, read_solid, subshapes
from cncplan.agents.a4_process.inspection import criterion

FONT = "CNCPlanSketch"
INK = HexColor("#142d42")
ACCENT = HexColor("#08746a")
MUTED = HexColor("#47596b")


def font_candidates() -> list[Path]:
    """Пути к кириллическим шрифтам по порядку: переменная окружения, затем папки Linux, Windows и macOS.

    В rl_config.TTFSearchPath нет `/System/Library/Fonts/Supplemental`, где macOS хранит Arial,
    а Windows может стоять не на диске C:, поэтому эти папки добавлены явно.
    """
    override = os.environ.get("CNCPLAN_SKETCH_FONT")
    folders = [
        *rl_config.TTFSearchPath,
        "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/truetype/liberation",
        str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"),
        "/System/Library/Fonts/Supplemental", "/Library/Fonts",
    ]
    names = ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "arial.ttf", "Arial.ttf")
    found = [Path(override)] if override else []
    found += [Path(folder).expanduser() / name for folder in folders for name in names]
    return found


def register_font() -> None:
    """Встраивает установленный кириллический шрифт, доступный при печати офлайн."""
    if FONT in pdfmetrics.getRegisteredFontNames():
        return
    for path in font_candidates():
        if path.is_file():
            pdfmetrics.registerFont(TTFont(FONT, str(path)))
            return
    raise ValueError("Для карты эскизов нужен DejaVu Sans, Liberation Sans или Arial "
                     "(или путь к TTF в переменной CNCPLAN_SKETCH_FONT).")


def visible_edges(shape):
    """Возвращает только видимые рёбра в проекции со стороны +Z."""
    algorithm = HLRBRep_Algo()
    algorithm.Add(shape)
    algorithm.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0))))
    algorithm.Update()
    algorithm.Hide()
    projection = HLRBRep_HLRToShape(algorithm)
    for compound in (projection.VCompound(), projection.OutLineVCompound()):
        if compound.IsNull():
            continue
        for edge in subshapes(compound, TopAbs_EDGE):
            curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
            samples = GCPnts_QuasiUniformDeflection(curve, 0.06)
            if samples.IsDone() and samples.NbPoints() >= 2:
                yield [(point.X(), point.Y()) for point in
                       (samples.Value(i) for i in range(1, samples.NbPoints() + 1))]


def find_target(d):
    """Выбирает связанное с ОК требование диаметра с полным допуском и геометрией отверстия."""
    if d.geometry is None:
        return None
    features = {feature.fid: feature for feature in d.geometry.features}
    for op in d.route.ops:
        if op.op_code != "OP60" or op.status == "blocked":
            continue
        for link in d.geometry.links:
            if link.fid not in op.features:
                continue
            feature = features[link.fid]
            if (feature.kind != "through_hole" or "+Z" not in feature.access_dirs
                    or not {"x", "y"} <= feature.position.keys() or feature.dims.get("dia", 0) <= 0):
                continue
            for requirement in link.requirement_ids:
                row = d.kit.requirements[requirement]
                if row["parameter"].casefold() == "диаметр":
                    text, lower, upper, _ = criterion(row)
                    if lower is not None and upper is not None and lower <= upper:
                        return op, feature, link.element_id, requirement, text
    return None


def write(d, out: Path) -> tuple[str, Path] | None:
    """Строит лист из STEP и связывает его с номером операции и допуском A02."""
    target = find_target(d)
    if target is None:
        return None
    op, feature, element, requirement, limit = target
    register_font()
    solid, _ = read_solid(d.kit.path("step"))
    bounds = Bounds.of(solid)
    lines = list(visible_edges(solid))
    if not lines:
        raise ValueError("Из STEP не получены видимые рёбра для карты эскизов.")
    width, height = landscape(A4)
    x_size, y_size, _ = bounds.size()
    scale = min(448 / x_size, 350 / y_size)
    left = 44 + (448 - x_size * scale) / 2
    bottom = 106 + (350 - y_size * scale) / 2
    path = out / f"KE-{op.seq}_{op.op_code}.pdf"
    page = Canvas(str(path), pagesize=(width, height), invariant=1)
    page.setTitle(f"Карта эскизов {d.kit.order.part_id} {op.seq} {op.op_code}")
    page.setFillColor(INK)
    page.setFont(FONT, 24)
    page.drawString(44, height - 61, "Карта эскизов")
    page.setFont(FONT, 12)
    page.drawString(44, height - 86, f"{d.kit.order.part_id}   /   Операция {op.seq} {op.op_code}")
    page.setStrokeColor(INK)
    page.setLineWidth(0.85)
    for points in lines:
        edge = page.beginPath()
        for index, (x, y) in enumerate(points):
            xy = (left + (x - bounds.lower[0]) * scale, bottom + (y - bounds.lower[1]) * scale)
            edge.moveTo(*xy) if index == 0 else edge.lineTo(*xy)
        page.drawPath(edge)
    x = left + feature.position["x"] * scale
    y = bottom + feature.position["y"] * scale
    radius = feature.dims["dia"] * scale / 2
    page.setStrokeColor(ACCENT)
    page.setLineWidth(2.5)
    page.circle(x, y, radius)
    page.setLineWidth(1)
    page.line(x + radius, y, 526, y)
    page.setFont(FONT, 11)
    page.setFillColor(MUTED)
    page.drawString(44, 75, "Ортогональный вид со стороны +Z, скрытые рёбра убраны")
    page.drawString(44, 51, f"STEP {d.kit.path('step').name}  /  SHA-256 {d.geometry.step_sha256[:16]}")
    page.setFillColor(ACCENT)
    page.setFont(FONT, 14)
    page.drawString(542, 432, f"Поверхность {element}")
    page.setFillColor(INK)
    page.setFont(FONT, 19)
    page.drawString(542, 393, f"Ø {limit}")
    page.setFont(FONT, 11)
    page.drawString(542, 374, f"Диаметр и пределы   /   A02 {requirement}")
    notes = (
        "Цветом выделен контур цилиндрической поверхности в проекции.",
        "Размер на эскизе указан по A02. Геометрия проекции получена из STEP.",
        "Контроль и средство измерения указаны в ОК ТК.",
    )
    at = 342
    for note in notes:
        for line in simpleSplit(note, FONT, 11, 250):
            page.drawString(542, at, line)
            at -= 17
        at -= 9
    page.showPage()
    page.save()
    return op.seq, path
