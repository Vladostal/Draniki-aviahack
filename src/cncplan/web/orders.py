"""Заказ цеха: несколько деталей одной загрузкой → комплекты → очередь расчётов.

Оператор присылает архив .zip. В нём несколько деталей (у каждой 3D-модель STEP, требования A02 и задание)
и, по желанию, справочники цеха — одни на весь заказ: станки, операции, оснастка, режимы, история показаний.
Сервер:
1. разбирает архив в памяти — на диск по именам из архива ничего не пишется; вид файла определяется
   по содержимому (uploads.classify), как у «Своего комплекта»;
2. раскладывает файлы по деталям: по папке, а если детали лежат в одной папке — по началу имени
   (NP-01.step, NP-01_Требования.csv, NP-01_Задание.docx);
3. каждую деталь собирает обычным комплектом (uploads.save_kit) с теми же проверками;
4. ставит принятые детали в очередь и считает по одной тем же `cncplan run` (jobs.JobManager).

Расчёт детали — тот же, что кнопкой «Рассчитать»: агенты и их логика не меняются, заказ только ставит запуски
в очередь. Состояние заказа хранится в <uploads>/.orders/<id>.json: после перезапуска сервера заказ виден,
а недосчитанные детали можно досчитать (resume).

Состояния детали: checking — ждёт проверки файлов; rejected — файлы не приняты (причина в error);
queued — в очереди; running — считается; done — посчитана (run_id); failed — расчёт упал; stopped — очередь
остановлена до этой детали.
"""

import copy
import io
import json
import re
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from uuid import uuid4

from cncplan.io.import_profile import Profile, ProfileError, is_profile
from cncplan.io.import_profile import apply as apply_profile
from cncplan.io.import_profile import parse as parse_profile

from .jobs import JobConflict, JobManager
from .uploads import SAFE, SHOP_CODES, TITLES, UploadError, classify, recognized, save_kit

# Пределы архива: тело запроса, число файлов внутри, размер после распаковки, число деталей.
MAX_ORDER_BODY = 200 * 1024 * 1024
MAX_ENTRIES = 3000
MAX_UNPACKED = 400 * 1024 * 1024
MAX_PARTS = 200
# Файлы, из которых собирается заказ; остальное в архиве (чертежи PDF, служебные файлы) не читается.
SUFFIXES = frozenset({".step", ".stp", ".csv", ".docx"})
# Как часто очередь проверяет, закончился ли расчёт детали, с.
POLL_S = 0.2
# Сколько символов причины ошибки хранить у детали.
ERROR_CHARS = 400
ORDERS_SUBDIR = ".orders"
# Папка общих справочников цеха среди сохранённых файлов неполных деталей заказа.
SHOP_DIR = "_shop"
ORDER_ID = re.compile(r"^[0-9a-f]{12}$")
# Детали, которые можно поставить в очередь заново.
RESUMABLE = frozenset({"stopped", "failed"})


class OrderError(ValueError):
    """Заказ не принят: текст объясняет оператору, что исправить."""


@dataclass
class PartFiles:
    """Файлы одной детали из архива; missing — чего не хватает до комплекта."""

    label: str
    files: list[tuple[str, bytes]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def entry_name(info: zipfile.ZipInfo) -> str:
    """Имя файла в архиве. Без отметки UTF-8 архиватор писал в своей кодировке: UTF-8 (macOS) или cp866 (Windows)."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for encoding in ("utf-8", "cp866"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def own_file(candidates: list[tuple[str, bytes]], stem: str, alone: bool, hint: str = "") -> tuple[str, bytes] | None:
    """Файл детали среди файлов её папки: имя начинается с имени STEP (NP-1 не забирает файл NP-10).

    alone — в папке одна деталь: тогда подходит и файл с любым именем (с hint в имени — в первую очередь).
    """
    start = re.compile(rf"^{re.escape(stem)}(?![0-9A-Za-zА-Яа-яЁё])", re.IGNORECASE)
    named = [item for item in candidates if start.match(Path(item[0]).stem)]
    if named:
        return named[0]
    if not alone or not candidates:
        return None
    hinted = [item for item in candidates if hint and hint in item[0].casefold()]
    return (hinted or candidates)[0]


def split_archive(data: bytes) -> tuple[list[PartFiles], list[tuple[str, bytes]], list[str]]:
    """Архив заказа → детали, общие справочники цеха и список пропущенных файлов с причиной."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise OrderError("Это не архив .zip") from None
    infos = [info for info in archive.infolist() if not info.is_dir()]
    if len(infos) > MAX_ENTRIES:
        raise OrderError(f"В архиве слишком много файлов: {len(infos)} (не больше {MAX_ENTRIES})")
    if sum(info.file_size for info in infos) > MAX_UNPACKED:
        raise OrderError(f"Архив после распаковки больше {MAX_UNPACKED // (1024 * 1024)} МБ")

    folders: dict[str, dict[str, list[tuple[str, bytes]]]] = {}
    shop: dict[str, tuple[str, bytes]] = {}
    skipped: list[str] = []
    entries: list[tuple[str, PurePosixPath, bytes]] = []
    for info in infos:
        name = entry_name(info).replace("\\", "/")
        path = PurePosixPath(name)
        # Служебные файлы macOS и скрытые папки заказу не нужны
        if any(part.startswith(".") or part == "__MACOSX" for part in path.parts):
            continue
        if path.suffix.lower() not in SUFFIXES:
            continue
        if info.flag_bits & 0x1:
            raise OrderError("Архив с паролем не принимается")
        entries.append((name, path, archive.read(info)))
    # Профиль импорта — один на заказ: по нему узнаются заводские таблицы всех деталей. Сам профиль идёт
    # в общие файлы заказа, и каждая деталь собирается с ним (журнал замен — в её комплекте)
    profiles = [
        (name, content) for name, path, content in entries if path.suffix.lower() == ".csv" and is_profile(content)
    ]
    if len(profiles) > 1:
        raise OrderError(f"В архиве два профиля импорта: {profiles[0][0]} и {profiles[1][0]}. Профиль — один на заказ")
    profile = None
    if profiles:
        try:
            profile = parse_profile(PurePosixPath(profiles[0][0]).name, profiles[0][1])
        except ProfileError as error:
            raise OrderError(str(error)) from None
        shop["profile"] = (PurePosixPath(profiles[0][0]).name, profiles[0][1])
    for name, path, content in entries:
        suffix = path.suffix.lower()
        if profile is not None and name == profiles[0][0]:
            continue
        if suffix == ".docx":
            # Word в папке детали — её задание; в общей папке лежат формы и нормы, они всегда стандартные
            kind = "docx"
        else:
            try:
                probe = content
                if profile is not None and suffix == ".csv":
                    probe = apply_profile(profile, path.name, content, columns=not recognized(path.name, content))[0]
                kind = classify(path.name, probe)
            except (UploadError, UnicodeDecodeError, ValueError) as error:
                skipped.append(str(error).replace(path.name, name, 1))
                continue
        if kind in SHOP_CODES:
            if kind in shop:
                raise OrderError(
                    f"В архиве два справочника «{TITLES[kind]}»: {shop[kind][0]} и {name}. "
                    "Справочники цеха — одни на весь заказ"
                )
            shop[kind] = (name, content)
            continue
        folders.setdefault(str(path.parent), {}).setdefault(kind, []).append((path.name, content))

    parts: list[PartFiles] = []
    for folder in sorted(folders):
        group = folders[folder]
        steps = sorted(group.get("step", []))
        used: set[str] = set()
        for step in steps:
            stem = Path(step[0]).stem
            alone = len(steps) == 1
            requirements = own_file(group.get("A02", []), stem, alone)
            order = own_file(group.get("order", []), stem, alone) or own_file(
                group.get("docx", []), stem, alone, "задани"
            )
            part = PartFiles(label=stem)
            if requirements is None:
                part.missing.append(TITLES["A02"])
            if order is None:
                part.missing.append(TITLES["order"])
            # Найденные файлы неполной детали тоже сохраняются: недостающие оператор догрузит в эту же деталь
            part.files = [item for item in (step, requirements, order) if item is not None]
            used.update(item[0] for item in (requirements, order) if item is not None)
            parts.append(part)
        # Таблицы детали без её 3D-модели: оператору видно, что они не попали в заказ
        where = "" if folder == "." else f"{folder}/"
        for kind in ("A02", "order"):
            for name, _ in group.get(kind, []):
                if name not in used:
                    skipped.append(f"{where}{name}: рядом нет 3D-модели STEP этой детали")
    if not parts:
        raise OrderError("В архиве нет 3D-моделей STEP. Заказ — это детали, у каждой STEP, требования A02 и задание")
    if len(parts) > MAX_PARTS:
        raise OrderError(f"В архиве слишком много деталей: {len(parts)} (не больше {MAX_PARTS})")
    return parts, [shop[code] for code in (*SHOP_CODES, "profile") if code in shop], skipped


def short_error(text: str | None) -> str:
    """Причина сбоя расчёта одной строкой: последняя непустая строка stderr."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return (lines[-1] if lines else "Расчёт завершился с ошибкой")[:ERROR_CHARS]


def order_profile(shared: list[tuple[str, bytes]]) -> Profile | None:
    """Профиль импорта среди общих файлов заказа или None."""
    found = next(
        ((name, data) for name, data in shared if Path(name).suffix.lower() == ".csv" and is_profile(data)), None
    )
    return parse_profile(*found) if found else None


def file_kind(name: str, data: bytes, profile: Profile | None = None) -> str:
    """Вид файла детали (step, A02, order…) с учётом профиля импорта заказа."""
    if Path(name).suffix.lower() == ".docx":
        return "order"
    if profile is not None and Path(name).suffix.lower() == ".csv":
        data = apply_profile(profile, name, data, columns=not recognized(name, data))[0]
    return classify(name, data)


def present(files: list[tuple[str, bytes]], profile: Profile | None = None) -> list[dict]:
    """Какие файлы детали уже есть: имя и вид (step, A02, order) для окна «дополнить деталь»."""
    result = []
    for name, data in files:
        kind = file_kind(name, data, profile)
        result.append({"name": name, "kind": kind, "title": TITLES.get(kind, kind)})
    return result


def new_part(label: str, state: str, **extra) -> dict:
    """Запись детали в заказе."""
    part = {
        "part": label,
        "state": state,
        "kit": None,
        "path": None,
        "job_id": None,
        "run_id": None,
        "error": None,
        "elapsed_s": None,
    }
    part.update(extra)
    return part


class OrderManager:
    """Хранит заказы и считает их детали по очереди: в один момент идёт расчёт одной детали одного заказа."""

    def __init__(self, uploads: Path, data_dir: Path, jobs: JobManager) -> None:
        """uploads — папка загруженных комплектов; data_dir — стандартные справочники; jobs — запуск расчётов."""
        self.uploads = uploads
        self.data_dir = data_dir
        self.jobs = jobs
        self.store = uploads / ORDERS_SUBDIR
        self.orders: dict[str, dict] = {}
        # Файлы деталей до проверки: живут в памяти, пока очередь не соберёт из них комплекты
        self.pending: dict[str, list[tuple[int, list[tuple[str, bytes]]]]] = {}
        self.stops: set[str] = set()
        self.lock = threading.RLock()
        # Очередь общая: второй заказ ждёт, пока досчитается первый
        self.turn = threading.Lock()
        self.load()

    # ── хранение ──

    def load(self) -> None:
        """Читает заказы с диска. Что не досчитано до перезапуска сервера — остановлено, его можно досчитать."""
        if not self.store.is_dir():
            return
        for path in sorted(self.store.glob("*.json")):
            try:
                order = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(order, dict) or not ORDER_ID.match(str(order.get("id"))):
                continue
            for part in order.get("parts", []):
                if part.get("state") == "checking":
                    part.update(
                        state="rejected", error="Сервер перезапущен до проверки файлов: загрузите архив ещё раз"
                    )
                elif part.get("state") in {"queued", "running"}:
                    part.update(state="stopped", job_id=None)
            order["state"] = "stopped" if any(p.get("state") == "stopped" for p in order.get("parts", [])) else "done"
            self.orders[order["id"]] = order

    def save(self, order: dict) -> None:
        """Пишет заказ на диск целиком (через временный файл: чтение не увидит половину записи)."""
        self.store.mkdir(parents=True, exist_ok=True)
        target = self.store / f"{order['id']}.json"
        draft = target.with_suffix(".tmp")
        draft.write_text(json.dumps(order, ensure_ascii=False, indent=1), encoding="utf-8")
        draft.replace(target)

    def update(self, order: dict, record: dict, /, **changes) -> None:
        """Меняет запись детали заказа и сохраняет заказ."""
        with self.lock:
            record.update(changes)
            self.save(order)

    # ── чтение ──

    def listing(self) -> list[dict]:
        """Все заказы, новые сверху."""
        with self.lock:
            orders = sorted(self.orders.values(), key=lambda order: order["created"], reverse=True)
            return copy.deepcopy(orders)

    def get(self, order_id: str) -> dict | None:
        """Заказ по идентификатору или None."""
        with self.lock:
            order = self.orders.get(order_id)
            return copy.deepcopy(order) if order else None

    # ── создание ──

    def register(self, name: str, parts: list[dict], skipped: list[str]) -> dict:
        """Заводит заказ и запускает его очередь."""
        clean = SAFE.sub(" ", Path(name or "").stem).strip()[:60] or "Заказ"
        order = {
            "id": uuid4().hex[:12],
            "name": clean,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "state": "running",
            "parts": parts,
            "skipped": skipped,
        }
        with self.lock:
            self.orders[order["id"]] = order
            self.save(order)
        return order

    def create(self, name: str, data: bytes) -> dict:
        """Архив заказа → заказ: детали ждут проверки, очередь стартует сразу."""
        files, shop, skipped = split_archive(data)
        profile = order_profile(shop)
        parts, pending = [], []
        kept: list[tuple[dict, list[tuple[str, bytes]]]] = []
        for item in files:
            if item.missing:
                part = new_part(
                    item.label,
                    "rejected",
                    error="Не хватает: " + ", ".join(item.missing),
                    pid=uuid4().hex[:8],
                    files=present(item.files, profile),
                    missing=item.missing,
                )
                parts.append(part)
                kept.append((part, item.files))
            else:
                part = new_part(item.label, "checking")
                parts.append(part)
                # В очереди проверки — сама запись детали, а не её номер: номера сдвигаются при удалении деталей
                pending.append((part, item.files + shop))
        order = self.register(name, parts, skipped)
        # Файлы неполных деталей и общие справочники — на диск: деталь можно дополнить и после перезапуска сервера
        for part, part_files in kept:
            self.keep(order["id"], part["pid"], part_files)
        # Справочники заказа сохраняются всегда: любую деталь, отклонённую сейчас или позже, дополняют с ними
        if shop:
            self.keep(order["id"], SHOP_DIR, shop)
        with self.lock:
            self.pending[order["id"]] = pending
        self.start(order["id"])
        return self.get(order["id"])

    def create_from_kits(self, name: str, kits: list[dict]) -> dict:
        """Заказ из комплектов, которые уже есть на сервере: проверка не нужна, детали сразу в очереди."""
        if not kits:
            raise OrderError("В заказе нет ни одной детали")
        if len(kits) > MAX_PARTS:
            raise OrderError(f"Слишком много деталей: {len(kits)} (не больше {MAX_PARTS})")
        parts = [new_part(kit.get("part") or kit["label"], "queued", kit=kit["id"], path=kit["path"]) for kit in kits]
        order = self.register(name, parts, [])
        with self.lock:
            # Комплекты существовали до заказа: при удалении заказа их папки не трогаем
            self.orders[order["id"]]["from_kits"] = True
            self.save(self.orders[order["id"]])
        self.start(order["id"])
        return self.get(order["id"])

    # ── очередь ──

    def start(self, order_id: str) -> None:
        """Запускает поток очереди заказа."""
        threading.Thread(target=self.work, args=(order_id,), daemon=True, name=f"order-{order_id}").start()

    def stopped(self, order_id: str) -> bool:
        """Очередь заказа остановлена оператором."""
        with self.lock:
            return order_id in self.stops

    def work(self, order_id: str) -> None:
        """Очередь одного заказа: сначала проверка файлов всех деталей, затем расчёты по одной."""
        with self.turn:
            with self.lock:
                order = self.orders.get(order_id)
                pending = self.pending.pop(order_id, [])
            if order is None:
                return
            try:
                for part, files in pending:
                    with self.lock:
                        removed = not any(item is part for item in order["parts"])
                    if removed:
                        continue
                    if self.stopped(order_id):
                        self.update(
                            order,
                            part,
                            state="rejected",
                            error="Очередь остановлена до проверки файлов: загрузите архив ещё раз",
                        )
                        continue
                    self.check(order, part, files)
                # Деталь, дополненная во время очереди, тоже встаёт в эту очередь: берём следующую ждущую, пока есть
                while not self.stopped(order_id):
                    with self.lock:
                        part = next((item for item in order["parts"] if item["state"] == "queued"), None)
                    if part is None:
                        break
                    self.calculate(order, part)
            except Exception as error:
                with self.lock:
                    self.stops.add(order_id)
                    for part in order["parts"]:
                        if part["state"] in {"checking", "running"}:
                            part.update(
                                state="failed" if part.get("path") else "rejected",
                                error=f"Сбой очереди: {error}"[:ERROR_CHARS],
                            )
            with self.lock:
                halted = order_id in self.stops
                self.stops.discard(order_id)
                for part in order["parts"]:
                    if part["state"] == "queued":
                        part["state"] = "stopped"
                order["state"] = (
                    "stopped" if halted and any(p["state"] == "stopped" for p in order["parts"]) else "done"
                )
                self.save(order)

    def check(self, order: dict, part: dict, files: list[tuple[str, bytes]]) -> None:
        """Собирает комплект детали теми же проверками, что «Свой комплект»."""
        try:
            folder = save_kit(self.uploads, self.data_dir, files)
        except UploadError as error:
            self.update(order, part, state="rejected", error=str(error)[:ERROR_CHARS])
            return
        except Exception as error:
            self.update(order, part, state="rejected", error=f"Комплект не собран: {error}"[:ERROR_CHARS])
            return
        step = next((path for path in sorted(folder.iterdir()) if path.suffix.lower() == ".step"), None)
        self.update(
            order,
            part,
            state="queued",
            kit=folder.name,
            path=str(folder.resolve()),
            part=step.stem if step else part["part"],
        )

    def calculate(self, order: dict, part: dict) -> None:
        """Считает одну деталь тем же запуском, что кнопка «Рассчитать», и ждёт его конца."""
        try:
            job = self.jobs.start_run(Path(part["path"]), None)
        except (JobConflict, OSError) as error:
            self.update(order, part, state="failed", error=str(error)[:ERROR_CHARS])
            return
        self.update(order, part, state="running", job_id=job.job_id, error=None, run_id=None)
        while job.state == "running":
            time.sleep(POLL_S)
        if job.state == "done" and job.run_id:
            self.update(order, part, state="done", run_id=job.run_id, elapsed_s=job.elapsed())
        else:
            self.update(
                order, part, state="failed", run_id=job.run_id, elapsed_s=job.elapsed(), error=short_error(job.error)
            )

    # ── управление ──

    def stop(self, order_id: str) -> dict | None:
        """Останавливает очередь: идущий расчёт досчитывается, остальные детали не запускаются."""
        with self.lock:
            order = self.orders.get(order_id)
            if order is None:
                return None
            if order["state"] == "running":
                self.stops.add(order_id)
                for part in order["parts"]:
                    if part["state"] == "queued":
                        part["state"] = "stopped"
                self.save(order)
            return copy.deepcopy(order)

    # ── неполные детали ──

    def kept_dir(self, order_id: str, name: str) -> Path:
        """Папка сохранённых файлов неполной детали (или общих справочников) заказа."""
        return self.store / order_id / name

    def keep(self, order_id: str, name: str, files: list[tuple[str, bytes]]) -> None:
        """Сохраняет файлы на диск под их собственными именами (без путей)."""
        folder = self.kept_dir(order_id, name)
        folder.mkdir(parents=True, exist_ok=True)
        for file_name, data in files:
            (folder / Path(file_name).name).write_bytes(data)

    def kept(self, order_id: str, name: str) -> list[tuple[str, bytes]]:
        """Сохранённые файлы; папки нет — пусто."""
        folder = self.kept_dir(order_id, name)
        if not folder.is_dir():
            return []
        return [(path.name, path.read_bytes()) for path in sorted(folder.iterdir()) if path.is_file()]

    def complete(self, order_id: str, index: int, added: list[tuple[str, bytes]]) -> dict | None:
        """Дополняет непринятую деталь недостающими файлами. Все на месте — комплект собирается и встаёт в очередь.

        Присланный файл того же вида заменяет сохранённый. Не хватает и теперь — деталь остаётся непринятой,
        в ответе видно, что уже есть и чего нет.
        """
        with self.lock:
            order = self.orders.get(order_id)
            if order is None:
                return None
            if not 0 <= index < len(order["parts"]):
                raise OrderError(f"В заказе нет детали №{index + 1}")
            part = order["parts"][index]
            if part["state"] != "rejected" or part.get("kit"):
                raise OrderError(f"Деталь {part['part']} не ждёт файлов")
            # Заказ из прежней версии: файлы детали не сохранялись — начинаем с пустого набора
            pid = part.setdefault("pid", uuid4().hex[:8])
        try:
            profile = order_profile(self.kept(order_id, SHOP_DIR))
        except ProfileError:
            profile = None
        by_kind: dict[str, tuple[str, bytes]] = {}
        for name, data in self.kept(order_id, pid):
            by_kind[file_kind(name, data, profile)] = (name, data)
        for name, data in added:
            try:
                kind = file_kind(name, data, profile)
            except (UploadError, UnicodeDecodeError, ValueError) as error:
                raise OrderError(str(error)) from None
            if kind not in {"step", "A02", "order"}:
                raise OrderError(
                    f"{name}: это {TITLES.get(kind, kind)}; справочники цеха общие для заказа, сюда — файлы детали"
                )
            by_kind[kind] = (Path(name).name, data)
        folder = self.kept_dir(order_id, pid)
        if folder.is_dir():
            shutil.rmtree(folder)
        self.keep(order_id, pid, list(by_kind.values()))
        missing = [TITLES[kind] for kind in ("step", "A02", "order") if kind not in by_kind]
        files = present(list(by_kind.values()), profile)
        if missing:
            with self.lock:
                self.update(order, part, files=files, missing=missing, error="Не хватает: " + ", ".join(missing))
                return copy.deepcopy(order)
        with self.lock:
            self.update(order, part, state="checking", files=files, missing=[], error=None)
        self.check(order, part, list(by_kind.values()) + self.kept(order_id, SHOP_DIR))
        with self.lock:
            accepted = part["state"] == "queued"
            if accepted:
                shutil.rmtree(folder, ignore_errors=True)
                part.pop("pid", None)
                self.save(order)
            running = order["state"] == "running"
            if accepted and not running:
                order["state"] = "running"
                self.stops.discard(order_id)
                self.save(order)
        if accepted and not running:
            self.start(order_id)
        return self.get(order_id)

    # ── удаление ──

    def own_folder(self, order: dict, part: dict) -> Path | None:
        """Папка комплекта, которую создал сам заказ (из архива), или None: выданные и прежние комплекты не удаляем."""
        if order.get("from_kits") or not part.get("path"):
            return None
        folder = Path(part["path"]).resolve()
        root = self.uploads.resolve()
        if folder == root or not folder.is_relative_to(root) or folder.is_relative_to(self.store.resolve()):
            return None
        # Тот же комплект в другом заказе (заказ из готовых комплектов) — папка ещё нужна
        shared = any(
            other is not order and any(item.get("path") == part["path"] for item in other["parts"])
            for other in self.orders.values()
        )
        return None if shared else folder

    def busy(self, folders: list[Path]) -> str | None:
        """Деталь, папка которой сейчас считается (расчёт из окна, массовый пересчёт): удалять её нельзя."""
        for folder in folders:
            if self.jobs.kit_busy(folder):
                return folder.name
        return None

    def delete(self, order_id: str) -> bool:
        """Удаляет заказ и папки его деталей из архива; расчёты деталей остаются в истории.

        Идущий заказ не удаляется: сначала его останавливают (OrderError).
        """
        with self.lock:
            order = self.orders.get(order_id)
            if order is None:
                return False
            if order["state"] == "running" or any(part["state"] in {"checking", "running"} for part in order["parts"]):
                raise OrderError("Заказ ещё считается: остановите очередь и дождитесь текущей детали")
            folders = [folder for part in order["parts"] if (folder := self.own_folder(order, part))]
            if name := self.busy(folders):
                raise OrderError(f"Деталь {name} сейчас считается: дождитесь окончания расчёта")
            del self.orders[order_id]
            self.pending.pop(order_id, None)
            self.stops.discard(order_id)
            (self.store / f"{order_id}.json").unlink(missing_ok=True)
        folders.append(self.store / order_id)
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)
        return True

    def delete_part(self, order_id: str, index: int) -> dict | None:
        """Убирает одну деталь из заказа (и папку её комплекта из архива); идущая и ждущая в очереди — нельзя."""
        with self.lock:
            order = self.orders.get(order_id)
            if order is None:
                return None
            if not 0 <= index < len(order["parts"]):
                raise OrderError(f"В заказе нет детали №{index + 1}")
            part = order["parts"][index]
            if part["state"] in {"checking", "running", "queued"}:
                raise OrderError(f"Деталь {part['part']} в очереди: остановите заказ, потом удаляйте")
            folder = self.own_folder(order, part)
            if folder is not None and self.busy([folder]):
                raise OrderError(f"Деталь {part['part']} сейчас считается: дождитесь окончания расчёта")
            if part.get("pid"):
                shutil.rmtree(self.kept_dir(order_id, part["pid"]), ignore_errors=True)
            order["parts"].pop(index)
            # Очередь проверки держит записи деталей, а не номера: убираем только удалённую
            self.pending[order_id] = [
                (item, files) for item, files in self.pending.get(order_id, []) if item is not part
            ]
            if not order["parts"]:
                del self.orders[order_id]
                (self.store / f"{order_id}.json").unlink(missing_ok=True)
                shutil.rmtree(self.store / order_id, ignore_errors=True)
                result = None
            else:
                self.save(order)
                result = copy.deepcopy(order)
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
        return result if result is not None else {"id": order_id, "deleted": True}

    def resume(self, order_id: str, everything: bool = False) -> dict | None:
        """Возвращает в очередь остановленные и упавшие детали и запускает её снова.

        everything — «Рассчитать все»: в очередь встают и уже посчитанные детали (новый расчёт каждой);
        непринятые детали (нет комплекта) остаются как есть.
        """
        with self.lock:
            order = self.orders.get(order_id)
            if order is None:
                return None
            if order["state"] == "running":
                return copy.deepcopy(order)
            states = RESUMABLE | {"done"} if everything else RESUMABLE
            again = [part for part in order["parts"] if part["state"] in states and part.get("path")]
            if not again:
                return copy.deepcopy(order)
            for part in again:
                part.update(state="queued", error=None, job_id=None, run_id=None, elapsed_s=None)
            order["state"] = "running"
            self.stops.discard(order_id)
            self.save(order)
        self.start(order_id)
        return self.get(order_id)
