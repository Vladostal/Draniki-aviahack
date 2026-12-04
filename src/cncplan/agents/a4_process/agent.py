"""A4. Переходы, оснастка, режимы и контроль по маршруту A3.

Вход: маршрут A3, геометрия A2, правила A1, справочники A05/A06 и требования A02.
Выход: ОК обработки, ОК технического контроля, таблица «Обоснование выполнимости»
и список невыполнимых пар «операция × станок», который раннер возвращает A3.
Решения принимает только этот детерминированный код; LLM здесь не используется.

Подключение к раннеру: `--agent A4=cncplan.agents.a4_process.agent:run`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.route import Infeasibility, ProcessPlan, RouteOperation, RoutePlan

from .facts import OpFacts, op_facts
from .feasibility import a3_rejection, check_pair
from .inspection import build_lines
from .models import FeasibilityRow, InspectionCard, InspectionLine, OpCard, Transition, Value
from .modes import cut_plan, policy_of, select_mode
from .tables import (
    BLIND_ALLOWANCE_MM, EXIT_ALLOWANCE_MM, INSTRUMENT_RATIO_MIN, Shop, fmt, split_list,
)

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext

VERSION = "0.1"
# Какие правила A04 печатаются в строке «Применённые правила» каждой карты.
CARD_RULES = ("N01", "N03", "N06", "U01", "U02", "U03", "U05")
INSPECTION_RULES = ("N01", "N04", "U01", "U02", "U04")


def card_id(op: RouteOperation) -> str:
    """Номер карты = номер операции маршрута (U04): «ОК-040»."""
    return f"ОК-{op.seq}"


def inspection_id(op: RouteOperation) -> str:
    """Номер ОК технического контроля: «ОК-ТК-110»."""
    return f"ОК-ТК-{op.seq}"


def rules_line(applicable: set[str], wanted: tuple[str, ...]) -> str:
    """«Применённые правила: N03, N06, …» — только пункты, которые A1 признал применимыми."""
    ids = [rule for rule in wanted if rule in applicable]
    return "Применённые правила A04: " + (", ".join(ids) if ids else "нет данных A1")


def setup_text(shop: Shop, machine_id: str, facts: OpFacts, transition_ids: list[str]) -> str:
    """Установ и базы (N06): приспособление, опоры и упоры по схеме 3-2-1."""
    kit = shop.kit
    bases = [name for name, _ in shop.base_elements()] or ["A", "B", "C"]
    primary, rest = bases[0], bases[1:]
    fixtures = []
    for tid in transition_ids:
        for fx in split_list(kit.transitions[tid].get("fixture_ids")):
            if machine_id in shop.resource_machines(fx) and fx not in fixtures:
                fixtures.append(fx)
    fixture_text = "; ".join(f"{fx} — {kit.resources[fx].get('description', '')}" for fx in fixtures) or "приспособление не задано"
    actions = [kit.transitions[t].get("action", "") for t in transition_ids]
    stops = " и ".join(rest)
    if facts.side == "-Z":
        return (f"{fixture_text}. Переустанов: сторона {primary} вверх, опора на обработанную противоположную "
                f"плоскость вне зон обработки, упоры {stops}; привязка по оси соосного элемента. "
                f"Погрешность переноса баз — см. вопросы.")
    if any("переустанов" in a.casefold() for a in actions[1:]):
        return (f"{fixture_text}. Установ 1: опора на параллельные подкладки, зажим по боковым граням, "
                f"обработка плоскости {primary}. Установ 2: переустанов на {primary} как технологическую базу, "
                f"обработка противоположной плоскости в размер.")
    points = ["3 точки", "2 точки", "1 точка"]
    scheme = ", ".join(f"{name} ({points[i] if i < 3 else 'упор'})" for i, name in enumerate(bases))
    return f"{fixture_text}. Схема 3-2-1: опора на {scheme}; прижимы сверху вне зоны обработки."


def assign_requirements(shop: Shop, transition_ids: list[str], rows) -> dict[str, list[str]]:
    """Распределяет строки A02 операции по переходам.

    Если в тексте перехода названа плоскость («Обработать плоскость A»), строки этого элемента
    идут в него. Остальные — в последний переход с резанием (он формирует размер).
    """
    kit = shop.kit
    result: dict[str, list[str]] = {tid: [] for tid in transition_ids}
    named: dict[str, str] = {}
    for tid in transition_ids:
        match = re.search(r"плоскост\w*\s+([A-ZА-Я])\b", kit.transitions[tid].get("action", ""))
        if match:
            named[match.group(1)] = tid
    cutting = [t for t in transition_ids if kit.transitions[t].get("cutting_resource_id")]
    last = (cutting or transition_ids)[-1]
    for rq, row in rows:
        result[named.get(row["element_id"], last)].append(rq)
    return result


def transition_control(lines: dict[str, InspectionLine], tk_id: str, rqs: list[str], cutting: bool,
                       cut: float | None, finish_next: bool, later_cards: list[str] | None = None) -> str:
    """Графа «Требование и контроль»: требование A02 с пределами и ссылка на строку ОК ТК."""
    if not rqs and cutting and later_cards:
        return f"Промежуточный размер; окончательный размер и контроль — в {', '.join(later_cards)}"
    if rqs:
        parts = []
        for rq in rqs:
            line = lines.get(rq)
            if line is None:
                continue
            si = f", {line.instrument_id}" if line.instrument_id else ""
            parts.append(f"{rq} {line.element_id} {line.parameter}: {line.criterion_text} → {tk_id} п.{line.line_no}{si}")
        return "\n".join(parts)
    if cutting and finish_next:
        return f"Черновой переход, съём {fmt(cut)} мм; размер обеспечивает чистовой переход"
    if cutting:
        return "Промежуточный переход; контроль по окончании операции"
    return "Визуально: базирование, закрепление, свободный выход инструмента"


def build_card(shop: Shop, op: RouteOperation, facts: OpFacts, lines: dict[str, InspectionLine], tk_id: str,
               applicable: set[str], last_op: dict[str, str]) -> tuple[OpCard, list[str]]:
    """Операционная карта обработки на станке, выбранном A3.

    Требование A02 печатается в той операции, которая формирует размер последней
    (`last_op`): например, Ø под развёртку — в развёртывании, а не в предварительном сверлении.
    """
    kit = shop.kit
    machine_id = op.machine_id
    tids = list(kit.operations[op.op_code].transition_ids)
    cuts = cut_plan(shop, tids, facts.depth)
    owned = [(rq, row) for rq, row in facts.rows if last_op.get(rq, op.seq) == op.seq]
    later = sorted({last_op[rq] for rq, _ in facts.rows if last_op.get(rq, op.seq) != op.seq})
    per_transition = assign_requirements(shop, tids, owned)
    notes: list[str] = []
    transitions = []
    for index, tid in enumerate(tids, 1):
        tr = kit.transitions[tid]
        tool_id = tr.get("tool_id") or None
        holder_id = shop.holder_for(tool_id) if tool_id else None
        fixtures = [fx for fx in split_list(tr.get("fixture_ids")) if machine_id in shop.resource_machines(fx)]
        tooling = " + ".join(x for x in (tool_id, holder_id) if x)
        tooling_text = ", ".join(x for x in (tooling, ", ".join(fixtures)) if x) or "—"
        mode, note = select_mode(shop, tid, machine_id, cuts.get(tid), facts.depth)
        if note and mode is not None:
            notes.append(f"{tid}: {note}")
        compat = ""
        if mode is not None and tool_id:
            row = kit.modes[mode.cutting_resource_id]
            compat = (f"{tool_id} (A06_01: {kit.resources[tool_id].get('machine_ids')}) · "
                      f"{mode.cutting_resource_id} ({row.get('material')}; {row.get('machine_ids')}) · "
                      f"{mode.n.derivation}")
        cutting = bool(tr.get("cutting_resource_id"))
        later_finish = any(policy_of(kit.transitions[t].get("action", "")) == "finish" for t in tids[index:])
        sources = [shop.ref("A05_03", tid)]
        if tool_id:
            sources.append(shop.ref("A06_01", tool_id))
        transitions.append(Transition(
            tr_no=f"{index:02d}", tid=tid, text=tr.get("action", ""), tool_id=tool_id, holder_id=holder_id,
            fixture_ids=fixtures, tooling_text=tooling_text, mode=mode,
            mode_note=None if mode else note, compat_line=compat,
            requirement_refs=per_transition[tid],
            control_text=transition_control(lines, tk_id, per_transition[tid], cutting, cuts.get(tid), later_finish,
                                            [f"ОК-{seq}" for seq in later] if tid == tids[-1] else []),
            sources=sources,
        ))
    op_row = shop.operations_raw.get(op.op_code, {})
    control = op_row.get("control", "")
    ids = op_row.get("measurement_ids", "")
    chosen = next((c for c in op.candidates if c.machine == machine_id), None)
    risk = ""
    if chosen and chosen.risk is not None:
        risk = f"Риск отказа {machine_id} на 24 ч: {chosen.risk:.3f} ({chosen.level or 'уровень не задан'}, A6)."
    if op.decision.risk_effect:
        risk = (risk + " " + op.decision.risk_effect).strip()
    if op.status == "conditional":
        risk = (risk + f" Назначение условное: {op.reason_code}, см. вопросы.").strip()
    tools = sorted({t.tool_id for t in transitions if t.tool_id})
    modes = sorted({t.mode.cutting_resource_id for t in transitions if t.mode})
    sources_line = "Источники: " + "; ".join(filter(None, [
        f"A05_02 {op.op_code}", f"A05_03 {', '.join(tids)}",
        f"A06_01 {', '.join(tools)}" if tools else "", f"A06_02 {', '.join(modes)}" if modes else "",
        f"A05_01 {machine_id}", f"A02 {', '.join(op.requirement_ids)}" if op.requirement_ids else "",
    ]))
    card = OpCard(
        card_id=card_id(op), seq=op.seq, op_code=op.op_code, op_name=op.name, machine=machine_id,
        workplace=op.workplace, status=op.status, setup_text=setup_text(shop, machine_id, facts, tids),
        transitions=transitions,
        op_control=f"Операционный контроль: {control} ({ids or 'СИ не указаны'}; A05_02 {op.op_code})" if control else "",
        requirement_ids=op.requirement_ids,
        t_pz=Value(value=op.t_pz, unit="мин", sources=[shop.ref("A05_02", op.op_code, "setup_min_per_batch")],
                   derivation="Тпз на партию по A05_02"),
        t_sht=Value(value=op.t_sht, unit="мин", sources=[shop.ref("A05_02", op.op_code, "piece_min")],
                    derivation="Тшт по A05_02"),
        risk_note=risk, sources_line=sources_line, rules_line=rules_line(applicable, CARD_RULES),
    )
    return card, notes


def blocked_card(op: RouteOperation, applicable: set[str]) -> OpCard:
    """Лист-заглушка для операции без станка: причина и затронутые требования."""
    return OpCard(
        card_id=card_id(op), seq=op.seq, op_code=op.op_code, op_name=op.name, machine=None, workplace=None,
        status="blocked", block_reason=op.reason_code or "BLOCKED",
        requirement_ids=op.requirement_ids,
        feasibility_text="; ".join(f"{c.machine}: {c.reason_code}" for c in op.candidates if c.reason_code),
        rules_line=rules_line(applicable, ("U03", "U04")),
    )


def last_forming_ops(route: RoutePlan) -> dict[str, str]:
    """Для каждой строки A02 — номер последней операции обработки, к которой её привязал A3."""
    last: dict[str, str] = {}
    for op in route.ops:
        if op.op_code in (None, "OP15", "OP80") or op.machine_id is None:
            continue
        for rq in op.requirement_ids:
            last[rq] = op.seq
    return last


def run(ctx: "RunContext") -> Envelope[ProcessPlan]:
    """Входная точка A4 для раннера."""
    kit = ctx.kit
    shop = Shop(kit)
    route: RoutePlan = ctx.results["A3"].payload
    geometry = ctx.results["A2"].payload
    norms = ctx.results.get("A1")
    applicable = {rule.rule_id for rule in norms.payload.rules} if norms else set()

    inspection_op = next((op for op in route.ops if op.op_code == "OP80"), None)
    tk_id = inspection_id(inspection_op) if inspection_op else "ОК-ТК"
    lines, questions = build_lines(shop)
    by_rq = {line.requirement_id: line for line in lines}
    last_op = last_forming_ops(route)

    cards: list[OpCard] = []
    blocked: list[OpCard] = []
    transfers: list[dict] = []
    feasibility: list[FeasibilityRow] = []
    infeasible: list[Infeasibility] = []
    issues: list[str] = []
    depth_unknown: list[str] = []

    for op in route.ops:
        if op.status == "blocked" or op.machine_id is None or op.op_code is None:
            blocked.append(blocked_card(op, applicable))
            continue
        if op.op_code == "OP15":
            transfers.append({"seq": op.seq, "op_code": op.op_code, "machine": op.machine_id, "key": op.key})
            continue
        if op.op_code == "OP80":
            continue
        tids = list(kit.operations[op.op_code].transition_ids)
        actions = [kit.transitions[t].get("action", "") for t in tids]
        facts = op_facts(shop, geometry, op.requirement_ids, op.features, actions)
        cuts = cut_plan(shop, tids, facts.depth)
        final_holes = {rq for rq, seq in last_op.items() if seq == op.seq}
        if facts.depth.value is None and any(kit.modes.get(kit.transitions[t].get("cutting_resource_id", ""), {})
                                             .get("ap_max_mm") for t in tids):
            depth_unknown.append(op.seq)
        for candidate in op.candidates:
            if candidate.verdict == "rejected":
                if kit.machines[candidate.machine].max_spindle_rpm is None:
                    continue  # контроль и перемещение — не станки резания, строка ничего не объясняет
                feasibility.append(FeasibilityRow(
                    seq=op.seq, op_code=op.op_code, machine_id=candidate.machine, chosen=False,
                    verdict="отклонён A3", reason_codes=[candidate.reason_code or "REJECTED_BY_A3"],
                    checks=[a3_rejection(candidate)],
                ))
                continue
            checks = check_pair(shop, op.op_code, candidate.machine, tids, facts, cuts, final_holes, geometry.bbox)
            failed = [c for c in checks if not c.ok]
            chosen = candidate.machine == op.machine_id
            feasibility.append(FeasibilityRow(
                seq=op.seq, op_code=op.op_code, machine_id=candidate.machine, chosen=chosen,
                verdict="невыполнима" if failed else "выполнима",
                reason_codes=[c.reason_code for c in failed if c.reason_code], checks=checks,
            ))
            if chosen and failed:
                infeasible.append(Infeasibility(
                    op_code=op.op_code, machine_id=candidate.machine, reason_code=failed[0].reason_code or "A4",
                    evidence=[c.text for c in failed],
                ))
                issues.append(f"A4 → A3: {op.seq} {op.op_code} на {candidate.machine} невыполнима "
                              f"({', '.join(c.reason_code or '' for c in failed)})")
        card, notes = build_card(shop, op, facts, by_rq, tk_id, applicable, last_op)
        chosen_row = next((r for r in feasibility if r.seq == op.seq and r.chosen), None)
        if chosen_row:
            passed = sum(c.ok for c in chosen_row.checks)
            card.feasibility_text = (
                f"Выполнимость на {op.machine_id}: {passed} из {len(chosen_row.checks)} проверок пройдено"
                + ("" if chosen_row.verdict == "выполнима" else f"; отказ: {', '.join(chosen_row.reason_codes)}")
            )
        issues.extend(notes)
        cards.append(card)

    inspection = InspectionCard(
        card_id=tk_id, seq=inspection_op.seq if inspection_op else "",
        op_code="OP80", workplace=inspection_op.workplace if inspection_op else None,
        machine=inspection_op.machine_id if inspection_op else None, lines=lines,
        rules_line=rules_line(applicable, INSPECTION_RULES),
    )
    if inspection_op and inspection_op.machine_id:
        fixtures = [fx for t in kit.operations["OP80"].transition_ids
                    for fx in split_list(kit.transitions[t].get("fixture_ids"))]
        bases = ", ".join(name for name, _ in shop.base_elements()) or "A, B, C"
        inspection.setup_text = (
            "; ".join(f"{fx} — {kit.resources.get(fx, {}).get('description', '')}" for fx in dict.fromkeys(fixtures))
            + f". Измерения от баз {bases} (U01)."
        )
        inspection.t_pz = Value(value=inspection_op.t_pz, unit="мин",
                                sources=[shop.ref("A05_02", "OP80", "setup_min_per_batch")])
        inspection.t_sht = Value(value=inspection_op.t_sht, unit="мин",
                                 sources=[shop.ref("A05_02", "OP80", "piece_min")])

    coverage: dict[str, list[str]] = {rq: [] for rq in kit.requirements}
    for card in cards:
        for tr in card.transitions:
            for rq in tr.requirement_refs:
                coverage[rq].append(f"{card.card_id} пер.{tr.tr_no}")
    for line in lines:
        coverage[line.requirement_id].append(f"{tk_id} п.{line.line_no}")

    assumptions = [
        "Значение n и F внутри диапазона A06_02 ∩ пределы станка A05_01: для переходов «Чистовая…» и "
        "«Развернуть…» n на 2/3 диапазона, F на 1/3; для остальных — середина (U05, учебные нормы).",
        "Черновой и чистовой переходы одной поверхности: чистовому оставлен съём ap_max его строки A06_02.",
        f"Вылет инструмента: глубина + {fmt(BLIND_ALLOWANCE_MM)} мм для глухих элементов, "
        f"толщина + {fmt(EXIT_ALLOWANCE_MM)} мм на выход для сквозной обработки.",
        f"Средство измерений пригодно, если допуск не меньше {fmt(INSTRUMENT_RATIO_MIN)} шагов (погрешностей) СИ.",
    ]
    questions.append(Question(
        qid="A4-POLICY", origin_agent="A4", severity="info",
        text="Режимы выбраны внутри диапазонов A06_02 по учебной политике (чистовые — n выше, F ниже середины).",
        what_to_clarify="Подтвердить политику выбора значения внутри диапазона",
        default_assumed=assumptions[0],
    ))
    questions.append(Question(
        qid="A4-SI-RATIO", origin_agent="A4", severity="info",
        text=f"Пригодность СИ проверена по отношению допуск / шаг ≥ {fmt(INSTRUMENT_RATIO_MIN)}.",
        what_to_clarify="Подтвердить порог или задать свой", default_assumed=assumptions[3],
    ))
    if depth_unknown:
        questions.append(Question(
            qid="A4-DEPTH", origin_agent="A4", severity="warn",
            text="Глубина резания не определяется по A02 для операций " + ", ".join(depth_unknown) + ".",
            affected_ops=depth_unknown, what_to_clarify="Глубина и число проходов",
            default_assumed="ap = ap_max строки A06_02, 1 проход",
        ))

    payload = ProcessPlan(
        op_cards=[c.model_dump(mode="json") for c in cards],
        inspection_card=inspection.model_dump(mode="json"),
        infeasible=infeasible,
        blocked_cards=[c.model_dump(mode="json") for c in blocked],
        transfers=transfers,
        feasibility_table=[r.model_dump(mode="json") for r in feasibility],
        coverage=coverage,
        assumptions=assumptions,
        iteration=route.iteration,
    )
    used = ("A02", "A05_01", "A05_02", "A05_03", "A06_01", "A06_02", "step", "order")
    return Envelope[ProcessPlan](
        agent="A4", version=VERSION, payload=payload, issues=issues, questions=questions,
        sources=[kit.files[key] for key in used if key in kit.files],
    )


