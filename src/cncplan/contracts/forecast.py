"""Поля прогноза A6, которые влияют на выбор оборудования."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

RiskLevel = Literal["low", "medium", "high", "unknown"]


class MachineForecast(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    machine_id: str
    as_of: AwareDatetime
    calc_time: AwareDatetime | None = None
    horizon_h: Literal[24] = 24
    risk: float | None = Field(default=None, ge=0, le=1)
    level: RiskLevel | None = None
    data_flags: list[str] = Field(default_factory=list)
    in_failure_at_as_of: bool = False

    @property
    def failed(self) -> bool:
        return self.in_failure_at_as_of or "in_failure_at_as_of" in self.data_flags


class ForecastReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    forecasts: list[MachineForecast]
