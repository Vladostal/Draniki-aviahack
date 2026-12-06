"""Векторная карта эскизов A07_01: масштабные виды, размеры, базы и реквизиты ОК."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from textwrap import wrap

from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from cncplan.agents.a2_geometry.brep import near

from .content import DocInput
from .sketch import Sketch, SketchPage, font_candidates
from .sketch_geometry import Curve, Point2D, SketchUnavailable, closed_outlines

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

    def point(self, x: float, y: float) -> Point2D:
        """Переводит точку модели (мм) в точку листа (мм)."""
        return self.x + x * self.scale, self.y + y * self.scale

    def project(self, line: Curve) -> Curve:
        """Переводит линию модели на лист."""
        return tuple(self.point(*point) for point in line)


class Sheet:
    """Графические примитивы в мм для масштабного листа A4."""

    def __init__(self, canvas: Canvas) -> None:
        self.c = canvas

    def text(self, x: float, y: float, label: str, size: float = 9, *, bold: bool = False, align: str = "left") -> None:
        """Надпись кеглем size пт с выравниванием left, center или right относительно x."""
        font = "KE-Bold" if bold else "KE-Regular"
        self.c.setFont(font, size / mm)
        self.c.setFillColor(INK)
        draw = {"left": self.c.drawString, "center": self.c.drawCentredString, "right": self.c.drawRightString}
        draw[align](x, y, label)

    def multiline(self, x: float, y: float, label: str, columns: int = 150, size: float = 9, count: int = 3) -> None:
        """Надпись в несколько строк; не больше count строк, иначе лист не выпускается."""
        lines = wrap(label, columns, break_long_words=False, break_on_hyphens=False)
        if len(lines) > count:
            raise SketchUnavailable("Реквизиты операции не помещаются на листе КЭ в читаемом кегле.")
        for i, line in enumerate(lines):
            self.text(x, y - 4 * i, line, size)

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: Color = INK,
        width: float = 0.25,
        dash: Sequence[float] = (),
    ) -> None:
        """Отрезок заданного цвета, толщины и штриха."""
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.setDash(list(dash))
        self.c.line(x1, y1, x2, y2)
        self.c.setDash()

    def path(self, lines: Iterable[Curve], *, closed: bool = False):
        """Контур из ломаных листа; closed замыкает каждую ломаную."""
        path = self.c.beginPath()
        for start, *points in lines:
            path.moveTo(*start)
            for point in points:
                path.lineTo(*point)
            if closed:
                path.close()
        return path

    def paths(self, lines: Iterable[Curve], color: Color = INK, width: float = 0.25, *, fill: bool = False) -> None:
        """Рисует ломаные; fill заливает замкнутые контуры цветом выделения."""
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.setFillColor(FILL)
        path = self.path(lines, closed=fill)
        self.c.drawPath(path, stroke=1, fill=int(fill), fillMode=0)

    def hatch(self, lines: tuple[Curve, ...], viewport: Viewport, width: float, height: float) -> None:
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

    def arrow(self, x: float, y: float, dx: float, dy: float) -> None:
        """Стрелка размерной линии с остриём в (x, y), направленная по (dx, dy)."""
        bx, by = x + dx * 1.8, y + dy * 1.8
        self.c.setFillColor(RULE)
        path = self.c.beginPath()
        path.moveTo(x, y)
        path.lineTo(bx - dy * 0.53, by + dx * 0.53)
        path.lineTo(bx + dy * 0.53, by - dx * 0.53)
        path.close()
        self.c.drawPath(path, stroke=0, fill=1)

    def horizontal(self, x1: float, x2: float, y: float, from1: float, from2: float, label: str) -> None:
        """Горизонтальный размер: выносные линии от from1 и from2, стрелки и подпись."""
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

    def vertical(
        self, y1: float, y2: float, x: float, from1: float, from2: float, label: str, *, rotated: bool = False
    ) -> None:
        """Вертикальный размер: выносные линии, стрелки и подпись (rotated — вдоль размерной линии)."""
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

    def datum(self, x: float, y: float, dx: float, dy: float, letter: str) -> None:
        """Обозначение базы: выноска со стрелкой и буква в рамке."""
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


def base_point(lines, axis: int, fraction: float, level: float = 0) -> float:
    """Выбирает место выноски на реальном ребре соответствующей базы."""
    intervals = [
        (min(first[1 - axis], last[1 - axis]), max(first[1 - axis], last[1 - axis]))
        for first, last in ((line[0], line[-1]) for line in lines)
        if all(near(point[axis], level) for point in (first, last))
    ]
    if not intervals or all(near(low, high) for low, high in intervals):
        raise SketchUnavailable("На выбранном виде не подтверждено ребро для обозначения базы.")
    low, high = max(intervals, key=lambda limits: (limits[1] - limits[0], limits[0]))
    return low + (high - low) * fraction


def draw_geometry(sheet: Sheet, sketch: Sketch, page: SketchPage, divisor: float) -> None:
    """Рисует вид со стороны обработки и разрез с выделенными гранями."""
    view = page.views
    if view is None:
        draw_transfer(sheet, sketch)
        return
    size = sketch.views.part.size()
    scale = 1 / divisor
    top = Viewport(40, 87, scale)
    sec = Viewport(40, 48, scale)
    right, upper = top.point(*size[:2])
    sheet.text(12, 176, "Вид сверху (+Z)" if view.side > 0 else "Вид снизу (−Z)", 11, bold=True)
    if view.fill:
        sheet.paths([top.project(edge) for edge in view.outlines], ACCENT, 0.52, fill=True)
    sheet.paths([top.project(edge) for edge in view.top], INK, 0.18)
    sheet.paths([top.project(edge) for edge in view.outlines], ACCENT, 0.50)
    base_y = 0 if view.side > 0 else size[1]
    if view.axis == 0:
        cut = top.point(0, view.cut if view.side > 0 else size[1] - view.cut)[1]
        sheet.line(top.x - 4, cut, right + 4, cut, RULE, 0.18, (3, 1, 0.6, 1))
        sheet.arrow(top.x - 4, cut, 0, -view.side)
        sheet.arrow(right + 4, cut, 0, -view.side)
        sheet.text(top.x - 6, cut + 3, "I", 8)
        sheet.text(right + 3, cut + 3, "I", 8)
    else:
        cut = top.point(view.cut, 0)[0]
        sheet.line(cut, top.y - 4, cut, upper + 4, RULE, 0.18, (3, 1, 0.6, 1))
        sheet.arrow(cut, top.y - 4, 1, 0)
        sheet.arrow(cut, upper + 4, 1, 0)
        sheet.text(cut + 2, top.y - 5, "I", 8)
        sheet.text(cut + 2, upper + 2, "I", 8)
    if "B" in page.datum_labels:
        sheet.datum(*top.point(0, base_point(view.top, 0, 0.75)), -9, 0, "B")
    if "C" in page.datum_labels:
        sheet.datum(*top.point(base_point(view.top, 1, 0.80, base_y), base_y), 0, -4 * view.side, "C")
    sheet.text(12, 76, f"Разрез I–I ({'XY'[view.axis]}–Z)", 11, bold=True)
    sheet.hatch(view.section, sec, size[view.axis], size[2])
    sheet.paths([sec.project(edge) for edge in view.section])
    sheet.paths([sec.project(edge) for edge in view.machined], ACCENT, 0.74)
    if "A" in page.datum_labels:
        sheet.datum(*sec.point(base_point(view.section, 1, 0.5), 0), 0, -5, "A")

    dim = {key: item.value for key, item in page.dimensions.items()}
    low, high = view.bounds.lower, view.bounds.upper
    xmin, ymin = top.point(low[0], low[1] if view.side > 0 else size[1] - high[1])
    xmax, ymax = top.point(high[0], high[1] if view.side > 0 else size[1] - low[1])
    level = low[2] if view.side > 0 else high[2]
    depth_right, floor = sec.point(view.bounds.upper[view.axis], level)
    section_right, section_top = sec.point(size[view.axis], size[2])
    if "part_x" in dim:
        sheet.horizontal(top.x, right, upper + 6, upper, upper, dim["part_x"])
    if "part_y" in dim:
        sheet.vertical(top.y, upper, right + 7, right, right, dim["part_y"], rotated=True)
    if "part_z" in dim:
        sheet.vertical(
            sec.y,
            section_top,
            section_right + 7,
            sec.point(base_point(view.section, 1, 0.9), 0)[0],
            sec.point(base_point(view.section, 1, 0.9, size[2]), size[2])[0],
            dim["part_z"],
        )
    if "depth" in dim:
        ref_at = view.wall_at if view.wall_at is not None else view.bounds.upper[view.axis]
        reference, _ = sec.point(ref_at, level)
        limits = (
            (floor, section_top, depth_right, reference) if view.side > 0 else (sec.y, floor, reference, depth_right)
        )
        sheet.vertical(limits[0], limits[1], section_right + 7, limits[2], limits[3], dim["depth"])
    if "width" in dim:
        left, _ = sec.point(view.bounds.lower[view.axis], level)
        sheet.horizontal(left, depth_right, section_top + 6, floor, floor, dim["width"])
        return

    center_x, center_y = (0.5 * (xmin + xmax), 0.5 * (ymin + ymax))
    if {"x", "y", "dia"} & dim.keys():
        sheet.line(center_x, center_y - 2.5, center_x, center_y + 2.5, RULE, 0.18)
        sheet.line(center_x - 2.5, center_y, center_x + 2.5, center_y, RULE, 0.18)
    if "x" in dim:
        sheet.horizontal(top.x, center_x, upper + 12, upper, center_y, dim["x"])
    if "y" in dim:
        ends = (top.y, center_y, top.x, center_x) if view.side > 0 else (center_y, upper, center_x, top.x)
        sheet.vertical(ends[0], ends[1], top.x - 18, ends[2], ends[3], dim["y"], rotated=True)
    if "dia" in dim:
        left, _ = sec.point(view.bounds.lower[0], level)
        axis = (left + depth_right) / 2
        sheet.line(axis, sec.y - 2, axis, section_top + 3, RULE, 0.16, (2.5, 0.7, 0.5, 0.7))
        entry = section_top if view.side > 0 else sec.y
        sheet.horizontal(left, depth_right, section_top + 7, entry, entry, f"Ø{dim['dia']}")
    if "width_x" in dim:
        sheet.horizontal(xmin, xmax, upper + 5, ymax, ymax, dim["width_x"])
    if "length_y" in dim:
        sheet.vertical(ymin, ymax, right + 7, xmax, xmax, dim["length_y"], rotated=True)
    if "corner_radius" in dim:
        x, y = min(
            (point for edge in view.outlines for point in edge),
            key=lambda point: point[0] + point[1],
        )
        x, y = top.point(x, y)
        sheet.line(x, y, x - 5, top.y - 3, RULE, 0.16)
        sheet.text(x - 6, top.y - 4, f"R{dim['corner_radius']}", 8, align="right")


def draw_transfer(sheet: Sheet, sketch: Sketch) -> None:
    """Чертит маршрут передачи без привязки к планировке цеха."""
    source, destination = sketch.transfer
    sheet.text(12, 176, "Маршрут передачи детали", 11, bold=True)
    for x, label, value in ((15, "Передаёт", source), (125, "Принимает", destination)):
        sheet.c.setStrokeColor(RULE)
        sheet.c.rect(x, 101, 57, 34, stroke=1, fill=0)
        sheet.text(x + 28.5, 125, label, 10, align="center")
        sheet.text(x + 28.5, 110, value, 14, align="center", bold=True)
    sheet.line(72, 118, 125, 118, ACCENT, 0.5)
    sheet.arrow(124, 118, -1, 0)
    sheet.text(98, 122, sketch.card.machine, 10, align="center")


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
        scale = f"Масштаб 1:{number}" if page.views else "Без масштаба"
        sheet.text(285, 187, f"{scale}   |   {card.card_id}", 10, align="right")
        sheet.line(12, 183, 285, 183, RULE)
        sheet.line(198, 43, 198, 179, RULE, 0.16)
        draw_geometry(sheet, sketch, page, divisor)
        sheet.text(205, 176, page.element, 11, bold=True)
        control = card.op_code == "OP80"
        if page.dimensions:
            sheet.text(205, 167, "Параметр", 9, bold=True)
            sheet.text(244, 167, "Критерий" if control else "Размер, мм", 9, bold=True, align="center")
            sheet.text(285, 167, "A02 / СИ" if control else "Источник / базы", 8.5, bold=True, align="right")
        for i, dimension in enumerate(page.dimensions.values()):
            y = 160 - i * 6.8
            sheet.line(205, y + 3.8, 285, y + 3.8, RULE, 0.13)
            sheet.text(205, y, dimension.label)
            sheet.text(244, y, dimension.value, 8.5, align="center", bold=True)
            source = dimension.requirement_id + (f" / {dimension.bases}" if dimension.bases else "")
            sheet.text(285, y, source, 8.5, align="right")
        if page.views and (page.views.outlines or page.views.machined):
            sheet.line(205, 105, 216, 105, ACCENT, 0.7)
            legend = (
                "Область контроля"
                if control
                else "Контур обработки"
                if not page.views.fill
                else "Обрабатываемые поверхности"
            )
            sheet.text(219, 104, legend)
        shown_bases = {letter: rid for letter, rid in sketch.bases.items() if letter in page.datum_labels}
        if shown_bases:
            sheet.text(205, 96, "Базы по A02", 9, bold=True)
        for i, (letter, rid) in enumerate(shown_bases.items()):
            axis = {"A": "Z", "B": "X", "C": "Y"}[letter]
            sheet.text(205, 90 - i * 5, f"{letter}   {axis} = 0   ·   {rid}")
        sheet.text(205, 70, "Переходы по МК и A05_03" if sketch.transfer else "Переходы операции", 9, bold=True)
        for i, transition in enumerate(page.transitions):
            sheet.multiline(
                205, 64 - i * 9, f"{transition.tr_no} / {transition.tid}  {transition.text}", columns=46, count=2
            )
        if len(page.transitions) > 2:
            raise SketchUnavailable("На листе КЭ не помещается перечень переходов элемента.")
        sheet.line(12, 38, 285, 38, RULE)
        setup_label = "Оснастка" if sketch.transfer else "Базы и закрепление"
        sheet.multiline(
            12, 32, f"{setup_label} ({card.card_id}): {page.setup or card.setup_text}", columns=158, count=3
        )
        sources = (
            "МК · A05_03 · A06_01"
            if sketch.transfer
            else f"{d.kit.path('step').name} · {d.kit.path('A02').name} · A07_01 · A05_03 · A06_01"
        )
        sheet.multiline(12, 18, f"Источники: {sources}", count=2)
        note = page.note or (
            "" if sketch.transfer else "Показан профиль готовой детали. Места прижимов уточняются при наладке."
        )
        if note:
            sheet.multiline(12, 8, note, columns=174, size=8, count=2)
        canvas.showPage()
    canvas.save()
    path = out / filename
    path.write_bytes(buffer.getvalue())
    return path
