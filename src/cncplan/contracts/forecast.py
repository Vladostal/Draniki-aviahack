"""Контракт прогноза A6: риск по станкам для A3 и данные сводки A07_02 для A5.

Обязательны только `machine_id` и `as_of`: так раннер принимает и полный отчёт агента A6,
и готовый JSON с минимальным набором полей. `risk is None` не означает «безопасно»:
причину показывает `status` (ok | in_failure | insufficient_data), уровень у таких станков `unknown`.
"""

from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from .common import Question

SCHEMA_VERSION = "a6.forecast.v1"

RiskLevel = Literal["low", "medium", "high", "unknown"]
ForecastStatus = Literal["ok", "in_failure", "insufficient_data"]


def format_risk(risk: float | None) -> str:
    """Риск для текста карт и вопросов: малые значения не превращаются в «0.000»."""
    if risk is None:
        return "нет оценки"
    return f"{risk:.3f}" if risk >= 0.001 else f"{risk:.1e}"


class Factor(BaseModel):
    """Признак, сильнее всего сдвинувший оценку риска."""

    feature: str
    label_ru: str
    value: float
    contribution: float = Field(description="coef_i * z_i в логите; не диагностика физической причины")


class MachineForecast(BaseModel):
    """Прогноз по одному станку на момент `as_of`."""

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    machine_id: str
    as_of: AwareDatetime
    calc_time: AwareDatetime | None = None
    horizon_h: Literal[24] = 24
    horizon_end: AwareDatetime | None = None
    risk: float | None = Field(
        default=None, ge=0, le=1,
        description="P(новый FAILURE в (as_of, as_of+24ч]); None при status != ok",
    )
    level: RiskLevel | None = None
    status: ForecastStatus | None = None
    top_factors: list[Factor] = Field(default_factory=list)
    data_flags: list[str] = Field(default_factory=list)
    question: str | None = Field(default=None, description="вопрос технологу, если risk is None")
    in_failure_at_as_of: bool = False

    @property
    def failed(self) -> bool:
        """Отказ активен на момент прогноза: станок нельзя назначать."""
        return (
            self.in_failure_at_as_of
            or self.status == "in_failure"
            or "in_failure_at_as_of" in self.data_flags
        )


class ModelInfo(BaseModel):
    """Паспорт обученной модели: по нему жюри проверяет воспроизводимость."""

    name: str = "logreg_l2"
    feature_set_version: str
    features: list[str]
    C: float
    cv_ap_by_C: dict[str, float]
    model_hash: str
    trained_on: str = Field(description="описание обучающей выборки")
    n_train: int
    n_pos_train: int
    n_events_train: int


class ForecastReport(BaseModel):
    """Отчёт A6. Всё, кроме `forecasts`, необязательно для готового внешнего JSON."""

    model_config = ConfigDict(extra="allow")

    agent: str = "A6_forecast"
    schema_version: str = SCHEMA_VERSION
    data_type: str | None = Field(
        default=None, description="пометка происхождения данных A08/A09, например SYNTHETIC",
    )
    as_of: AwareDatetime | None = None
    split: AwareDatetime | None = None
    model: ModelInfo | None = Field(
        default=None, description="валидационная модель: обучена только до split, по ней все метрики",
    )
    inference_model: ModelInfo | None = Field(
        default=None, description="итоговый refit на всех размеченных точках, по нему прогноз",
    )
    metrics: dict[str, Any] = Field(
        default_factory=dict,
        description="поле pr_auc — это Average Precision (AP), не площадь под PR-кривой по трапециям",
    )
    baselines: dict[str, Any] = Field(default_factory=dict)
    levels: dict[str, Any] = Field(default_factory=dict)
    forecasts: list[MachineForecast]
    data_quality: dict[str, Any] = Field(default_factory=dict)
    inputs: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
