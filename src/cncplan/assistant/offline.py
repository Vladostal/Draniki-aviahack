"""Помощник без LLM: распознаёт частые вопросы технолога и отвечает по шаблону из строк SQL.

Работает офлайн (на защите без интернета) и как запасной путь, если LLM недоступна. Выдумать здесь
нечего: каждый ответ собран из результатов запросов к базе прогона, сами запросы показываются оператору.
Неузнанный вопрос — список того, что помощник умеет, а не догадка.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import export as ex
from .export import file_url
from .interface import guide
from .sql import query

FORMAT_WORDS = {
    "pdf": ("pdf", "пдф"),
    "md": ("markdown", "маркдаун", " md"),
    "csv": ("csv", "эксел", "excel", "таблиц"),
    "txt": ("txt", "текстов", "текстом", "блокнот"),
    "json": ("json", "джейсон"),
    "docx": ("docx", "word", "ворд"),
}
LEVEL_RU = {"low": "низкий", "medium": "средний", "high": "высокий", "unknown": "не оценён"}
STATUS_RU = {"planned": "назначена", "conditional": "назначена условно", "blocked": "заблокирована"}
VERDICT_RU = {"chosen": "выбран", "feasible": "допустим", "rejected": "исключён"}
READY_RU = {
    "ready": "готов к передаче",
    "review_required": "нужна проверка технолога",
    "blocked": "есть блокировки",
    "not_evaluated": "не оценён",
}

HELP = (
    "Я отвечаю только по данным этого прогона. Можно спросить, например:\n"
    "— Почему OP60 на этом станке?\n"
    "— Какие режимы на ОК-070?\n"
    "— Чем контролировать RQ-25?\n"
    "— Какой риск отказа у станков?\n"
    "— Что заблокировано и почему?\n"
    "— Сколько времени на партию?\n"
    "— Какие вопросы к технологу?\n"
    "— Что значит правило U03?\n"
    "— Дай МК в PDF (или: ОК-070 в Markdown, весь комплект в CSV)\n"
    "— Как выглядит файл переходов? Какие файлы нужны для своего комплекта?\n"
    "— Где изменить условие и пересчитать? Как загрузить несколько деталей сразу?"
)

# Входные файлы комплекта и слова, по которым их узнаём в вопросе (первое совпадение по порядку).
INPUT_WORDS = (
    ("A05_03", r"переход|a05_03|а05_03"),
    ("A05_01", r"оборудован|станк|станок|a05_01|а05_01"),
    ("A05_02", r"операци|a05_02|а05_02"),
    ("A06_01", r"оснаст|инструмент|a06_01|а06_01"),
    ("A06_02", r"режим|a06_02|а06_02"),
    ("A02", r"требован|a02|а02"),
    ("order", r"задани"),
    ("A08", r"истори|показан|телеметр|a08|а08"),
    ("A09", r"событ|журнал|a09|а09"),
    ("step", r"step|stp|3d|3д|модел"),
)
# Вопрос о самом файле, а не о результате расчёта.
ABOUT_FILE = r"выгляд|формат|шаблон|столбц|колонк|заполн|структур|пример|\bпол[яей]\b|файл"
# Вопрос о документе прогона (МК, ОК, карта), а не о входном файле.
ABOUT_DOCUMENT = r"\bмк\b|маршрутн|\bок\b|ок[- ]?\d|ок[- ]?тк|карт"
# Слова о данных расчёта: с ними вопрос «где/как» — о значениях прогона, а не о кнопках окна.
DATA_FIRST = r"режим|оборот|подач|скорост|риск|заблокир|блокир|допуск|почему|\bврем|минут|\bсколько\b|\b[nu]\d{2}\b"
# Вопрос о заказе из нескольких деталей: на него отвечает справка по окну, а не перечень файлов комплекта.
ABOUT_ORDER = r"заказ|архив|zip|зип|нескольк\w* детал|очеред"
ABOUT_KIT = r"сво(й|его|ю|ей) (комплект|детал)|какие файлы|что загруж|как загруз|загрузить"


@dataclass
class Answer:
    """Ответ помощника: текст, запросы, на которых он основан, и выданные файлы."""

    text: str
    queries: list[dict] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    mode: str = "offline"
    blocked: bool = False
    unverified: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        """Ответ в виде JSON для окна помощника."""
        return {
            "answer": self.text,
            "queries": self.queries,
            "files": self.files,
            "mode": self.mode,
            "blocked": self.blocked,
            "unverified": self.unverified,
        }


def num(value: object) -> str:
    """Число по-русски: без лишних нулей, запятая; очень малые — в экспоненте."""
    if value is None:
        return "—"
    if isinstance(value, float) and 0 < abs(value) < 0.001:
        return f"{value:.1e}".replace(".", ",")
    text = f"{value:.3f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)
    return text.replace(".", ",")


class Run:
    """Запросы к базе одного прогона с записью, что и как спросили."""

    def __init__(self, run_dir: Path, db: Path) -> None:
        """run_dir — папка прогона (для выгрузки файлов), db — его база помощника."""
        self.run_dir, self.db = run_dir, db
        self.queries: list[dict] = []

    def select(self, sql: str) -> list[dict]:
        """Строки запроса как словари «столбец → значение»; сам запрос сохраняется для оператора."""
        result = query(self.db, sql)
        self.queries.append({"sql": sql, **result})
        return [dict(zip(result["columns"], row, strict=True)) for row in result["rows"]]


def quote(text: str) -> str:
    """Строковая константа SQL (только для значений, найденных регулярным выражением)."""
    return "'" + text.replace("'", "''") + "'"


def entities(question: str) -> dict[str, str | None]:
    """Коды из вопроса: операция, карта, станок, требование, элемент."""
    q = question.upper().replace("ОП", "OP")

    def find(pattern: str) -> str | None:
        """Первое совпадение шаблона в вопросе или None."""
        return m.group(0) if (m := re.search(pattern, q)) else None

    card = re.search(r"ОК[- ]?(ТК[- ]?)?(\d{3})", question.upper())
    return {
        "op": op.replace(" ", "") if (op := find(r"\bOP\s?\d{2}\b")) else None,
        "seq": card.group(2) if card else (find(r"(?<![\d.,])0\d0(?![\d.,])") or None),
        "machine": find(r"\b(?:M|LOG|Q)\d{2}\b"),
        "rq": find(r"\bRQ-\d{2}\b"),
        "element": find(r"\b[HPSE]\d{2}\b"),
    }


def ask_format(question: str) -> str | None:
    """Формат документа, который просят: pdf, md, csv, txt, json, docx."""
    q = " " + question.lower()
    for fmt, words in FORMAT_WORDS.items():
        if any(word in q for word in words):
            return fmt
    return None


def ask_document(run: Run, question: str) -> str | None:
    """Документ из вопроса: имя файла в out/ или «all» для всего комплекта."""
    q = question.lower()
    names = [
        row["file_name"]
        for row in run.select("SELECT file_name FROM documents WHERE format = 'docx' ORDER BY file_name")
    ]
    if re.search(r"\bвесь\b|\bвсе\b|\bвсё\b|комплект|всю документ", q):
        return ex.ALL
    if card := re.search(r"ок[- ]?(тк[- ]?)?(\d{3})", q):
        found = [n for n in names if n.lower().startswith(f"ок-{'тк-' if card.group(1) else ''}{card.group(2)}")]
        return found[0] if found else None
    patterns = [
        (r"\bмк\b|маршрутн", "мк"),
        (r"ок[- ]?тк|техническ.*контрол", "ок-тк"),
        (r"вопрос", "вопросы"),
        (r"сводк.*исход|исходн", "сводка_исходных"),
        (r"прогноз|a07_02|а07_02|отказ", "сводка_прогноза"),
    ]
    for pattern, prefix in patterns:
        if re.search(pattern, q):
            found = [n for n in names if n.lower().startswith(prefix)]
            return found[0] if found else None
    return None


def files_for(run: Run, document: str, fmt: str) -> list[dict]:
    """Выпускает документ в формате и возвращает ссылку для скачивания."""
    path = ex.export(run.run_dir, document, fmt)
    return [{"name": path.name, "url": file_url(run.run_dir, path), "format": fmt}]


def input_kind(question: str) -> str | None:
    """Входной файл, о формате которого спрашивают: код из таблицы formats или «kit» — о комплекте целиком."""
    q = question.lower()
    if re.search(ABOUT_DOCUMENT, q) or entities(question)["op"]:
        return None
    if re.search(ABOUT_ORDER, q):
        return None
    if re.search(ABOUT_FILE, q):
        for code, pattern in INPUT_WORDS:
            if re.search(pattern, q):
                return code
    return "kit" if re.search(ABOUT_KIT, q) else None


def input_file(run: Run, code: str) -> Answer:
    """Как выглядит входной файл: обязателен ли, столбцы, первые строки из этого прогона и шаблон."""
    if code == "kit":
        rows = run.select("SELECT code, title, required FROM formats ORDER BY required DESC, rowid")
        need = [f"— {r['title']}" for r in rows if r["required"]]
        shop = [f"— {r['title']}" for r in rows if not r["required"]]
        return Answer(
            "Для своего комплекта нужны три файла:\n"
            + "\n".join(need)
            + "\nПо желанию — справочники цеха, без них берутся стандартные:\n"
            + "\n".join(shop)
            + "\nДобавьте файлы кнопкой «Загрузить» вверху окна: каждый файл определится сам. "
            "Спросите «как выглядит файл переходов» — покажу столбцы и дам шаблон.",
            run.queries,
        )
    rows = run.select(
        f"SELECT code, title, required, purpose, columns, example, template FROM formats WHERE code = {quote(code)}"
    )
    if not rows:
        return Answer("Такого входного файла в данных прогона нет.", run.queries)
    r = rows[0]
    need = "обязательный файл" if r["required"] else "по желанию: без своего берётся стандартный"
    lines = [f"{r['title']} — {need}.", r["purpose"]]
    if code == "step":
        lines.append("Таблицы у него нет: сохраните модель из CAD в формате STEP (.step или .stp).")
        return Answer("\n".join(lines), run.queries)
    if r["columns"]:
        lines.append("Столбцы: " + r["columns"].replace(",", ", ") + ".")
    if r["example"]:
        lines.append("Первые строки этого файла в текущем прогоне:\n" + r["example"])
    if rule := run.select("SELECT rule_id, text FROM rules WHERE rule_id = 'U06'"):
        lines.append(f"Общие правила CSV ({rule[0]['rule_id']}): {rule[0]['text']}")
    files = []
    try:
        path = ex.template(run.run_dir, code)
        files = [{"name": path.name, "url": file_url(run.run_dir, path), "format": "csv"}]
        lines.append("Шаблон — файл ниже: поправьте его и добавьте кнопкой «Загрузить» вверху окна.")
    except ex.ExportError:
        pass
    return Answer("\n".join(lines), run.queries, files)


def answer(run_dir: Path, db: Path, question: str) -> Answer:
    """Ответ по шаблону на частый вопрос или подсказка, что можно спросить."""
    run = Run(run_dir, db)
    q = question.lower()
    e = entities(question)

    if kind := input_kind(question):
        return input_file(run, kind)

    if (fmt := ask_format(question)) and re.search(
        r"формат|дай|выгруз|скача|перевед|сделай|нужн|пришли|отправ|экспорт|в\s", q
    ):
        document = ask_document(run, question)
        if document is None:
            docs = run.select("SELECT kind, file_name FROM documents WHERE format = 'docx' ORDER BY file_name")
            listed = "\n".join(f"— {row['file_name']}" for row in docs)
            return Answer(
                f"Какой документ перевести в {ex.FORMAT_TITLES[fmt]}? Есть:\n{listed}\nИли скажите «весь комплект».",
                run.queries,
            )
        try:
            files = files_for(run, document, fmt)
        except ex.ExportError as error:
            return Answer(str(error), run.queries)
        what = "Весь комплект" if document == ex.ALL else document
        return Answer(f"{what} в формате {ex.FORMAT_TITLES[fmt]}: файл ниже.", run.queries, files)

    # Вопрос об окне (где что, куда нажать): готовый текст справки. Если в вопросе есть операция, элемент,
    # станок или слова о данных расчёта (режимы, риск, блокировки, допуски, время) — сначала отвечают данные
    # прогона, а справка по окну остаётся запасным ответом перед общей подсказкой
    asks_data = any(e.values()) or re.search(DATA_FIRST, q)
    if not asks_data and (place := guide(question)):
        return Answer(place, run.queries)

    op_filter = f"op_code = {quote(e['op'])}" if e["op"] else f"seq = {quote(e['seq'])}" if e["seq"] else None

    if re.search(r"режим|оборот|подач|скорост|\bn\b|\bf\b", q):
        where = f"WHERE {op_filter}" if op_filter else ""
        rows = run.select(
            f"SELECT card_id, tr_no, text, tool_id, cutting_resource_id, n_rpm, feed_mm_min, ap_mm, n_how "
            f"FROM transitions {where} ORDER BY seq, tr_no"
        )
        if not rows:
            return Answer("Таких переходов в прогоне нет.", run.queries)
        lines = [
            f"— {r['card_id']} п.{r['tr_no']} {r['text']}: {r['tool_id'] or 'без инструмента'}, режим "
            f"{r['cutting_resource_id'] or '—'}, n {num(r['n_rpm'])} об/мин, F {num(r['feed_mm_min'])} мм/мин"
            + (f", ap {num(r['ap_mm'])} мм" if r["ap_mm"] is not None else "")
            for r in rows[:12]
        ]
        how = rows[0]["n_how"] if op_filter and rows[0]["n_how"] else None
        return Answer(
            "Режимы по операционным картам:\n" + "\n".join(lines) + (f"\nКак получено n: {how}" if how else ""),
            run.queries,
        )

    if re.search(r"почему|из-за чего|зачем|выбран", q) and (op_filter or e["machine"]):
        where = op_filter or f"machine_id = {quote(e['machine'])}"
        ops = run.select(
            f"SELECT seq, op_code, name, machine_id, status, reason_code, why FROM operations "
            f"WHERE {where} ORDER BY seq"
        )
        if not ops:
            return Answer("Такой операции в маршруте нет.", run.queries)
        op = ops[0]
        cands = run.select(
            f"SELECT machine_id, verdict, level, risk, detail FROM candidates WHERE seq = {quote(op['seq'])} "
            f"AND verdict IN ('chosen', 'feasible', 'rejected') ORDER BY verdict"
        )
        lines = [
            f"{op['seq']} {op['op_code'] or ''} {op['name']}: станок {op['machine_id'] or 'не назначен'}, "
            f"{STATUS_RU.get(op['status'], op['status'])}."
        ]
        if op["why"]:
            lines.append(f"Почему: {op['why']}")
        for c in cands:
            if c["verdict"] == "rejected" and (c["detail"] or "").startswith("не предусмотрен"):
                continue
            risk = (
                f", риск {LEVEL_RU.get(c['level'], c['level'] or '—')} {num(c['risk'])}"
                if c["risk"] is not None
                else ""
            )
            reason = f" — {c['detail']}" if c["verdict"] == "rejected" and c["detail"] else ""
            lines.append(f"— {c['machine_id']}: {VERDICT_RU.get(c['verdict'], c['verdict'])}{risk}{reason}")
        return Answer("\n".join(lines), run.queries)

    if re.search(r"контрол|измер|средств|допуск|чем мер|предел", q):
        if e["rq"]:
            where = f"WHERE requirement_id = {quote(e['rq'])}"
        elif e["element"]:
            where = f"WHERE element_id = {quote(e['element'])}"
        else:
            where = ""
        rows = run.select(
            f"SELECT line_no, requirement_id, element_label, parameter, criterion, instrument_id, method, "
            f"instrument_ok, result FROM inspection {where} ORDER BY line_no"
        )
        if not rows:
            return Answer("Таких строк в ОК технического контроля нет.", run.queries)
        lines = [
            f"— п.{r['line_no']} {r['requirement_id']} {r['element_label']}, {r['parameter']}: {r['criterion']}; "
            f"{r['instrument_id'] or 'средство не указано'}"
            + ("" if r["instrument_ok"] in (1, None) else " (средство может не подходить)")
            for r in rows[:15]
        ]
        more = f"\nЕщё строк: {len(rows) - 15}." if len(rows) > 15 else ""
        return Answer("ОК технического контроля:\n" + "\n".join(lines) + more, run.queries)

    if re.search(r"риск|прогноз|отказ|сломает", q):
        where = f"WHERE machine_id = {quote(e['machine'])}" if e["machine"] else ""
        rows = run.select(
            f"SELECT machine_id, risk, level, status, as_of, horizon_end, factors FROM forecast {where} "
            f"ORDER BY machine_id"
        )
        if not rows:
            return Answer("Прогноза для этого станка в прогоне нет.", run.queries)
        lines = [
            f"— {r['machine_id']}: риск {num(r['risk'])}, уровень {LEVEL_RU.get(r['level'], r['level'])}"
            + (f"; признаки: {r['factors']}" if r["factors"] else "")
            for r in rows
        ]
        return Answer(
            f"Риск отказа в окне с {rows[0]['as_of']} до {rows[0]['horizon_end']}:\n" + "\n".join(lines), run.queries
        )

    if re.search(r"заблокир|блокиров|готов|проблем|не так|что делать|что исправ", q):
        info = run.select("SELECT status, readiness FROM run")[0]
        blocked = run.select(
            "SELECT seq, op_code, name, reason_code FROM operations WHERE status = 'blocked' ORDER BY seq"
        )
        asks = run.select(
            "SELECT qid, severity, what_to_clarify FROM questions WHERE severity IN ('blocker', 'warn') "
            "ORDER BY severity, qid"
        )
        lines = [f"Готовность: {READY_RU.get(info['readiness'], info['readiness'] or '—')}."]
        lines += [f"— {r['seq']} {r['op_code'] or ''} {r['name']} заблокирована ({r['reason_code']})" for r in blocked]
        if asks:
            lines.append("Что уточнить:")
            lines += [f"— {r['what_to_clarify']}" for r in asks[:8]]
        if not blocked and not asks:
            lines.append("Блокировок и вопросов, требующих решения, нет.")
        return Answer("\n".join(lines), run.queries)

    if re.search(r"врем|минут|норм|сколько", q):
        total = run.select("SELECT total_minutes, assigned_minutes, batch_size FROM run")[0]
        ops = run.select(
            "SELECT seq, op_code, machine_id, t_batch FROM operations WHERE t_batch IS NOT NULL ORDER BY t_batch DESC"
        )
        if total["total_minutes"] is None:
            # Заблокированная операция: партия не будет изготовлена, сумма назначенных операций — не время партии
            stuck = run.select("SELECT seq, op_code, name FROM operations WHERE status = 'blocked' ORDER BY seq")
            names = ", ".join(f"{r['seq']} {r['op_code'] or r['name']}" for r in stuck)
            lines = [
                f"Время на партию {total['batch_size']} шт не определено: заблокированы {names}, без них партия "
                f"не будет изготовлена.",
                f"Назначенные операции занимают {num(total['assigned_minutes'])} мин — это не время партии.",
            ]
        else:
            lines = [f"Время на партию {total['batch_size']} шт: {num(total['total_minutes'])} мин."]
        lines += [f"— {r['seq']} {r['op_code']} на {r['machine_id']}: {num(r['t_batch'])} мин" for r in ops[:5]]
        return Answer("\n".join(lines), run.queries)

    if rule := re.search(r"\b([NU]\d{2})\b", question.upper()):
        rows = run.select(f"SELECT rule_id, text, status, reason FROM rules WHERE rule_id = {quote(rule.group(1))}")
        if not rows:
            return Answer(f"Правила {rule.group(1)} в данных прогона нет.", run.queries)
        r = rows[0]
        return Answer(f"{r['rule_id']}: {r['text']}\nВ этом прогоне: {r['reason'] or r['status']}.", run.queries)

    if re.search(r"вопрос|уточн", q):
        rows = run.select("SELECT qid, severity, text, what_to_clarify FROM questions ORDER BY severity, qid")
        if not rows:
            return Answer("Вопросов технологу в этом прогоне нет.", run.queries)
        lines = [f"— {r['qid']}: {r['text']} Что уточнить: {r['what_to_clarify'] or '—'}" for r in rows[:10]]
        return Answer("Вопросы технологу:\n" + "\n".join(lines), run.queries)

    if re.search(r"маршрут|порядок|операци|станк", q):
        rows = run.select("SELECT seq, op_code, name, machine_id, status FROM operations ORDER BY seq")
        lines = [
            f"— {r['seq']} {r['op_code'] or ''} {r['name']}: {r['machine_id'] or 'нет станка'}"
            + ("" if r["status"] == "planned" else f" ({STATUS_RU.get(r['status'], r['status'])})")
            for r in rows
        ]
        return Answer("Маршрут:\n" + "\n".join(lines), run.queries)

    if place := guide(question):
        return Answer(place, run.queries)
    return Answer(HELP, run.queries)
