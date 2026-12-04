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

    def source_text(self) -> str:
        """Короткие ссылки: «A06_02 <режим>.n_min_rpm; A05_01 <станок>.max_spindle_rpm»."""
        return "; ".join(short(ref) for ref in self.sources)


def short(ref: SourceRef) -> str:
    """Короткое имя источника для печати в ячейке."""
    name = ref.file.rsplit("/", 1)[-1].lstrip("!")
    for code in ("A05_01", "A05_02", "A05_03", "A06_01", "A06_02", "A04"):
        if name.startswith(code):
            name = code
            break
    else:
        if "Требования" in name:
            name = "A02"
        elif "Задание" in name:
            name = "Задание"
        elif name.lower().endswith((".step", ".stp")):
            name = "STEP"
    text = name
    if ref.row_key:
        text += f" {ref.row_key}"
    if ref.column:
        text += f".{ref.column}"
    return text


class CheckResult(BaseModel):
    """Одна проверка выполнимости (операция × станок)."""

    check: str
    ok: bool
    reason_code: str | None = None
    text: str


class Mode(BaseModel):
    """Режим резания перехода: n, F, ap, число проходов."""

    cutting_resource_id: str
    policy: str  # finish | mid
    n: Value
    F: Value
    ap: Value | None = None
    passes: int = 1

    def cell(self) -> str:
        """Текст графы «Режимы n / F / ap»."""
        ap = "—"
        if self.ap is not None and self.ap.value is not None:
            from .tables import fmt
            ap = f"{fmt(self.ap.value)} мм"
            if self.passes > 1:
                ap += f" × {self.passes} прох."
        from .tables import fmt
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
    """ОК технического контроля (самостоятельная операция, U04)."""

    card_id: str
    seq: str
    op_code: str
    workplace: str | None
    machine: str | None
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
