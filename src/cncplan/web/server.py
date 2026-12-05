"""HTTP-сервер веб-интерфейса: статика, JSON API и файлы прогонов (только stdlib).

Маршруты:
  GET  /                          → 302 на /v/<DEFAULT_VARIANT>/
  GET  /v/<name>/…, /static/…      → файлы из static/ (без выхода за её пределы)
  GET  /api/kits, /api/runs, /api/runs/<id>, /api/runs/<id>/compare/<other>, /api/jobs/<job_id>
  POST /api/run, /api/rerun        → 202 {"job_id"}
  GET  /runs/<id>/out/…, diff.md, diff.json → документы прогона

Защита от чужих страниц в браузере: заголовок Host — только localhost, IP-адрес или адрес,
на котором поднят сервер (против DNS rebinding); POST — только с Content-Type: application/json
(кросс-доменный запрос тогда требует preflight OPTIONS, которого сервер не поддерживает)
и, если браузер прислал Origin, только со своего же адреса.
"""

import ipaddress
import json
import mimetypes
import re
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from cncplan.io.kit_loader import participant_path
from cncplan.orchestrator.diff import diff_runs

from .jobs import JobConflict, JobManager
from .summary import KITS_SUBDIR, RUN_ID, list_kits, list_runs, run_summary

DEFAULT_PORT = 8765
# Вариант интерфейса, который открывается по адресу «/».
DEFAULT_VARIANT = "app"
STATIC_DIR = Path(__file__).resolve().parent / "static"
REPO_ROOT = Path(__file__).resolve().parents[3]
# Наибольший размер тела POST-запроса.
MAX_BODY = 64 * 1024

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
                 static_dir: Path = STATIC_DIR, repo_root: Path = REPO_ROOT) -> None:
        """runs_root — папка прогонов; data_dir — папка с комплектами участников."""
        self.runs_root = runs_root.resolve()
        self.runs_root.mkdir(parents=True, exist_ok=True)
        self.data_dir = (data_dir or repo_root / KITS_SUBDIR).resolve()
        self.static_dir = static_dir.resolve()
        # Адрес, указанный при запуске (имя или IP): обращения к нему разрешены в заголовке Host.
        self.bind_host = str(address[0]).strip("[]").lower()
        self.jobs = JobManager(self.runs_root, repo_root)
        super().__init__(address, Handler)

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
        for kit in list_kits(self.data_dir):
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
            self.send_json(list_kits(server.data_dir))
        elif parts == ["runs"]:
            self.send_json(list_runs(server.runs_root))
        elif len(parts) == 2 and parts[0] == "runs":
            self.send_json(run_summary(server.run_dir(parts[1])))
        elif len(parts) == 4 and parts[0] == "runs" and parts[2] == "compare":
            before, after = server.run_dir(parts[1]), server.run_dir(parts[3])
            try:
                self.send_json(diff_runs(before, after))
            except (OSError, ValueError) as error:
                raise ApiError(400, f"Сравнить прогоны не удалось: {error}") from None
        elif len(parts) == 2 and parts[0] == "jobs":
            status = server.jobs.status(parts[1])
            if status is None:
                raise ApiError(404, f"Задача {parts[1]} не найдена")
            self.send_json(status)
        else:
            raise ApiError(404, "Метод API не найден")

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
        allowed = (inner[0] == "out" and len(inner) > 1) or inner in (["diff.md"], ["diff.json"])
        if not allowed:
            raise ApiError(404, "Файл не найден")
        target = contained(run_dir, inner)
        self.send_file(target, attachment=target.suffix.lower() == ".docx")

    def read_body(self) -> dict:
        """Тело POST-запроса как JSON-объект."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "Некорректный Content-Length") from None
        if length < 0 or length > MAX_BODY:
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
        """POST /api/run и /api/rerun."""
        self.check_host()
        self.check_post_origin()
        path = urlsplit(self.path).path.rstrip("/")
        body = self.read_body()
        server = self.server
        if path == "/api/run":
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


def make_server(host: str, port: int, runs_root: Path, data_dir: Path | None = None) -> WebServer:
    """Создаёт сервер (port=0 — свободный порт); запуск — serve_forever()."""
    return WebServer((host, port), runs_root, data_dir)
