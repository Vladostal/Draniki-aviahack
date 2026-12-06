"""Проверки выполнимости «операция × станок» (A4). Каждая проверка — отдельная функция,
отказ получает код причины из общего списка (ARCHITECTURE.md §6).

Проверки станка, инструмента и режима относятся ко всей операции. Ширина, радиус, Ø,
вылет и позиционирование проверяются по каждому элементу: если не прошёл только часть
элементов, A4 возвращает `Infeasibility` с их fid, и A3 выносит в блокировку только их.
"""

from __future__ import annotations

import re

from cncplan.contracts.route import Candidate

from .facts import CBORE_ROOTS, Depth, ElementFacts, HoleLimit, OpFacts
from .models import CheckResult
from .modes import bounded_range
from .tables import BLIND_ALLOWANCE_MM, EXIT_ALLOWANCE_MM, Shop, fmt, num, split_list


def ok(check: str, text: str, element: ElementFacts | None = None) -> CheckResult:
    """Пройденная проверка; для проверки по элементу — с его id и fid."""
    return CheckResult(check=check, ok=True, text=text, **_where(element))


def fail(check: str, code: str, text: str, element: ElementFacts | None = None) -> CheckResult:
    """Непройденная проверка с кодом причины (ARCHITECTURE.md §6)."""
    return CheckResult(check=check, ok=False, reason_code=code, text=text, **_where(element))


def _where(element: ElementFacts | None) -> dict:
    """Поля elements/fids проверки: пусто — проверка всей операции."""
    if element is None:
        return {}
    return {"elements": [element.element_id], "fids": list(element.fids)}


def worst_or_failed(items: list[tuple[ElementFacts, CheckResult]]) -> list[CheckResult]:
    """Свёртка проверок по элементам: строка на каждый непрошедший элемент,
    а если прошли все — одна строка по самому жёсткому (первому в списке) элементу."""
    failed = [check for _, check in items if not check.ok]
    if failed or not items:
        return failed
    check = items[0][1]
    if len(items) > 1:
        check.text += f" — самый жёсткий из {len(items)} элементов"
    return [check]


def check_envelope(shop: Shop, machine_id: str, cutting: bool, bbox) -> CheckResult:
    """Заготовка (или готовая деталь для контроля) помещается в рабочую зону A05_01."""
    machine = shop.kit.machines.get(machine_id)
    if machine is None:
        return fail("envelope", "MACHINE_MISSING", f"станок {machine_id} отсутствует в A05_01")
    piece = shop.kit.order.blank if cutting else bbox
    size = f"{fmt(piece.x)}×{fmt(piece.y)}×{fmt(piece.z)}"
    zone = f"{fmt(machine.capacity_x_mm)}×{fmt(machine.capacity_y_mm)}×{fmt(machine.capacity_z_mm)}"
    name = "заготовка" if cutting else "деталь"
    if piece.fits(machine.capacity):
        return ok("envelope", f"{name} {size} ≤ зона {zone} (A05_01 {machine_id})")
    return fail("envelope", "ENVELOPE", f"{name} {size} не входит в зону {zone} (A05_01 {machine_id})")


def contour_forbidden(shop: Shop, machine_id: str) -> bool:
    """Ограничение станка в A05_01.constraints: контурное фрезерование недоступно."""
    text = shop.machines_raw.get(machine_id, {}).get("constraints", "").casefold()
    return bool(re.search(r"контурн\w*[^.]*недоступн", text))


def check_method(shop: Shop, op_code: str, machine_id: str) -> CheckResult:
    """Фрезерование требует контурной обработки и круговой интерполяции."""
    method = shop.operations_raw.get(op_code, {}).get("method", "")
    if "фрезер" in method.casefold() and contour_forbidden(shop, machine_id):
        return fail(
            "method",
            "METHOD_LIMIT",
            f"метод «{method}» (A05_02 {op_code}); у {machine_id} контур недоступен (A05_01.constraints)",
        )
    return ok("method", f"метод «{method or 'не указан'}» допустим на {machine_id}")


def check_transition(shop: Shop, tid: str, machine_id: str) -> list[CheckResult]:
    """Инструмент, державка, приспособление и строка режима одного перехода.

    Отсутствующая строка A05_03, A06_01 или A06_02 — отказ с понятной причиной, а не исключение.
    """
    kit = shop.kit
    if tid not in kit.transitions:
        return [fail("transition", "TRANSITION_MISSING", f"переход {tid} отсутствует в A05_03")]
    tr = kit.transitions[tid]
    results: list[CheckResult] = []
    tool_id = tr.get("tool_id", "")
    if tool_id and tool_id not in kit.resources:
        results.append(fail("tool_machine", "TOOL_MISSING", f"{tool_id} (переход {tid}) отсутствует в A06_01"))
    elif tool_id:
        allowed = shop.resource_machines(tool_id)
        results.append(
            ok("tool_machine", f"{tool_id}: {machine_id} ∈ A06_01.machine_ids {'|'.join(allowed)}")
            if machine_id in allowed
            else fail(
                "tool_machine",
                "TOOL_NOT_FOR_MACHINE",
                f"{tool_id} не разрешён на {machine_id} (A06_01: {'|'.join(allowed)})",
            )
        )
        holder = shop.holder_for(tool_id)
        if holder:
            h_allowed = shop.resource_machines(holder)
            results.append(
                ok("holder_machine", f"{holder} для {tool_id}: {machine_id} ∈ {'|'.join(h_allowed)}")
                if machine_id in h_allowed
                else fail(
                    "holder_machine",
                    "HOLDER_NOT_FOR_MACHINE",
                    f"{holder} не разрешён на {machine_id} (A06_01: {'|'.join(h_allowed)})",
                )
            )
    fixtures = split_list(tr.get("fixture_ids"))
    if fixtures:
        usable = [fx for fx in fixtures if machine_id in shop.resource_machines(fx)]
        missing = [fx for fx in fixtures if fx not in kit.resources]
        results.append(
            ok("fixture_machine", f"{'|'.join(usable)} разрешено на {machine_id} (A06_01)")
            if usable
            else fail(
                "fixture_machine",
                "FIXTURE_NOT_FOR_MACHINE",
                f"ни одно из {'|'.join(fixtures)} не разрешено на {machine_id} (A06_01"
                + (f"; нет строк {'|'.join(missing)})" if missing else ")"),
            )
        )
    mode_id = tr.get("cutting_resource_id", "")
    if mode_id:
        row = kit.modes.get(mode_id)
        if row is None:
            results.append(fail("mode_row", "MODE_MISSING", f"{mode_id} (переход {tid}) отсутствует в A06_02"))
        elif row.get("material", "").casefold() != kit.order.material.casefold():
            results.append(
                fail(
                    "mode_material",
                    "NO_MODE_FOR_MATERIAL",
                    f"{mode_id}: материал «{row.get('material')}» ≠ «{kit.order.material}» (Задание)",
                )
            )
        elif machine_id not in split_list(row.get("machine_ids")) or row.get("tool_id") != tool_id:
            results.append(
                fail("mode_row", "NO_MODE_ROW", f"{mode_id}: нет строки для {tool_id} на {machine_id} (A06_02)")
            )
        else:
            results.append(ok("mode_row", f"{mode_id}: {row['material']}, {tool_id}, {machine_id} (A06_02)"))
            n_lo, n_hi, n_text = bounded_range(shop, mode_id, machine_id, "n_min_rpm", "n_max_rpm", "max_spindle_rpm")
            results.append(
                ok("rpm_range", f"n {n_text} не пуст")
                if n_lo is not None and n_lo <= n_hi
                else fail("rpm_range", "RPM_RANGE_EMPTY", f"n {n_text} пуст")
            )
            f_lo, f_hi, f_text = bounded_range(
                shop, mode_id, machine_id, "feed_min_mm_min", "feed_max_mm_min", "max_feed_mm_min"
            )
            results.append(
                ok("feed_range", f"F {f_text} не пуст")
                if f_lo is not None and f_lo <= f_hi
                else fail("feed_range", "FEED_GT_MACHINE", f"F {f_text} пуст")
            )
    return results


def check_reach(shop: Shop, facts: OpFacts, transition_ids: list[str]) -> list[CheckResult]:
    """Вылет каждого режущего инструмента ≥ глубина, до которой он доходит в элементе, + запас.

    Для глухого элемента — его глубина от верха (A02), для сквозного — толщина детали (STEP)
    и выход, для плоскости — припуск на сторону. Если глубина не определена ни у одного
    элемента, берётся глубина операции.
    """
    results: list[CheckResult] = []
    targets: list[tuple[ElementFacts | None, Depth]] = [(e, e.depth) for e in facts.items if e.depth.value is not None]
    if not targets and facts.depth.value is not None:
        targets = [(None, facts.depth)]
    for tool_id in dict.fromkeys(
        shop.transition(t).get("tool_id", "") for t in transition_ids if shop.transition(t).get("cutting_resource_id")
    ):
        reach = num(shop.kit.resources.get(tool_id, {}).get("work_length_mm")) if tool_id else None
        if reach is None:
            continue
        items = []
        for element, depth in sorted(targets, key=lambda item: -(item[1].value + _allowance(item[1].kind))):
            allowance = _allowance(depth.kind)
            need = depth.value + allowance
            prefix = f"{element.label}: " if element else ""
            text = (
                f"{prefix}вылет {tool_id} {fmt(reach)} мм ≥ {fmt(depth.value)} + {fmt(allowance)} = {fmt(need)} мм "
                f"(A06_01.work_length_mm; {depth.text})"
            )
            items.append(
                (
                    element,
                    ok("reach", text, element)
                    if reach >= need
                    else fail("reach", "TOOL_REACH", text.replace("≥", "<", 1), element),
                )
            )
        results.extend(worst_or_failed(items))
    return results


def _allowance(kind: str) -> float:
    """Запас вылета: выход за нижнюю плоскость для сквозной обработки, иначе запас над глубиной."""
    return EXIT_ALLOWANCE_MM if kind == "through" else BLIND_ALLOWANCE_MM


def tool_diameters(shop: Shop, transition_ids: list[str]) -> list[tuple[str, float]]:
    """Режущие инструменты операции с диаметром из A06_01, без повторов, в порядке переходов."""
    result: dict[str, float] = {}
    for tid in transition_ids:
        tr = shop.transition(tid)
        tool_id = tr.get("tool_id", "")
        dia = num(shop.kit.resources.get(tool_id, {}).get("diameter_mm")) if tool_id else None
        if dia is not None and tr.get("cutting_resource_id"):
            result.setdefault(tool_id, dia)
    return list(result.items())


def check_geometry_fit(
    shop: Shop, facts: OpFacts, transition_ids: list[str], final_holes: set[str]
) -> list[CheckResult]:
    """Ширина закрытого кармана, радиус угла, диаметр отверстия и ступени против инструмента —
    отдельно по каждому элементу операции."""
    results: list[CheckResult] = []
    tools = tool_diameters(shop, transition_ids)
    if not tools:
        return results
    for tool_id, dia in tools:
        items = []
        for e in sorted((e for e in facts.items if e.closed_width), key=lambda e: e.closed_width.value):
            text = f"{e.label}: Ø{tool_id} {fmt(dia)} ≤ {e.closed_width.text}"
            items.append(
                (
                    e,
                    ok("width", text, e)
                    if dia <= e.closed_width.value
                    else fail("width", "TOOL_DIA_GT_WIDTH", text.replace("≤", ">", 1), e),
                )
            )
        results.extend(worst_or_failed(items))
    for tool_id, dia in tools:
        items = []
        for e in sorted((e for e in facts.items if e.corner_radius), key=lambda e: e.corner_radius.value):
            text = f"{e.label}: R{tool_id} {fmt(dia / 2)} ≤ {e.corner_radius.text}"
            items.append(
                (
                    e,
                    ok("corner_radius", text, e)
                    if dia / 2 <= e.corner_radius.value + 1e-9
                    else fail("corner_radius", "TOOL_R_GT_CORNER_R", text.replace("≤", ">", 1), e),
                )
            )
        results.extend(worst_or_failed(items))
    last_tool_id, last_dia = tools[-1]
    for e in facts.items:
        for hole in e.holes:
            results.append(check_hole(hole, e, last_tool_id, last_dia, final_holes))
    return results


def check_hole(hole: HoleLimit, element: ElementFacts, tool_id: str, dia: float, final_holes: set[str]) -> CheckResult:
    """Ø элемента против последнего инструмента операции.

    Ступень/цековка — Ø не меньше инструмента; окончательный Ø — инструмент в поле допуска;
    промежуточный Ø (размер формирует следующая операция) — инструмент меньше нижнего предела,
    остаётся припуск под развёртку.
    """
    lim = hole.limits
    span = f"[{fmt(lim.lower, lim.decimals)}; {fmt(lim.upper, lim.decimals)}]"
    if any(root in hole.feature_type.casefold() for root in CBORE_ROOTS):
        if lim.lower is not None and lim.lower + 1e-9 < dia:
            return fail(
                "cbore",
                "CBORE_DIA_LT_TOOL",
                f"Ø{hole.element_id} {span} меньше Ø{tool_id} {fmt(dia)} ({hole.requirement_id})",
                element,
            )
        how = "врезание" if abs((lim.nominal or 0) - dia) < 1e-9 else "круговая интерполяция"
        return ok("cbore", f"Ø{hole.element_id} {span} ≥ Ø{tool_id} {fmt(dia)}: {how}", element)
    if hole.requirement_id not in final_holes:
        stock = (lim.lower - dia) / 2
        text = (
            f"Ø{tool_id} {fmt(dia)} < Ø{hole.element_id} {fmt(lim.lower, lim.decimals)} ({hole.requirement_id}): "
            f"припуск под окончательную обработку ({fmt(lim.lower, lim.decimals)} − {fmt(dia)}) / 2 = "
            f"{fmt(round(stock, 4))} мм"
        )
        return (
            ok("allowance", text, element)
            if stock > 1e-9
            else fail("allowance", "NO_REAM_ALLOWANCE", text.replace("<", "≥", 1), element)
        )
    text = f"Ø{tool_id} {fmt(dia)} ∈ {span} мм ({hole.requirement_id})"
    inside = (lim.lower or 0) - 1e-9 <= dia <= (lim.upper if lim.upper is not None else dia) + 1e-9
    return (
        ok("hole_dia", text, element)
        if inside
        else fail("hole_dia", "NO_TOOL_FOR_DIA", text.replace("∈", "∉"), element)
    )


def check_positioning(shop: Shop, facts: OpFacts, machine_id: str) -> list[CheckResult]:
    """Точность позиционирования станка против позиционного допуска каждого элемента."""
    limit = shop.machine_max(machine_id, "positioning_limit_mm")
    if limit is None:
        return []
    items = []
    for e in sorted((e for e in facts.items if e.position_tol), key=lambda e: e.position_tol.value):
        ratio = e.position_tol.value / limit
        good = limit <= e.position_tol.value
        text = (
            f"{e.label}: positioning {fmt(limit)} мм (A05_01 {machine_id}) {'≤' if good else '>'} "
            f"{e.position_tol.text}; запас ×{fmt(round(ratio, 1))}"
        )
        items.append((e, ok("positioning", text, e) if good else fail("positioning", "POSITIONING_LIMIT", text, e)))
    return worst_or_failed(items)


def check_pair(
    shop: Shop, op_code: str, machine_id: str, transition_ids: list[str], facts: OpFacts, final_holes: set[str], bbox
) -> list[CheckResult]:
    """Все проверки пары «операция × станок»: общие для операции и по каждому элементу.

    Одинаковые проверки (тот же инструмент и режим в двух переходах) считаются один раз.
    """
    cutting = any(shop.transition(t).get("cutting_resource_id") for t in transition_ids)
    results = [check_envelope(shop, machine_id, cutting, bbox)]
    if cutting:
        results.append(check_method(shop, op_code, machine_id))
    for tid in transition_ids:
        results.extend(check_transition(shop, tid, machine_id))
    if cutting:
        results.extend(check_reach(shop, facts, transition_ids))
        results.extend(check_geometry_fit(shop, facts, transition_ids, final_holes))
        results.extend(check_positioning(shop, facts, machine_id))
    unique = {(c.check, c.text): c for c in results}
    return list(unique.values())


def a3_rejection(candidate: Candidate, reason: str | None = None) -> CheckResult:
    """Отказ, который уже выставил A3 (доступность, A05, зона, риск, ранее отказ A4) — с исходной причиной."""
    code = candidate.reason_code or "REJECTED_BY_A3"
    text = f"отклонён A3: {code}"
    if reason:
        text += f" — {reason}"
    return fail("a3_filter", code, text)
