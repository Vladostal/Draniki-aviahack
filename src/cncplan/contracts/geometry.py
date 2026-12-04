"""Поля результата A2, которые нужны маршруту."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Dimensions(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    x: float = Field(gt=0)
    y: float = Field(gt=0)
    z: float = Field(gt=0)

    def fits(self, capacity: "Dimensions") -> bool:
        """Проверяет габарит в осях описанного установа."""
        return self.x <= capacity.x and self.y <= capacity.y and self.z <= capacity.z


class Feature(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    fid: str
    kind: Literal[
        "base_plane", "outer_contour", "through_hole", "blind_hole",
        "counterbore", "pocket", "step", "bottom_step", "unknown",
    ]
    dims: dict[str, float] = Field(default_factory=dict)
    position: dict[str, float] = Field(default_factory=dict)
    access_dirs: list[str] = Field(default_factory=list)


class GeometryLink(BaseModel):
    model_config = ConfigDict(extra="allow")

    fid: str
    element_id: str
    requirement_ids: list[str] = Field(default_factory=list)


class GeometryReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    step_sha256: str
    units: Literal["mm"]
    bbox: Dimensions
    features: list[Feature]
    links: list[GeometryLink]
