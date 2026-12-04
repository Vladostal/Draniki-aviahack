"""Результат разбора нормативных требований."""

from typing import Literal

from pydantic import BaseModel

from .common import SourceRef


class Rule(BaseModel):
    """Пункт A04: ссылка на пункт, область применения и причина решения A1 по этому комплекту."""

    rule_id: str
    source: SourceRef
    text_excerpt: str
    applies_to: list[str]
    check_id: str | None = None
    status: Literal["applicable", "not_applicable", "unencoded"]
    reason: str


class NormsReport(BaseModel):
    """Отчёт A1: применимые, неприменимые и незакодированные пункты A04."""

    rules: list[Rule]
    not_applicable: list[Rule]
    unencoded: list[Rule]
