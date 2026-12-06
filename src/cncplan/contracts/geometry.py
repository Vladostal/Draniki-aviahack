"""Поля результата A2, которые нужны маршруту."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Dimensions(BaseModel):
    """Размеры по осям X, Y, Z в мм (габарит детали, заготовки или рабочей зоны станка)."""

    model_config = ConfigDict(allow_inf_nan=False)

    x: float = Field(gt=0)
    y: float = Field(gt=0)
    z: float = Field(gt=0)

    def fits(self, capacity: "Dimensions") -> bool:
        """Проверяет габарит в осях описанного установа."""
        return self.x <= capacity.x and self.y <= capacity.y and self.z <= capacity.z


class Feature(BaseModel):
    """Элемент STEP, найденный A2: вид, размеры и положение в мм от баз A/B/C, стороны доступа.

    chamfer (фаска/зенковка), slot (паз) и boss (выступ) A3 пока не обрабатывает:
    для них маршрут задаёт вопрос «технология не подобрана».
    """

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    fid: str
    kind: Literal[
        "base_plane",
        "outer_contour",
        "through_hole",
        "blind_hole",
        "counterbore",
        "pocket",
        "step",
        "bottom_step",
        "chamfer",
        "slot",
        "boss",
        "unknown",
    ]
    dims: dict[str, float] = Field(default_factory=dict)
    position: dict[str, float] = Field(default_factory=dict)
    access_dirs: list[str] = Field(default_factory=list)


class GeometryLink(BaseModel):
    """Связь элемента STEP (fid) с группой строк A02 (element_id).

    method — что сравнивалось (вид + координаты [+ размеры]), residual_mm — наибольшая невязка, мм.
    """

    model_config = ConfigDict(extra="allow")

    fid: str
    element_id: str
    requirement_ids: list[str] = Field(default_factory=list)
    method: str | None = None
    residual_mm: float | None = None


class GeometryReport(BaseModel):
    """Результат A2: габарит, элементы STEP, связи с A02 и то, что связать не удалось."""

    model_config = ConfigDict(extra="allow")

    step_sha256: str
    units: Literal["mm"]
    bbox: Dimensions
    features: list[Feature]
    links: list[GeometryLink]
    unmatched_features: list[str] = Field(default_factory=list)
    unmatched_requirements: list[str] = Field(default_factory=list)
