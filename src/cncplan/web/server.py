"""HTTP-сервер веб-интерфейса: статика, JSON API и файлы прогонов (только stdlib).

Маршруты:
  GET  /                          → 302 на /v/<DEFAULT_VARIANT>/
  GET  /v/<name>/…, /static/…      → файлы из static/ (без выхода за её пределы)
  GET  /api/kits, /api/runs, /api/runs/<id>, /api/runs/<id>/compare/<other>, /api/jobs/<job_id>
  GET  /api/kits/<id>/model, /api/runs/<id>/model → 3D-модель детали из STEP (model3d.py)
  GET  /api/runs/<id>/engineering  → инженерные данные прогона: элементы, требования, переходы, режимы, источники (engineering.py)
  GET  /api/runs/<id>/telemetry    → показания A08 и события A09 не позже момента прогноза; ?days=N — последние N суток
  POST /api/kits                   → 201 загруженный комплект (uploads.py): {"files": [{"name", "content" (base64)}]}
                                     и сразу проверка его данных (поле check)
  GET  /api/kits/<id>/check        → проверка данных комплекта до расчёта: CSV против STEP, формат, задание (kit_check.py)
  GET, POST /api/runs/<id>/unblock, /api/runs/<id>/alternatives → разбор прогона пробными пересчётами
                                     (analysis.py, orchestrator/trials.py): как снять блокировку и другие выполнимые
                                     маршруты; POST запускает в фоне (202), GET — состояние и итог
  POST /api/fleet                  → 202 массовый пересчёт без станка: {"machine": "M02"} → все детали (fleet.py)
  GET  /api/fleet, /api/fleet/<id> → последний пересчёт или пересчёт по id: итог по каждой детали
  GET  /api/templates, /api/templates/<имя> → шаблоны CSV для оператора (пример детали и справочники цеха)
  GET  /api/vibro, /api/vibro/<id>  → записи вибраций data/vibro и их расчёт: виброскорость, СКЗ, пики, пик-фактор
  POST /api/vibro                  → 201 загруженная запись .dat: {"name", "content" (base64)} → data/vibro/загружено
  POST /api/assistant              → ответ помощника технолога по данным прогона: {"run", "messages": [{role, content}]};
                                     run "" — расчёта ещё нет, ответ только по окну программы
  GET  /api/orders, /api/orders/<id> → заказы цеха: детали одной загрузкой и очередь их расчётов (orders.py)
  POST /api/orders                 → 201 заказ: архив .zip {"name", "content" (base64)} или комплекты {"name", "kits": [id]}
  POST /api/orders/<id>/stop, /resume, /run → остановить очередь, досчитать остановленное или рассчитать все детали заново
  POST /api/orders/<id>/delete     → удалить заказ (не идущий) и папки его деталей из архива; расчёты остаются
  POST /api/orders/<id>/parts/<n>/delete → убрать деталь №n (с нуля) из заказа
  POST /api/orders/<id>/parts/<n>/files → дополнить непринятую деталь: {"files": [{name, content}]} → заказ;
                                     все файлы на месте — комплект собирается и деталь встаёт в очередь
  POST /api/kits/<id>/delete       → удалить свой загруженный комплект (выданные из data/ не удаляются)
  POST /api/run, /api/rerun        → 202 {"job_id"}
  POST /api/intake                 → 202 {"job_id"}: документ с изменением условий {"base", "text"} или
                                     {"base", "name", "content" (base64)} → приёмщик (cncplan.intake) → rerun
  GET  /runs/<id>/out/…, diff.md, diff.json → документы прогона
  GET  /runs/<id>/intake/Извещение_об_изменении.docx|.md → извещение приёмщика документов
  GET  /runs/<id>/out/Комплект_ТД.docx → все карты прогона одним .docx (kit_docx.py, собирается по запросу)

Защита от чужих страниц в браузере: заголовок Host — только localhost, IP-адрес или адрес,
на котором поднят сервер (против DNS rebinding); POST — только с Content-Type: application/json
(кросс-доменный запрос тогда требует preflight OPTIONS, которого сервер не поддерживает)
и, если браузер прислал Origin, только со своего же адреса.
"""

import base64
import binascii
import ipaddress
import json
import mimetypes
import re
import shutil
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from cncplan.intake.notice import NAME as NOTICE_NAME
from cncplan.io.kit_loader import participant_path
from cncplan.orchestrator.diff import diff_runs

from .engineering import engineering, telemetry
from .analysis import KINDS as ANALYSIS_KINDS
from .analysis import AnalysisManager
from .fleet import FleetManager
from .jobs import JobConflict, JobManager
from .kit_docx import KIT_NAME
from .kit_docx import build as build_kit_docx
from .orders import MAX_ORDER_BODY, ORDER_ID, OrderError, OrderManager
from .summary import KITS_SUBDIR, RUN_ID, list_kits, list_runs, run_summary
from .uploads import IMPORT_DIR, JOURNAL, REQUIRED, TITLES, UploadError, save_kit, templates

DEFAULT_PORT = 8765
# Вариант интерфейса, который открывается по адресу «/».
DEFAULT_VARIANT = "app"
STATIC_DIR = Path(__file__).resolve().parent / "static"
REPO_ROOT = Path(__file__).resolve().parents[3]
# Наибольший размер тела POST-запроса; у загрузки комплекта (файлы в base64) — больше.
MAX_BODY = 64 * 1024
MAX_UPLOAD_BODY = 60 * 1024 * 1024
# Запись осциллографа — до ~70 МБ (04.dat — 62,5 МБ), в base64 на треть больше
MAX_VIBRO_BODY = 120 * 1024 * 1024
# Документ с изменением условий (до 5 МБ, в base64 на треть больше).
MAX_INTAKE_BODY = 8 * 1024 * 1024
# Имя загруженного документа: буквы, цифры, «_», «-».
UNSAFE_NAME = re.compile(r"[^0-9A-Za-zА-Яа-яЁё_\-]+")
# Помощник технолога: число реплик диалога в запросе и длина одной реплики.
MAX_ASSISTANT_MESSAGES = 20
MAX_ASSISTANT_TEXT = 4000
# Папка загруженных комплектов внутри папки прогонов (не в git, как и прогоны).
UPLOADS_SUBDIR = "uploads"
# Шаблон: имя файла — буквы, цифры, «_», «-», точка.
TEMPLATE_NAME = re.compile(r"^[\w\-.]{1,80}\.csv$")

# Изменение условия: ТАБЛИЦА.КЛЮЧ.ПОЛЕ=ЗНАЧЕНИЕ или order.ПОЛЕ=ЗНАЧЕНИЕ, без пробелов и управляющих символов.
SET_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[\w\-]+){1,3}=[^\s\x00-\x1f]{0,200}")
# Удаление строки справочника: ТАБЛИЦА.КЛЮЧ.
DROP_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_]*\.[\w\-.]{1,64}")
# Сколько изменений допускается в одном перезапуске.
MAX_CHANGES = 50
# Имена хоста, которые всегда считаются локальными.
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

MIME = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8", ".svg": "image/svg+xml",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".woff2": "font/woff2", ".woff": "font/woff", ".png": "image/png", ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg", ".webp": "image/webp", ".ico": "image/x-icon", ".gif": "image/gif",
}


class ApiError(Exception):
    """Ошибка запроса с HTTP-кодом и текстом по-русски."""

    def __init__(self, status: int, message: str) -> None:
        """status — HTTP-код (400/403/404/409/415), message — текст для поля error."""
        super().__init__(message)
        self.status = status
        self.message = message


def valid_set(value: object) -> str:
    """Проверяет изменение --set и возвращает его строкой."""
    if not isinstance(value, str) or not SET_PATTERN.fullmatch(value):
        raise ApiError(400, f"Некорректное изменение set: {value!r}. Ожидается ТАБЛИЦА.КЛЮЧ.ПОЛЕ=ЗНАЧЕНИЕ без пробелов")
    return value


def valid_drop(value: object) -> str:
    """Проверяет удаление --drop и возвращает его строкой."""
    if not isinstance(value, str) or not DROP_PATTERN.fullmatch(value):
        raise ApiError(400, f"Некорректное удаление drop: {value!r}. Ожидается ТАБЛИЦА.КЛЮЧ, например A06_01.T05")
    return value


def valid_as_of(value: object) -> str | None:
    """Момент прогноза: ISO 8601 с часовым поясом или None."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value.startswith("-"):
        raise ApiError(400, "as_of: ожидается строка ISO 8601 с часовым поясом")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ApiError(400, f"as_of: не удалось разобрать дату-время {value!r}") from None
    if moment.tzinfo is None:
        raise ApiError(400, "as_of: укажите часовой пояс, например 2026-11-28T09:00:00+03:00")
    return value


def host_name(value: str) -> str | None:
    """Имя хоста из заголовка Host или netloc без порта и скобок IPv6; None — не разобрать."""
    try:
        parts = urlsplit("//" + value.strip())
        name = parts.hostname
        parts.port  # noqa: B018 — проверка, что порт число
    except ValueError:
        return None
    return name.rstrip(".") if name else None


def is_ip(name: str) -> bool:
    """Имя — IP-адрес (обращение по адресу, а не по домену: DNS rebinding невозможен)."""
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def safe_segments(path: str) -> list[str]:
    """Сегменты пути URL после декодирования; «.», «..», разделители и NUL запрещены."""
    segments = []
    for raw in path.split("/"):
        if raw == "":
            continue
        segment = unquote(raw)
        if segment in {".", ".."} or any(char in segment for char in ("/", "\\", "\x00")):
            raise ApiError(404, "Файл не найден")
        segments.append(segment)
    return segments


def contained(root: Path, segments: list[str]) -> Path:
    """Путь внутри root; выход за его пределы (в том числе по ссылке) — 404."""
    base = root.resolve()
    target = base.joinpath(*segments).resolve()
    if not target.is_relative_to(base):
        raise ApiError(404, "Файл не найден")
    return target


class WebServer(ThreadingHTTPServer):
    """HTTP-сервер с настройками приложения: папка прогонов, комплекты, статика, задачи."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], runs_root: Path, data_dir: Path | None = None,
                 static_dir: Path = STATIC_DIR, repo_root: Path = REPO_ROOT, vibro_dir: Path | None = None) -> None:
        """runs_root — папка прогонов; data_dir — папка с комплектами участников."""
        self.runs_root = runs_root.resolve()
        self.runs_root.mkdir(parents=True, exist_ok=True)
        self.data_dir = (data_dir or repo_root / KITS_SUBDIR).resolve()
        self.static_dir = static_dir.resolve()
        # Адрес, указанный при запуске (имя или IP): обращения к нему разрешены в заголовке Host.
        self.bind_host = str(address[0]).strip("[]").lower()
        self.jobs = JobManager(self.runs_root, repo_root)
        self.uploads = self.runs_root / UPLOADS_SUBDIR
        # Заказы цеха: несколько деталей одной загрузкой и очередь их расчётов (orders.py)
        self.orders = OrderManager(self.uploads, self.data_dir, self.jobs)
        # Записи осциллографа (data/vibro, в git их нет) и кэш их расчёта рядом с прогонами
        self.vibro_dir = (vibro_dir or repo_root / "data" / "vibro").resolve()
        self.vibro_cache = self.runs_root / "vibro"
        # Кэш проверок данных комплектов и массовые пересчёты по отказу станка
        self.kit_checks = self.runs_root / "checks"
        self.fleet = FleetManager(self.jobs, self.runs_root, self.kits)
        self.analysis = AnalysisManager(self.runs_root, repo_root)
        super().__init__(address, Handler)

    def kits(self) -> list[dict]:
        """Комплекты участников из data/ и загруженные через интерфейс (новые сверху, с пометкой uploaded)."""
        uploaded = [kit | {"uploaded": True} for kit in reversed(list_kits(self.uploads))]
        return list_kits(self.data_dir) + uploaded

    def allowed_host(self, header: str | None) -> bool:
        """Заголовок Host допустим: localhost, IP-адрес или адрес запуска сервера; без заголовка — не браузер."""
        if header is None:
            return True
        name = host_name(header)
        if not name:
            return False
        return name in LOCAL_HOSTS or name == self.bind_host or is_ip(name)

    def run_dir(self, run_id: str) -> Path:
        """Папка существующего прогона по идентификатору или ApiError 404."""
        if not RUN_ID.match(run_id):
            raise ApiError(404, f"Прогон {run_id!r} не найден")
        path = contained(self.runs_root, [run_id])
        if not (path / "manifest.json").is_file():
            raise ApiError(404, f"Прогон {run_id} не найден")
        return path

    def kit_path(self, value: object) -> Path:
        """Папка комплекта: id из /api/kits или абсолютный путь участника."""
        if not isinstance(value, str) or not value.strip():
            raise ApiError(400, "Укажите комплект: kit")
        for kit in self.kits():
            if kit["id"] == value:
                return Path(kit["path"])
        path = Path(value)
        if not path.is_absolute():
            raise ApiError(400, f"Комплект {value!r} не найден")
        try:
            path = participant_path(path)
        except ValueError as error:
            raise ApiError(400, str(error)) from None
        if not path.is_dir():
            raise ApiError(400, f"Папка комплекта не найдена: {value}")
        return path


class Handler(BaseHTTPRequestHandler):
    """Обработчик запросов: маршрутизация GET/POST."""

    server: WebServer
    protocol_version = "HTTP/1.1"
    server_version = "cncplan-web"

    # ── ответы ──

    def send_bytes(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        """Отправляет ответ с телом и заголовками."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, value, status: int = 200) -> None:
        """JSON-ответ в UTF-8 без экранирования кириллицы."""
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_bytes(status, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def send_redirect(self, location: str) -> None:
        """Перенаправление 302."""
        self.send_bytes(302, b"", "text/plain; charset=utf-8", {"Location": location})

    def send_file(self, path: Path, attachment: bool = False) -> None:
        """Файл с типом по расширению; .docx — вложением с именем в UTF-8."""
        if not path.is_file():
            raise ApiError(404, "Файл не найден")
        suffix = path.suffix.lower()
        content_type = MIME.get(suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        headers = {"Cache-Control": "no-cache"}
        if attachment:
            fallback = path.name.encode("ascii", "replace").decode("ascii").replace("?", "_").replace('"', "_")
            headers["Content-Disposition"] = f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(path.name)}"
        elif suffix in {".html", ".htm"}:
            headers["Content-Disposition"] = f"inline; filename*=UTF-8''{quote(path.name)}"
        self.send_bytes(200, path.read_bytes(), content_type, headers)

    def log_message(self, format: str, *args) -> None:
        """Журнал запросов без частого опроса /api/jobs."""
        if "/api/jobs/" in self.path and len(args) > 1 and str(args[1]) == "200":
            return
        super().log_message(format, *args)

    # ── маршрутизация ──

    def handle_errors(self, action) -> None:
        """Выполняет обработчик и превращает ошибки в JSON {"error"}."""
        try:
            action()
        except ApiError as error:
            # Тело запроса могло остаться непрочитанным: соединение после ошибки закрываем.
            self.close_connection = True
            self.send_json({"error": error.message}, error.status)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:  # noqa: BLE001 — сервер не должен падать на одном запросе
            self.log_error("Ошибка обработки %s: %r", self.path, error)
            self.send_json({"error": f"Внутренняя ошибка сервера: {type(error).__name__}: {error}"}, 500)

    def do_GET(self) -> None:  # noqa: N802 — имя задаёт http.server
        """GET-запросы."""
        self.handle_errors(self.route_get)

    def do_HEAD(self) -> None:  # noqa: N802
        """HEAD — как GET без тела."""
        self.handle_errors(self.route_get)

    def do_POST(self) -> None:  # noqa: N802
        """POST-запросы."""
        self.handle_errors(self.route_post)

    def check_host(self) -> None:
        """Отклоняет запрос с чужим заголовком Host (страница стороннего домена через DNS rebinding)."""
        if not self.server.allowed_host(self.headers.get("Host")):
            raise ApiError(400, "Недопустимый заголовок Host: откройте интерфейс по адресу 127.0.0.1 или localhost")

    def check_post_origin(self) -> None:
        """POST только с JSON и только со своей страницы: иначе любой открытый сайт мог бы запускать прогоны."""
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(415, "Тело запроса должно быть JSON: Content-Type: application/json")
        origin = self.headers.get("Origin")
        if origin is None:
            return
        parts = urlsplit(origin.strip())
        host = (self.headers.get("Host") or "").strip().lower()
        if parts.scheme != "http" or not host or parts.netloc.lower() != host:
            raise ApiError(403, f"Запрос со страницы {origin} отклонён: разрешена только своя страница интерфейса")

    def route_get(self) -> None:
        """Разбор пути GET-запроса."""
        self.check_host()
        path = urlsplit(self.path).path
        if path == "/":
            self.send_redirect(f"/v/{DEFAULT_VARIANT}/")
            return
        segments = safe_segments(path)
        head = segments[0] if segments else ""
        if head == "api":
            self.route_api(segments[1:])
        elif head == "v":
            if len(segments) < 2:
                raise ApiError(404, "Вариант интерфейса не указан")
            if len(segments) == 2 and not path.endswith("/"):
                self.send_redirect(f"/v/{quote(segments[1])}/")
                return
            self.send_static(["v", *segments[1:]])
        elif head == "static":
            self.send_static(segments[1:])
        elif head == "runs":
            self.send_run_file(segments[1:])
        elif path == "/favicon.ico":
            self.send_bytes(204, b"", "image/x-icon")
        else:
            raise ApiError(404, "Страница не найдена")

    def route_api(self, parts: list[str]) -> None:
        """GET /api/…"""
        server = self.server
        if parts == ["kits"]:
            self.send_json(server.kits())
        elif parts == ["runs"]:
            self.send_json(list_runs(server.runs_root))
        elif len(parts) == 2 and parts[0] == "runs":
            self.send_json(run_summary(server.run_dir(parts[1])))
        elif len(parts) == 3 and parts[0] == "kits" and parts[2] == "check":
            self.send_json(self.kit_check(server.kit_path(parts[1])))
        elif parts == ["fleet"]:
            self.send_json(server.fleet.latest())
        elif len(parts) == 2 and parts[0] == "fleet":
            state = server.fleet.get(parts[1])
            if state is None:
                raise ApiError(404, f"Пересчёт {parts[1]} не найден")
            self.send_json(state)
        elif len(parts) == 3 and parts[0] in {"kits", "runs"} and parts[2] == "model":
            self.send_model(parts[0], parts[1])
        elif len(parts) == 3 and parts[0] == "runs" and parts[2] in ANALYSIS_KINDS:
            self.send_json(server.analysis.get(server.run_dir(parts[1]), parts[2]))
        elif len(parts) == 3 and parts[0] == "runs" and parts[2] == "engineering":
            self.send_json(engineering(server.run_dir(parts[1])))
        elif len(parts) == 3 and parts[0] == "runs" and parts[2] == "telemetry":
            self.send_json(telemetry(server.run_dir(parts[1]), self.query_days()))
        elif parts == ["templates"]:
            self.send_json([
                {"name": name, "kind": kind, "title": TITLES[kind], "required": kind in REQUIRED}
                for name, (kind, _) in templates(server.data_dir).items()
            ])
        elif len(parts) == 2 and parts[0] == "templates":
            self.send_template(parts[1])
        elif len(parts) == 4 and parts[0] == "runs" and parts[2] == "compare":
            before, after = server.run_dir(parts[1]), server.run_dir(parts[3])
            try:
                self.send_json(diff_runs(before, after))
            except (OSError, ValueError) as error:
                raise ApiError(400, f"Сравнить прогоны не удалось: {error}") from None
        elif parts == ["vibro"]:
            from cncplan.vibro.analysis import list_records

            self.send_json(list_records(server.vibro_dir))
        elif len(parts) == 2 and parts[0] == "vibro":
            self.send_vibro(parts[1])
        elif parts == ["orders"]:
            self.send_json(server.orders.listing())
        elif len(parts) == 2 and parts[0] == "orders":
            self.send_json(self.found_order(server.orders.get(parts[1]), parts[1]))
        elif len(parts) == 2 and parts[0] == "jobs":
            status = server.jobs.status(parts[1])
            if status is None:
                raise ApiError(404, f"Задача {parts[1]} не найдена")
            self.send_json(status)
        else:
            raise ApiError(404, "Метод API не найден")

    def query_days(self) -> float | None:
        """Параметр ?days=N запроса телеметрии: положительное число суток или None (вся история)."""
        raw = (parse_qs(urlsplit(self.path).query).get("days") or [""])[0]
        if not raw:
            return None
        try:
            days = float(raw)
        except ValueError:
            raise ApiError(400, f"days: ожидается число суток, получено {raw!r}") from None
        if not 0 < days <= 3660:
            raise ApiError(400, "days: число суток должно быть больше 0")
        return days

    def send_model(self, scope: str, key: str) -> None:
        """3D-модель детали: по комплекту (до расчёта) или по прогону (с шагами маршрута)."""
        # OCC загружается только при первом запросе модели: запуск сервера и остальные ответы не ждут его
        from .model3d import kit_model, run_model

        try:
            model = kit_model(self.server.kit_path(key)) if scope == "kits" else run_model(self.server.run_dir(key))
        except (OSError, ValueError) as error:
            raise ApiError(400, f"3D-модель не построена: {error}") from None
        self.send_json(model)

    def kit_check(self, folder: Path) -> dict:
        """Проверка данных комплекта (кэш по хешам файлов): расхождения CSV и STEP, формат, задание."""
        from cncplan.orchestrator.kit_check import check_cached

        try:
            return check_cached(folder, self.server.kit_checks)
        except (OSError, ValueError, RuntimeError) as error:
            raise ApiError(400, f"Проверка комплекта не выполнена: {error}") from None

    def send_vibro(self, record: str) -> None:
        """Расчёт вибрационной записи: виброскорость, СКЗ и пики по окнам, пик-фактор, зона (кэш на диске)."""
        from cncplan.vibro.analysis import analyze_cached, find_record

        try:
            path = find_record(self.server.vibro_dir, record)
        except KeyError:
            raise ApiError(404, f"Запись {record} не найдена") from None
        try:
            self.send_json(analyze_cached(path, self.server.vibro_cache))
        except (OSError, ValueError) as error:
            raise ApiError(400, f"Запись не рассчитана: {error}") from None

    def send_template(self, name: str) -> None:
        """Шаблон CSV для оператора — файлом для сохранения."""
        found = templates(self.server.data_dir).get(name) if TEMPLATE_NAME.match(name) else None
        if found is None:
            raise ApiError(404, f"Шаблон {name} не найден")
        self.send_bytes(200, found[1], MIME[".csv"], {
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store",
        })

    def ask_assistant(self, body: dict) -> dict:
        """POST /api/assistant: ответ помощника технолога по данным прогона (только чтение, см. cncplan.assistant)."""
        run = body.get("run")
        if not isinstance(run, str):
            raise ApiError(400, "Укажите прогон: run")
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages or len(messages) > MAX_ASSISTANT_MESSAGES:
            raise ApiError(400, f"messages: список реплик (1…{MAX_ASSISTANT_MESSAGES})")
        clean = []
        for item in messages:
            if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"} or not isinstance(item.get("content"), str):
                raise ApiError(400, "Реплика: объект {role: user|assistant, content: текст}")
            clean.append({"role": item["role"], "content": item["content"][:MAX_ASSISTANT_TEXT]})
        if not run:
            # Расчёта ещё нет: помощник подсказывает только по окну (где что и куда нажать), без модели и данных
            from cncplan.assistant.interface import without_run

            return {"answer": without_run(clean[-1]["content"]), "queries": [], "files": [], "mode": "offline",
                    "blocked": False, "unverified": []}
        run_dir = self.server.run_dir(run)
        # Помощник и его зависимости (anthropic, python-docx, reportlab) грузятся при первом вопросе
        from cncplan.assistant.agent import answer

        try:
            return answer(run_dir, clean)
        except (OSError, ValueError) as error:
            raise ApiError(400, f"Помощник не ответил: {error}") from None

    @staticmethod
    def decoded_files(body: dict) -> list[tuple[str, bytes]]:
        """Файлы запроса {"files": [{name, content (base64)}]} → [(имя без пути, байты)]."""
        files = body.get("files")
        if not isinstance(files, list) or not files:
            raise ApiError(400, "Пришлите файлы: files: список {name, content}")
        decoded = []
        for item in files:
            name, content = (item.get("name"), item.get("content")) if isinstance(item, dict) else (None, None)
            if not isinstance(name, str) or not isinstance(content, str):
                raise ApiError(400, "Каждый файл: объект {name, content} с содержимым в base64")
            try:
                decoded.append((Path(name).name, base64.b64decode(content, validate=True)))
            except (binascii.Error, ValueError):
                raise ApiError(400, f"{name}: содержимое не в base64") from None
        return decoded

    def upload_kit(self, body: dict) -> dict:
        """POST /api/kits: файлы в base64 → проверенная папка комплекта → запись для списка комплектов."""
        decoded = self.decoded_files(body)
        try:
            folder = save_kit(self.server.uploads, self.server.data_dir, decoded)
        except UploadError as error:
            raise ApiError(400, str(error)) from None
        kit = next(kit for kit in self.server.kits() if Path(kit["path"]) == folder.resolve())
        # Профиль импорта: какие заводские названия заменены (журнал в комплекте, папка .импорт)
        journal = folder / IMPORT_DIR / JOURNAL
        if journal.is_file():
            kit["import_log"] = journal.read_text(encoding="utf-8").splitlines()
        # Данные проверяются сразу при загрузке: расхождения видны технологу до расчёта
        try:
            kit["check"] = self.kit_check(folder)
        except ApiError:
            kit["check"] = None
        return kit

    @staticmethod
    def found_order(order: dict | None, order_id: str) -> dict:
        """Заказ или ApiError 404."""
        if order is None:
            raise ApiError(404, f"Заказ {order_id} не найден")
        return order

    def delete_kit(self, kit_id: str) -> dict:
        """POST /api/kits/<id>/delete: удаляет свой загруженный комплект; выданные (data/) и детали заказов — нет."""
        server = self.server
        kit = next((item for item in server.kits() if item["id"] == kit_id), None)
        if kit is None:
            raise ApiError(404, f"Комплект {kit_id} не найден")
        folder = Path(kit["path"]).resolve()
        uploads = server.uploads.resolve()
        if not kit.get("uploaded") or folder == uploads or not folder.is_relative_to(uploads):
            raise ApiError(400, "Выданный комплект удалить нельзя: удаляются только свои загруженные детали")
        if any(part.get("kit") == kit_id for order in server.orders.listing() for part in order["parts"]):
            raise ApiError(409, "Деталь входит в заказ: удалите её из заказа")
        if server.jobs.kit_busy(folder):
            raise ApiError(409, "Деталь сейчас считается: дождитесь окончания расчёта")
        shutil.rmtree(folder)
        return {"id": kit_id, "deleted": True}

    def create_order(self, body: dict) -> dict:
        """POST /api/orders: архив .zip с несколькими деталями ({"name", "content" в base64}) или список
        комплектов сервера ({"name", "kits": [id]}) → заказ, детали которого считаются по очереди."""
        server = self.server
        name = body.get("name") if isinstance(body.get("name"), str) else ""
        kits = body.get("kits")
        try:
            if isinstance(kits, list):
                known = {kit["id"]: kit for kit in server.kits()}
                missing = [value for value in kits if value not in known]
                if missing:
                    raise ApiError(400, f"Комплект {missing[0]!r} не найден")
                return server.orders.create_from_kits(name or "Заказ", [known[value] for value in kits])
            content = body.get("content")
            if not isinstance(content, str) or not content:
                raise ApiError(400, "Пришлите архив заказа: {name, content} с содержимым .zip в base64")
            try:
                data = base64.b64decode(content, validate=True)
            except (binascii.Error, ValueError):
                raise ApiError(400, "Содержимое архива не в base64") from None
            return server.orders.create(name, data)
        except OrderError as error:
            raise ApiError(400, str(error)) from None

    def save_document(self, body: dict) -> Path:
        """Документ с изменением условий из запроса → файл в runs/intake/inbox; читает и проверяет его приёмщик."""
        from uuid import uuid4

        from cncplan.intake.reader import MAX_BYTES, SUFFIXES

        text, name, content = body.get("text"), body.get("name"), body.get("content")
        if isinstance(text, str) and text.strip():
            data, file_name = text.encode("utf-8"), "текст.txt"
        elif isinstance(name, str) and isinstance(content, str):
            suffix = Path(name).suffix.lower()
            if suffix not in SUFFIXES:
                raise ApiError(400, f"{name}: нужен документ {', '.join(sorted(SUFFIXES))}")
            try:
                data = base64.b64decode(content, validate=True)
            except (binascii.Error, ValueError):
                raise ApiError(400, f"{name}: содержимое не в base64") from None
            file_name = (UNSAFE_NAME.sub("_", Path(name).stem)[:80] or "документ") + suffix
        else:
            raise ApiError(400, "Пришлите документ: text или {name, content} с содержимым в base64")
        if not data or len(data) > MAX_BYTES:
            raise ApiError(400, f"Документ пустой или больше {MAX_BYTES // 1024 // 1024} МБ")
        folder = self.server.runs_root / "intake" / "inbox" / uuid4().hex[:12]
        folder.mkdir(parents=True)
        path = folder / file_name
        path.write_bytes(data)
        return path

    def upload_vibro(self, body: dict) -> dict:
        """POST /api/vibro: запись .dat в base64 → data/vibro/загружено → запись для списка вибраций."""
        from cncplan.vibro.analysis import list_records, record_id, save_record

        name, content = body.get("name"), body.get("content")
        if not isinstance(name, str) or not isinstance(content, str):
            raise ApiError(400, "Пришлите запись: {name, content} с содержимым файла в base64")
        try:
            data = base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError(400, f"{name}: содержимое не в base64") from None
        try:
            path = save_record(self.server.vibro_dir, name, data)
        except (OSError, ValueError) as error:
            raise ApiError(400, str(error)) from None
        wanted = record_id(self.server.vibro_dir, path)
        return next(r for r in list_records(self.server.vibro_dir) if r["id"] == wanted)

    def send_static(self, segments: list[str]) -> None:
        """Файл из static/; для каталога — его index.html."""
        target = contained(self.server.static_dir, segments)
        if target.is_dir():
            target = target / "index.html"
        self.send_file(target)

    def send_run_file(self, segments: list[str]) -> None:
        """Файл прогона: только out/…, diff.md и diff.json."""
        if len(segments) < 2:
            raise ApiError(404, "Файл не найден")
        run_dir = self.server.run_dir(segments[0])
        inner = segments[1:]
        allowed = ((inner[0] == "out" and len(inner) > 1) or inner in (["diff.md"], ["diff.json"])
                   or inner in (["intake", f"{NOTICE_NAME}.docx"], ["intake", f"{NOTICE_NAME}.md"]))
        if not allowed:
            raise ApiError(404, "Файл не найден")
        if inner == ["out", KIT_NAME]:
            self.send_kit_docx(run_dir)
            return
        # Комплект в другом формате собирается по запросу; файл, который в прогоне есть (HTML-копия), отдаётся как есть
        if (len(inner) == 2 and inner[0] == "out" and Path(inner[1]).stem == Path(KIT_NAME).stem
                and not (run_dir / "out" / inner[1]).is_file()):
            self.send_kit_converted(run_dir, Path(inner[1]).suffix.lower().lstrip("."))
            return
        target = contained(run_dir, inner)
        # Документы, переведённые помощником в другой формат (out/export/), — файлом для сохранения
        exported = inner[:2] == ["out", "export"]
        self.send_file(target, attachment=exported or target.suffix.lower() == ".docx")

    def send_kit_docx(self, run_dir: Path) -> None:
        """Комплект ТД одним .docx вложением: склейка карт out/*.docx в памяти, файлы прогона не меняются."""
        try:
            body = build_kit_docx(run_dir / "out")
        except FileNotFoundError:
            raise ApiError(404, "В прогоне нет карт .docx") from None
        fallback = "Komplekt_TD.docx"
        self.send_bytes(200, body, MIME[".docx"], {
            "Cache-Control": "no-cache",
            "Content-Disposition": f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(KIT_NAME)}",
        })

    def send_kit_converted(self, run_dir: Path, fmt: str) -> None:
        """Комплект ТД в другом формате (pdf, md, txt, csv, json): склеенный .docx переводится как документы помощника."""
        from cncplan.assistant.export import FORMATS, ExportError, convert

        if fmt not in FORMATS or fmt == "docx":
            raise ApiError(404, f"Формат {fmt} для комплекта не поддерживается (можно: {', '.join(FORMATS)})")
        try:
            body = build_kit_docx(run_dir / "out")
        except FileNotFoundError:
            raise ApiError(404, "В прогоне нет карт .docx") from None
        out_dir = run_dir / "out" / "export"
        out_dir.mkdir(parents=True, exist_ok=True)
        source = out_dir / KIT_NAME
        source.write_bytes(body)
        try:
            target = convert(source, fmt, out_dir)
        except ExportError as error:
            raise ApiError(400, str(error)) from None
        self.send_file(target, attachment=True)

    def read_body(self, limit: int = MAX_BODY) -> dict:
        """Тело POST-запроса как JSON-объект (не больше limit байт)."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "Некорректный Content-Length") from None
        if length < 0 or length > limit:
            raise ApiError(400, "Слишком большое тело запроса")
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw.strip() else {}
        except (UnicodeDecodeError, ValueError):
            raise ApiError(400, "Тело запроса должно быть JSON в UTF-8") from None
        if not isinstance(body, dict):
            raise ApiError(400, "Тело запроса должно быть JSON-объектом")
        return body

    def route_post(self) -> None:
        """POST /api/run, /api/rerun и /api/kits (загрузка комплекта)."""
        self.check_host()
        self.check_post_origin()
        path = urlsplit(self.path).path.rstrip("/")
        limits = {"/api/kits": MAX_UPLOAD_BODY, "/api/vibro": MAX_VIBRO_BODY, "/api/intake": MAX_INTAKE_BODY,
                  "/api/orders": MAX_ORDER_BODY}
        # Дополнение детали заказа файлами — такой же объём, как загрузка комплекта
        files_upload = path.startswith("/api/orders/") and path.endswith("/files")
        body = self.read_body(MAX_UPLOAD_BODY if files_upload else limits.get(path, MAX_BODY))
        server = self.server
        if path == "/api/vibro":
            self.send_json(self.upload_vibro(body), HTTPStatus.CREATED)
            return
        if path == "/api/kits":
            self.send_json(self.upload_kit(body), HTTPStatus.CREATED)
            return
        segments = safe_segments(path)
        if path == "/api/orders":
            self.send_json(self.create_order(body), HTTPStatus.CREATED)
            return
        if len(segments) == 4 and segments[:2] == ["api", "orders"] and segments[3] == "delete":
            if not ORDER_ID.match(segments[2]):
                raise ApiError(404, f"Заказ {segments[2]} не найден")
            try:
                deleted = server.orders.delete(segments[2])
            except OrderError as error:
                raise ApiError(409, str(error)) from None
            if not deleted:
                raise ApiError(404, f"Заказ {segments[2]} не найден")
            self.send_json({"id": segments[2], "deleted": True})
            return
        if len(segments) == 6 and segments[:2] == ["api", "orders"] and segments[3] == "parts" and segments[5] == "delete":
            if not ORDER_ID.match(segments[2]) or not segments[4].isdigit():
                raise ApiError(404, "Деталь заказа не найдена")
            try:
                result = server.orders.delete_part(segments[2], int(segments[4]))
            except OrderError as error:
                raise ApiError(409, str(error)) from None
            self.send_json(self.found_order(result, segments[2]))
            return
        if len(segments) == 6 and segments[:2] == ["api", "orders"] and segments[3] == "parts" and segments[5] == "files":
            if not ORDER_ID.match(segments[2]) or not segments[4].isdigit():
                raise ApiError(404, "Деталь заказа не найдена")
            try:
                result = server.orders.complete(segments[2], int(segments[4]), self.decoded_files(body))
            except OrderError as error:
                raise ApiError(400, str(error)) from None
            self.send_json(self.found_order(result, segments[2]))
            return
        if len(segments) == 4 and segments[:2] == ["api", "runs"] and segments[3] in ANALYSIS_KINDS:
            self.send_json(server.analysis.start(server.run_dir(segments[2]), segments[3]), HTTPStatus.ACCEPTED)
            return
        if len(segments) == 4 and segments[:2] == ["api", "kits"] and segments[3] == "delete":
            self.send_json(self.delete_kit(segments[2]))
            return
        if len(segments) == 4 and segments[:2] == ["api", "orders"] and segments[3] in {"stop", "resume", "run"}:
            if not ORDER_ID.match(segments[2]):
                raise ApiError(404, f"Заказ {segments[2]} не найден")
            actions = {"stop": server.orders.stop, "resume": server.orders.resume,
                       "run": lambda order_id: server.orders.resume(order_id, everything=True)}
            self.send_json(self.found_order(actions[segments[3]](segments[2]), segments[2]))
            return
        if path == "/api/assistant":
            self.send_json(self.ask_assistant(body))
            return
        if path == "/api/fleet":
            machine = body.get("machine")
            if not isinstance(machine, str):
                raise ApiError(400, "Укажите станок: machine")
            try:
                state = server.fleet.start(machine)
            except JobConflict as error:
                raise ApiError(409, str(error)) from None
            except ValueError as error:
                raise ApiError(400, str(error)) from None
            self.send_json(state, HTTPStatus.ACCEPTED)
            return
        if path == "/api/intake":
            base = body.get("base")
            if not isinstance(base, str):
                raise ApiError(400, "Укажите базовый прогон: base")
            server.run_dir(base)
            job = self.start_job(server.jobs.start_intake, base, self.save_document(body))
        elif path == "/api/run":
            kit = server.kit_path(body.get("kit"))
            job = self.start_job(server.jobs.start_run, kit, valid_as_of(body.get("as_of")))
        elif path == "/api/rerun":
            base = body.get("base")
            if not isinstance(base, str):
                raise ApiError(400, "Укажите базовый прогон: base")
            server.run_dir(base)
            sets, drops = body.get("set") or [], body.get("drop") or []
            if not isinstance(sets, list) or not isinstance(drops, list):
                raise ApiError(400, "set и drop должны быть списками строк")
            if len(sets) + len(drops) > MAX_CHANGES:
                raise ApiError(400, f"Не больше {MAX_CHANGES} изменений за один перезапуск")
            sets = [valid_set(value) for value in sets]
            drops = [valid_drop(value) for value in drops]
            as_of = valid_as_of(body.get("as_of"))
            if not sets and not drops and not as_of:
                raise ApiError(400, "Укажите хотя бы одно изменение: set, drop или as_of")
            job = self.start_job(server.jobs.start_rerun, base, sets, drops, as_of)
        else:
            raise ApiError(404, "Метод API не найден")
        self.send_json({"job_id": job.job_id}, HTTPStatus.ACCEPTED)

    @staticmethod
    def start_job(start, *args):
        """Запускает задачу; конфликт с уже идущим расчётом — 409."""
        try:
            return start(*args)
        except JobConflict as error:
            raise ApiError(409, str(error)) from None


def make_server(host: str, port: int, runs_root: Path, data_dir: Path | None = None,
                vibro_dir: Path | None = None) -> WebServer:
    """Создаёт сервер (port=0 — свободный порт); запуск — serve_forever()."""
    return WebServer((host, port), runs_root, data_dir, vibro_dir=vibro_dir)
