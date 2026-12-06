"""ОК технического контроля: каждая строка A02 → строка карты (N04, U02).

Разбор обобщённый: любые имена параметров, «_макс»/«_мин» — уже граница, нечисловое
значение печатается текстом и порождает вопрос. Средство измерений — из measurement_id
строки A02, его диапазон и шаг разбираются из описания A06_01.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from cncplan.contracts.common import Question

from .models import InspectionLine
from .tables import INSTRUMENT_RATIO_MIN, UNITS_RU, Shop, fmt, limits

NUMBER = r"(\d+(?:\.\d+)?)"


@dataclass
class Instrument:
    """Возможности средства измерений, прочитанные из описания и примечания A06_01."""

    resource_id: str
    text: str
    visual: bool
    lo: float | None = None
    hi: float | None = None
    roughness: bool = False
    resolution: float | None = None
    volume: tuple[float, float, float] | None = None
    min_hole: float | None = None


def parse_instrument(shop: Shop, resource_id: str) -> Instrument | None:
    """Диапазон «0…150 мм», «Ra 0.05…10», шаг, погрешность, рабочий объём «250×230×190 мм»."""
    row = shop.kit.resources.get(resource_id)
    if row is None:
        return None
    text = f"{row.get('description', '')}; {row.get('note', '')}"
    info = Instrument(resource_id, row.get("description", ""), "осмотр" in row.get("category", "").casefold())
    span = re.search(rf"(Ra\s*)?{NUMBER}\s*…\s*{NUMBER}", text)
    if span:
        info.roughness = bool(span.group(1))
        info.lo, info.hi = float(span.group(2)), float(span.group(3))
    step = re.search(rf"шаг\s*{NUMBER}", text) or re.search(rf"погрешность[^0-9]*{NUMBER}", text)
    if step:
        info.resolution = float(step.group(1))
    volume = re.search(rf"{NUMBER}\s*×\s*{NUMBER}\s*×\s*{NUMBER}", text)
    if volume:
        info.volume = tuple(float(v) for v in volume.groups())
    hole = re.search(rf"≥\s*{NUMBER}\s*мм", text)
    if hole and "отверст" in text.casefold():
        info.min_hole = float(hole.group(1))
    return info


def criterion(row: dict[str, str]) -> tuple[str, float | None, float | None, bool]:
    """Текст критерия годности и пределы по U02."""
    lim = limits(row)
    unit = UNITS_RU.get(row.get("unit", ""), row.get("unit", ""))
    is_ra = row.get("parameter", "").casefold().startswith("ra")
    prefix = "Ra " if is_ra else ""
    if not lim.numeric:
        return f"{row.get('nominal_or_limit')} — {row.get('locator')}", None, None, False
    d = lim.decimals
    if lim.lower is not None and lim.upper is not None:
        return f"{prefix}{fmt(lim.lower, d)}–{fmt(lim.upper, d)} {unit}".strip(), lim.lower, lim.upper, True
    if lim.upper is not None:
        return f"{prefix}≤ {fmt(lim.upper, d)} {unit}".strip(), None, lim.upper, True
    if lim.lower is not None:
        return f"{prefix}≥ {fmt(lim.lower, d)} {unit}".strip(), lim.lower, None, True
    return f"{prefix}= {fmt(lim.nominal, d)} {unit} (допуск в A02 не задан)".strip(), None, None, True


def hole_diameter(shop: Shop, element_id: str) -> float | None:
    """Номинальный диаметр элемента по строке A02 «Диаметр» (для проверки щупа профилометра)."""
    for row in shop.kit.requirements.values():
        if row["element_id"] == element_id and row.get("parameter", "").casefold() == "диаметр":
            return limits(row).nominal
    return None


def instrument_check(shop: Shop, info: Instrument, row: dict[str, str], lower, upper) -> tuple[bool | None, str]:
    """Подходит ли СИ: вид величины, диапазон, рабочий объём, щуп для отверстий, отношение допуска к шагу.

    Вид величины: шероховатость Ra измеряет только СИ с диапазоном «Ra …» (профилометр),
    а размеры и координаты — не профилометр.
    """
    notes = []
    fits = True
    bounds = sorted({value for value in (lower, upper) if value is not None})
    is_ra = row.get("parameter", "").casefold().startswith("ra")
    if info.visual:
        fits = False
        notes.append(
            f"{info.resource_id} предназначено для визуального контроля и не измеряет {row.get('parameter', '')}"
        )
    elif is_ra and not info.roughness:
        fits = False
        notes.append(f"{info.resource_id} не измеряет шероховатость Ra (в A06_01 нет диапазона Ra)")
    elif not is_ra and info.roughness:
        fits = False
        notes.append(f"{info.resource_id} измеряет только шероховатость Ra, а не {row.get('parameter', '')}")
    if info.lo is not None and info.hi is not None and bounds and info.roughness == is_ra:
        outside = [value for value in bounds if not info.lo <= value <= info.hi]
        if outside:
            fits = False
            limits_text = ", ".join(fmt(value) for value in outside)
            notes.append(f"границы {limits_text} вне диапазона {fmt(info.lo)}…{fmt(info.hi)}")
        else:
            notes.append(f"в диапазоне {fmt(info.lo)}…{fmt(info.hi)}")
    if info.volume is not None:
        box = shop.kit.order.blank
        if not (box.x <= info.volume[0] and box.y <= info.volume[1] and box.z <= info.volume[2]):
            fits = False
            notes.append("деталь не входит в рабочий объём")
        else:
            notes.append("деталь в рабочем объёме")
    if (
        is_ra
        and info.min_hole is not None
        and "отверст" in row.get("feature_type", "").casefold() + row.get("locator", "").casefold()
    ):
        dia = hole_diameter(shop, row["element_id"])
        if dia is not None and dia < info.min_hole:
            fits = False
            notes.append(f"Ø{fmt(dia)} меньше {fmt(info.min_hole)} мм для щупа")
    if lower is not None and upper is not None and info.resolution:
        ratio = (upper - lower) / info.resolution
        notes.append(f"допуск/шаг = {fmt(round(ratio, 1))}")
        if ratio < INSTRUMENT_RATIO_MIN:
            fits = False
            notes.append(f"меньше {fmt(INSTRUMENT_RATIO_MIN)} (допущение)")
    if fits and (
        not bounds
        or (info.lo is None and info.volume is None)
        or (lower is not None and upper is not None and not info.resolution)
    ):
        notes.append("в справочнике недостаточно характеристик для подтверждения измеримости")
        return None, "; ".join(notes)
    return fits, "; ".join(notes)


def build_lines(shop: Shop, inspection_seq: str | None = None) -> tuple[list[InspectionLine], list[Question]]:
    """Строки ОК ТК в порядке A02 и вопросы по ним.

    `inspection_seq` — номер операции технического контроля в маршруте A3; вопросы о СИ и
    критериях адресуются ей (affected_ops), как и остальные вопросы — по номеру операции.
    """
    affected = [inspection_seq] if inspection_seq else []
    lines: list[InspectionLine] = []
    questions: list[Question] = []
    for index, (rq, row) in enumerate(shop.kit.requirements.items(), 1):
        text, lower, upper, numeric = criterion(row)
        sources = [shop.ref("A02", rq)]
        iid = row.get("measurement_id") or None
        info = parse_instrument(shop, iid) if iid else None
        is_base = "базов" in row.get("feature_type", "").casefold() and not numeric
        if info is None:
            method = "СИ не задано в A02 — см. вопросы"
            questions.append(
                Question(
                    qid=f"A4-SI-{rq}",
                    origin_agent="A4",
                    severity="warn",
                    text=f"{rq}: в A02 нет средства измерений (measurement_id) или его нет в A06_01.",
                    what_to_clarify="Какое средство измерений применить",
                    affected_ops=affected,
                )
            )
            fits, note = None, ""
        else:
            sources.append(shop.ref("A06_01", iid, "description"))
            verb = "Визуальный контроль" if info.visual else ("Измерение" if numeric else "Проверка базы")
            method = f"{verb}: {info.text}, {iid}"
            fits, note = instrument_check(shop, info, row, lower, upper) if numeric else (None, "")
            if numeric and fits is not True:
                state = "пригодность не подтверждена" if fits is None else "средство может не подходить"
                questions.append(
                    Question(
                        qid=f"A4-SI-{rq}",
                        origin_agent="A4",
                        severity="warn",
                        text=f"{rq}: {iid}: {state} ({note}).",
                        what_to_clarify="Подтвердить СИ или назначить другое",
                        affected_ops=affected,
                        default_assumed=f"оставлено {iid} по A02",
                    )
                )
        if not numeric and not is_base:
            questions.append(
                Question(
                    qid=f"A4-VAL-{rq}",
                    origin_agent="A4",
                    severity="warn",
                    text=(
                        f"{rq}: нечисловое значение «{row.get('nominal_or_limit')}» в параметре {row.get('parameter')}."
                    ),
                    what_to_clarify="Критерий годности",
                    affected_ops=affected,
                )
            )
        if numeric and lower is None and upper is None:
            questions.append(
                Question(
                    qid=f"A4-TOL-{rq}",
                    origin_agent="A4",
                    severity="warn",
                    text=f"{rq}: у числового параметра {row.get('parameter')} нет предела годности в A02.",
                    what_to_clarify="Подтвердить критерий годности или указать, что размер справочный.",
                    affected_ops=affected,
                )
            )
        result = (
            "Подлежит измерению"
            if numeric
            else ("Подлежит проверке (база измерений)" if is_base else "Подлежит проверке")
        )
        lines.append(
            InspectionLine(
                line_no=f"{index:02d}",
                requirement_id=rq,
                element_id=row["element_id"],
                element_label=f"{row['element_id']} · {row.get('feature_type', '')}",
                parameter=row.get("parameter", ""),
                lower=lower,
                upper=upper,
                unit=UNITS_RU.get(row.get("unit", ""), row.get("unit", "")),
                criterion_text=text,
                method=method,
                instrument_id=iid,
                instrument_ok=fits,
                instrument_note=note,
                result=result,
                sources=sources,
            )
        )
    return lines, questions
