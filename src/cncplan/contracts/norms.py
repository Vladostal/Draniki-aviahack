"""Результат разбора нормативных требований."""

from typing import Literal

from pydantic import BaseModel

from .common import SourceRef


class Rule(BaseModel):
    rule_id: str
    source: SourceRef
    text_excerpt: str
    applies_to: list[str]
    check_id: str | None = None
    status: Literal["applicable", "not_applicable", "unencoded"]
    reason: str


class NormsReport(BaseModel):
    rules: list[Rule]
    not_applicable: list[Rule]
    unencoded: list[Rule]
