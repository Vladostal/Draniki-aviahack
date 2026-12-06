"""Выбор режима резания: диапазон A06_02 ∩ пределы станка A05_01, значение по политике.

Политика (допущение по U05, печатается в Сводке и в вопросах технологу):
- переход «Чистовая …» или «Развернуть …» → finish: n на 2/3 диапазона, F на 1/3;
- остальные → mid: середина диапазона n и F.
Глубина ap и число проходов считаются от глубины операции (facts.Depth).
"""

from __future__ import annotations

import math

from .facts import Depth
from .models import Mode, Value
from .tables import Shop, fmt, num

POLICY_FRACTIONS = {"finish": (2 / 3, 1 / 3), "mid": (0.5, 0.5)}
N_STEP = 10  # округление n, об/мин
F_STEP = 5  # округление F, мм/мин


def policy_of(action: str) -> str:
    """Политика выбора значения внутри диапазона по тексту действия A05_03."""
    text = action.casefold()
    return "finish" if "чистов" in text or "разверн" in text else "mid"


def pick(lo: float, hi: float, fraction: float, step: int) -> float:
    """Точка внутри [lo; hi], округлённая до шага и возвращённая в диапазон."""
    value = round((lo + (hi - lo) * fraction) / step) * step
    return float(min(max(value, lo), hi))


def bounded_range(
    shop: Shop, mode_id: str, machine_id: str, low_col: str, high_col: str, machine_col: str
) -> tuple[float | None, float | None, str]:
    """[max(A06.min); min(A06.max, станок.max)] и текст вывода."""
    row = shop.kit.modes[mode_id]
    lo, hi_row = num(row.get(low_col)), num(row.get(high_col))
    machine_max = shop.machine_max(machine_id, machine_col)
    if lo is None or hi_row is None:
        return None, None, "диапазон не задан в A06_02"
    hi = hi_row if machine_max is None else min(hi_row, machine_max)
    text = f"[{fmt(lo)}; min({fmt(hi_row)}, {fmt(machine_max)} {machine_id})]"
    return lo, hi, text


def split_passes(cut: float, ap_max: float) -> tuple[int, float]:
    """Число проходов и ap: съём делится поровну, ap ≤ ap_max."""
    passes = max(1, math.ceil(cut / ap_max - 1e-9))
    return passes, round(cut / passes, 3)


def select_mode(
    shop: Shop,
    transition_id: str,
    machine_id: str,
    cut: float | None,
    depth: Depth,
    others: list[tuple[str, float | None, Depth]] = (),
) -> tuple[Mode | None, str | None]:
    """Режим перехода на станке. Возвращает (режим, примечание) или (None, причина).

    ap и число проходов считаются по самому глубокому элементу операции (`depth`, `cut`);
    для остальных элементов (`others`: метка, съём, глубина) проходы печатаются в выводе ap.
    """
    transition = shop.transition(transition_id)
    mode_id = transition.get("cutting_resource_id", "")
    if not mode_id:
        return None, "режим не назначается (переход без резания / ручной)"
    row = shop.kit.modes.get(mode_id)
    if row is None:
        return None, f"нет строки {mode_id} в A06_02"
    policy = policy_of(transition.get("action", ""))
    n_frac, f_frac = POLICY_FRACTIONS[policy]
    policy_ru = "чистовая: n — 2/3, F — 1/3 диапазона" if policy == "finish" else "середина диапазона"

    n_lo, n_hi, n_text = bounded_range(shop, mode_id, machine_id, "n_min_rpm", "n_max_rpm", "max_spindle_rpm")
    f_lo, f_hi, f_text = bounded_range(
        shop, mode_id, machine_id, "feed_min_mm_min", "feed_max_mm_min", "max_feed_mm_min"
    )
    if n_lo is None or n_hi is None or n_lo > n_hi:
        return None, f"RPM_RANGE_EMPTY: n {n_text}"
    if f_lo is None or f_hi is None or f_lo > f_hi:
        return None, f"FEED_GT_MACHINE: F {f_text}"

    n = Value(
        value=pick(n_lo, n_hi, n_frac, N_STEP),
        unit="об/мин",
        sources=[
            shop.ref("A06_02", mode_id, "n_min_rpm"),
            shop.ref("A06_02", mode_id, "n_max_rpm"),
            shop.ref("A05_01", machine_id, "max_spindle_rpm"),
        ],
        derivation=f"n ∈ {n_text} = [{fmt(n_lo)}; {fmt(n_hi)}], {policy_ru}",
    )
    feed = Value(
        value=pick(f_lo, f_hi, f_frac, F_STEP),
        unit="мм/мин",
        sources=[
            shop.ref("A06_02", mode_id, "feed_min_mm_min"),
            shop.ref("A06_02", mode_id, "feed_max_mm_min"),
            shop.ref("A05_01", machine_id, "max_feed_mm_min"),
        ],
        derivation=f"F ∈ {f_text} = [{fmt(f_lo)}; {fmt(f_hi)}], {policy_ru}",
    )

    ap_min, ap_max = num(row.get("ap_min_mm")), num(row.get("ap_max_mm"))
    ap = None
    passes = 1
    note = None
    if ap_max is not None:
        ap_sources = [
            shop.ref("A06_02", mode_id, "ap_min_mm"),
            shop.ref("A06_02", mode_id, "ap_max_mm"),
            *depth.sources,
        ]
        if cut is None or cut <= 0:
            ap = Value(
                value=ap_max,
                unit="мм",
                sources=ap_sources,
                derivation=f"глубина не определена по A02 — принято ap_max {fmt(ap_max)} мм",
            )
            note = "глубина резания не определена по A02"
        else:
            passes, value = split_passes(cut, ap_max)
            if ap_min is not None and value < ap_min:
                value = ap_min
                note = f"съём {fmt(cut)} мм меньше ap_min {fmt(ap_min)} мм"
            derivation = f"съём {fmt(cut)} мм ({depth.text}); ap ≤ {fmt(ap_max)} → {passes} прох. по {fmt(value)} мм"
            for label, other_cut, other_depth in others:
                if other_cut is None or other_cut <= 0:
                    continue
                other_passes, other_value = split_passes(other_cut, ap_max)
                derivation += (
                    f"; {label}: съём {fmt(other_cut)} мм ({other_depth.text}) → "
                    f"{other_passes} прох. по {fmt(other_value)} мм"
                )
                ap_sources.extend(other_depth.sources)
            ap = Value(value=value, unit="мм", sources=ap_sources, derivation=derivation)
    mode = Mode(cutting_resource_id=mode_id, policy=policy, n=n, F=feed, ap=ap, passes=passes)
    return mode, note


def cut_plan(shop: Shop, transition_ids: list[str], depth: Depth) -> dict[str, float | None]:
    """Съём по переходам операции.

    Черновой + чистовой переход одной глубины: чистовому оставляем ap_max его строки A06_02
    (допущение), черновому — остальное. Обработка плоскостей: каждый переход снимает свой
    припуск на сторону. Иначе каждый переход снимает всю глубину.
    """
    plan: dict[str, float | None] = dict.fromkeys(transition_ids, depth.value)
    if depth.value is None or depth.kind == "face":
        return plan
    cutting = [
        tid
        for tid in transition_ids
        if num(shop.kit.modes.get(shop.transition(tid).get("cutting_resource_id", ""), {}).get("ap_max_mm")) is not None
    ]
    finishing = [tid for tid in cutting if policy_of(shop.transition(tid).get("action", "")) == "finish"]
    roughing = [tid for tid in cutting if tid not in finishing]
    if finishing and roughing:
        finish_id = finishing[-1]
        mode_id = shop.transition(finish_id)["cutting_resource_id"]
        allowance = min(num(shop.kit.modes[mode_id]["ap_max_mm"]) or 0, depth.value)
        for tid in roughing:
            plan[tid] = round(depth.value - allowance, 6)
        for tid in finishing:
            plan[tid] = allowance
    return plan
