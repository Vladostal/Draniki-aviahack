"""Маршрут, причины отклонения и вход для проверки переходов."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import Question, SourceRef
from .forecast import RiskLevel


class Candidate(BaseModel):
    machine: str
    verdict: Literal["feasible", "chosen", "rejected"]
    reason_code: str | None = None
    risk: float | None = None
    level: RiskLevel | None = None
    detail: str | None = None
    evidence: list[str | dict] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)


class RouteDecision(BaseModel):
    rule_ids: list[str]
    risk_effect: str | None = None


class RouteOperation(BaseModel):
    key: str
    seq: str
    op_code: str | None
    name: str
    features: list[str]
    requirement_ids: list[str]
    machine_id: str | None = None
    workplace: str | None = None
    status: Literal["planned", "conditional", "blocked"]
    setup_id: str | None = None
    t_pz: float | None = None
    t_sht: float | None = None
    t_batch: float | None = None
    candidates: list[Candidate] = Field(default_factory=list)
    decision: RouteDecision
    reason_code: str | None = None
    sources: list[SourceRef] = Field(default_factory=list)


class RoutePlan(BaseModel):
    ops: list[RouteOperation]
    iteration: int
    batch_size: int
    total_planned_minutes: float
    questions: list[Question] = Field(default_factory=list)

    @property
    def full_batch_minutes(self) -> float | None:
        """Полная норма партии известна только для маршрута без блокировок."""
        return None if any(op.status == "blocked" for op in self.ops) else self.total_planned_minutes


class Infeasibility(BaseModel):
    """Отказ A4: пара «операция — станок» невыполнима целиком или для части элементов.

    Пустой `features` означает отказ для всей операции на этом станке. Непустой список
    называет fid элементов A2, которые нельзя выполнить этой операцией на этом станке;
    остальные элементы операции остаются выполнимыми.
    """

    op_code: str
    machine_id: str
    reason_code: str
    operation_key: str | None = None
    features: list[str] = Field(default_factory=list)
    text: str | None = None
    evidence: list[str | dict] = Field(default_factory=list)


class ProcessPlan(BaseModel):
    model_config = ConfigDict(extra="allow")

    op_cards: list[dict]
    inspection_card: dict
    infeasible: list[Infeasibility]


class DocsReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    files: list[dict] = Field(min_length=1)
    links_ok: bool | None = None
