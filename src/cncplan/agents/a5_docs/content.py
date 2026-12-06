"""Содержимое документов A5: строки МК, ОК, ОК ТК, A07_02 и вопросов.

Здесь собираются тексты ячеек вместе с источником («откуда число»). DOCX и HTML
рендерят одно и то же содержимое, поэтому номера и значения в них совпадают.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from cncplan.agents.a3_route import KIND_NAMES
from cncplan.agents.a4_process.models import InspectionCard, OpCard
from cncplan.agents.a4_process.tables import Shop, fmt
from cncplan.contracts.common import Question
from cncplan.contracts.forecast import ForecastReport, MachineForecast, format_risk
from cncplan.contracts.geometry import GeometryReport
from cncplan.contracts.route import RoutePlan
from cncplan.io.kit_loader import Kit, order_cells

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext

Cell = tuple[str, str | None]
SEVERITY_RU = {"blocker": "блокирует", "warn": "важно", "info": "к сведению"}
LEVEL_RU = {"low": "низкий", "medium": "средний", "high": "высокий", "unknown": "не определён"}
NOT_PASSED = "не передано A6"

# Коды причин A3, A4 и раннера → текст для документов. Неизвестный код печатается как есть с пометкой;
# тест test_every_reason_code_has_russian_text сверяет словарь с кодами в исходниках A3/A4/раннера.
REASON_RU = {
    # A3: доступность и применимость станка (U03)
    "NOT_AVAILABLE": "станок недоступен (A05_01.available = no)",
    "NOT_IN_A05_01": "станок указан в A05_02, но строки нет в A05_01",
    "MACHINE_UNAVAILABLE": "все применимые станки недоступны (A05_01)",
    "NOT_ALLOWED_A05": "операция не разрешена на станке по справочникам A05_01/A05_02",
    "ACTIVE_FAILURE": "станок в отказе на момент прогноза (A6)",
    "TOOL_NOT_SUPPORTED": "инструмент перехода не предусмотрен для станка (A06_01.machine_ids)",
    "FIXTURE_NOT_SUPPORTED": "оснастка перехода не предусмотрена для станка (A06_01.machine_ids)",
    "RESOURCE_MISSING": "в справочниках A05_03/A06_01/A06_02 нет строки, на которую ссылается операция",
    "NO_APPLICABLE_MACHINE": "нет доступного станка, на котором операция разрешена справочниками",
    "NO_COMMON_MACHINE": "связанные операции нельзя выполнить на одном станке и установе",
    "UNSUPPORTED_FEATURE": "для элемента нет подходящей операции в справочниках",
    "UNLINKED_REQUIREMENT": "строки A02 не связаны с элементом STEP",
    "PREDECESSOR_BLOCKED": "заблокирована предшествующая операция",
    "HIGH_RISK": "высокий риск отказа станка на 24 ч (A6), назначение условное — решение за технологом",
    "RISK_UNCONFIRMED": "риск отказа станка не оценён (A6), назначение условное",
    "SETUP_UNCONFIRMED": "база или ось привязки после переустанова требует подтверждения технологом",
    "SPLIT_NORM_REVIEW": "элементы назначены раздельно, установы и нормы групп требуют подтверждения",
    # A3 ↔ A4 и раннер
    "BANNED_BY_A4": "пара «операция — станок» отклонена агентом A4 при проверке переходов",
    "REJECTED_BY_A4": "пара «операция — станок» отклонена агентом A4 при проверке переходов",
    "REJECTED_BY_A3": "станок отклонён агентом A3 до проверки переходов",
    "REPLAN_LIMIT": "согласование A3↔A4 остановлено по лимиту итераций: A4 отклонил предложенные станки",
    "BLOCKED": "операция заблокирована",
    # A4: проверки выполнимости (операция × станок)
    "MACHINE_MISSING": "станка нет в A05_01",
    "ENVELOPE": "заготовка не помещается в рабочую зону станка (A05_01)",
    "METHOD_LIMIT": "метод обработки недоступен на станке (A05_01.constraints)",
    "TRANSITION_MISSING": "перехода операции нет в A05_03",
    "TOOL_MISSING": "инструмента перехода нет в A06_01",
    "MODE_MISSING": "режима резания перехода нет в A06_02",
    "TOOL_NOT_FOR_MACHINE": "инструмент не предусмотрен для станка (A06_01)",
    "HOLDER_NOT_FOR_MACHINE": "оправка не предусмотрена для станка (A06_01)",
    "FIXTURE_NOT_FOR_MACHINE": "приспособление не предусмотрено для станка (A06_01)",
    "NO_MODE_FOR_MATERIAL": "нет режима A06_02 для материала заготовки",
    "NO_MODE_ROW": "нет строки режима A06_02 для станка, материала и инструмента",
    "RPM_RANGE_EMPTY": "диапазон частоты вращения A06_02 не пересекается с пределом станка (A05_01)",
    "FEED_RANGE_EMPTY": "минимальная подача режима A06_02 выше предела подачи станка (A05_01)",
    "MODE_RANGE_EMPTY": "диапазон режима в A06_02 пуст: минимальное значение больше максимального",
    "RPM_LIMIT_MISSING": "в A05_01 у станка не задан предел оборотов шпинделя",
    "FEED_LIMIT_MISSING": "в A05_01 у станка не задан предел подачи",
    "FEED_GT_MACHINE": "диапазон подачи A06_02 не пересекается с пределом подачи станка (A05_01)",
    "TOOL_REACH": "вылета инструмента не хватает на глубину элемента",
    "TOOL_DIA_GT_WIDTH": "диаметр инструмента больше ширины элемента",
    "TOOL_R_GT_CORNER_R": "радиус инструмента больше радиуса угла элемента",
    "CBORE_DIA_LT_TOOL": "диаметр цековки меньше диаметра инструмента",
    "NO_TOOL_FOR_DIA": "в A06_01 нет инструмента нужного диаметра",
    "NO_REAM_ALLOWANCE": "нет припуска под окончательную обработку отверстия",
    "POSITIONING_LIMIT": "точность позиционирования станка (A05_01) хуже позиционного допуска A02",
}
CODE_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
# Уровни риска A6 (значения контракта) в тексте агентов: «<станок> (high, 0.990)» → «<станок> (высокий, 0.990)».
LEVEL_WORD_RE = re.compile(r"\b(low|medium|high|unknown)\b")
# Размеры элемента A2 (ключи dims) по-русски.
DIM_RU = {
    "dia": "Ø",
    "depth": "глубина",
    "width": "ширина",
    "width_x": "ширина по X",
    "length": "длина",
    "length_y": "длина по Y",
    "height": "высота",
    "size": "размер",
    "corner_radius": "R угла",
    "tip_depth": "глубина конуса",
}
# Статус прогноза A6 (значения контракта) → текст для графы источника A07_02.
STATUS_RU = {"ok": "риск рассчитан", "in_failure": "станок в отказе", "insufficient_data": "недостаточно данных"}

# Флаги данных A6 → текст.
FLAG_RU = {
    "in_failure_at_as_of": "отказ активен на момент прогноза",
    "no_telemetry": "нет показаний A08 до момента прогноза",
    "stale_telemetry": "показания A08 устарели",
    "insufficient_history": "истории показаний меньше 24 ч",
    "machine_not_in_training": "станка не было в обучающей выборке",
    "operating_hours_reset": "сброс наработки на стыке истории",
}
MODEL_RU = {"logreg_l2": "логистическая регрессия с L2-регуляризацией"}
METHOD_RU = {"type+coordinates+dimensions": "по типу, координатам и размерам"}
BASELINE_RU = {
    "prior": "постоянный риск (доля отказов)",
    "warning_rule": "правило по предупреждениям",
    "vibration_rule": "правило по вибрации",
}


def reason_text(code: str | None, detail: str | None = None) -> str:
    """Причина по-русски: человеческий текст агента, иначе словарь кодов."""
    if detail:
        return detail.rstrip(". ")
    if not code:
        return "причина не указана"
    return REASON_RU.get(code, f"причина {code} (нет расшифровки)")


def humanize(text: str | None) -> str:
    """Заменяет известные коды причин и уровни риска внутри строки агента на русский текст."""
    text = CODE_RE.sub(lambda m: REASON_RU.get(m.group(0), m.group(0)), text or "")
    return LEVEL_WORD_RE.sub(lambda m: LEVEL_RU[m.group(0)], text)


@dataclass
class DocInput:
    """Всё, что нужно A5: комплект, результаты агентов и вопросы."""

    kit: Kit
    shop: Shop
    route: RoutePlan
    cards: list[OpCard]
    blocked: list[OpCard]
    inspection: InspectionCard | None
    process: dict
    forecast: ForecastReport | None
    geometry: GeometryReport | None
    norms: object | None
    questions: list[Question]
    order_cells: dict[str, str]
    as_of: datetime
    run_dir: Path
    manifest: dict = field(default_factory=dict)
    forecast_version: str | None = None
    scheme_links: dict[str, tuple[str, str]] = field(default_factory=dict)

    @property
    def part(self) -> str:
        """Обозначение и наименование детали из Задания."""
        return self.order_cells.get("Деталь") or self.kit.order.part_id

    def card_of(self, seq: str) -> OpCard | None:
        """Карта ОК (или заглушка) по номеру операции."""
        return next((c for c in self.cards + self.blocked if c.seq == seq), None)


def read_order_cells(path: Path) -> dict[str, str]:
    """Таблица «Параметр | Значение» Задания как словарь (Word или CSV — kit_loader.order_cells)."""
    return order_cells(path)


def machine_ops(kit: Kit, route: RoutePlan | None, machine_id: str) -> list[str]:
    """Номера операций маршрута, которые справочник A05_02 разрешает на станке."""
    if route is None:
        return []
    return [
        op.seq
        for op in route.ops
        if op.op_code in kit.operations and machine_id in kit.operations[op.op_code].machine_ids
    ]


def forecast_question(kit: Kit, route: RoutePlan | None, item: MachineForecast) -> Question:
    """Вопрос технологу по станку без оценки риска (MachineForecast.question)."""
    m = item.machine_id
    ops = machine_ops(kit, route, m)
    if item.failed:
        clarify = f"Срок восстановления станка {m}; можно ли выполнять на нём операции {', '.join(ops) or '—'}"
        default = f"{m} не назначается до восстановления (A3: станок в отказе)"
    else:
        reason = ", ".join(FLAG_RU.get(f, f) for f in item.data_flags) or "нет оценки риска"
        clarify = f"Состояние станка {m} ({reason}): актуальные показания A08 или подтверждение исправности"
        default = f"Риск {m} не определён; назначение на {m} условное"
    return Question(
        qid=f"A6-{m}",
        origin_agent="A6",
        severity="warn",
        text=item.question or "",
        affected_ops=ops,
        what_to_clarify=clarify,
        default_assumed=default,
    )


def as_question(agent: str, index: int, item) -> Question:
    """Вопрос агента как Question; строка (старый формат) превращается в вопрос без потерь."""
    if isinstance(item, Question):
        return item
    if isinstance(item, dict):
        return Question.model_validate({"origin_agent": agent, "severity": "warn", "qid": f"{agent}-Q{index}", **item})
    return Question(
        qid=f"{agent}-Q{index}",
        origin_agent=agent,
        severity="warn",
        text=str(item),
        what_to_clarify="Подтвердить данные, на которые указывает вопрос",
        default_assumed="Принято так, как указано в тексте вопроса",
    )


def collect_questions(ctx: RunContext) -> list[Question]:
    """Вопросы всех агентов (Envelope.questions, payload.questions, вопросы станков A6) без повторов."""
    seen: set[str] = set()
    result: list[Question] = []
    route_env = ctx.results.get("A3")
    route = route_env.payload if route_env is not None else None

    def add(question: Question) -> None:
        """Добавляет вопрос, если такого текста ещё нет (тексты сравниваются без пробелов по краям)."""
        key = question.text.strip()
        if key and key not in seen:
            seen.add(key)
            result.append(question)

    for agent in ("A1", "A2", "A6", "A3", "A4"):
        envelope = ctx.results.get(agent)
        if envelope is None:
            continue
        extra = list(getattr(envelope.payload, "questions", None) or [])
        for index, item in enumerate(list(envelope.questions) + extra, 1):
            add(as_question(agent, index, item))
        if agent == "A6":
            for item in getattr(envelope.payload, "forecasts", []):
                if item.question and not any(item.question.strip() in q.text for q in result):
                    add(forecast_question(ctx.kit, route, item))
    order = {"blocker": 0, "warn": 1, "info": 2}
    return sorted(result, key=lambda q: order.get(q.severity, 3))


def load(ctx: RunContext) -> DocInput:
    """Собирает вход A5 из контекста раннера."""
    process = ctx.results["A4"].payload
    extra = process.model_extra or {}
    inspection = InspectionCard.model_validate(process.inspection_card) if process.inspection_card else None
    manifest_path = ctx.run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    a6 = ctx.results.get("A6")
    return DocInput(
        kit=ctx.kit,
        shop=Shop(ctx.kit),
        route=ctx.results["A3"].payload,
        cards=[OpCard.model_validate(card) for card in process.op_cards],
        blocked=[OpCard.model_validate(card) for card in extra.get("blocked_cards", [])],
        inspection=inspection,
        process=process.model_dump(mode="json"),
        forecast=a6.payload if a6 is not None else None,
        geometry=ctx.results["A2"].payload if "A2" in ctx.results else None,
        norms=ctx.results["A1"].payload if "A1" in ctx.results else None,
        questions=collect_questions(ctx),
        order_cells=read_order_cells(ctx.kit.path("order")),
        as_of=ctx.as_of,
        run_dir=ctx.run_dir,
        manifest=manifest,
        forecast_version=a6.version if a6 is not None else None,
    )


def question_ref(d: DocInput, seq: str) -> str:
    """Номера вопросов, которые касаются операции: «см. вопросы 2, 5»."""
    numbers = [str(i) for i, q in enumerate(d.questions, 1) if seq in q.affected_ops]
    return f"см. вопросы {', '.join(numbers)}" if numbers else "см. вопросы технологу"


def element_label(d: DocInput, op) -> str:
    """Операция без кода A05: называем элемент STEP, элемент A02 и строки требований."""
    links = {link.fid: link.element_id for link in (d.geometry.links if d.geometry else [])}
    kinds = {f.fid: f for f in (d.geometry.features if d.geometry else [])}
    parts = []
    for fid in op.features:
        feature = kinds.get(fid)
        dims = ", ".join(f"{DIM_RU.get(k, k)} {fmt(v)}" for k, v in feature.dims.items()) if feature else ""
        name = links.get(fid, "не связан с A02")
        kind = f", {KIND_NAMES.get(feature.kind, feature.kind)}" if feature else ""
        parts.append(f"{name} ({fid}{kind}{'; ' + dims if dims else ''})")
    rqs = ", ".join(op.requirement_ids)
    text = "элемент " + "; ".join(parts) if parts else "элемент не указан"
    return text + (f", строки A02 {rqs}" if rqs else "")


def status_of(d: DocInput, op) -> str:
    """Статус операции для документов: по маршруту A3; если A4 выпустил ОК условной
    (базы формируются в заблокированных операциях), операция печатается как условная."""
    card = d.card_of(op.seq)
    if op.status == "planned" and card is not None and card.status == "conditional":
        return "conditional"
    return op.status


def status_reason(d: DocInput, op) -> str:
    """Причина блокировки или условного назначения по-русски (код A3 или условная ОК A4)."""
    if op.status == "planned" and status_of(d, op) == "conditional":
        return "ОК условна: базы формируются в заблокированных операциях (A4)"
    return reason_text(op.reason_code)


def op_label(d: DocInput, op) -> str:
    """«010 OP10» или, для операции без кода, «010 элемент <id A02> (<fid STEP>…)»."""
    return f"{op.seq} {op.op_code}" if op.op_code else f"{op.seq} {element_label(d, op)}"


# ---------- МК ----------


def mk_header(d: DocInput) -> list[str]:
    """Деталь, материал, заготовка, партия — из Задания."""
    cells = d.order_cells
    return [
        d.part,
        cells.get("Материал", d.kit.order.material),
        cells.get("Заготовка", "—"),
        cells.get("Партия", str(d.kit.order.batch_size)),
    ]


def related_card(d: DocInput, op) -> str:
    """Графа «Связанная карта» = номер карты = имя файла = якорь HTML."""
    if op.op_code == "OP15":
        return "МК"
    if op.op_code == "OP80" and d.inspection and d.inspection.seq == op.seq:
        # Отдельной заглушки для OP80 нет: заблокированная ОК ТК печатается с причиной.
        return d.inspection.card_id + (" (заблокирована)" if d.inspection.status == "blocked" else "")
    card = d.card_of(op.seq)
    if card is None:
        return "—"
    if card.status == "blocked":
        return f"{card.card_id} (заглушка)"
    return card.card_id


def mk_rows(d: DocInput) -> list[list[Cell]]:
    """Строки МК по маршруту A3 (U04: порядковый номер + код A05)."""
    rows = []
    for op in d.route.ops:
        code = op.op_code or "—"
        name = f"{op.name} / {code}" if op.op_code else f"{op.name}: {element_label(d, op)}"
        reason = status_reason(d, op)
        if op.status == "blocked":
            rows.append(
                [
                    (op.seq, None),
                    (name, f"A3: {reason}"),
                    ("—", None),
                    ("не назначен", f"ЗАБЛОКИРОВАНО: {reason}; {question_ref(d, op.seq)}"),
                    ("—", None),
                    ("—", None),
                    (related_card(d, op), None),
                ]
            )
            continue
        machine_src = f"A05_01 {op.machine_id}; выбор A3"
        if status_of(d, op) == "conditional":
            machine_src += f"; условно: {reason}; {question_ref(d, op.seq)}"
        rows.append(
            [
                (op.seq, "U04"),
                (name, f"A05_02 {code}.operation_name"),
                (d.shop.workplace(op.machine_id), f"A05_01 {op.machine_id}.equipment_type"),
                (op.machine_id or "—", machine_src),
                (fmt(op.t_pz), f"A05_02 {code}.setup_min_per_batch"),
                (fmt(op.t_sht), f"A05_02 {code}.piece_min"),
                (related_card(d, op), None),
            ]
        )
    return rows


def mk_notes(d: DocInput) -> list[str]:
    """Итоги МК: время партии, заблокированные операции, правила."""
    total = d.route.total_planned_minutes
    batch = d.route.batch_size
    blocked = [op for op in d.route.ops if op.status == "blocked"]
    conditional = [op for op in d.route.ops if status_of(d, op) == "conditional"]
    if blocked:
        label = f"Время на готовую партию {batch} шт. не определено. Сумма назначенных операций"
    else:
        label = f"{'Условная норма' if conditional else 'Итого'} на партию {batch} шт."
    notes = [
        f"{label}: Σ(Тпз + партия × Тшт) = {fmt(round(total, 1))} мин "
        f"(≈ {fmt(round(total / 60, 1))} ч). Тпз и Тшт — A05_02, партия — Задание."
    ]
    if blocked:
        notes.append(
            "Не обоснованы и в итог времени не входят: "
            + "; ".join(f"{op_label(d, op)} — {reason_text(op.reason_code)}" for op in blocked)
        )
    if conditional:
        notes.append(
            "Назначены условно: "
            + "; ".join(f"{op_label(d, op)} на {op.machine_id} — {status_reason(d, op)}" for op in conditional)
        )
    notes.append(rules_text(d, ("N01", "N02", "U03", "U04")))
    return notes


def rules_text(d: DocInput, wanted: tuple[str, ...]) -> str:
    """Строка «Применённые правила A04» по результату A1."""
    rules = {r.rule_id: r for r in getattr(d.norms, "rules", [])}
    ids = [rule for rule in wanted if rule in rules]
    return "Применённые правила A04: " + (", ".join(ids) if ids else "нет данных A1")


# ---------- ОК ----------


def ok_header(d: DocInput, card: OpCard) -> list[str]:
    """Деталь, № операции, станок, установ и базы."""
    code = card.op_code or "операция A05_02 не подобрана"
    return [d.part, f"{card.seq} ({code}) · {card.card_id}", d.shop.machine_label(card.machine), card.setup_text or "—"]


def mode_cell(transition) -> Cell:
    """Режим с источником: «n / F / ap» и вывод из A06_02 ∩ A05_01."""
    mode = transition.mode
    if mode is None:
        return ("—", transition.mode_note)
    parts = [mode.n.derivation, mode.F.derivation]
    if mode.ap is not None:
        parts.append(mode.ap.derivation)
    return (mode.cell(), f"A06_02 {mode.cutting_resource_id}: " + "; ".join(parts))


def ok_rows(card: OpCard) -> list[list[Cell]]:
    """Переходы ОК: содержание, оснастка, режимы, требование и контроль."""
    if card.status == "blocked":
        return [
            [
                ("—", None),
                (
                    f"ОПЕРАЦИЯ ЗАБЛОКИРОВАНА: {humanize(card.block_reason) or 'причина не указана'}. "
                    "Переходы не назначены.",
                    "A3 03_route.json, A4 blocked_cards",
                ),
                ("—", None),
                ("—", None),
                (", ".join(card.requirement_ids) or "—", "требования A02 без обоснованной операции"),
            ]
        ]
    rows = []
    for tr in card.transitions:
        tooling_src = f"A05_03 {tr.tid}" + (f"; A06_01 {tr.tool_id}" if tr.tool_id else "")
        if tr.compat_line:
            tooling_src += f"; {tr.compat_line}"
        rows.append(
            [
                (tr.tr_no, None),
                (tr.text, f"A05_03 {tr.tid}.action"),
                (tr.tooling_text, tooling_src),
                mode_cell(tr),
                (humanize(tr.control_text), "A02 → ОК ТК" if tr.requirement_refs else None),
            ]
        )
    return rows


def ok_notes(card: OpCard) -> list[str]:
    """Строки под таблицей ОК."""
    if card.status == "blocked":
        basis = humanize(card.feasibility_text).rstrip(". ") or "нет данных"
        return [
            f"Причина: {humanize(card.block_reason) or 'не указана'}. Станки и обоснование: {basis}.",
            "Операция передаётся технологу (см. Вопросы технологу).",
            card.rules_line,
        ]
    notes = [card.op_control, humanize(card.feasibility_text), humanize(card.risk_note)]
    if card.t_pz and card.t_sht:
        notes.append(
            f"Тпз {fmt(card.t_pz.value)} мин на партию, Тшт {fmt(card.t_sht.value)} мин (A05_02 {card.op_code})."
        )
    notes.extend([card.rules_line, card.sources_line])
    return [n for n in notes if n]


# ---------- ОК ТК ----------


def tk_header(d: DocInput, card: InspectionCard) -> list[str]:
    """Шапка ОК ТК: деталь, № операции, рабочее место."""
    workplace = f"{card.machine} · {d.shop.workplace(card.machine)}" if card.machine else "не назначено"
    return [d.part, f"{card.seq} ({card.op_code}) · {card.card_id}", workplace]


def criterion_source(line) -> str:
    """Как получен критерий годности по U02."""
    if line.lower is not None and line.upper is not None:
        return f"U02: A02 {line.requirement_id} номинал + отклонения"
    if line.upper is not None:
        return f"U02: A02 {line.requirement_id} «_макс» — верхняя граница"
    if line.lower is not None:
        return f"U02: A02 {line.requirement_id} «_мин» — нижняя граница"
    return f"A02 {line.requirement_id}"


def tk_rows(card: InspectionCard) -> list[list[Cell]]:
    """Строки ОК ТК: по строке A02 на строку карты."""
    rows = []
    for line in card.lines:
        method_src = line.instrument_note or None
        if line.result == "Подлежит измерению" and line.instrument_ok is not True:
            method_src = f"Требуется подтверждение СИ. {line.instrument_note}".strip()
        rows.append(
            [
                (line.line_no, None),
                (f"{line.element_label}: {line.parameter}", f"A02 {line.requirement_id}"),
                (line.criterion_text, criterion_source(line)),
                (line.method, method_src),
                (line.result, None),
            ]
        )
    return rows


def tk_notes(d: DocInput, card: InspectionCard) -> list[str]:
    """Строки под таблицей ОК ТК: базирование, время, источник строк."""
    notes = []
    if card.status == "blocked":
        notes.append(
            f"ОПЕРАЦИЯ КОНТРОЛЯ ЗАБЛОКИРОВАНА: {humanize(card.block_reason) or 'причина не указана'}. "
            f"Рабочее место не назначено, строки подготовлены для контроля после решения технолога "
            f"({question_ref(d, card.seq)})."
        )
    if card.setup_text:
        notes.append(f"Базирование: {card.setup_text}")
    if card.t_pz and card.t_sht:
        notes.append(f"Тпз {fmt(card.t_pz.value)} мин на партию, Тшт {fmt(card.t_sht.value)} мин (A05_02 OP80).")
    ref = d.kit.files["A02"]
    notes.append(
        f"Строки взяты из {Path(ref.file).name} (sha256 {ref.sha256[:12]}…), "
        f"по одной на каждую строку A02. Заключение «годен / не годен» — после измерения всех пунктов."
    )
    notes.append(card.rules_line)
    return notes


# ---------- Сводка прогноза A07_02 ----------


def number(value, spec: str = ".2f") -> str:
    """Число из отчёта A6 по формату; нечисловое значение печатается как есть."""
    if value is None:
        return NOT_PASSED
    try:
        return format(float(value), spec)
    except (TypeError, ValueError):
        return str(value)


def forecast_of(d: DocInput, machine_id: str) -> MachineForecast | None:
    """Прогноз A6 по станку или None, если A6 его не передал."""
    return next((f for f in (d.forecast.forecasts if d.forecast else []) if f.machine_id == machine_id), None)


def forecast_status(item: MachineForecast) -> str | None:
    """Статус прогноза; у минимального JSON без status выводится из полей."""
    if item.failed:
        return "in_failure"
    return item.status or ("ok" if item.risk is not None else None)


def risk_cell_text(item: MachineForecast | None) -> str:
    """Графа «Риск 0–1 / уровень»: риск через format_risk, у станка без оценки — причина."""
    if item is None:
        return "нет оценки (A6 не передал прогноз) / не определён"
    status = forecast_status(item)
    if status == "in_failure":
        return "отказ активен — станок не назначается / не определён"
    if item.risk is None:
        reason = "недостаточно данных" if status == "insufficient_data" else "риск не передан"
        return f"нет оценки: {reason} / {LEVEL_RU['unknown']}"
    return f"{format_risk(item.risk)} / {LEVEL_RU.get(item.level or 'unknown', item.level)}"


def factor_text(item: MachineForecast | None) -> str:
    """Графа «Возможные признаки риска»: топ-признаки A6 или причина отсутствия оценки."""
    if item is None:
        return "A6 не передал прогноз по станку; A3 считает риск неизвестным."
    flags = [FLAG_RU.get(flag, flag) for flag in item.data_flags if flag != "in_failure_at_as_of"]
    status = forecast_status(item)
    if status == "in_failure":
        text = "Отказ активен на момент прогноза, риск нового отказа не рассчитывается."
    elif item.risk is None:
        text = "Нет оценки: " + (", ".join(flags) or "A6 не указал причину") + "."
    else:
        factors = [f"{x.label_ru} = {x.value:g} (вклад {x.contribution:+.2f} в логит)" for x in item.top_factors[:3]]
        text = "; ".join(factors) or f"признаки: {NOT_PASSED}"
        if flags:
            text += "; флаги данных: " + ", ".join(flags)
    if item.question:
        text += f" Вопрос A6: {item.question}"
    return text


def horizon_cell(d: DocInput, item: MachineForecast | None) -> Cell:
    """Графа «Горизонт, ч» с концом окна прогноза."""
    if item is None:
        return ("24", f"окно до {(d.as_of + timedelta(hours=24)).isoformat()} (U08)")
    end = item.horizon_end or (item.as_of + timedelta(hours=item.horizon_h))
    return (str(item.horizon_h), f"окно ({item.as_of.isoformat()}; {end.isoformat()}] (U08)")


def risk_of(d: DocInput, machine_id: str) -> str:
    """Риск станка для пояснений: «<станок> 3.0e-07 (низкий)»."""
    item = forecast_of(d, machine_id)
    if item is None or item.risk is None:
        return f"{machine_id} {risk_cell_text(item).split(' / ')[0]}"
    return f"{machine_id} {format_risk(item.risk)} ({LEVEL_RU.get(item.level or 'unknown', item.level)})"


def influence(d: DocInput, machine_id: str) -> str:
    """Как станок участвовал в выборе (U03: доступность → применимость → риск)."""
    chosen, feasible = [], []
    rejected: dict[str, list[str]] = {}
    effects: dict[str, list[str]] = {}
    for op in d.route.ops:
        operation = d.kit.operations.get(op.op_code or "")
        if operation is None or machine_id not in operation.machine_ids:
            continue  # станок не предусмотрен для операции справочником A05_02 — в сравнении не участвует
        candidate = next((c for c in op.candidates if c.machine == machine_id), None)
        if op.machine_id == machine_id:
            chosen.append(op_label(d, op))
            if op.decision.risk_effect:
                effects.setdefault(op.decision.risk_effect.strip().rstrip("."), []).append(op.seq)
        elif candidate is not None and candidate.verdict == "feasible":
            feasible.append(op_label(d, op))
        elif candidate is not None:
            rejected.setdefault(reason_text(candidate.reason_code, candidate.detail), []).append(op.seq)
    parts = []
    if chosen:
        parts.append("Назначен: " + ", ".join(chosen) + ".")
    if feasible:
        parts.append("Применим, но не выбран: " + ", ".join(feasible) + ".")
    for reason, seqs in rejected.items():
        parts.append(f"Отклонён до сравнения риска ({', '.join(seqs)}): {reason}.")
    mentioned = {machine_id}
    for text, seqs in effects.items():
        parts.append(f"Пояснение A3 ({', '.join(seqs)}): {humanize(text)}.")
        mentioned |= {m for m in d.kit.machines if re.search(rf"\b{re.escape(m)}\b", text)}
    if effects and len(mentioned) > 1:
        parts.append("Риск по A6 на 24 ч: " + ", ".join(risk_of(d, m) for m in sorted(mentioned)) + ".")
    machine = d.kit.machines.get(machine_id)
    if machine is None:
        parts.append("Станка нет в A05_01 этого прогона, в выборе не участвовал.")
    elif machine.available == "no":
        parts.append("Исключён из доступных (A05_01.available = no), риск не учитывался.")
    held = [op for op in d.route.ops if op.machine_id == machine_id and status_of(d, op) == "conditional"]
    if held:
        parts.append("Передать технологу: " + "; ".join(f"{op.seq} — {status_reason(d, op)}" for op in held) + ".")
    return " ".join(parts) or "Ни для одной операции маршрута не применим по A05_02."


def a07_02_row(d: DocInput, machine_id: str) -> list[Cell]:
    """Строка сводки прогноза по станку."""
    item = forecast_of(d, machine_id)
    status = forecast_status(item) if item else None
    status = STATUS_RU.get(status, status or "не указан") if item else "прогноз не передан"
    return [
        (machine_id, None),
        horizon_cell(d, item),
        (risk_cell_text(item), f"06_forecast.json (A6), статус: {status}"),
        (factor_text(item), "A6: вклад coef×z в логит, не физическая причина"),
        (influence(d, machine_id), "03_route.json (A3), порядок U03"),
    ]


def a07_02_rows(d: DocInput, extra_ids: tuple[str, ...] = ()) -> dict[str, list[Cell]]:
    """Строки сводки по станкам: станки с ЧПУ комплекта, станки из прогноза и строки формы."""
    ids = list(d.kit.machine_tool_ids())
    ids += [f.machine_id for f in (d.forecast.forecasts if d.forecast else []) if f.machine_id not in ids]
    ids += [m for m in extra_ids if m not in ids]
    return {machine_id: a07_02_row(d, machine_id) for machine_id in ids}


def data_type_of(d: DocInput) -> str | None:
    """Пометка происхождения данных A08/A09: поле data_type или допущение A6 со словом SYNTHETIC."""
    if d.forecast is None:
        return None
    if d.forecast.data_type:
        return d.forecast.data_type
    return "SYNTHETIC" if any("SYNTHETIC" in a for a in d.forecast.assumptions) else None


def model_text(d: DocInput) -> str:
    """Шапка «Модель и версия»: модель прогноза, признаки, C, хэши, версия A6, тип данных."""
    if d.forecast is None:
        return "A6 не запускался"
    rep = d.forecast
    main = rep.inference_model or rep.model
    parts = []
    if main is not None:
        parts.append(
            f"{main.name} ({MODEL_RU.get(main.name, 'модель A6')}), признаки {main.feature_set_version} "
            f"({len(main.features)} шт. из A08), C = {main.C:g}"
        )
        if rep.inference_model is not None:
            parts.append(f"прогноз — модель {rep.inference_model.model_hash[:12]}")
        if rep.model is not None:
            parts.append(f"метрики — модель {rep.model.model_hash[:12]}")
    else:
        parts.append(f"модель {NOT_PASSED}")
    parts.append(f"версия A6 {d.forecast_version}" if d.forecast_version else f"версия {NOT_PASSED}")
    parts.append(f"данные A08/A09: {data_type_of(d) or NOT_PASSED}")
    return "; ".join(parts)


def a07_02_header(d: DocInput) -> list[str]:
    """Деталь, модель и версия, время расчёта и часовой пояс."""
    items = d.forecast.forecasts if d.forecast else []
    calc = next((f.calc_time for f in items if f.calc_time), None)
    end = next((f.horizon_end for f in items if f.horizon_end), None) or d.as_of + timedelta(hours=24)
    offset = d.as_of.strftime("%z")
    zone = f"UTC{offset[:3]}:{offset[3:]}" if offset else "часовой пояс не указан"
    calc_text = f"расчёт {calc.isoformat()}" if calc else f"время расчёта {NOT_PASSED}"
    return [
        d.part,
        model_text(d),
        f"момент прогноза {d.as_of.isoformat()} ({zone}), {calc_text}, горизонт до {end.isoformat()}",
    ]


def observations_note(d: DocInput) -> str:
    """На каких наблюдениях получен прогноз и что найдено в качестве данных."""
    rep = d.forecast
    text = f"Наблюдения: показания A08 до момента {d.as_of.isoformat()} включительно, горизонт 24 ч (U08, U09)."
    dq = rep.data_quality if rep else {}
    if not dq:
        return text + f" Качество данных: {NOT_PASSED}."
    dropped = dq.get("dropped_after_as_of") or {}
    resets = dq.get("operating_hours_resets") or []
    text += (
        f" После момента отсечено строк A08: {dropped.get('a08_rows', NOT_PASSED)}, событий A09: "
        f"{dropped.get('a09_events', NOT_PASSED)}. Сбросов наработки: {len(resets)}, разрывов каденции: "
        f"{len(dq.get('time_gaps') or [])}, дублей: {len(dq.get('duplicates') or [])}."
    )
    for reset in resets:
        if isinstance(reset, dict):
            text += (
                f" {reset.get('machine_id', '?')}: наработка {reset.get('hours_before', '?')} → "
                f"{reset.get('hours_after', '?')} ч в {reset.get('at', '?')} (стык истории и новых показаний)."
            )
    labels = (rep.inputs or {}).get("labels_until") if rep else None
    if labels:
        text += f" Метки отказов известны до {labels}."
    return text


def levels_note(d: DocInput) -> str:
    """Границы уровней low/medium/high и как они выбраны."""
    levels = d.forecast.levels if d.forecast else {}
    main = levels.get("inference_model") if isinstance(levels.get("inference_model"), dict) else levels
    if not main or "high" not in main or "medium" not in main:
        return f"Границы уровней риска: {NOT_PASSED}."
    text = (
        f"Границы уровней риска (модель прогноза): низкий < {format_risk(main['medium'])} ≤ средний < "
        f"{format_risk(main['high'])} ≤ высокий."
    )
    if "high_share" in main and "medium_share" in main:
        text += (
            f" Выбраны так, чтобы «высокий» получали {number(main['high_share'], '.0%')}, «средний» — "
            f"{number(main['medium_share'], '.0%')} оценок (бюджет тревог)"
        )
        text += f"; по выборке: {main['chosen_on']}." if main.get("chosen_on") else "."
    return text


def metrics_note(d: DocInput) -> str:
    """Метрика качества человеческим текстом с пояснением, что она значит."""
    m = d.forecast.metrics if d.forecast else {}
    # Поле есть, но None: метрика не определена (в периоде проверки нет отказов), а не «не передана».
    undefined = "pr_auc" in m and m["pr_auc"] is None
    note = m.get("pr_auc_note") or m.get("not_validated") or "в периоде проверки нет ни одного отказа"
    parts = []
    if undefined:
        parts.append(f"Average Precision (PR-AUC) и ROC-AUC не определены: {note}")
    elif "pr_auc" in m:
        part = (
            f"Average Precision (PR-AUC) = {number(m['pr_auc'])} — насколько выше остальных модель ставит моменты, "
            f"после которых в 24 ч был отказ (1 — идеально)"
        )
        if "pr_auc_prior" in m:
            part += f"; уровень угадывания = доля таких моментов {number(m['pr_auc_prior'], '.3f')}"
        parts.append(part)
    if "roc_auc" in m and not (undefined and m["roc_auc"] is None):
        parts.append(f"ROC-AUC = {number(m['roc_auc'])} (0.5 — угадывание)")
    if "brier" in m:
        parts.append(f"Brier = {number(m['brier'], '.4f')} — средний квадрат ошибки вероятности, меньше — лучше")
    if "event_recall_high" in m:
        part = f"отказов периода проверки заранее отмечено уровнем «высокий»: {m['event_recall_high']}"
        if m.get("lead_time_h_median_high") is not None:
            part += f" (упреждение по медиане {number(m['lead_time_h_median_high'], 'g')} ч)"
        parts.append(part)
    if "false_high_per_machine_week" in m:
        parts.append(f"ложных тревог «высокий»: {number(m['false_high_per_machine_week'], 'g')} на станко-неделю")
    if not parts:
        if m.get("not_validated"):
            return f"Метрика проверки не рассчитана: {m['not_validated']}."
        return f"Метрика проверки: {NOT_PASSED}."
    text = "Метрика проверки (валидационная модель, период после границы): " + "; ".join(parts) + "."
    baselines = [
        f"{BASELINE_RU.get(name, name)} — AP "
        + ("не определена" if b["average_precision"] is None else number(b["average_precision"]))
        for name, b in (d.forecast.baselines or {}).items()
        if isinstance(b, dict) and "average_precision" in b
    ]
    if baselines:
        text += " Для сравнения простые правила: " + "; ".join(baselines) + "."
    if m.get("not_validated") and m["not_validated"] not in text:
        text += f" Модель не проверена: {m['not_validated']}."
    return text


def period_note(d: DocInput) -> str:
    """Период обучения и проверки, размеры выборок."""
    rep = d.forecast
    if rep is None or (rep.model is None and rep.split is None):
        return f"Период обучения и проверки: {NOT_PASSED}."
    m = rep.metrics or {}
    split = rep.split.isoformat() if rep.split else NOT_PASSED
    text = f"Граница проверки: {split} (U09)."
    if rep.model is not None:
        # trained_on у валидационной модели может содержать и правило проверки — его печатаем отдельно.
        train_rule = re.split(r";\s*валидац", rep.model.trained_on, maxsplit=1)[0].strip()
        text += (
            f" Обучение: период {train_rule} (окно метки целиком до границы); объём "
            f"{rep.model.n_train} точек, из них {rep.model.n_pos_train} с отказом в следующие 24 ч, "
            f"{rep.model.n_events_train} отказов."
        )
    if "n_val" in m:
        labels = (rep.inputs or {}).get("labels_until")
        until = f" до {labels}" if labels else ""
        text += (
            f" Проверка: период t ≥ {split} с полным 24-ч окном{until}; объём {m['n_val']} точек, "
            f"из них {m.get('n_val_pos', NOT_PASSED)} с отказом в следующие 24 ч, "
            f"{m.get('events_val', NOT_PASSED)} отказов."
        )
    if rep.inference_model is not None:
        text += (
            f" Прогноз выдаёт итоговая модель: {rep.inference_model.trained_on}; {rep.inference_model.n_train} точек."
        )
    return text


def a07_02_notes(d: DocInput) -> list[str]:
    """Пояснения под таблицей A07_02: данные, наблюдения, уровни, метрика, период, допущения."""
    notes = []
    data_type = data_type_of(d)
    notes.append(
        f"Исходные данные A08/A09: {data_type} — учебные данные, не реальная телеметрия (правило 7)."
        if data_type
        else f"Тип исходных данных A08/A09: {NOT_PASSED}."
    )
    notes += [observations_note(d), levels_note(d), metrics_note(d), period_note(d)]
    notes.append(
        "Риск сравнивается только среди применимых станков после проверки доступности "
        "и технологической возможности (U03). Риски меньше 0.001 печатаются в экспоненциальной записи "
        "(например, 3.0e-07), чтобы малые различия не превращались в одинаковые нули."
    )
    for text in d.forecast.assumptions if d.forecast else []:
        notes.append(f"Допущение A6: {humanize(text)}")
    no_risk = [f for f in (d.forecast.forecasts if d.forecast else []) if f.risk is None]
    for item in no_risk:
        number_ref = [
            str(i) for i, q in enumerate(d.questions, 1) if q.origin_agent == "A6" and item.machine_id in q.text
        ]
        notes.append(
            f"{item.machine_id}: {risk_cell_text(item).split(' / ')[0]}"
            + (f" — см. вопросы {', '.join(number_ref)}." if number_ref else ".")
        )
    held = [op for op in d.route.ops if status_of(d, op) in {"conditional", "blocked"}]
    if held:
        notes.append(
            "Передать технологу: " + "; ".join(f"{op_label(d, op)} — {status_reason(d, op)}" for op in held) + "."
        )
    else:
        notes.append("Операций, требующих решения технолога из-за риска или отсутствия замены, нет.")
    return notes


# ---------- Вопросы ----------


def question_rows(d: DocInput) -> list[list[Cell]]:
    """Перечень вопросов технологу; пустые «что уточнить» и «по умолчанию» помечаются явно."""
    rows = []
    for index, question in enumerate(d.questions, 1):
        missing = f"не указано агентом {question.origin_agent}"
        rows.append(
            [
                (str(index), question.qid),
                (question.origin_agent, None),
                (SEVERITY_RU.get(question.severity, question.severity), None),
                (humanize(question.text), None),
                (", ".join(question.affected_ops) or "—", None),
                (humanize(question.what_to_clarify) or missing, None),
                (humanize(question.default_assumed) or missing, None),
            ]
        )
    return rows
