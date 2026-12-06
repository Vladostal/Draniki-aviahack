"""Загрузка своего комплекта через веб-интерфейс: оператор присылает файлы, сервер собирает папку комплекта.

Формат (подробно — docs/INPUT_FORMAT.md):
- обязательно: 3D-модель STEP; требования A02 (CSV); производственное задание — CSV «Параметр,Значение»
  (или таблица Word, как в выданных комплектах);
- по желанию — справочники цеха в CSV: A05_01 оборудование, A05_02 операции, A05_03 переходы,
  A06_01 оснастка, A06_02 режимы, A08 история показаний, A09 журнал событий. Чего нет — берётся из
  стандартных 00_Общие_материалы. Правила A04 и формы A07 (Word) всегда стандартные.

Вид файла определяется по содержимому, а не по имени: STEP — по заголовку ISO-10303-21, CSV — по набору
столбцов (requirement_id → A02, machine_id + equipment_type → A05_01 …). Имена файлов в комплекте сервер
задаёт сам (<деталь>.step, <деталь>_Требования.csv, <деталь>_Задание.csv), поэтому имя от клиента в пути
не используется. Собранный комплект проверяется загрузчиком kit_loader и разбором STEP до того, как
появится в списке: ошибка — понятный текст, папка удаляется.
"""

import csv
import io
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from docx.opc.exceptions import PackageNotFoundError

from cncplan.io.import_profile import ProfileError, is_profile
from cncplan.io.import_profile import apply as apply_profile
from cncplan.io.import_profile import parse as parse_profile
from cncplan.io.import_profile import template as profile_template
from cncplan.io.kit_loader import COMMON_DIRECTORY, files_under, load_kit, order_cells, read_order

from .summary import list_kits

# Вид CSV по столбцам: (код, обязательные столбцы). Проверяется по порядку: первый подошедший.
CSV_KINDS: tuple[tuple[str, frozenset[str]], ...] = (
    ("A02", frozenset({"requirement_id", "element_id", "parameter"})),
    ("A05_01", frozenset({"machine_id", "equipment_type", "available"})),
    ("A05_02", frozenset({"operation_id", "operation_name"})),
    ("A05_03", frozenset({"transition_id", "operation_id"})),
    ("A06_01", frozenset({"resource_id", "category"})),
    ("A06_02", frozenset({"cutting_resource_id", "material"})),
    ("A08", frozenset({"machine_id", "timestamp"})),
    ("A09", frozenset({"event_id", "machine_id", "event_type"})),
)
# Справочники цеха, которые можно заменить своими (остальные общие файлы — Word-шаблоны).
SHOP_CODES = ("A05_01", "A05_02", "A05_03", "A06_01", "A06_02", "A08", "A09")
REQUIRED = ("step", "A02", "order")
# Профиль импорта в комплекте: исходные заводские файлы и журнал замен (скрытая папка — загрузчик её не читает).
IMPORT_DIR = ".импорт"
JOURNAL = "журнал.txt"
# Столбцы A02, без которых агенты не прочитают требование (формат выданных комплектов).
A02_COLUMNS = (
    "requirement_id",
    "part_id",
    "element_id",
    "feature_type",
    "parameter",
    "nominal_or_limit",
    "lower_deviation",
    "upper_deviation",
)
TITLES = {
    "step": "3D-модель STEP",
    "A02": "Требования A02",
    "order": "Производственное задание",
    "A05_01": "A05_01 Оборудование",
    "A05_02": "A05_02 Операции",
    "A05_03": "A05_03 Переходы",
    "A06_01": "A06_01 Оснастка",
    "A06_02": "A06_02 Режимы",
    "A08": "A08 История показаний",
    "A09": "A09 Журнал событий",
    "profile": "Профиль импорта",
}
# Пределы загрузки: число файлов и общий размер, байт.
MAX_FILES = 12
MAX_TOTAL = 40 * 1024 * 1024
# Безопасная часть имени папки из обозначения детали.
SAFE = re.compile(r"[^0-9A-Za-zА-Яа-яЁё_\-]+")


class UploadError(ValueError):
    """Комплект не принят: текст объясняет оператору, что исправить."""


def csv_header(data: bytes) -> list[str]:
    """Первая строка CSV (U06: UTF-8, BOM допустим, разделитель «,»)."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise UploadError("CSV должен быть в кодировке UTF-8 (правило U06)") from error
    first = next(csv.reader(io.StringIO(text)), [])
    return [cell.strip() for cell in first]


def classify(name: str, data: bytes) -> str:
    """Вид файла по содержимому: step, order, A02, A05_01 … A09."""
    suffix = Path(name).suffix.lower()
    if suffix in {".step", ".stp"} or data.lstrip()[:12] == b"ISO-10303-21":
        if not data.lstrip().startswith(b"ISO-10303-21"):
            raise UploadError(f"{name}: это не STEP (нет заголовка ISO-10303-21)")
        return "step"
    if suffix == ".docx":
        if not data.startswith(b"PK"):
            raise UploadError(f"{name}: файл Word повреждён")
        return "order"
    if suffix != ".csv":
        raise UploadError(f"{name}: принимаются STEP, CSV и задание в Word (.docx)")
    header = csv_header(data)
    if header[:1] and header[0].casefold() in {"параметр", "поле"}:
        return "order"
    columns = set(header)
    for code, needed in CSV_KINDS:
        if needed <= columns:
            return code
    raise UploadError(f"{name}: не удалось понять, что это за таблица (столбцы: {', '.join(header[:6])}…)")


def recognized(name: str, data: bytes) -> bool:
    """Файл уже в схеме программы (вид узнаётся без профиля): профиль меняет в нём только значения."""
    try:
        classify(name, data)
    except UploadError:
        return False
    return True


def default_common(data_dir: Path) -> Path:
    """Стандартные справочники цеха: 00_Общие_материалы рядом с комплектами участников."""
    common = data_dir / COMMON_DIRECTORY
    if not common.is_dir():
        raise UploadError("Нет стандартных справочников цеха (00_Общие_материалы)")
    return common


def common_file(common: Path, code: str) -> Path | None:
    """Файл справочника по коду в копии общих материалов (имя начинается с кода, «!» в начале не важен)."""
    return next((path for path in files_under(common) if path.name.lstrip("!").startswith(code)), None)


def save_kit(uploads: Path, data_dir: Path, files: list[tuple[str, bytes]]) -> Path:
    """Собирает папку комплекта из присланных файлов, проверяет и возвращает её путь."""
    if not files:
        raise UploadError("Файлы не выбраны")
    if len(files) > MAX_FILES:
        raise UploadError(f"Слишком много файлов: {len(files)} (не больше {MAX_FILES})")
    if sum(len(data) for _, data in files) > MAX_TOTAL:
        raise UploadError(f"Файлы больше {MAX_TOTAL // (1024 * 1024)} МБ")
    # Профиль импорта (заводские названия столбцов и значений → схема комплекта) применяется к CSV до
    # определения их вида; исходные файлы и журнал замен сохраняются в комплекте (папка .импорт)
    profiles = [(name, data) for name, data in files if Path(name).suffix.lower() == ".csv" and is_profile(data)]
    if len(profiles) > 1:
        raise UploadError(f"Два профиля импорта: {profiles[0][0]} и {profiles[1][0]}; нужен один")
    profile = None
    if profiles:
        try:
            profile = parse_profile(*profiles[0])
        except ProfileError as error:
            raise UploadError(str(error)) from None
    originals: list[tuple[str, bytes]] = []
    journal: list[str] = []
    converted = []
    for name, data in files:
        if profile is not None and (name, data) == profiles[0]:
            continue
        if profile is not None and Path(name).suffix.lower() == ".csv":
            try:
                new, log = apply_profile(profile, name, data, columns=not recognized(name, data))
            except (UnicodeDecodeError, ValueError) as error:
                raise UploadError(f"{name}: профиль импорта не применён: {error}") from None
            if log:
                originals.append((name, data))
                journal += log
            data = new
        converted.append((name, data))
    files = converted
    kinds: dict[str, tuple[str, bytes]] = {}
    for name, data in files:
        kind = classify(name, data)
        if kind in kinds:
            raise UploadError(f"Два файла одного вида ({TITLES[kind]}): {kinds[kind][0]} и {name}")
        kinds[kind] = (name, data)
    missing = [TITLES[kind] for kind in REQUIRED if kind not in kinds]
    if missing:
        raise UploadError("Не хватает: " + ", ".join(missing))
    a02_name, a02_data = kinds["A02"]
    absent = [column for column in A02_COLUMNS if column not in csv_header(a02_data)]
    if absent:
        raise UploadError(f"{a02_name}: в требованиях A02 нет столбцов {', '.join(absent)}")

    uploads.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    staging = uploads / f".new-{stamp}-{len(list(uploads.iterdir()))}"
    staging.mkdir()
    try:
        # Задание первым: из него обозначение детали для имён файлов
        order_name, order_data = kinds["order"]
        order_suffix = ".csv" if Path(order_name).suffix.lower() != ".docx" else ".docx"
        order_path = staging / f"order_Задание{order_suffix}"
        order_path.write_bytes(order_data)
        try:
            part = read_order(order_path).part_id
        except ValueError as error:
            raise UploadError(str(error).replace(order_path.name, order_name)) from None
        except (KeyError, zipfile.BadZipFile, PackageNotFoundError):
            raise UploadError(f"{order_name}: файл Word повреждён или это не задание") from None
        stem = SAFE.sub("_", part).strip("_") or "деталь"
        order_path.rename(staging / f"{stem}_Задание{order_suffix}")
        (staging / f"{stem}.step").write_bytes(kinds["step"][1])
        (staging / f"{stem}_Требования.csv").write_bytes(kinds["A02"][1])
        if profile is not None:
            imported = staging / IMPORT_DIR
            imported.mkdir()
            (imported / Path(profiles[0][0]).name).write_bytes(profiles[0][1])
            for name, data in originals:
                (imported / Path(name).name).write_bytes(data)
            (imported / JOURNAL).write_text(
                f"Профиль импорта: {Path(profiles[0][0]).name}\n" + ("\n".join(journal) or "замен нет") + "\n",
                encoding="utf-8",
            )
        # Справочники цеха: копия стандартных, присланные заменяют свои файлы
        common = staging / COMMON_DIRECTORY
        shutil.copytree(default_common(data_dir), common)
        for code in SHOP_CODES:
            if code in kinds:
                target = common_file(common, code) or common / f"{code}.csv"
                target.write_bytes(kinds[code][1])
        try:
            load_kit(staging)
        except (KeyError, ValueError) as error:
            raise UploadError(f"Комплект не собран: {error}") from None
        # Импорт по месту: model3d загружает OpenCascade, он нужен только при сборке комплекта
        from .model3d import kit_model

        try:
            kit_model(staging)
        except (OSError, ValueError, RuntimeError) as error:
            # В тексте ошибки — имя файла, который прислал оператор, а не имя в папке комплекта
            text = str(error).replace(f"{stem}.step", kinds["step"][0])
            raise UploadError(f"3D-модель не прочитана: {text}") from None
        folder = uploads / f"{stem}_{stamp}"
        staging.rename(folder)
        return folder
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def templates(data_dir: Path) -> dict[str, tuple[str, bytes]]:
    """Шаблоны для оператора: имя файла → (вид, содержимое).

    Пример детали — первый комплект участника из data/: его требования и задание (задание — в CSV).
    Справочники цеха — текущие стандартные: их удобно выгрузить, поправить и загрузить обратно.
    """
    result: dict[str, tuple[str, bytes]] = {}
    sample = next((Path(kit["path"]) for kit in list_kits(data_dir) if kit.get("part")), None)
    if sample is not None:
        requirements = next(
            (p for p in files_under(sample) if p.suffix.lower() == ".csv" and "требования" in p.stem.casefold()), None
        )
        order = next(
            (
                p
                for p in files_under(sample)
                if "задание" in p.stem.casefold() and p.suffix.lower() in {".docx", ".csv"}
            ),
            None,
        )
        if requirements is not None:
            result["Пример_Требования_A02.csv"] = ("A02", requirements.read_bytes())
        if order is not None:
            stream = io.StringIO()
            csv.writer(stream).writerows(order_cells(order).items())
            result["Пример_Задание.csv"] = ("order", ("\ufeff" + stream.getvalue()).encode("utf-8"))
    result["Пример_Профиль_импорта.csv"] = ("profile", profile_template())
    common = data_dir / COMMON_DIRECTORY
    if common.is_dir():
        for code in SHOP_CODES:
            path = common_file(common, code)
            if path is not None:
                result[path.name.lstrip("!")] = (code, path.read_bytes())
    return result
