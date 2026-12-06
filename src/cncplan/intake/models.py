"""Данные приёмщика: предложение изменения, решение предохранителя и отчёт о разборе документа."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cncplan.io.change_applier import Change, Value

Source = Literal["rules", "llm", "rules+llm"]


class Proposal(BaseModel):
    """Предложение изменить одну ячейку или удалить строку; quote — дословный фрагмент документа-основания."""

    model_config = ConfigDict(extra="forbid")

    table: str = Field(min_length=1, max_length=16)
    key: str = Field(min_length=1, max_length=64)
    field: str | None = Field(default=None, max_length=64)
    value: str | None = Field(default=None, max_length=200)
    op: Literal["set", "drop"] = "set"
    quote: str = Field(min_length=3, max_length=400)
    source: Source = "rules"


class Verdict(BaseModel):
    """Решение предохранителя по предложению: принято или отклонено, с кодом и текстом причины."""

    proposal: Proposal
    accepted: bool
    code: str
    reason: str
    old: Value = None
    new: Value = None
    # Принятое изменение в формате ядра: именно оно уходит в пересчёт
    change: Change | None = None


class LLMStatus(BaseModel):
    """Как отработала модель: ok — предложения получены, skipped — не вызывалась, failed — ответа нет."""

    provider: str = "none"
    model: str | None = None
    status: Literal["ok", "skipped", "failed"] = "skipped"
    reason: str | None = None
    proposed: int = 0


class IntakeReport(BaseModel):
    """Итог разбора документа: что принято, что отклонено и почему, что осталось технологу."""

    document: str
    document_sha256: str
    chars: int
    base_run: str
    llm: LLMStatus
    verdicts: list[Verdict]
    unparsed: list[str]
    new_issues: list[str]
    run_dir: str | None = None

    @property
    def accepted(self) -> list[Verdict]:
        """Принятые изменения в порядке применения."""
        return [item for item in self.verdicts if item.accepted]

    @property
    def rejected(self) -> list[Verdict]:
        """Отклонённые предложения (без совпадающих с текущим состоянием)."""
        return [item for item in self.verdicts if not item.accepted and item.code != "NO_CHANGE"]
