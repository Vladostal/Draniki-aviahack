"""Модели результата A4. В контракте `ProcessPlan` карты лежат как словари (extra="allow"),
поэтому подробные модели живут в агенте и выгружаются через `model_dump(mode="json")`.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from cncplan.contracts.common import SourceRef


class Value(BaseModel):
    """Число карты вместе с источниками и способом получения («откуда число?»)."""

    value: float | str | None
    unit: str | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    derivation: str = ""


class CheckResult(BaseModel):
    """Одна проверка выполнимости (операция × станок).

    `elements` и `fids` пусты для проверок всей операции (станок, инструмент, режим) и
    называют элементы A02 и STEP для проверок по элементу (ширина, радиус, Ø, вылет, позиция).
    """

    check: str
    ok: bool
    reason_code: str | None = None
    text: str
    elements: list[str] = Field(default_factory=list)
    fids: list[str] = Field(default_factory=list)


class Mode(BaseModel):
    """Режим резания перехода: n, F, ap, число проходов."""

    cutting_resource_id: str
    policy: str  # политика: finish (чистовая) или mid (середина диапазона)
    n: Value
    F: Value
    ap: Value | None = None
    passes: int = 1

    def cell(self) -> str:
        """Текст графы «Режимы n / F / ap»."""
        from .tables import fmt

        ap = "—"
        if self.ap is not None and self.ap.value is not None:
            ap = f"{fmt(self.ap.value)} мм"
            if self.passes > 1:
                ap += f" × {self.passes} прох."
        return f"{fmt(self.n.value)} об/мин / {fmt(self.F.value)} мм/мин / {ap}"


class Transition(BaseModel):
    """Переход операционной карты."""

    tr_no: str
    tid: str
    text: str
    tool_id: str | None = None
    holder_id: str | None = None
    fixture_ids: list[str] = Field(default_factory=list)
    tooling_text: str = ""
    mode: Mode | None = None
    mode_note: str | None = None
    compat_line: str = ""
    requirement_refs: list[str] = Field(default_factory=list)
    control_text: str = ""
    sources: list[SourceRef] = Field(default_factory=list)


class OpCard(BaseModel):
    """Операционная карта обработки (или заглушка заблокированной операции)."""

    card_id: str
    seq: str
    op_code: str | None
    op_name: str
    machine: str | None
    workplace: str | None
    status: str
    block_reason: str | None = None
    setup_text: str = ""
    transitions: list[Transition] = Field(default_factory=list)
    op_control: str = ""
    requirement_ids: list[str] = Field(default_factory=list)
    t_pz: Value | None = None
    t_sht: Value | None = None
    risk_note: str = ""
    feasibility_text: str = ""
    sources_line: str = ""
    rules_line: str = ""
    ke_ref: str | None = None


class InspectionLine(BaseModel):
    """Строка ОК технического контроля: одна строка A02 — одна строка карты."""

    line_no: str
    requirement_id: str
    element_id: str
    element_label: str
    parameter: str
    lower: float | None = None
    upper: float | None = None
    unit: str = ""
    criterion_text: str
    method: str
    instrument_id: str | None = None
    instrument_ok: bool | None = None
    instrument_note: str = ""
    result: str = "Подлежит измерению"
    sources: list[SourceRef] = Field(default_factory=list)


class InspectionCard(BaseModel):
    """ОК технического контроля (самостоятельная операция, U04).

    Если A3 не нашёл рабочего места контроля, карта остаётся одна: `status="blocked"` и
    `block_reason` с причиной; отдельная ОК-заглушка для этой операции не выпускается.
    """

    card_id: str
    seq: str
    op_code: str
    workplace: str | None
    machine: str | None
    status: str = "planned"
    block_reason: str | None = None
    setup_text: str = ""
    lines: list[InspectionLine] = Field(default_factory=list)
    t_pz: Value | None = None
    t_sht: Value | None = None
    rules_line: str = ""


class FeasibilityRow(BaseModel):
    """Строка таблицы «Обоснование выполнимости»."""

    seq: str
    op_code: str
    machine_id: str
    chosen: bool
    verdict: str
    reason_codes: list[str] = Field(default_factory=list)
    checks: list[CheckResult] = Field(default_factory=list)
