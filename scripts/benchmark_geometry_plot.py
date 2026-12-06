"""Рисует схемы синтетических деталей и график времени прогона."""

from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Circle, FancyBboxPatch, Rectangle
from matplotlib.ticker import FuncFormatter, MaxNLocator

BACKGROUND = "#f4f7fc"
PAPER = "#ffffff"
INK = "#16253d"
MUTED = "#496079"
BLUE = "#2355a0"
TEAL = "#087a70"
ORANGE = "#ae551b"


def draw_part(axis, spec: dict) -> None:
    """Рисует вид сверху по параметрам STEP."""
    width, length, _ = spec["size"]
    axis.add_patch(
        FancyBboxPatch(
            (-4, -4),
            width + 8,
            length + 8,
            boxstyle="round,pad=1,rounding_size=5",
            ec="#dce8f6",
            fc="#edf4ff",
            lw=1.1,
        )
    )
    axis.add_patch(Rectangle((0, 0), width, length, fc="#dce9ff", ec="#3263a1", lw=1.3))
    if spec["step"]:
        step_width, _ = spec["step"]
        axis.add_patch(Rectangle((width - step_width, 0), step_width, length, fc="#89acd8", ec=BLUE, lw=0.9))
    if spec["pocket"]:
        cx, cy, px, py, _, radius = spec["pocket"]
        axis.add_patch(
            FancyBboxPatch(
                (cx - px / 2, cy - py / 2),
                px,
                py,
                boxstyle=f"round,pad=0,rounding_size={radius}",
                fc="#789fc8",
                ec=BLUE,
                lw=1,
            )
        )
    for cx, cy, diameter in spec["holes"]:
        axis.add_patch(Circle((cx, cy), diameter / 2, ec=BLUE, fc=PAPER, lw=0.95))
    if spec["counterbore"]:
        cx, cy, diameter, _ = spec["counterbore"]
        axis.add_patch(Circle((cx, cy), diameter / 2, ec=ORANGE, fill=False, lw=1.5, linestyle=(0, (2, 1))))
    axis.set(xlim=(-9, width + 9), ylim=(-8, length + 8), aspect="equal")
    axis.set_axis_off()


def draw_timings(axis, values, medians, title, unit, color, decimals) -> None:
    """Показывает замеры и медианы крупным планом, отмечая значения вне шкалы."""
    spread = max(max(medians) - min(medians), max(medians) * 0.035, 10**-decimals)
    lower = max(0, min(medians) - 0.42 * spread)
    upper = max(medians) + 0.42 * spread
    for x, samples in enumerate(values):
        middle = (len(samples) - 1) / 2
        step = 0.17 / max(1, len(samples) - 1)
        axis.scatter(
            [x + (i - middle) * step for i in range(len(samples))],
            samples,
            color=color,
            alpha=0.32,
            linewidths=0,
            s=22,
            zorder=2,
        )
        for limit, marker, count in (
            (lower, "v", sum(value < lower for value in samples)),
            (upper, "^", sum(value > upper for value in samples)),
        ):
            if count:
                axis.scatter(x, limit, marker=marker, color=color, s=32, clip_on=False, zorder=5)
                if count > 1:
                    axis.annotate(
                        f"×{count}",
                        (x, limit),
                        xytext=(7, 0),
                        textcoords="offset points",
                        va="center",
                        color=MUTED,
                        fontsize=9,
                    )
    axis.plot(range(len(medians)), medians, "o-", color=color, lw=2.1, markersize=6.2, zorder=3)
    for x, value in enumerate(medians):
        label = f"{value:.{decimals}f}".replace(".", ",")
        axis.annotate(
            label,
            (x, value),
            xytext=(0, -11),
            textcoords="offset points",
            ha="center",
            va="top",
            fontsize=11,
            weight="bold",
            color=color,
            bbox={"fc": PAPER, "ec": "none", "pad": 1.4},
            zorder=4,
        )
    axis.set(
        xlim=(-0.55, len(medians) - 0.45),
        ylim=(lower, upper),
        xticks=range(len(medians)),
        xticklabels=(),
        ylabel=unit,
        facecolor=PAPER,
    )
    axis.set_title(title, fontsize=13.5, weight="bold", color=INK, loc="left", pad=10)
    axis.yaxis.set_major_locator(MaxNLocator(nbins=5))
    axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}".replace(".", ",")))
    axis.set_axisbelow(True)
    axis.grid(color="#e1e9f4", linewidth=0.8, axis="y")
    axis.grid(color="#edf1f8", linewidth=0.7, axis="x")
    axis.spines[:].set_visible(False)
    axis.tick_params(axis="both", length=0, labelcolor=MUTED, pad=6, labelsize=10)
    axis.yaxis.label.set_color(MUTED)


def draw_chart(path: Path, metadata: dict, summary: list[dict], measurements: list[dict]) -> None:
    """Сохраняет PNG с двумя шкалами времени и схемами четырёх вариантов детали."""
    figure = Figure(figsize=(11.6, 8.7), facecolor=BACKGROUND)
    FigureCanvasAgg(figure)
    figure.text(0.08, 0.944, "Время прогона для разной геометрии", color=INK, fontsize=24, weight="bold")
    figure.text(
        0.08,
        0.907,
        f"Четыре плиты одинаковых габаритов · Прогонов на вариант: {summary[0]['runs']} · Без LLM",
        fontsize=11.5,
        color=MUTED,
    )

    left, width = 0.092, 0.85
    for level, row in enumerate(summary):
        center = left + (level + 0.55) * width / (len(summary) + 0.1)
        diagram = figure.add_axes((center - 0.079, 0.692, 0.158, 0.184))
        draw_part(diagram, metadata[row["part_id"]])
        figure.text(center, 0.677, row["title"], color=INK, ha="center", weight="bold", fontsize=12)
        figure.text(center, 0.652, f"Граней STEP: {row['step_faces']}", ha="center", color=MUTED, fontsize=9.6)

    for bottom, height, metric, median_key, title, unit, color, decimals in (
        (0.392, 0.211, "pipeline_s", "pipeline_median_s", "Полный прогон", "с", BLUE, 3),
        (
            0.137,
            0.190,
            "geometry_ms",
            "geometry_median_ms",
            "Разбор STEP и сопоставление требований (A2)",
            "мс",
            TEAL,
            1,
        ),
    ):
        values = [[sample[metric] for sample in measurements if sample["part_id"] == row["part_id"]] for row in summary]
        axis = figure.add_axes((left, bottom, width, height))
        draw_timings(axis, values, [row[median_key] for row in summary], title, unit, color, decimals)

    figure.text(
        left,
        0.103,
        "Точки — замеры, линии — медианы, треугольники — замеры за шкалой, пунктир — цековка снизу.",
        fontsize=9.3,
        color=MUTED,
    )
    figure.patches.append(
        FancyBboxPatch(
            (0.077, 0.026),
            0.869,
            0.053,
            transform=figure.transFigure,
            boxstyle="round,pad=0.008,rounding_size=0.012",
            ec="#efd5b8",
            fc="#fff3e5",
            lw=0.8,
            zorder=0,
        )
    )
    figure.text(0.094, 0.052, "Коническая полость — отдельная проверка", color=ORANGE, fontsize=10.4, weight="bold")
    figure.text(
        0.094,
        0.032,
        "Маршрут заблокирован. График сравнивает варианты с завершённым маршрутом.",
        color=MUTED,
        fontsize=9.5,
    )
    figure.savefig(path, dpi=180, facecolor=BACKGROUND)
