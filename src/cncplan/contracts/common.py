"""Источник, вопрос технологу и результат агента."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class SourceRef(BaseModel):
    """Источник числа: файл комплекта с его SHA-256 и, при необходимости, строка и столбец."""

    file: str
    sha256: str
    row_key: str | None = None
    column: str | None = None

    def at(self, row_key: str, column: str | None = None) -> "SourceRef":
        """Уточняет место в исходном файле."""
        return self.model_copy(update={"row_key": row_key, "column": column})


class Question(BaseModel):
    """Вопрос технологу: что неясно, какие операции затронуты и какое допущение принято до ответа."""

    qid: str
    origin_agent: str
    severity: Literal["blocker", "warn", "info"]
    text: str
    affected_ops: list[str] = Field(default_factory=list)
    what_to_clarify: str | None = None
    default_assumed: str | None = None


class Envelope(BaseModel, Generic[T]):
    """Единая обёртка результата агента: полезная нагрузка, замечания, вопросы и источники."""

    agent: str
    version: str
    payload: T
    issues: list[str | dict] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
