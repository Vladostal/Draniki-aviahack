"""A4. Переходы, оснастка, режимы и контроль по маршруту A3.

Вход: маршрут A3, геометрия A2, правила A1, справочники A05/A06 и требования A02.
Выход: ОК обработки, ОК технического контроля, таблица «Обоснование выполнимости»
и список отказов (`Infeasibility`: вся операция на станке или только часть элементов),
который раннер возвращает A3. Журнал отказов (`refusal_log`) переходит из итерации в
итерацию, поэтому в итоговых картах и вопросах видна исходная причина отказа.
Решения принимает только этот детерминированный код; LLM здесь не используется.

Подключение к раннеру: `--agent A4=cncplan.agents.a4_process.agent:run`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.forecast import format_risk
from cncplan.contracts.route import Candidate, Infeasibility, ProcessPlan, RouteOperation, RoutePlan

from .facts import Depth, OpFacts, op_facts
from .feasibility import a3_rejection, check_pair
from .inspection import build_lines
from .models import CheckResult, FeasibilityRow, InspectionCard, InspectionLine, OpCard, Transition, Value
from .modes import cut_plan, policy_of, select_mode
from .tables import (
    BLIND_ALLOWANCE_MM,
    EXIT_ALLOWANCE_MM,
    INSTRUMENT_RATIO_MIN,
    Shop,
    fmt,
    split_list,
)

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext

VERSION = "0.1"
# Какие правила A04 печатаются в строке «Применённые правила» каждой карты.
CARD_RULES = ("N01", "N03", "N06", "U01", "U02", "U03", "U05")
INSPECTION_RULES = ("N01", "N04", "U01", "U02", "U04")
# Коды отказа, которыми A3 помечает станок после возврата от A4.
A4_REJECTIONS = ("BANNED_BY_A4", "REJECTED_BY_A4")
# Что уточнить у технолога по коду причины отказа A4 (ARCHITECTURE.md §6).
CLARIFY = {
    "TOOL_DIA_GT_WIDTH": "Инструмент меньшего диаметра (строки A06_01/A06_02) или изменение размера элемента",
    "TOOL_R_GT_CORNER_R": "Инструмент меньшего радиуса (строки A06_01/A06_02) или увеличение радиуса угла",
    "NO_TOOL_FOR_DIA": "Инструмент под заданный диаметр или изменение допуска",
    "NO_REAM_ALLOWANCE": "Диаметр предварительного инструмента под окончательную обработку",
    "CBORE_DIA_LT_TOOL": "Инструмент меньшего диаметра для ступени",
    "TOOL_REACH": "Инструмент с большим вылетом (A06_01.work_length_mm) или обработка с двух сторон",
    "POSITIONING_LIMIT": "Станок с точностью позиционирования не хуже допуска или изменение допуска",
    "RPM_RANGE_EMPTY": "Станок с подходящим пределом оборотов или другая строка режима A06_02",
    "FEED_GT_MACHINE": "Станок с подходящим пределом подачи или другая строка режима A06_02",
    "TOOL_MISSING": "Инструмент для перехода: строка в A06_01 отсутствует",
    "MODE_MISSING": "Режим резания для перехода: строка в A06_02 отсутствует",
    "TRANSITION_MISSING": "Переход операции: строка в A05_03 отсутствует",
    "MACHINE_MISSING": "Станок для операции: строка в A05_01 отсутствует",
}
# Уровень риска A6 по-русски для графы риска в ОК.
LEVEL_RU = {"low": "низкий", "medium": "средний", "high": "высокий", "unknown": "не определён"}
REASON_CODES = (
    *CLARIFY,
    "ENVELOPE",
    "METHOD_LIMIT",
    "TOOL_NOT_FOR_MACHINE",
    "HOLDER_NOT_FOR_MACHINE",
    "FIXTURE_NOT_FOR_MACHINE",
    "NO_MODE_FOR_MATERIAL",
    "NO_MODE_ROW",
)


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


def formed_bases(shop: Shop, rows) -> list[str]:
    """Базы A02 (feature_type «Базовая поверхность»), которые формирует операция: элементы её строк A02."""
    names = [name for name, _ in shop.base_elements()]
    elements = {row["element_id"] for _, row in rows}
    return [name for name in names if name in elements]


def setup_text(
    shop: Shop,
    machine_id: str,
    facts: OpFacts,
    transition_ids: list[str],
    rebase_qid: str | None = None,
    ready: set[str] | None = None,
) -> str:
    """Установ и базы (N06): приспособление, опоры и упоры по схеме 3-2-1.

    `ready` — базы, сформированные предшествующими операциями маршрута (None — считать готовыми
    все базы, кроме формируемых здесь). Опираться можно только на готовые базы: базы, которые
    формирует сама операция или ещё не сформированные, заменяются необработанными гранями
    заготовки (черновые базы).
    """
    kit = shop.kit
    bases = [name for name, _ in shop.base_elements()] or ["A", "B", "C"]
    primary, rest = bases[0], bases[1:]
    fixtures = []
    for tid in transition_ids:
        for fx in split_list(shop.transition(tid).get("fixture_ids")):
            if machine_id in shop.resource_machines(fx) and fx not in fixtures:
                fixtures.append(fx)
    fixture_text = (
        "; ".join(f"{fx} — {kit.resources[fx].get('description', '')}" for fx in fixtures) or "приспособление не задано"
    )
    actions = [shop.transition(t).get("action", "") for t in transition_ids]
    stops = " и ".join(rest)
    if facts.side == "-Z":
        return (
            f"{fixture_text}. Переустанов: сторона {primary} вверх, опора на обработанную противоположную "
            f"плоскость вне зон обработки, упоры {stops}; привязка по оси соосного элемента. "
            f"Погрешность переноса баз — см. вопрос {rebase_qid}."
        )
    if any("переустанов" in a.casefold() for a in actions[1:]):
        return (
            f"{fixture_text}. Установ 1: опора на параллельные подкладки, зажим по боковым граням, "
            f"обработка плоскости {primary}. Установ 2: переустанов на {primary} как технологическую базу, "
            f"обработка противоположной плоскости в размер."
        )
    points = ["3 точки", "2 точки", "1 точка"]
    here = formed_bases(shop, facts.rows)
    pending = [name for name in bases if name in here or (ready is not None and name not in ready)]
    if pending:
        # Операция до формирования баз или сама их формирует: схема 3-2-1 только на готовые базы.
        support = (
            f"опора на параллельные подкладки по необработанной плоскости заготовки вместо {primary} (черновая база)"
            if primary in pending
            else f"опора на {primary} (3 точки, база готова)"
        )
        stops = [
            f"упор {name} ({points[i] if i < 3 else 'упор'})"
            for i, name in enumerate(bases)
            if i and name not in pending
        ]
        rough = [name for name in rest if name in pending]
        if rough:
            stops.append(f"упоры по необработанным боковым граням заготовки вместо {' и '.join(rough)} (черновые базы)")
        notes = []
        if here:
            notes.append(f"базы {', '.join(here)} формируются в этой операции")
        later = [name for name in pending if name not in here]
        if later:
            notes.append(f"базы {', '.join(later)} ещё не сформированы")
        return (
            f"{fixture_text}. Базирование на готовые и черновые базы: {'; '.join([support, *stops])}; "
            f"{'; '.join(notes)}; прижимы сверху вне контура обработки."
        )
    scheme = ", ".join(f"{name} ({points[i] if i < 3 else 'упор'})" for i, name in enumerate(bases))
    return f"{fixture_text}. Схема 3-2-1: опора на {scheme}; прижимы сверху вне зоны обработки."


def assign_requirements(shop: Shop, transition_ids: list[str], rows) -> dict[str, list[str]]:
    """Распределяет строки A02 операции по переходам.

    Если в тексте перехода названа плоскость («Обработать плоскость A»), строки этого элемента
    идут в него. Остальные — в последний переход с резанием (он формирует размер).
    """
    result: dict[str, list[str]] = {tid: [] for tid in transition_ids}
    named: dict[str, str] = {}
    for tid in transition_ids:
        match = re.search(r"плоскост\w*\s+([A-ZА-Я])\b", shop.transition(tid).get("action", ""))
        if match:
            named[match.group(1)] = tid
    cutting = [t for t in transition_ids if shop.transition(t).get("cutting_resource_id")]
    last = (cutting or transition_ids)[-1]
    for rq, row in rows:
        result[named.get(row["element_id"], last)].append(rq)
    return result


def transition_control(
    lines: dict[str, InspectionLine],
    tk_id: str,
    rqs: list[str],
    cutting: bool,
    cut: float | None,
    finish_next: bool,
    later_cards: list[str] | None = None,
    tk_blocked: str | None = None,
) -> str:
    """Графа «Требование и контроль»: требование A02 с пределами и ссылка на строку ОК ТК.

    Если ОК ТК заблокирована (`tk_blocked` — причина), ссылка заменяется пометкой, что контроль не назначен.
    """
    if not rqs and cutting and later_cards:
        return f"Промежуточный размер; окончательный размер и контроль — в {', '.join(later_cards)}"
    if rqs:
        parts = []
        for rq in rqs:
            line = lines.get(rq)
            if line is None:
                continue
            if tk_blocked:
                parts.append(
                    f"{rq} {line.element_id} {line.parameter}: {line.criterion_text} → контроль не назначен: "
                    f"{tk_id} заблокирована ({tk_blocked})"
                )
                continue
            si = f", {line.instrument_id}" if line.instrument_id else ""
            parts.append(
                f"{rq} {line.element_id} {line.parameter}: {line.criterion_text} → {tk_id} п.{line.line_no}{si}"
            )
        return "\n".join(parts)
    if cutting and finish_next:
        return f"Черновой переход, съём {fmt(cut)} мм; размер обеспечивает чистовой переход"
    if cutting:
        return "Промежуточный переход; контроль по окончании операции"
    return "Визуально: базирование, закрепление, свободный выход инструмента"


def other_depths(shop: Shop, facts: OpFacts, tids: list[str]) -> list[tuple[str, dict[str, float | None], Depth]]:
    """Остальные глухие элементы операции (кроме самого глубокого): их съём по переходам для вывода ap."""
    result = []
    if facts.depth.kind != "blind":
        return result
    for element in facts.items:
        depth = element.depth
        if depth.kind == "blind" and depth.value is not None and depth.text != facts.depth.text:
            result.append((element.label, cut_plan(shop, tids, depth), depth))
    return result


def build_card(
    shop: Shop,
    op: RouteOperation,
    facts: OpFacts,
    lines: dict[str, InspectionLine],
    tk_id: str,
    applicable: set[str],
    last_op: dict[str, str],
    tk_blocked: str | None = None,
    ready: set[str] | None = None,
) -> tuple[OpCard, list[str]]:
    """Операционная карта обработки на станке, выбранном A3.

    `ready` — базы, сформированные предшествующими операциями (для схемы базирования).

    Требование A02 печатается в той операции, которая формирует размер последней
    (`last_op`): например, Ø под развёртку — в развёртывании, а не в предварительном сверлении.
    """
    kit = shop.kit
    machine_id = op.machine_id
    tids = shop.transition_ids(op.op_code)
    cuts = cut_plan(shop, tids, facts.depth)
    others = other_depths(shop, facts, tids)
    owned = [(rq, row) for rq, row in facts.rows if last_op.get(rq, op.seq) == op.seq]
    later = sorted({last_op[rq] for rq, _ in facts.rows if last_op.get(rq, op.seq) != op.seq})
    per_transition = assign_requirements(shop, tids, owned)
    notes: list[str] = []
    transitions = []
    for index, tid in enumerate(tids, 1):
        tr = shop.transition(tid)
        tool_id = tr.get("tool_id") or None
        holder_id = shop.holder_for(tool_id) if tool_id else None
        fixtures = [fx for fx in split_list(tr.get("fixture_ids")) if machine_id in shop.resource_machines(fx)]
        tooling = " + ".join(x for x in (tool_id, holder_id) if x)
        tooling_text = ", ".join(x for x in (tooling, ", ".join(fixtures)) if x) or "—"
        mode, note = select_mode(
            shop,
            tid,
            machine_id,
            cuts.get(tid),
            facts.depth,
            [(label, plan.get(tid), depth) for label, plan, depth in others],
        )
        if note and mode is not None:
            notes.append(f"{tid}: {note}")
        compat = ""
        if mode is not None and tool_id:
            row = kit.modes[mode.cutting_resource_id]
            compat = (
                f"{tool_id} (A06_01: {kit.resources.get(tool_id, {}).get('machine_ids')}) · "
                f"{mode.cutting_resource_id} ({row.get('material')}; {row.get('machine_ids')}) · "
                f"{mode.n.derivation}"
            )
        cutting = bool(tr.get("cutting_resource_id"))
        later_finish = any(policy_of(shop.transition(t).get("action", "")) == "finish" for t in tids[index:])
        sources = [shop.ref("A05_03", tid)]
        if tool_id:
            sources.append(shop.ref("A06_01", tool_id))
        transitions.append(
            Transition(
                tr_no=f"{index:02d}",
                tid=tid,
                text=tr.get("action", ""),
                tool_id=tool_id,
                holder_id=holder_id,
                fixture_ids=fixtures,
                tooling_text=tooling_text,
                mode=mode,
                mode_note=None if mode else note,
                compat_line=compat,
                requirement_refs=per_transition[tid],
                control_text=transition_control(
                    lines,
                    tk_id,
                    per_transition[tid],
                    cutting,
                    cuts.get(tid),
                    later_finish,
                    [f"ОК-{seq}" for seq in later] if tid == tids[-1] else [],
                    tk_blocked,
                ),
                sources=sources,
            )
        )
    op_row = shop.operations_raw.get(op.op_code, {})
    control = op_row.get("control", "")
    ids = op_row.get("measurement_ids", "")
    chosen = next((c for c in op.candidates if c.machine == machine_id), None)
    risk = ""
    if chosen and (chosen.risk is not None or chosen.level):
        level = LEVEL_RU.get(chosen.level or "unknown", chosen.level)
        risk = f"Риск отказа {machine_id} на 24 ч: {format_risk(chosen.risk)} (уровень {level}, A6)."
    if op.decision.risk_effect:
        risk = (risk + " " + op.decision.risk_effect).strip()
    if op.status == "conditional":
        risk = (risk + f" Назначение условное: {op.reason_code}, см. вопросы.").strip()
    tools = sorted({t.tool_id for t in transitions if t.tool_id})
    modes = sorted({t.mode.cutting_resource_id for t in transitions if t.mode})
    sources_line = "Источники: " + "; ".join(
        filter(
            None,
            [
                f"A05_02 {op.op_code}",
                f"A05_03 {', '.join(tids)}",
                f"A06_01 {', '.join(tools)}" if tools else "",
                f"A06_02 {', '.join(modes)}" if modes else "",
                f"A05_01 {machine_id}",
                f"A02 {', '.join(op.requirement_ids)}" if op.requirement_ids else "",
            ],
        )
    )
    card = OpCard(
        card_id=card_id(op),
        seq=op.seq,
        op_code=op.op_code,
        op_name=op.name,
        machine=machine_id,
        workplace=op.workplace,
        status=op.status,
        setup_text=setup_text(shop, machine_id, facts, tids, rebase_qid(op), ready),
        transitions=transitions,
        op_control=f"Операционный контроль: {control} ({ids or 'СИ не указаны'}; A05_02 {op.op_code})"
        if control
        else "",
        requirement_ids=op.requirement_ids,
        t_pz=Value(
            value=op.t_pz,
            unit="мин",
            sources=[shop.ref("A05_02", op.op_code, "setup_min_per_batch")],
            derivation="Тпз на партию по A05_02",
        ),
        t_sht=Value(
            value=op.t_sht,
            unit="мин",
            sources=[shop.ref("A05_02", op.op_code, "piece_min")],
            derivation="Тшт по A05_02",
        ),
        risk_note=risk,
        sources_line=sources_line,
        rules_line=rules_line(applicable, CARD_RULES),
    )
    return card, notes


def rebase_qid(op: RouteOperation) -> str:
    """Номер вопроса о погрешности переноса баз для операции с переустановом."""
    return f"A4-REBASE-{op.seq}"


def codes_in(text: str) -> list[str]:
    """Коды причин отказа A4, упомянутые в тексте (в порядке списка кодов)."""
    return [code for code in REASON_CODES if re.search(rf"\b{code}\b", text)]


def blocked_card(
    op: RouteOperation, applicable: set[str], reasons: dict[str, str], a4: dict[str, str], a3_text: str = ""
) -> OpCard:
    """Лист-заглушка для операции без станка: причина по каждому станку и затронутые требования.

    `reasons` — причина по каждому кандидату A3, `a4` — исходные причины отказов A4 по станкам
    (код и числа из проверки); так в карте видно, почему операция заблокирована. Если у позиции
    нет кандидатов (A3 выделил элемент без технологии), причиной служит текст вопроса A3 (`a3_text`).
    """
    codes = codes_in(" ".join(a4.values()))
    block_reason = (op.reason_code or "BLOCKED") + (f" ({', '.join(codes)})" if codes else "")
    parts = [
        f"{c.machine}: {c.reason_code}" + (f" — {reasons[c.machine]}" if c.machine in reasons else "")
        for c in op.candidates
        if c.reason_code
    ]
    known = {c.machine for c in op.candidates}
    parts += [f"{machine}: отказ A4 — {text}" for machine, text in a4.items() if machine not in known]
    return OpCard(
        card_id=card_id(op),
        seq=op.seq,
        op_code=op.op_code,
        op_name=op.name,
        machine=None,
        workplace=None,
        status="blocked",
        block_reason=block_reason,
        requirement_ids=op.requirement_ids,
        feasibility_text="; ".join(parts) or a3_text or f"заблокирована A3: {op.reason_code or 'причина не указана'}",
        rules_line=rules_line(applicable, ("U03", "U04")),
    )


def previous_refusals(ctx: RunContext) -> list[Infeasibility]:
    """Отказы A4 прошлых итераций этого прогона.

    Раннер передаёт A4 результат его прошлой итерации (`ctx.results["A4"]`), а в нём — журнал
    `refusal_log`. Так исходная причина отказа не теряется, даже если A3 её не передал.
    """
    previous = ctx.results.get("A4")
    if previous is None:
        return []
    log = getattr(previous.payload, "refusal_log", None) or []
    return [Infeasibility.model_validate(item) for item in log]


def log_text(item: Infeasibility) -> str:
    """Запись журнала отказов A4 одной строкой: код и текст с числами."""
    return f"{item.reason_code}: {item.text or '; '.join(str(e) for e in item.evidence)}"


def candidate_reason(op: RouteOperation, candidate: Candidate, log: list[Infeasibility]) -> str | None:
    """Исходная причина отказа станка: текст A3 (detail/evidence) или запись журнала отказов A4."""
    if candidate.detail:
        return candidate.detail
    if candidate.evidence:
        return "; ".join(str(item) for item in candidate.evidence)
    if candidate.reason_code not in A4_REJECTIONS:
        return None
    matches = [
        item
        for item in log
        if item.op_code == op.op_code
        and item.machine_id == candidate.machine
        and (not item.features or not op.features or set(item.features) & set(op.features))
    ]
    return "; ".join(dict.fromkeys(log_text(item) for item in matches)) or None


def a4_reasons(op: RouteOperation, log: list[Infeasibility]) -> dict[str, str]:
    """Исходные причины отказов A4 по станкам для заблокированной позиции.

    Берутся из кандидатов A3 с кодом отказа A4 и из журнала: запись о тех же элементах (fid)
    или об этой операции целиком. Так причина видна и у позиции, которую A3 выделил из операции.
    """
    reasons = {}
    for candidate in op.candidates:
        if candidate.reason_code in A4_REJECTIONS and (text := candidate_reason(op, candidate, log)):
            reasons[candidate.machine] = text
    for item in log:
        same_elements = bool(item.features) and bool(set(item.features) & set(op.features))
        whole_op = not item.features and item.op_code == op.op_code
        if (same_elements or whole_op) and item.machine_id not in reasons:
            reasons[item.machine_id] = log_text(item)
    return reasons


def refusal(op: RouteOperation, machine_id: str, failed: list[CheckResult], facts: OpFacts) -> Infeasibility:
    """Отказ A4 для A3: на часть элементов (их fid) или на всю операцию на этом станке.

    Только часть элементов — если все непрошедшие проверки относятся к элементам, у этих
    элементов есть fid STEP и в операции остаются другие элементы. Иначе отказ на всю операцию.
    """
    whole = [c for c in failed if not c.elements]
    bad = list(dict.fromkeys(e for c in failed for e in c.elements))
    bad_items = [item for item in facts.items if item.element_id in bad]
    partial = not whole and bad_items and len(bad_items) < len(facts.items) and all(item.fids for item in bad_items)
    evidence = list(dict.fromkeys(c.text for c in failed))
    if partial:
        rest = ", ".join(item.label for item in facts.items if item.element_id not in bad)
        text = (
            f"{op.op_code} ({op.name}) на {machine_id}: невыполнимо для части элементов — "
            f"{'; '.join(evidence)}. "
            f"Остальные элементы операции ({rest}) выполнимы."
        )
    else:
        text = f"{op.op_code} ({op.name}) на {machine_id} невыполнима: {'; '.join(evidence)}."
    return Infeasibility(
        op_code=op.op_code,
        machine_id=machine_id,
        reason_code=failed[0].reason_code or "A4",
        operation_key=op.key,
        features=(
            [fid for item in bad_items for fid in item.fids] if partial else op.features if op.key != op.op_code else []
        ),
        text=text,
        evidence=evidence,
    )


def element_text(shop: Shop, op: RouteOperation) -> str:
    """«элементы <id A02> (<fid>); строки A02 <id строк>» для вопросов технологу."""
    elements = list(
        dict.fromkeys(
            shop.kit.requirements[rq]["element_id"] for rq in op.requirement_ids if rq in shop.kit.requirements
        )
    )
    parts = []
    if elements or op.features:
        parts.append(
            "элементы "
            + ", ".join(elements or op.features)
            + (f" ({', '.join(op.features)})" if elements and op.features else "")
        )
    if op.requirement_ids:
        parts.append("строки A02 " + ", ".join(op.requirement_ids))
    return "; ".join(parts) or "элементы не указаны"


def blocked_question(shop: Shop, op: RouteOperation, reasons: dict[str, str]) -> Question:
    """Вопрос технологу по позиции, заблокированной из-за отказа A4: элемент, станки и настоящая причина."""
    codes = codes_in(" ".join(reasons.values()))
    clarify = next(
        (CLARIFY[code] for code in codes if code in CLARIFY),
        "Как выполнить операцию: станок, инструмент или изменение требования",
    )
    detail = "; ".join(f"на {machine}: {text}" for machine, text in reasons.items())
    return Question(
        qid=f"A4-BLOCK-{op.seq}",
        origin_agent="A4",
        severity="blocker",
        text=f"{card_id(op)} {op.op_code or ''} «{op.name}», {element_text(shop, op)}: не выполняется "
        f"ни на одном станке. {detail}",
        affected_ops=[op.seq],
        what_to_clarify=clarify,
        default_assumed="Позиция исключена из маршрута до решения технолога; строки A02 элемента "
        "оставлены в ОК ТК для контроля после доработки.",
    )


def rebase_question(shop: Shop, op: RouteOperation, facts: OpFacts, lines: dict[str, InspectionLine]) -> Question:
    """Вопрос о погрешности переноса баз при переустанове на противоположную сторону."""
    actions = " ".join(shop.transition(t).get("action", "") for t in shop.transition_ids(op.op_code))
    axis_match = re.search(r"\bоси\s+([A-ZА-Я]+\d+)\b", actions)
    axis = axis_match.group(1) if axis_match else None
    axis_rows = [
        rq
        for rq, row in shop.kit.requirements.items()
        if axis and row["element_id"] == axis and re.match(r"[xy]_", row.get("parameter", "").casefold())
    ]
    sizes = "; ".join(f"{rq} {lines[rq].parameter}: {lines[rq].criterion_text}" for rq, _ in facts.rows if rq in lines)
    instruments = sorted({row.get("measurement_id") for _, row in facts.rows if row.get("measurement_id")})
    axis_text = f"оси {axis}" + (f" ({', '.join(axis_rows)})" if axis_rows else "") if axis else "оси соосного элемента"
    labels = ", ".join(item.label for item in facts.items)
    return Question(
        qid=rebase_qid(op),
        origin_agent="A4",
        severity="warn",
        text=f"{card_id(op)} {op.op_code} на {op.machine_id}: элемент {labels} обрабатывается после переустанова "
        f"на сторону A. База — обработанная противоположная плоскость, привязка по {axis_text}. "
        f"Погрешность переноса баз входит в совмещение осей и в размеры: {sizes or 'строк A02 нет'}.",
        affected_ops=[op.seq],
        what_to_clarify=f"Способ привязки после переустанова (по {axis_text} щупом или по упорам B/C) и "
        f"допустимая погрешность совмещения осей {labels} и {axis or 'соосного элемента'}",
        default_assumed=f"Привязка нуля по {axis_text} щупом, упоры B и C; совмещение осей проверяется "
        f"в ОК ТК ({', '.join(instruments) or 'СИ по A02'})",
    )


def bases_clarify(forming: str) -> str:
    """Суть вопроса A4-BASES: что уточнить, если базы формируются в заблокированных операциях."""
    return f"Как базировать последующие операции: восстановить {forming} или назначить временные базы"


def last_forming_ops(route: RoutePlan) -> dict[str, str]:
    """Для каждой строки A02 — номер последней операции обработки, к которой её привязал A3."""
    last: dict[str, str] = {}
    for op in route.ops:
        if op.op_code in (None, "OP15", "OP80") or op.machine_id is None or op.status == "blocked":
            continue
        for rq in op.requirement_ids:
            last[rq] = op.seq
    return last


def run(ctx: RunContext) -> Envelope[ProcessPlan]:
    """Входная точка A4 для раннера."""
    kit = ctx.kit
    shop = Shop(kit)
    route: RoutePlan = ctx.results["A3"].payload
    geometry = ctx.results["A2"].payload
    norms = ctx.results.get("A1")
    applicable = {rule.rule_id for rule in norms.payload.rules} if norms else set()
    log = previous_refusals(ctx)

    inspection_op = next((op for op in route.ops if op.op_code == "OP80"), None)
    tk_id = inspection_id(inspection_op) if inspection_op else "ОК-ТК"
    tk_blocked = None
    if inspection_op and (inspection_op.status == "blocked" or inspection_op.machine_id is None):
        tk_blocked = ", ".join(
            filter(
                None,
                [inspection_op.reason_code]
                + [
                    f"{c.machine}: {c.reason_code}"
                    for c in inspection_op.candidates
                    if c.reason_code and c.reason_code != "NOT_ALLOWED_A05"
                ],
            )
        )
    lines, questions = build_lines(shop, inspection_op.seq if inspection_op else None)
    by_rq = {line.requirement_id: line for line in lines}
    last_op = last_forming_ops(route)

    # Базы A/B/C, которые формируют заблокированные операции: последующие карты условны.
    base_names = {name for name, _ in shop.base_elements()}
    blocked_bases: dict[str, list[str]] = {}
    first_blocked_base = None
    for index, op in enumerate(route.ops):
        if op.status != "blocked" or op is inspection_op:
            continue
        for rq in op.requirement_ids:
            element = kit.requirements.get(rq, {}).get("element_id")
            if element in base_names:
                blocked_bases.setdefault(element, [])
                if card_id(op) not in blocked_bases[element]:
                    blocked_bases[element].append(card_id(op))
                first_blocked_base = index if first_blocked_base is None else first_blocked_base

    cards: list[OpCard] = []
    blocked: list[OpCard] = []
    transfers: list[dict] = []
    feasibility: list[FeasibilityRow] = []
    infeasible: list[Infeasibility] = []
    issues: list[str] = []
    depth_unknown: list[str] = []
    conditional_by_bases: list[str] = []
    # Базы, сформированные предшествующими операциями (в т.ч. заблокированными — карты после них условны).
    ready: set[str] | None = set() if base_names else None

    for index, op in enumerate(route.ops):
        if op is inspection_op:
            continue
        ready_before = set(ready) if ready is not None else None
        if ready is not None:
            ready.update(
                kit.requirements[rq]["element_id"]
                for rq in op.requirement_ids
                if kit.requirements.get(rq, {}).get("element_id") in base_names
            )
        if op.status == "blocked" or op.machine_id is None or op.op_code is None:
            reasons = {c.machine: text for c in op.candidates if (text := candidate_reason(op, c, log))}
            a4 = a4_reasons(op, log)
            a3_text = " ".join(q.text for q in route.questions if op.seq in q.affected_ops)
            blocked.append(blocked_card(op, applicable, reasons, a4, a3_text))
            # Вопрос A4 — только если вопрос A3 по этой позиции не называет исходную причину отказа.
            if a4 and not set(codes_in(" ".join(a4.values()))) <= set(codes_in(a3_text)):
                questions.append(blocked_question(shop, op, a4))
            continue
        if op.op_code == "OP15":
            transfers.append({"seq": op.seq, "op_code": op.op_code, "machine": op.machine_id, "key": op.key})
            continue
        tids = shop.transition_ids(op.op_code)
        actions = [shop.transition(t).get("action", "") for t in tids]
        facts = op_facts(shop, geometry, op.requirement_ids, op.features, actions)
        final_holes = {rq for rq, seq in last_op.items() if seq == op.seq}
        if facts.depth.value is None and any(
            kit.modes.get(shop.transition(t).get("cutting_resource_id", ""), {}).get("ap_max_mm") for t in tids
        ):
            depth_unknown.append(op.seq)
        for candidate in op.candidates:
            if candidate.verdict == "rejected":
                machine = kit.machines.get(candidate.machine)
                if machine is None or machine.max_spindle_rpm is None:
                    continue  # контроль и перемещение — не станки резания, строка ничего не объясняет
                feasibility.append(
                    FeasibilityRow(
                        seq=op.seq,
                        op_code=op.op_code,
                        machine_id=candidate.machine,
                        chosen=False,
                        verdict="отклонён A3",
                        reason_codes=[candidate.reason_code or "REJECTED_BY_A3"],
                        checks=[a3_rejection(candidate, candidate_reason(op, candidate, log))],
                    )
                )
                continue
            checks = check_pair(shop, op.op_code, candidate.machine, tids, facts, final_holes, geometry.bbox)
            failed = [c for c in checks if not c.ok]
            chosen = candidate.machine == op.machine_id
            feasibility.append(
                FeasibilityRow(
                    seq=op.seq,
                    op_code=op.op_code,
                    machine_id=candidate.machine,
                    chosen=chosen,
                    verdict="невыполнима" if failed else "выполнима",
                    reason_codes=[c.reason_code for c in failed if c.reason_code],
                    checks=checks,
                )
            )
            if chosen and failed:
                item = refusal(op, candidate.machine, failed, facts)
                infeasible.append(item)
                issues.append(f"A4 → A3: {item.text}")
        card, notes = build_card(shop, op, facts, by_rq, tk_id, applicable, last_op, tk_blocked, ready_before)
        chosen_row = next((r for r in feasibility if r.seq == op.seq and r.chosen), None)
        if chosen_row:
            passed = sum(c.ok for c in chosen_row.checks)
            card.feasibility_text = (
                f"Выполнимость на {op.machine_id}: {passed} из {len(chosen_row.checks)} проверок пройдено"
                + ("" if chosen_row.verdict == "выполнима" else f"; отказ: {', '.join(chosen_row.reason_codes)}")
            )
        if facts.side == "-Z":
            questions.append(rebase_question(shop, op, facts, by_rq))
        for item in facts.items:
            if item.pocket_without_radius and item.fids:
                questions.append(
                    Question(
                        qid=f"A4-CORNER-{op.seq}-{item.element_id}",
                        origin_agent="A4",
                        severity="warn",
                        text=f"{card_id(op)} {op.op_code}: у кармана {item.label} радиус угла не задан ни в A02, "
                        f"ни в STEP; концевая фреза оставляет в углах радиус не меньше своего радиуса.",
                        affected_ops=[op.seq],
                        what_to_clarify=f"Допустимый радиус углов кармана {item.element_id}",
                        default_assumed="Радиус углов равен радиусу инструмента операции (A06_01.diameter_mm / 2)",
                    )
                )
        if first_blocked_base is not None and index > first_blocked_base:
            bases = ", ".join(blocked_bases)
            forming = ", ".join(dict.fromkeys(c for ids in blocked_bases.values() for c in ids))
            # Если A3 уже задал вопрос о заблокированной предшествующей операции — ссылаемся на него.
            asked = next(
                (q for q in route.questions if op.seq in q.affected_ops and op.reason_code == "PREDECESSOR_BLOCKED"),
                None,
            )
            if asked is None:
                qid, gist = "A4-BASES", bases_clarify(forming)
                conditional_by_bases.append(op.seq)
            else:
                qid, gist = asked.qid, asked.what_to_clarify or asked.text
            gist = gist.rstrip(". ")
            card.setup_text += (
                f" Условно: базы {bases} формируются в заблокированных {forming}; "
                f"до решения технолога карта не исполняется "
                f"(см. вопрос {qid} — {gist[:1].lower()}{gist[1:]})."
            )
            if card.status == "planned":
                card.status = "conditional"
        issues.extend(notes)
        cards.append(card)

    inspection = InspectionCard(
        card_id=tk_id,
        seq=inspection_op.seq if inspection_op else "",
        op_code=inspection_op.op_code if inspection_op else "OP80",
        workplace=inspection_op.workplace if inspection_op else None,
        machine=inspection_op.machine_id if inspection_op else None,
        lines=lines,
        rules_line=rules_line(applicable, INSPECTION_RULES),
    )
    if tk_blocked:
        inspection.status = "blocked"
        inspection.block_reason = tk_blocked
        questions.append(
            Question(
                qid="A4-TK-BLOCKED",
                origin_agent="A4",
                severity="blocker",
                text=f"{tk_id} {inspection_op.op_code} «{inspection_op.name}» не назначена ({tk_blocked}): "
                f"{len(lines)} строк A02 остаются без контроля годности.",
                affected_ops=[inspection_op.seq],
                what_to_clarify=f"Рабочее место технического контроля для {inspection_op.op_code} (A05_01, A05_02)",
                default_assumed="Строки ОК ТК подготовлены со средствами измерений из A02; контроль не выполняется "
                "до назначения рабочего места.",
            )
        )
    elif inspection_op and inspection_op.machine_id:
        fixtures = [
            fx
            for t in shop.transition_ids(inspection_op.op_code)
            for fx in split_list(shop.transition(t).get("fixture_ids"))
        ]
        bases = ", ".join(name for name, _ in shop.base_elements()) or "A, B, C"
        inspection.setup_text = (
            "; ".join(f"{fx} — {kit.resources.get(fx, {}).get('description', '')}" for fx in dict.fromkeys(fixtures))
            + f". Измерения от баз {bases} (U01)."
        )
        inspection.t_pz = Value(
            value=inspection_op.t_pz,
            unit="мин",
            sources=[shop.ref("A05_02", inspection_op.op_code, "setup_min_per_batch")],
        )
        inspection.t_sht = Value(
            value=inspection_op.t_sht, unit="мин", sources=[shop.ref("A05_02", inspection_op.op_code, "piece_min")]
        )

    if conditional_by_bases:
        rqs = [rq for rq, row in kit.requirements.items() if row["element_id"] in blocked_bases]
        forming = ", ".join(dict.fromkeys(c for ids in blocked_bases.values() for c in ids))
        questions.append(
            Question(
                qid="A4-BASES",
                origin_agent="A4",
                severity="warn",
                text=f"Базы {', '.join(blocked_bases)} (строки A02 {', '.join(rqs)}) формируются в заблокированных "
                f"{forming}, а карты {', '.join(f'ОК-{seq}' for seq in conditional_by_bases)} базируются на них.",
                affected_ops=conditional_by_bases,
                what_to_clarify=bases_clarify(forming),
                default_assumed=(
                    "Карты выпущены условно со схемой 3-2-1 на базы из A02 и до решения технолога не исполняются"
                ),
            )
        )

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
        f"Вылет инструмента: глубина элемента + {fmt(BLIND_ALLOWANCE_MM)} мм для глухих элементов, "
        f"толщина + {fmt(EXIT_ALLOWANCE_MM)} мм на выход для сквозной обработки.",
        f"Средство измерений пригодно, если допуск не меньше {fmt(INSTRUMENT_RATIO_MIN)} шагов (погрешностей) СИ.",
    ]
    questions.append(
        Question(
            qid="A4-POLICY",
            origin_agent="A4",
            severity="info",
            text="Режимы выбраны внутри диапазонов A06_02 по учебной политике (чистовые — n выше, F ниже середины).",
            what_to_clarify="Подтвердить политику выбора значения внутри диапазона",
            default_assumed=assumptions[0],
        )
    )
    questions.append(
        Question(
            qid="A4-SI-RATIO",
            origin_agent="A4",
            severity="info",
            text=f"Пригодность СИ проверена по отношению допуск / шаг ≥ {fmt(INSTRUMENT_RATIO_MIN)}.",
            what_to_clarify="Подтвердить порог или задать свой",
            default_assumed=assumptions[3],
        )
    )
    if depth_unknown:
        questions.append(
            Question(
                qid="A4-DEPTH",
                origin_agent="A4",
                severity="warn",
                text="Глубина резания не определяется по A02 для операций " + ", ".join(depth_unknown) + ".",
                affected_ops=depth_unknown,
                what_to_clarify="Глубина и число проходов",
                default_assumed="ap = ap_max строки A06_02, 1 проход",
            )
        )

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
        refusal_log=[item.model_dump(mode="json") for item in (*log, *infeasible)],
    )
    used = ("A02", "A05_01", "A05_02", "A05_03", "A06_01", "A06_02", "step", "order")
    return Envelope[ProcessPlan](
        agent="A4",
        version=VERSION,
        payload=payload,
        issues=issues,
        questions=questions,
        sources=[kit.files[key] for key in used if key in kit.files],
    )
