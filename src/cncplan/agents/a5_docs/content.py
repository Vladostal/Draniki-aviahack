"""Содержимое документов A5: строки МК, ОК, ОК ТК, A07_02 и вопросов.

Здесь собираются тексты ячеек вместе с источником («откуда число»). DOCX и HTML
рендерят одно и то же содержимое, поэтому номера и значения в них совпадают.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from docx import Document

from cncplan.agents.a4_process.models import InspectionCard, OpCard
from cncplan.agents.a4_process.tables import Shop, fmt
from cncplan.contracts.common import Question
from cncplan.contracts.forecast import ForecastReport
from cncplan.contracts.geometry import GeometryReport
from cncplan.contracts.route import RoutePlan
from cncplan.io.kit_loader import Kit

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext

Cell = tuple[str, str | None]
SEVERITY_RU = {"blocker": "блокирует", "warn": "важно", "info": "к сведению"}
LEVEL_RU = {"low": "низкий", "medium": "средний", "high": "высокий", "unknown": "не определён"}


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

    @property
    def part(self) -> str:
        """Обозначение и наименование детали из Задания."""
        return self.order_cells.get("Деталь") or self.kit.order.part_id

    def card_of(self, seq: str) -> OpCard | None:
        return next((c for c in self.cards + self.blocked if c.seq == seq), None)


def read_order_cells(path: Path) -> dict[str, str]:
    """Таблица «Параметр | Значение» Задания как словарь."""
    doc = Document(path)
    return {
        row.cells[0].text.strip(): row.cells[1].text.strip()
        for table in doc.tables for row in table.rows if len(row.cells) == 2
    }


def collect_questions(ctx: "RunContext") -> list[Question]:
    """Вопросы всех агентов без повторов (по qid и тексту), блокирующие — первыми."""
    seen: set[tuple[str, str]] = set()
    result: list[Question] = []
    for agent in ("A1", "A2", "A6", "A3", "A4"):
        envelope = ctx.results.get(agent)
        if envelope is None:
            continue
        extra = list(getattr(envelope.payload, "questions", []) or [])
        for question in list(envelope.questions) + extra:
            key = (question.qid, question.text)
            if key not in seen:
                seen.add(key)
                result.append(question)
    order = {"blocker": 0, "warn": 1, "info": 2}
    return sorted(result, key=lambda q: order[q.severity])


def load(ctx: "RunContext") -> DocInput:
    """Собирает вход A5 из контекста раннера."""
    process = ctx.results["A4"].payload
    extra = process.model_extra or {}
    inspection = InspectionCard.model_validate(process.inspection_card) if process.inspection_card else None
    manifest_path = ctx.run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    return DocInput(
        kit=ctx.kit, shop=Shop(ctx.kit), route=ctx.results["A3"].payload,
        cards=[OpCard.model_validate(card) for card in process.op_cards],
        blocked=[OpCard.model_validate(card) for card in extra.get("blocked_cards", [])],
        inspection=inspection, process=process.model_dump(mode="json"),
        forecast=ctx.results["A6"].payload if "A6" in ctx.results else None,
        geometry=ctx.results["A2"].payload if "A2" in ctx.results else None,
        norms=ctx.results["A1"].payload if "A1" in ctx.results else None,
        questions=collect_questions(ctx), order_cells=read_order_cells(ctx.kit.path("order")),
        as_of=ctx.as_of, run_dir=ctx.run_dir, manifest=manifest,
    )


def question_ref(d: DocInput, seq: str) -> str:
    """Номера вопросов, которые касаются операции: «см. вопросы 2, 5»."""
    numbers = [str(i) for i, q in enumerate(d.questions, 1) if seq in q.affected_ops]
    return f"см. вопросы {', '.join(numbers)}" if numbers else "см. вопросы технологу"


# ---------- МК ----------

def mk_header(d: DocInput) -> list[str]:
    """Деталь, материал, заготовка, партия — из Задания."""
    cells = d.order_cells
    return [d.part, cells.get("Материал", d.kit.order.material),
            cells.get("Заготовка", ""), cells.get("Партия", str(d.kit.order.batch_size))]


def related_card(d: DocInput, op) -> str:
    """Графа «Связанная карта» = номер карты = имя файла = якорь HTML."""
    if op.op_code == "OP15":
        return "МК"
    if op.op_code == "OP80" and d.inspection and op.machine_id:
        return d.inspection.card_id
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
        name = f"{op.name} / {code}"
        if op.status == "blocked":
            rows.append([
                (op.seq, None), (name, f"A3: {op.reason_code}"), ("—", None),
                ("не назначен", f"ЗАБЛОКИРОВАНО: {op.reason_code}; {question_ref(d, op.seq)}"),
                ("—", None), ("—", None), (related_card(d, op), None),
            ])
            continue
        machine_src = f"A05_01 {op.machine_id}; выбор A3"
        if op.status == "conditional":
            machine_src += f"; условно ({op.reason_code})"
        rows.append([
            (op.seq, "U04"), (name, f"A05_02 {code}.operation_name"),
            (d.shop.workplace(op.machine_id), f"A05_01 {op.machine_id}.equipment_type"),
            (op.machine_id or "—", machine_src),
            (fmt(op.t_pz), f"A05_02 {code}.setup_min_per_batch"),
            (fmt(op.t_sht), f"A05_02 {code}.piece_min"),
            (related_card(d, op), None),
        ])
    return rows


def mk_notes(d: DocInput) -> list[str]:
    """Итоги МК: время партии, заблокированные операции, правила."""
    total = d.route.total_planned_minutes
    batch = d.route.batch_size
    notes = [f"Итого на партию {batch} шт.: Σ(Тпз + партия × Тшт) = {fmt(round(total, 1))} мин "
             f"(≈ {fmt(round(total / 60, 1))} ч). Тпз и Тшт — A05_02, партия — Задание."]
    blocked = [op for op in d.route.ops if op.status == "blocked"]
    if blocked:
        notes.append("Не обоснованы и в итог времени не входят: " + "; ".join(
            f"{op.seq} {op.op_code or op.key} ({op.reason_code})" for op in blocked))
    conditional = [op for op in d.route.ops if op.status == "conditional"]
    if conditional:
        notes.append("Назначены условно: " + "; ".join(
            f"{op.seq} {op.op_code} на {op.machine_id} ({op.reason_code})" for op in conditional))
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
    return [d.part, f"{card.seq} ({card.op_code or '—'}) · {card.card_id}",
            d.shop.machine_label(card.machine), card.setup_text or "—"]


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
        return [[("—", None),
                 (f"ОПЕРАЦИЯ ЗАБЛОКИРОВАНА: {card.block_reason}. Переходы не назначены.", "A3"),
                 ("—", None), ("—", None),
                 (", ".join(card.requirement_ids) or "—", "требования A02 без обоснованной операции")]]
    rows = []
    for tr in card.transitions:
        tooling_src = f"A05_03 {tr.tid}" + (f"; A06_01 {tr.tool_id}" if tr.tool_id else "")
        if tr.compat_line:
            tooling_src += f"; {tr.compat_line}"
        rows.append([
            (tr.tr_no, None), (tr.text, f"A05_03 {tr.tid}.action"), (tr.tooling_text, tooling_src),
            mode_cell(tr), (tr.control_text, "A02 → ОК ТК" if tr.requirement_refs else None),
        ])
    return rows


def ok_notes(card: OpCard) -> list[str]:
    """Строки под таблицей ОК."""
    if card.status == "blocked":
        return [f"Причина: {card.block_reason}. Кандидаты: {card.feasibility_text or 'нет'}.",
                "Операция передаётся технологу (см. Вопросы технологу).", card.rules_line]
    notes = [card.op_control, card.feasibility_text, card.risk_note]
    if card.t_pz and card.t_sht:
        notes.append(f"Тпз {fmt(card.t_pz.value)} мин на партию, Тшт {fmt(card.t_sht.value)} мин "
                     f"(A05_02 {card.op_code}).")
    if card.ke_ref:
        notes.append(f"Эскиз: {card.ke_ref}.")
    notes.extend([card.rules_line, card.sources_line])
    return [n for n in notes if n]


# ---------- ОК ТК ----------

def tk_header(d: DocInput, card: InspectionCard) -> list[str]:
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
        if line.instrument_ok is False:
            method_src = f"ВНИМАНИЕ: {line.instrument_note}"
        rows.append([
            (line.line_no, None),
            (f"{line.element_label}: {line.parameter}", f"A02 {line.requirement_id}"),
            (line.criterion_text, criterion_source(line)),
            (line.method, method_src),
            (line.result, None),
        ])
    return rows


def tk_notes(d: DocInput, card: InspectionCard) -> list[str]:
    notes = []
    if card.setup_text:
        notes.append(f"Базирование: {card.setup_text}")
    if card.t_pz and card.t_sht:
        notes.append(f"Тпз {fmt(card.t_pz.value)} мин на партию, Тшт {fmt(card.t_sht.value)} мин (A05_02 OP80).")
    ref = d.kit.files["A02"]
    notes.append(f"Строки взяты из {Path(ref.file).name} (sha256 {ref.sha256[:12]}…), "
                 f"по одной на каждую строку A02. Заключение «годен / не годен» — после измерения всех пунктов.")
    notes.append(card.rules_line)
    return notes


# ---------- A07_02 ----------

def influence(d: DocInput, machine_id: str) -> str:
    """Как станок участвовал в выборе (U03: доступность → применимость → риск)."""
    chosen, feasible, rejected, effects = [], [], [], []
    for op in d.route.ops:
        for candidate in op.candidates:
            if candidate.machine != machine_id:
                continue
            label = f"{op.seq} {op.op_code}"
            if op.machine_id == machine_id:
                chosen.append(label)
                if op.decision.risk_effect and "вместо" in op.decision.risk_effect:
                    effects.append(f"{label}: {op.decision.risk_effect}")
            elif candidate.verdict == "feasible":
                feasible.append(label)
            elif candidate.reason_code and not (
                op.op_code in {"OP15", "OP80"} and candidate.reason_code.startswith("NOT_ALLOWED")
            ):
                rejected.append(f"{label} ({candidate.reason_code})")
    parts = []
    if chosen:
        parts.append("Назначен: " + ", ".join(chosen) + ".")
    if feasible:
        parts.append("Применим, но не выбран: " + ", ".join(feasible) + ".")
    if rejected:
        parts.append("Отклонён до сравнения риска: " + ", ".join(rejected) + ".")
    if effects:
        parts.append("Риск изменил выбор: " + "; ".join(effects) + ".")
    machine = d.kit.machines.get(machine_id)
    if machine and machine.available == "no":
        parts.append("Исключён из доступных (A05_01.available = no), риск не учитывался.")
    held = [f"{op.seq} {op.op_code}" for op in d.route.ops
            if op.machine_id == machine_id and op.status == "conditional"]
    if held:
        parts.append("Передать технологу (замены нет): " + ", ".join(held) + ".")
    return " ".join(parts) or "Ни для одной операции маршрута не применим."


def factor_text(forecast) -> str:
    """Признаки риска из прогноза A6 (если A6 их передал)."""
    extra = forecast.model_extra or {}
    factors = extra.get("top_factors") or extra.get("factors") or []
    texts = []
    for item in factors[:3]:
        if isinstance(item, dict):
            name = item.get("feature_ru") or item.get("feature") or item.get("name")
            value = item.get("value")
            texts.append(f"{name} = {value}" if value is not None else str(name))
        else:
            texts.append(str(item))
    if forecast.data_flags:
        texts.append("флаги данных: " + ", ".join(forecast.data_flags))
    return "; ".join(texts) or "A6 не передал признаки"


def a07_02_rows(d: DocInput) -> dict[str, list[Cell]]:
    """Строки сводки прогноза по станкам: риск, уровень, признаки, влияние."""
    rows: dict[str, list[Cell]] = {}
    for forecast in (d.forecast.forecasts if d.forecast else []):
        level = LEVEL_RU.get(forecast.level or "", forecast.level or "—")
        risk = "нет данных" if forecast.risk is None else f"{forecast.risk:.3f}"
        horizon_end = forecast.as_of.isoformat()
        rows[forecast.machine_id] = [
            (forecast.machine_id, None),
            (str(forecast.horizon_h), f"Задание: момент {horizon_end}"),
            (f"{risk} / {level}", "06_forecast.json (A6)"),
            (factor_text(forecast), "A6"),
            (influence(d, forecast.machine_id), "03_route.json (A3), порядок U03"),
        ]
    return rows


def a07_02_header(d: DocInput) -> list[str]:
    """Деталь, модель и версия, время расчёта и часовой пояс."""
    extra = (d.forecast.model_extra or {}) if d.forecast else {}
    model = extra.get("model") or {}
    if isinstance(model, dict):
        model_text = " ".join(str(model.get(k)) for k in ("name", "version") if model.get(k)) or "не передано A6"
    else:
        model_text = str(model)
    calc = next((f.calc_time for f in (d.forecast.forecasts if d.forecast else []) if f.calc_time), None)
    moment = d.as_of.isoformat()
    calc_text = f"расчёт {calc.isoformat()}" if calc else "время расчёта не передано A6"
    return [d.part, model_text, f"момент прогноза {moment} (UTC+03:00), {calc_text}"]


def a07_02_notes(d: DocInput) -> list[str]:
    """Пояснения под таблицей A07_02: наблюдения, границы уровней, метрика, период проверки."""
    extra = (d.forecast.model_extra or {}) if d.forecast else {}
    notes = []
    data_type = extra.get("data_type")
    if data_type:
        notes.append(f"Тип данных прогноза: {data_type}.")
    notes.append(f"Прогноз на момент {d.as_of.isoformat()} из Задания, горизонт 24 ч; "
                 "использованы показания A08 до этого момента включительно (U09).")
    levels = extra.get("levels")
    notes.append(f"Границы уровней риска: {json.dumps(levels, ensure_ascii=False)}." if levels
                 else "Границы уровней: не переданы A6.")
    metrics = extra.get("metrics")
    notes.append(f"Метрика проверки: {json.dumps(metrics, ensure_ascii=False)}." if metrics
                 else "Метрика и период проверки: не переданы A6.")
    for key in ("split", "train_period", "val_period", "limitations"):
        if extra.get(key):
            notes.append(f"{key}: {extra[key]}")
    notes.append("Риск сравнивается только среди применимых станков после проверки доступности "
                 "и технологической возможности (U03).")
    held = [op for op in d.route.ops if op.status in {"conditional", "blocked"}]
    if held:
        notes.append("Передать технологу: " + "; ".join(
            f"{op.seq} {op.op_code or op.key} ({op.reason_code})" for op in held) + ".")
    else:
        notes.append("Операций, требующих решения технолога из-за риска или отсутствия замены, нет.")
    return notes


# ---------- Вопросы ----------

def question_rows(d: DocInput) -> list[list[Cell]]:
    """Перечень вопросов технологу."""
    rows = []
    for index, question in enumerate(d.questions, 1):
        rows.append([
            (str(index), question.qid), (question.origin_agent, None),
            (SEVERITY_RU.get(question.severity, question.severity), None),
            (question.text, None), (", ".join(question.affected_ops) or "—", None),
            (question.what_to_clarify or "—", None), (question.default_assumed or "—", None),
        ])
    return rows
