"""ЧЕРНОВИК контракта ForecastReport (А6 -> А3, А5). Ждёт согласования с R5 (общие контракты).

Ключевое правило для читателей: `risk is None` — НЕ «безопасно». Смотрите `status`:
ok | in_failure | insufficient_data. У таких станков `level == "unknown"`.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "a6.forecast.v0"


class Factor(BaseModel):
    feature: str
    label_ru: str
    value: float
    contribution: float = Field(description="coef_i * z_i в логите; не диагностика физической причины")


class MachineForecast(BaseModel):
    machine_id: str
    calc_time: str = Field(description="ISO +03:00; по умолчанию равно as_of (детерминизм)")
    as_of: str
    horizon_h: int = 24
    horizon_end: str
    risk: float | None = Field(description="P(новый FAILURE в (as_of, as_of+24ч]); None при status != ok")
    level: Literal["low", "medium", "high", "unknown"]
    status: Literal["ok", "in_failure", "insufficient_data"]
    top_factors: list[Factor] = []
    data_flags: list[str] = []
    question: str | None = Field(default=None, description="вопрос технологу, если risk is None")


class ModelInfo(BaseModel):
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
    agent: str = "A6_forecast"
    schema_version: str = SCHEMA_VERSION
    as_of: str
    split: str
    model: ModelInfo = Field(description="валидационная модель: обучена только до split, по ней все метрики")
    inference_model: ModelInfo = Field(description="итоговый refit на всех размеченных точках, по нему прогноз")
    metrics: dict = Field(description="поле pr_auc — это Average Precision (AP), не площадь под PR-кривой по трапециям")
    baselines: dict
    levels: dict
    forecasts: list[MachineForecast]
    data_quality: dict
    inputs: dict
    assumptions: list[str] = []
    questions: list[str] = []
