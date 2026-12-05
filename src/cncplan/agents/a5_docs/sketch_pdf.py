"""Векторная карта эскизов A07_01: масштабные виды, размеры, базы и реквизиты ОК."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from textwrap import wrap

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from cncplan.agents.a2_geometry.brep import near

from .content import DocInput
from .sketch import Sketch, SketchPage, font_candidates
from .sketch_geometry import Curve, SketchUnavailable, closed_outlines

INK = HexColor("#192932")
RULE = HexColor("#73838C")
ACCENT = HexColor("#076672")
FILL = HexColor("#DCF0F1")
HATCH = HexColor("#BDC9CE")


def register_fonts() -> None:
    """Встраивает выбранный кириллический шрифт и переносимый полужирный шрифт."""
    if {"KE-Regular", "KE-Bold"} <= set(pdfmetrics.getRegisteredFontNames()):
        return
    regular = next((path for path in font_candidates() if path.is_file()), None)
    if regular is None:
        raise SketchUnavailable("Кириллический шрифт для карты эскизов не найден.")
    bold = Path(__file__).with_name("fonts") / "LiberationSans-Bold.ttf"
    pdfmetrics.registerFont(TTFont("KE-Regular", str(regular)))
    pdfmetrics.registerFont(TTFont("KE-Bold", str(bold if bold.is_file() else regular)))


@dataclass(frozen=True)
class Viewport:
    """Положение начала и единый масштаб проекции в миллиметрах страницы."""

    x: float
    y: float
    scale: float

    def point(self, x, y):
        return self.x + x * self.scale, self.y + y * self.scale

    def project(self, line: Curve) -> Curve:
        return tuple(self.point(*point) for point in line)


class Sheet:
    """Графические примитивы в мм для масштабного листа A4."""

    def __init__(self, canvas: Canvas):
        self.c = canvas

    def text(self, x, y, label, size=9, *, bold=False, align="left"):
        font = "KE-Bold" if bold else "KE-Regular"
        self.c.setFont(font, size / mm)
        self.c.setFillColor(INK)
        draw = {"left": self.c.drawString, "center": self.c.drawCentredString, "right": self.c.drawRightString}
        draw[align](x, y, label)

    def multiline(self, x, y, label, columns=150, size=9, count=3):
        lines = wrap(label, columns, break_long_words=False, break_on_hyphens=False)
        if len(lines) > count:
            raise SketchUnavailable("Реквизиты операции не помещаются на листе КЭ в читаемом кегле.")
        for i, line in enumerate(lines):
            self.text(x, y - 4 * i, line, size)

    def line(self, x1, y1, x2, y2, color=INK, width=0.25, dash=()):
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.setDash(list(dash))
        self.c.line(x1, y1, x2, y2)
        self.c.setDash()

    def path(self, lines, *, closed=False):
        path = self.c.beginPath()
        for start, *points in lines:
            path.moveTo(*start)
            for point in points:
                path.lineTo(*point)
            if closed:
                path.close()
        return path

    def paths(self, lines, color=INK, width=0.25, *, fill=False):
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.setFillColor(FILL)
        path = self.path(lines, closed=fill)
        self.c.drawPath(path, stroke=1, fill=int(fill), fillMode=0)

    def hatch(self, lines: tuple[Curve, ...], viewport: Viewport, width: float, height: float):
        """Обрезает штриховку по замкнутым контурам материала на разрезе."""
        rings = [viewport.project(ring) for ring in closed_outlines(lines)]
        if not rings:
            raise SketchUnavailable("В разрезе STEP нет замкнутого контура материала.")
        self.c.saveState()
        self.c.clipPath(self.path(rings, closed=True), stroke=0, fill=0, fillMode=0)
        x, y = viewport.x, viewport.y
        h = height * viewport.scale
        for offset in range(-int(h) - 3, int(width * viewport.scale) + 1, 3):
            self.line(x + offset, y, x + offset + h, y + h, HATCH, 0.13)
        self.c.restoreState()

    def arrow(self, x, y, dx, dy):
        bx, by = x + dx * 1.8, y + dy * 1.8
        self.c.setFillColor(RULE)
        path = self.c.beginPath()
        path.moveTo(x, y)
        path.lineTo(bx - dy * 0.53, by + dx * 0.53)
        path.lineTo(bx + dy * 0.53, by - dx * 0.53)
        path.close()
        self.c.drawPath(path, stroke=0, fill=1)

    def horizontal(self, x1, x2, y, from1, from2, label):
        for x, origin in ((x1, from1), (x2, from2)):
            self.line(x, origin, x, y + (1.3 if y > origin else -1.3), RULE, 0.16)
        inward = 1 if x2 - x1 >= 7 else -1
        self.line(x1 if inward > 0 else x1 - 4, y, x2 if inward > 0 else x2 + 4, y, RULE, 0.16)
        self.arrow(x1, y, inward, 0)
        self.arrow(x2, y, -inward, 0)
        center = (x1 + x2) / 2
        width = pdfmetrics.stringWidth(label, "KE-Bold", 9 / mm)
        self.c.setFillColor(white)
        self.c.rect(center - width / 2 - 0.4, y + 0.5, width + 0.8, 3.7, stroke=0, fill=1)
        self.text(center, y + 1.1, label, bold=True, align="center")

    def vertical(self, y1, y2, x, from1, from2, label, *, rotated=False):
        for y, origin in ((y1, from1), (y2, from2)):
            self.line(origin, y, x + (1.3 if x > origin else -1.3), y, RULE, 0.16)
        inward = 1 if y2 - y1 >= 7 else -1
        self.line(x, y1 if inward > 0 else y1 - 4, x, y2 if inward > 0 else y2 + 4, RULE, 0.16)
        self.arrow(x, y1, 0, inward)
        self.arrow(x, y2, 0, -inward)
        if rotated:
            self.c.saveState()
            self.c.translate(x + 2.9, (y1 + y2) / 2)
            self.c.rotate(90)
            self.text(0, 0, label, bold=True, align="center")
            self.c.restoreState()
        else:
            self.text(x + 2.5, (y1 + y2) / 2, label, bold=True)

    def datum(self, x, y, dx, dy, letter):
        self.line(x, y, x + dx, y + dy, RULE)
        length = abs(dx) + abs(dy)
        self.arrow(x, y, dx / length, dy / length)
        bx, by = x + dx, y + dy
        self.c.setStrokeColor(RULE)
        self.c.rect(bx - 2.5, by - 2.5, 5, 5, stroke=1, fill=0)
        self.text(bx, by - 1.05, letter, 8, bold=True, align="center")


def scale_of(part) -> float:
    """Выбирает стандартный масштаб уменьшения под поле двух видов A4."""
    width, length, height = part
    for divisor in (1, 2, 2.5, 4, 5, 10, 15, 20, 25, 40, 50, 75, 100):
        if max(width, length) / divisor <= 128 and length / divisor <= 74 and height / divisor <= 21:
            return divisor
    raise SketchUnavailable("Деталь не помещается на поле эскиза в доступных масштабах.")


def base_point(lines, axis: int, fraction: float) -> float:
    """Выбирает место выноски на реальном ребре соответствующей базы."""
    intervals = [(min(first[1 - axis], last[1 - axis]), max(first[1 - axis], last[1 - axis]))
                 for first, last in ((line[0], line[-1]) for line in lines)
                 if all(near(point[axis], 0) for point in (first, last))]
    if not intervals or all(near(low, high) for low, high in intervals):
        raise SketchUnavailable("На выбранном виде не подтверждено ребро для обозначения базы.")
    low, high = max(intervals, key=lambda limits: (limits[1] - limits[0], limits[0]))
    return low + (high - low) * fraction


def draw_geometry(sheet: Sheet, sketch: Sketch, page: SketchPage, divisor: float):
    """Рисует вид +Z с разметкой плоскости рассечения и профиль с выделенными гранями."""
    view = page.views
    size = sketch.views.part.size()
    scale = 1 / divisor
    top = Viewport(40, 87, scale)
    sec = Viewport(40, 48, scale)
    right, upper = top.point(*size[:2])
    sheet.text(12, 176, "Вид сверху (+Z)", 11, bold=True)
    sheet.paths([top.project(edge) for edge in view.outlines], ACCENT, 0.52, fill=True)
    # Видимые рёбра сохраняются поверх заливки, в том числе отверстие в дне кармана.
    sheet.paths([top.project(edge) for edge in view.top], INK, 0.18)
    sheet.paths([top.project(edge) for edge in view.outlines], ACCENT, 0.50)
    if view.axis == 0:
        cut = top.point(0, view.cut)[1]
        sheet.line(top.x - 4, cut, right + 4, cut, RULE, 0.18, (3, 1, 0.6, 1))
        sheet.arrow(top.x - 4, cut, 0, -1)
        sheet.arrow(right + 4, cut, 0, -1)
        sheet.text(top.x - 6, cut + 3, "I", 8)
        sheet.text(right + 3, cut + 3, "I", 8)
    else:
        cut = top.point(view.cut, 0)[0]
        sheet.line(cut, top.y - 4, cut, upper + 4, RULE, 0.18, (3, 1, 0.6, 1))
        sheet.arrow(cut, top.y - 4, 1, 0)
        sheet.arrow(cut, upper + 4, 1, 0)
        sheet.text(cut + 2, top.y - 5, "I", 8)
        sheet.text(cut + 2, upper + 2, "I", 8)
    sheet.datum(*top.point(0, base_point(view.top, 0, 0.75)), -9, 0, "B")
    sheet.datum(*top.point(base_point(view.top, 1, 0.80), 0), 0, -4, "C")
    sheet.text(12, 76, f"Разрез I–I ({'XY'[view.axis]}–Z)", 11, bold=True)
    sheet.hatch(view.section, sec, size[view.axis], size[2])
    sheet.paths([sec.project(edge) for edge in view.section])
    sheet.paths([sec.project(edge) for edge in view.machined], ACCENT, 0.74)
    sheet.datum(*sec.point(base_point(view.section, 1, 0.5), 0), 0, -5, "A")

    dim = {key: item.value for key, item in page.dimensions.items()}
    xmin, ymin = top.point(*view.bounds.lower[:2])
    xmax, ymax = top.point(*view.bounds.upper[:2])
    level = view.bounds.lower[2]
    depth_right, floor = sec.point(view.bounds.upper[view.axis], level)
    section_right, section_top = sec.point(size[view.axis], size[2])
    if "depth" in dim:
        entry = view.wall_at if view.wall_at is not None else view.bounds.upper[view.axis]
        top_reference, _ = sec.point(entry, level)
        sheet.vertical(floor, section_top, section_right + 7, depth_right, top_reference, dim["depth"])
    if "width" in dim:
        left, _ = sec.point(view.bounds.lower[view.axis], level)
        sheet.horizontal(left, depth_right, section_top + 6, floor, floor, dim["width"])
        return

    center_x, center_y = (0.5 * (xmin + xmax), 0.5 * (ymin + ymax))
    sheet.line(center_x, center_y - 2.5, center_x, center_y + 2.5, RULE, 0.18)
    sheet.line(center_x - 2.5, center_y, center_x + 2.5, center_y, RULE, 0.18)
    sheet.horizontal(top.x, center_x, upper + 12, upper, center_y, dim["x"])
    sheet.vertical(top.y, center_y, top.x - 18, top.x, center_x, dim["y"], rotated=True)
    if "dia" in dim:
        left, _ = sec.point(view.bounds.lower[0], level)
        axis = (left + depth_right) / 2
        sheet.line(axis, sec.y - 2, axis, section_top + 3, RULE, 0.16, (2.5, 0.7, 0.5, 0.7))
        sheet.horizontal(left, depth_right, section_top + 7, section_top, section_top, f"Ø{dim['dia']}")
    else:
        sheet.horizontal(xmin, xmax, upper + 5, ymax, ymax, dim["width_x"])
        sheet.vertical(ymin, ymax, right + 7, xmax, xmax, dim["length_y"], rotated=True)
    if "corner_radius" in dim:
        x, y = min(
            (point for edge in view.outlines for point in edge),
            key=lambda point: point[0] + point[1],
        )
        x, y = top.point(x, y)
        sheet.line(x, y, x - 5, top.y - 3, RULE, 0.16)
        sheet.text(x - 6, top.y - 4, f"R{dim['corner_radius']}", 8, align="right")


def write(d: DocInput, sketch: Sketch, out: Path) -> Path:
    """Формирует PDF в памяти и публикует его только после проверки всех листов."""
    register_fonts()
    part = d.kit.order.part_id
    card = sketch.card
    divisor = scale_of(sketch.views.part.size())
    number = f"{divisor:g}".replace(".", ",")
    filename = f"KE-{card.seq}_{card.op_code}.pdf"
    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=landscape(A4), invariant=1, pageCompression=1)
    canvas.setTitle(f"Карта эскизов {part} • {card.seq} {card.op_code}")
    sheet = Sheet(canvas)
    for index, page in enumerate(sketch.pages, 1):
        canvas.scale(mm, mm)
        sheet.text(12, 196, "Карта эскизов", 19, bold=True)
        sheet.text(285, 197, f"КЭ-{card.seq}  ·  Лист {index} из {len(sketch.pages)}", 10, align="right")
        sheet.text(12, 187, f"{part}   •   Операция {card.seq} / {card.op_code}   •   {card.op_name}", 11, bold=True)
        sheet.text(285, 187, f"Масштаб 1:{number}   |   Связанная ОК {card.card_id}", 10, align="right")
        sheet.line(12, 183, 285, 183, RULE)
        sheet.line(198, 43, 198, 179, RULE, 0.16)
        draw_geometry(sheet, sketch, page, divisor)
        sheet.text(205, 176, f"Элемент {page.element} · размеры в мм", 11, bold=True)
        sheet.text(205, 167, "Параметр", 9, bold=True)
        sheet.text(247, 167, "Номинал и откл.", 9, bold=True, align="center")
        sheet.text(285, 167, "A02 / базы", 9, bold=True, align="right")
        for i, dimension in enumerate(page.dimensions.values()):
            y = 160 - i * 6.8
            sheet.line(205, y + 3.8, 285, y + 3.8, RULE, 0.13)
            sheet.text(205, y, dimension.label)
            sheet.text(244, y, dimension.value, align="center", bold=True)
            source = dimension.requirement_id + (f" / {dimension.bases}" if dimension.bases else "")
            sheet.text(285, y, source, align="right")
        sheet.line(205, 105, 216, 105, ACCENT, 0.7)
        sheet.text(219, 104, "Обрабатываемые поверхности")
        sheet.text(205, 96, "Базы по A02", 9, bold=True)
        for i, (letter, rid) in enumerate(sketch.bases.items()):
            axis = {"A": "Z", "B": "X", "C": "Y"}[letter]
            sheet.text(205, 90 - i * 5, f"{letter}   {axis} = 0   ·   {rid}")
        sheet.text(205, 70, "Переходы по связанной ОК", 9, bold=True)
        for i, transition in enumerate(page.transitions):
            sheet.multiline(205, 64 - i * 9, f"{transition.tr_no} / {transition.tid}  {transition.text}",
                            columns=46, count=2)
        if len(page.transitions) > 2:
            raise SketchUnavailable("На листе КЭ не помещается перечень переходов элемента.")
        sheet.line(12, 38, 285, 38, RULE)
        sheet.multiline(12, 32, f"Базы и закрепление ({card.card_id}): {card.setup_text}", columns=158, count=3)
        sheet.multiline(12, 18, f"Источники: {d.kit.path('step').name} · {d.kit.path('A02').name} "
                               "· A07_01 (форма КЭ) · U02 (предельные размеры)", count=2)
        note = ("Цилиндрическая поверхность на разрезе соответствует готовому отверстию."
                if "dia" in page.dimensions else "Показан профиль готовой детали.")
        sheet.text(12, 8, f"Примечание. {note} Места прижимов уточняются при наладке.", 8)
        canvas.showPage()
    canvas.save()
    path = out / filename
    path.write_bytes(buffer.getvalue())
    return path
