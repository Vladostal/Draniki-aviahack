"""Проверки выполнимости «операция × станок» (A4). Каждая проверка — отдельная функция,
отказ получает код причины из общего списка (ARCHITECTURE.md §6).

Если проверка не прошла на станке, который выбрал A3, A4 возвращает `Infeasibility`
и раннер просит A3 перепланировать без этой пары.
"""

from __future__ import annotations

import re

from cncplan.contracts.route import Candidate

from .facts import CBORE_ROOTS, OpFacts
from .models import CheckResult
from .modes import bounded_range
from .tables import BLIND_ALLOWANCE_MM, EXIT_ALLOWANCE_MM, Shop, fmt, num, split_list

SERVICE_ENVELOPE = "bbox"  # для контроля и перемещения сравниваем готовую деталь, иначе заготовку


def ok(check: str, text: str) -> CheckResult:
    return CheckResult(check=check, ok=True, text=text)


def fail(check: str, code: str, text: str) -> CheckResult:
    return CheckResult(check=check, ok=False, reason_code=code, text=text)


def check_envelope(shop: Shop, machine_id: str, cutting: bool, bbox) -> CheckResult:
    """Заготовка (или готовая деталь для контроля) помещается в рабочую зону A05_01."""
    machine = shop.kit.machines[machine_id]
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
        return fail("method", "METHOD_LIMIT",
                    f"метод «{method}» (A05_02 {op_code}); у {machine_id} контур недоступен (A05_01.constraints)")
    return ok("method", f"метод «{method or 'не указан'}» допустим на {machine_id}")


def check_transition(shop: Shop, tid: str, machine_id: str, cut: float | None, depth_kind: str) -> list[CheckResult]:
    """Инструмент, державка, приспособление, строка режима и вылет одного перехода."""
    kit = shop.kit
    tr = kit.transitions[tid]
    results: list[CheckResult] = []
    tool_id = tr.get("tool_id", "")
    if tool_id:
        allowed = shop.resource_machines(tool_id)
        results.append(ok("tool_machine", f"{tool_id}: {machine_id} ∈ A06_01.machine_ids {'|'.join(allowed)}")
                       if machine_id in allowed else
                       fail("tool_machine", "TOOL_NOT_FOR_MACHINE",
                            f"{tool_id} не разрешён на {machine_id} (A06_01: {'|'.join(allowed)})"))
        holder = shop.holder_for(tool_id)
        if holder:
            h_allowed = shop.resource_machines(holder)
            results.append(ok("holder_machine", f"{holder} для {tool_id}: {machine_id} ∈ {'|'.join(h_allowed)}")
                           if machine_id in h_allowed else
                           fail("holder_machine", "HOLDER_NOT_FOR_MACHINE",
                                f"{holder} не разрешён на {machine_id} (A06_01: {'|'.join(h_allowed)})"))
    fixtures = split_list(tr.get("fixture_ids"))
    if fixtures:
        usable = [fx for fx in fixtures if machine_id in shop.resource_machines(fx)]
        results.append(ok("fixture_machine", f"{'|'.join(usable)} разрешено на {machine_id} (A06_01)")
                       if usable else
                       fail("fixture_machine", "FIXTURE_NOT_FOR_MACHINE",
                            f"ни одно из {'|'.join(fixtures)} не разрешено на {machine_id} (A06_01)"))
    mode_id = tr.get("cutting_resource_id", "")
    if mode_id:
        row = kit.modes.get(mode_id, {})
        if row.get("material", "").casefold() != kit.order.material.casefold():
            results.append(fail("mode_material", "NO_MODE_FOR_MATERIAL",
                                f"{mode_id}: материал «{row.get('material')}» ≠ «{kit.order.material}» (Задание)"))
        elif machine_id not in split_list(row.get("machine_ids")) or row.get("tool_id") != tool_id:
            results.append(fail("mode_row", "NO_MODE_ROW",
                                f"{mode_id}: нет строки для {tool_id} на {machine_id} (A06_02)"))
        else:
            results.append(ok("mode_row", f"{mode_id}: {row['material']}, {tool_id}, {machine_id} (A06_02)"))
            n_lo, n_hi, n_text = bounded_range(shop, mode_id, machine_id, "n_min_rpm", "n_max_rpm", "max_spindle_rpm")
            results.append(ok("rpm_range", f"n {n_text} не пуст") if n_lo is not None and n_lo <= n_hi else
                           fail("rpm_range", "RPM_RANGE_EMPTY", f"n {n_text} пуст"))
            f_lo, f_hi, f_text = bounded_range(shop, mode_id, machine_id, "feed_min_mm_min", "feed_max_mm_min",
                                               "max_feed_mm_min")
            results.append(ok("feed_range", f"F {f_text} не пуст") if f_lo is not None and f_lo <= f_hi else
                           fail("feed_range", "FEED_GT_MACHINE", f"F {f_text} пуст"))
    reach = num(kit.resources.get(tool_id, {}).get("work_length_mm")) if tool_id else None
    if reach is not None and cut is not None and mode_id:
        allowance = EXIT_ALLOWANCE_MM if depth_kind == "through" else BLIND_ALLOWANCE_MM
        need = cut + allowance
        text = f"вылет {tool_id} {fmt(reach)} мм ≥ {fmt(cut)} + {fmt(allowance)} = {fmt(need)} мм (A06_01.work_length_mm)"
        results.append(ok("reach", text) if reach >= need else
                       fail("reach", "TOOL_REACH", text.replace("≥", "<")))
    return results


def tool_diameters(shop: Shop, transition_ids: list[str]) -> list[tuple[str, float]]:
    """Режущие инструменты операции с диаметром из A06_01."""
    result = []
    for tid in transition_ids:
        tool_id = shop.kit.transitions[tid].get("tool_id", "")
        dia = num(shop.kit.resources.get(tool_id, {}).get("diameter_mm")) if tool_id else None
        if dia is not None and shop.kit.transitions[tid].get("cutting_resource_id"):
            result.append((tool_id, dia))
    return result


def check_geometry_fit(shop: Shop, facts: OpFacts, transition_ids: list[str], final_holes: set[str]) -> list[CheckResult]:
    """Ширина закрытого кармана, радиус угла, диаметр отверстия и ступени против инструмента."""
    results: list[CheckResult] = []
    tools = tool_diameters(shop, transition_ids)
    if not tools:
        return results
    if facts.closed_width is not None:
        for tool_id, dia in tools:
            text = f"Ø{tool_id} {fmt(dia)} ≤ {facts.closed_width.text}"
            results.append(ok("width", text) if dia <= facts.closed_width.value else
                           fail("width", "TOOL_DIA_GT_WIDTH", text.replace("≤", ">")))
    if facts.corner_radius is not None:
        for tool_id, dia in tools:
            text = f"R{tool_id} {fmt(dia / 2)} ≤ {facts.corner_radius.text}"
            results.append(ok("corner_radius", text) if dia / 2 <= facts.corner_radius.value + 1e-9 else
                           fail("corner_radius", "TOOL_R_GT_CORNER_R", text.replace("≤", ">")))
    last_tool_id, last_dia = tools[-1]
    for hole in facts.holes:
        lim = hole.limits
        span = f"[{fmt(lim.lower, lim.decimals)}; {fmt(lim.upper, lim.decimals)}]"
        is_cbore = any(root in hole.feature_type.casefold() for root in CBORE_ROOTS)
        if is_cbore:
            if lim.lower is not None and lim.lower + 1e-9 < last_dia:
                results.append(fail("cbore", "CBORE_DIA_LT_TOOL",
                                    f"Ø{hole.element_id} {span} меньше Ø{last_tool_id} {fmt(last_dia)} ({hole.requirement_id})"))
            else:
                how = "врезание" if abs((lim.nominal or 0) - last_dia) < 1e-9 else "круговая интерполяция"
                results.append(ok("cbore", f"Ø{hole.element_id} {span} ≥ Ø{last_tool_id} {fmt(last_dia)}: {how}"))
            continue
        if hole.requirement_id not in final_holes:
            continue
        text = f"Ø{last_tool_id} {fmt(last_dia)} ∈ {span} мм ({hole.requirement_id})"
        inside = (lim.lower or 0) - 1e-9 <= last_dia <= (lim.upper if lim.upper is not None else last_dia) + 1e-9
        results.append(ok("hole_dia", text) if inside else fail("hole_dia", "NO_TOOL_FOR_DIA", text.replace("∈", "∉")))
    return results


def check_positioning(shop: Shop, facts: OpFacts, machine_id: str) -> CheckResult | None:
    """Точность позиционирования станка против самого жёсткого позиционного допуска операции."""
    limit = shop.machine_max(machine_id, "positioning_limit_mm")
    if limit is None or facts.position_tol is None:
        return None
    ratio = facts.position_tol.value / limit
    text = (f"positioning {fmt(limit)} мм (A05_01 {machine_id}) ≤ {facts.position_tol.text}; "
            f"запас ×{fmt(round(ratio, 1))}")
    return ok("positioning", text) if limit <= facts.position_tol.value else fail("positioning", "POSITIONING_LIMIT", text)


def check_pair(shop: Shop, op_code: str, machine_id: str, transition_ids: list[str], facts: OpFacts,
               cuts: dict[str, float | None], final_holes: set[str], bbox) -> list[CheckResult]:
    """Все проверки пары «операция × станок»."""
    cutting = any(shop.kit.transitions[t].get("cutting_resource_id") for t in transition_ids)
    results = [check_envelope(shop, machine_id, cutting, bbox)]
    if cutting:
        results.append(check_method(shop, op_code, machine_id))
    for tid in transition_ids:
        results.extend(check_transition(shop, tid, machine_id, cuts.get(tid), facts.depth.kind))
    if cutting:
        results.extend(check_geometry_fit(shop, facts, transition_ids, final_holes))
        position = check_positioning(shop, facts, machine_id)
        if position:
            results.append(position)
    return results


def a3_rejection(candidate: Candidate) -> CheckResult:
    """Отказ, который уже выставил A3 (доступность, A05, зона, риск)."""
    return fail("a3_filter", candidate.reason_code or "REJECTED_BY_A3",
                f"отклонён A3: {candidate.reason_code or 'без кода'}")
