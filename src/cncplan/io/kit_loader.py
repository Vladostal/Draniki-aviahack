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
COMMON_FILES = {
    "A04": ".docx",
    "A05_01": ".csv",
    "A05_02": ".csv",
    "A05_03": ".csv",
    "A06_01": ".csv",
    "A06_02": ".csv",
    "A07_01": ".docx",
    "A07_02": ".docx",
    "A08": ".csv",
    "A09": ".csv",
}
FORECAST_FILES = {"A08", "A09"}
# Каталоги, в которых не ищем файлы комплекта: служебные папки и результаты прогонов.
SKIPPED_DIRECTORIES = {"runs", ".git", ".venv", "__pycache__", "inputs", "out"}
MOSCOW = timezone(timedelta(hours=3))
# Подписи строк таблицы производственного задания (сравниваются по началу, без учёта регистра).
ORDER_LABELS = {
    "part": "деталь",
    "material": "материал",
    "blank": "заготовка",
    "batch_size": "партия",
    "as_of": "момент прогноза",
}
DATE_TIME = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})[ ,T]+(\d{1,2}):(\d{2})")
ISO_DATE_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:?\d{2}|Z)?")

# Защита от материалов жюри: включена по умолчанию, отключается флагом --allow-control-kit.
control_kit_allowed = False


def allow_control_kit(allowed: bool) -> None:
    """Разрешает (или снова запрещает) чтение комплекта контрольной детали, выданного на защите."""
    global control_kit_allowed
    control_kit_allowed = allowed


class ProductionOrder(BaseModel):
    """Производственное задание: деталь, материал, заготовка, партия и момент прогноза."""

    part_id: str
    material: str
    blank: Dimensions
    batch_size: int = Field(gt=0)
    as_of: AwareDatetime


class Machine(BaseModel):
    """Строка A05_01, нужная маршруту; остальные столбцы агенты читают из файла kit.path('A05_01')."""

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
        """Рабочая зона станка по трём осям."""
        return Dimensions(x=self.capacity_x_mm, y=self.capacity_y_mm, z=self.capacity_z_mm)


class Operation(BaseModel):
    """Строка A05_02: операция, допустимые станки, переходы и нормы времени."""

    model_config = ConfigDict(allow_inf_nan=False)

    operation_id: str
    operation_name: str
    machine_ids: tuple[str, ...]
    transition_ids: tuple[str, ...]
    setup_min_per_batch: float = Field(ge=0)
    piece_min: float = Field(ge=0)


class Kit(BaseModel):
    """Входной комплект прогона. Словари и kit.files построены из одних и тех же файлов."""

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
        """Путь к входному файлу по коду (A05_01, step, order и т.д.)."""
        return Path(self.files[key].file)

    def machine_tool_ids(self) -> list[str]:
        """Станки с приводом шпинделя (в A05_01 задан max_spindle_rpm): для них A6 считает риск."""
        return sorted(key for key, machine in self.machines.items() if machine.max_spindle_rpm is not None)


def participant_path(path: Path) -> Path:
    """Разрешает путь участника, в том числе при наличии символической ссылки.

    Пути с признаками материалов жюри запрещены, пока не вызван allow_control_kit(True).
    """
    resolved = path.resolve()
    if control_kit_allowed:
        return resolved
    for part in (*path.parts, *resolved.parts):
        name = re.sub(r"[ _-]+", "_", part.casefold())
        if any(
            marker in name
            for marker in (
                "kontrol_i_ekspert",
                "только_для_жюри",
                "rukovodstvo_eksperta",
            )
        ) or re.match(r"np_k(?:[._]|$)", name):
            raise ValueError(
                f"Служебный путь жюри вне комплекта участника: {path}. Если это комплект контрольной "
                "детали или файл изменения, выданные жюри на защите, добавьте флаг --allow-control-kit."
            )
    return resolved


def source_ref(path: Path) -> SourceRef:
    """Ссылка на файл с его sha256."""
    path = participant_path(path)
    with path.open("rb") as stream:
        return SourceRef(file=str(path), sha256=file_digest(stream, "sha256").hexdigest())


def read_table(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Читает CSV по U06 (utf-8-sig, запятая): заголовок и строки как есть."""
    with participant_path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames or []), list(reader)


def write_table(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    """Записывает CSV по U06: UTF-8 с BOM, разделитель запятая."""
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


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


def files_under(folder: Path) -> list[Path]:
    """Все файлы папки и её подпапок, кроме скрытых и служебных каталогов."""
    found = []
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder).parts
        if any(part.startswith(".") or part in SKIPPED_DIRECTORIES for part in relative[:-1]):
            continue
        if path.is_file() and not path.name.startswith((".", "~$")):
            found.append(path)
    return found


def single_file(paths: list[Path], label: str, searched: list[Path], hint: str = "") -> Path:
    """Возвращает единственный подходящий файл или объясняет, где искали."""
    if len(paths) != 1:
        where = ", ".join(str(path) for path in searched)
        names = f": {', '.join(path.name for path in paths)}" if paths else ""
        raise ValueError(f"{label}: ожидается один файл, найдено {len(paths)}{names} (искали в {where}).{hint}")
    return participant_path(paths[0])


# Расширения файла производственного задания: таблица Word или CSV из двух столбцов «Параметр, Значение».
ORDER_SUFFIXES = {".docx", ".csv"}


def order_cells(path: Path) -> dict[str, str]:
    """Строки задания «подпись → значение».

    DOCX — таблицы из двух столбцов; CSV (U06: UTF-8 с BOM, разделитель «,») — строки «Параметр,Значение»
    с теми же подписями, что в таблице Word: «Деталь», «Материал», «Заготовка», «Партия», «Момент прогноза».
    """
    path = participant_path(path)
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return {row[0].strip(): row[1].strip() for row in csv.reader(stream) if len(row) >= 2 and row[0].strip()}
    doc = Document(path)
    return {
        row.cells[0].text.strip(): row.cells[1].text.strip()
        for table in doc.tables
        for row in table.rows
        if len(row.cells) == 2
    }


def order_cell(cells: dict[str, str], field: str) -> str:
    """Значение строки задания по началу подписи («Момент прогноза (МСК)» тоже подходит)."""
    label = ORDER_LABELS[field]
    for name, value in cells.items():
        if name.casefold().startswith(label):
            return value
    raise KeyError(f"нет строки «{label.capitalize()}»")


def parse_moment(text: str) -> datetime | None:
    """Момент прогноза из текста задания: «28.11.2026 9:00 мск» или ISO с часовым поясом.

    Без явного пояса время считается московским (так записано в заданиях кейса).
    """
    iso = ISO_DATE_TIME.search(text)
    if iso:
        moment = datetime.fromisoformat(iso[0].replace(" ", "T").replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=MOSCOW)
    match = DATE_TIME.search(text)
    if match is None:
        return None
    day, month, year, hour, minute = (int(value) for value in match.groups())
    return datetime(year, month, day, hour, minute, tzinfo=MOSCOW)


def read_order(path: Path, as_of: datetime | None = None) -> ProductionOrder:
    """Разбирает производственное задание. `as_of` из CLI заменяет момент прогноза из задания."""
    cells = order_cells(path)
    try:
        box = re.search(
            r"(\d+(?:[.,]\d+)?)\s*[×xх*]\s*(\d+(?:[.,]\d+)?)\s*[×xх*]\s*(\d+(?:[.,]\d+)?)",
            order_cell(cells, "blank"),
        )
        if box is None:
            raise ValueError("в строке «Заготовка» ожидаются три размера через ×")
        batch = re.search(r"\d+", order_cell(cells, "batch_size"))
        if batch is None:
            raise ValueError("в строке «Партия» ожидается целое число")
        if as_of is None:
            as_of = parse_moment(order_cell(cells, "as_of"))
            if as_of is None:
                raise ValueError(
                    "в строке «Момент прогноза» ожидается «ДД.ММ.ГГГГ ЧЧ:ММ» (МСК) или ISO; можно указать --as-of"
                )
        x, y, z = (float(value.replace(",", ".")) for value in box.groups())
        return ProductionOrder(
            part_id=order_cell(cells, "part").split("·", 1)[0].strip(),
            material=order_cell(cells, "material"),
            blank=Dimensions(x=x, y=y, z=z),
            batch_size=int(batch[0]),
            as_of=as_of,
        )
    except (KeyError, ValueError) as error:
        raise ValueError(f"{path.name}: неверное производственное задание ({error})") from error


def parse_machine(row: dict[str, str]) -> Machine:
    """Строка A05_01 → Machine (списки через «|», пустые пределы → None)."""
    return Machine.model_validate(
        {
            **row,
            "operation_ids": tuple(filter(None, row["operation_ids"].split("|"))),
            "max_spindle_rpm": row.get("max_spindle_rpm") or None,
            "max_feed_mm_min": row.get("max_feed_mm_min") or None,
        }
    )


def find_inputs(
    folder: Path,
    common: Path | None = None,
    telemetry: Path | None = None,
) -> tuple[Path, Path, dict[str, Path]]:
    """Находит файлы комплекта: STEP, A02, задание и общие справочники (поиск по подпапкам)."""
    folder = participant_path(folder)
    if not folder.is_dir():
        raise ValueError(f"Папка комплекта отсутствует: {folder}")
    if common is None:
        # Общий каталог внутри папки детали, рядом с ней или сама папка (плоский комплект).
        options = (folder / COMMON_DIRECTORY, folder.parent / COMMON_DIRECTORY, folder)
        common = next(path for path in options if path.is_dir())
    common = participant_path(common)
    part_files = [path for path in files_under(folder) if COMMON_DIRECTORY not in path.relative_to(folder).parts]
    paths = {
        "step": single_file(
            [p for p in part_files if p.suffix.lower() in {".step", ".stp"}],
            "STEP",
            [folder],
        ),
        "A02": single_file(
            [p for p in part_files if p.suffix.lower() == ".csv" and "требования" in p.stem.casefold()],
            "A02 (файл *_Требования.csv)",
            [folder],
        ),
        "order": single_file(
            [p for p in part_files if p.suffix.lower() in ORDER_SUFFIXES and "задание" in p.stem.casefold()],
            "Задание (файл *_Задание.docx или *_Задание.csv)",
            [folder],
        ),
    }
    common_files = files_under(common)
    hint = f" Укажите --common <папка {COMMON_DIRECTORY}>."
    for code, suffix in COMMON_FILES.items():
        matches = [p for p in common_files if p.name.lstrip("!").startswith(code) and p.suffix.lower() == suffix]
        if matches or code not in FORECAST_FILES:
            paths[code] = single_file(matches, code, [common], hint)
    if telemetry is not None:
        paths["telemetry"] = participant_path(telemetry)
    return folder, common, paths


def build_kit(folder: Path, common: Path, paths: dict[str, Path], as_of: datetime | None = None) -> Kit:
    """Собирает Kit из указанных файлов (исходных или материализованных изменённых копий)."""
    order = read_order(paths["order"], as_of)
    requirements = rows_by(paths["A02"], "requirement_id")
    if any(row.get("part_id") != order.part_id for row in requirements.values()):
        raise ValueError("A02 и производственное задание относятся к разным деталям")
    operations = {
        key: Operation.model_validate(
            {
                **row,
                "machine_ids": tuple(filter(None, row["machine_ids"].split("|"))),
                "transition_ids": tuple(filter(None, row["transition_ids"].split("|"))),
            }
        )
        for key, row in rows_by(paths["A05_02"], "operation_id").items()
    }
    machines = {key: parse_machine(row) for key, row in rows_by(paths["A05_01"], "machine_id").items()}
    return Kit(
        folder=folder,
        common=common,
        order=order,
        files={key: source_ref(path) for key, path in paths.items()},
        requirements=requirements,
        operations=operations,
        machines=machines,
        transitions=rows_by(paths["A05_03"], "transition_id"),
        resources=rows_by(paths["A06_01"], "resource_id"),
        modes=rows_by(paths["A06_02"], "cutting_resource_id"),
    )


def load_kit(
    folder: Path,
    common: Path | None = None,
    telemetry: Path | None = None,
    as_of: datetime | None = None,
) -> Kit:
    """Находит и читает комплект участника."""
    folder, common, paths = find_inputs(folder, common, telemetry)
    return build_kit(folder, common, paths, as_of)
