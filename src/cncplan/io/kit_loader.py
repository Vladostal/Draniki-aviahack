"""Чтение комплекта участника и фиксация происхождения входных данных."""

import csv
import re
from datetime import datetime, timedelta, timezone
from hashlib import file_digest
from pathlib import Path
from typing import Literal

from docx import Document
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from cncplan.contracts.common import SourceRef
from cncplan.contracts.geometry import Dimensions

COMMON_DIRECTORY = "00_Общие_материалы"
COMMON_SECTIONS = ("02_Нормативы_и_справочники", "03_Формы", "04_Данные_ML")
COMMON_FILES = {
    "A04": ".docx", "A05_01": ".csv", "A05_02": ".csv", "A05_03": ".csv",
    "A06_01": ".csv", "A06_02": ".csv", "A07_01": ".docx", "A07_02": ".docx",
    "A08": ".csv", "A09": ".csv",
}
MOSCOW = timezone(timedelta(hours=3))


class ProductionOrder(BaseModel):
    part_id: str
    material: str
    blank: Dimensions
    batch_size: int = Field(gt=0)
    as_of: AwareDatetime


class Machine(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    machine_id: str
    available: Literal["yes", "no"]
    operation_ids: tuple[str, ...]
    capacity_x_mm: float = Field(gt=0)
    capacity_y_mm: float = Field(gt=0)
    capacity_z_mm: float = Field(gt=0)
    max_spindle_rpm: float | None = Field(default=None, gt=0)
    max_feed_mm_min: float | None = Field(default=None, gt=0)

    @property
    def capacity(self) -> Dimensions:
        return Dimensions(x=self.capacity_x_mm, y=self.capacity_y_mm, z=self.capacity_z_mm)


class Operation(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    operation_id: str
    operation_name: str
    machine_ids: tuple[str, ...]
    transition_ids: tuple[str, ...]
    setup_min_per_batch: float = Field(ge=0)
    piece_min: float = Field(ge=0)


class Kit(BaseModel):
    folder: Path
    common: Path
    order: ProductionOrder
    files: dict[str, SourceRef]
    requirements: dict[str, dict[str, str]]
    machines: dict[str, Machine]
    operations: dict[str, Operation]
    transitions: dict[str, dict[str, str]]
    resources: dict[str, dict[str, str]]
    modes: dict[str, dict[str, str]]

    def path(self, key: str) -> Path:
        return Path(self.files[key].file)


def participant_path(path: Path) -> Path:
    """Разрешает путь участника, в том числе при наличии символической ссылки."""
    resolved = path.resolve()
    for part in (*path.parts, *resolved.parts):
        name = re.sub(r"[ _-]+", "_", part.casefold())
        if any(marker in name for marker in (
            "kontrol_i_ekspert", "только_для_жюри", "rukovodstvo_eksperta",
        )) or re.match(r"np_k(?:[._]|$)", name):
            raise ValueError(f"Служебный путь жюри вне комплекта участника: {path}")
    return resolved


def source_ref(path: Path) -> SourceRef:
    path = participant_path(path)
    with path.open("rb") as stream:
        return SourceRef(file=str(path), sha256=file_digest(stream, "sha256").hexdigest())


def rows_by(path: Path, key: str) -> dict[str, dict[str, str]]:
    """Читает справочник U06 и выявляет пустые и повторные ключи."""
    with participant_path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = reader.fieldnames or []
        if key not in columns or len(set(columns)) != len(columns):
            raise ValueError(f"{path.name}: ожидается уникальный столбец {key}")
        rows = {}
        for row in reader:
            row_id = row.get(key)
            if not row_id or row_id in rows or None in row or None in row.values():
                raise ValueError(f"{path.name}, строка {reader.line_num}: некорректная запись {key}")
            rows[row_id] = row
    if not rows:
        raise ValueError(f"{path.name}: пустой справочник")
    return rows


def single_file(paths: list[Path], label: str) -> Path:
    if len(paths) != 1:
        raise ValueError(f"{label}: ожидается один файл, найдено {len(paths)}")
    return participant_path(paths[0])


def read_order(path: Path) -> ProductionOrder:
    doc = Document(participant_path(path))
    cells = {
        row.cells[0].text.strip(): row.cells[1].text.strip()
        for table in doc.tables
        for row in table.rows
        if len(row.cells) == 2
    }
    try:
        box = re.search(r"(\d+(?:[.,]\d+)?)\s*[×xх]\s*(\d+(?:[.,]\d+)?)\s*[×xх]\s*(\d+(?:[.,]\d+)?)", cells["Заготовка"])
        batch = re.match(r"\d+", cells["Партия"])
        prediction = re.search(r"\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2}", cells["Момент прогноза"])
        if box is None or batch is None or prediction is None:
            raise ValueError("ожидаются три размера, целая партия и момент прогноза МСК")
        x, y, z = (float(value.replace(",", ".")) for value in box.groups())
        return ProductionOrder(
            part_id=cells["Деталь"].split("·", 1)[0].strip(),
            material=cells["Материал"],
            blank=Dimensions(x=x, y=y, z=z),
            batch_size=int(batch[0]),
            as_of=datetime.strptime(prediction[0], "%d.%m.%Y %H:%M").replace(tzinfo=MOSCOW),
        )
    except (KeyError, ValueError) as error:
        raise ValueError(f"{path.name}: неверное производственное задание ({error})") from error


def parse_machine(row: dict[str, str]) -> Machine:
    return Machine.model_validate({
        **row,
        "operation_ids": tuple(filter(None, row["operation_ids"].split("|"))),
        "max_spindle_rpm": row.get("max_spindle_rpm") or None,
        "max_feed_mm_min": row.get("max_feed_mm_min") or None,
    })


def load_kit(folder: Path, common: Path | None = None, telemetry: Path | None = None) -> Kit:
    folder = participant_path(folder)
    if not folder.is_dir():
        raise ValueError(f"Папка комплекта отсутствует: {folder}")
    if common is None:
        # Плоский комплект и общий каталог рядом с папкой детали.
        options = (folder / COMMON_DIRECTORY, folder.parent / COMMON_DIRECTORY, folder)
        common = next(path for path in options if path.is_dir())
    common = participant_path(common)
    part_files = [path for path in folder.iterdir() if path.is_file()]
    paths = {
        "step": single_file([p for p in part_files if p.suffix.lower() in {".step", ".stp"}], "STEP"),
        "A02": single_file([p for p in part_files if p.suffix == ".csv" and "требования" in p.stem.casefold()], "A02"),
        "order": single_file([p for p in part_files if p.suffix == ".docx" and "задание" in p.stem.casefold()], "Задание"),
    }
    common_files = [
        path
        for section in (common, *(common / name for name in COMMON_SECTIONS))
        if section.is_dir()
        for path in participant_path(section).iterdir()
        if path.is_file()
    ]
    for code, suffix in COMMON_FILES.items():
        paths[code] = single_file(
            [p for p in common_files if p.name.lstrip("!").startswith(code) and p.suffix == suffix],
            code,
        )
    if telemetry is not None:
        paths["telemetry"] = participant_path(telemetry)
    order = read_order(paths["order"])
    requirements = rows_by(paths["A02"], "requirement_id")
    if any(row.get("part_id") != order.part_id for row in requirements.values()):
        raise ValueError("A02 и производственное задание относятся к разным деталям")
    operations = {
        key: Operation.model_validate({
            **row,
            "machine_ids": row["machine_ids"].split("|"),
            "transition_ids": row["transition_ids"].split("|"),
        })
        for key, row in rows_by(paths["A05_02"], "operation_id").items()
    }
    machines = {
        key: parse_machine(row) for key, row in rows_by(paths["A05_01"], "machine_id").items()
    }
    return Kit(
        folder=folder, common=common, order=order,
        files={key: source_ref(path) for key, path in paths.items()},
        requirements=requirements, operations=operations, machines=machines,
        transitions=rows_by(paths["A05_03"], "transition_id"),
        resources=rows_by(paths["A06_01"], "resource_id"),
        modes=rows_by(paths["A06_02"], "cutting_resource_id"),
    )
