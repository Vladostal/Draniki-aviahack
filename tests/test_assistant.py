"""Помощник технолога: база прогона, SQL только на чтение, перевод документов, офлайн-ответы и защита от выдумок.

Ответы Claude в тестах подменяются заготовленными (без сети и ключа): проверяется, что выдуманное число
не доходит до оператора, а запросы и файлы записываются.
"""

import csv
import io
import json
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_web as tw

from cncplan.assistant import agent, interface, offline
from cncplan.assistant.db import INPUT_FILES, SCHEMA, build, snapshot
from cncplan.assistant.export import ExportError, export, template
from cncplan.assistant.sql import QueryError, query
from cncplan.io.kit_loader import read_table
from cncplan.web.uploads import classify

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> Path:
    """Прогон NP-03 без LLM."""
    root = tmp_path_factory.mktemp("assistant_runs")
    return Path(tw.cli("run", "--kit", DATA / "Команда_3", "--llm", "none", "--output", root)["run_dir"])


@pytest.fixture(scope="module")
def db(run) -> Path:
    """База ассистента, собранная из прогона NP-03."""
    return build(run)


def test_db_has_run_data(run, db):
    """Все таблицы схемы есть; маршрут, переходы, контроль и требования совпадают с файлами прогона."""
    route = json.loads((run / "03_route.json").read_text(encoding="utf-8"))["payload"]["ops"]
    assert query(db, "SELECT count(*) FROM operations")["rows"][0][0] == len(route)
    for table in SCHEMA:
        query(db, f"SELECT * FROM {table} LIMIT 1")
    assert query(db, "SELECT count(*) FROM requirements")["rows"][0][0] == 30
    assert query(db, "SELECT count(*) FROM inspection")["rows"][0][0] == 30
    reaming = query(db, "SELECT n_rpm, tool_id FROM transitions WHERE cutting_resource_id = 'RES_REAM'")["rows"]
    assert reaming and reaming[0][0] > 0
    assert build(run) == db  # повторно — та же база без пересборки


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM run",
        "UPDATE operations SET machine_id = 'M01'",
        "DROP TABLE run",
        "SELECT 1; DROP TABLE run",
        "ATTACH DATABASE 'x.db' AS x",
        "PRAGMA table_info(run)",
        "CREATE TABLE t (a)",
        "WITH x AS (SELECT 1) INSERT INTO run SELECT * FROM run",
        "SELECT load_extension('evil')",
        "",
    ],
)
def test_sql_is_read_only(db, sql):
    """Всё, кроме одного SELECT на чтение, отклоняется; база не меняется."""
    with pytest.raises(QueryError):
        query(db, sql)
    assert query(db, "SELECT count(*) FROM run")["rows"][0][0] == 1


def test_sql_limits_rows(db):
    """Больше MAX_ROWS строк не отдаётся — признак truncated."""
    result = query(db, "SELECT a.requirement_id FROM requirements a, requirements b", max_rows=50)
    assert result["row_count"] == 50 and result["truncated"]


@pytest.mark.parametrize("fmt", ["md", "txt", "csv", "pdf", "json", "docx"])
def test_export_formats(run, fmt):
    """МК в каждом формате: содержимое берётся из выпущенного Word без изменений."""
    path = export(run, "МК.docx", fmt)
    data = path.read_bytes()
    assert path.parent.name == "export" and data
    if fmt == "pdf":
        assert data.startswith(b"%PDF")
    elif fmt == "csv":
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        assert rows[0][0].startswith("№ оп")
    elif fmt == "json":
        assert json.loads(data)["tables"]
    elif fmt == "md":
        assert "| № оп." in data.decode()


def test_export_whole_kit_and_errors(run):
    """Весь комплект — ZIP со всеми документами; неизвестный документ или формат — понятная ошибка."""
    archive = export(run, "all", "md")
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
    assert "МК.md" in names and any(name.startswith("ОК-ТК") for name in names)
    with pytest.raises(ExportError, match="не найден"):
        export(run, "Нет_такого.docx", "pdf")
    with pytest.raises(ExportError, match="не поддерживается"):
        export(run, "МК.docx", "exe")


@pytest.mark.parametrize(
    "question, expect",
    [
        ("Почему OP60 на этом станке?", "Почему:"),
        ("Какие режимы на ОК-070?", "об/мин"),
        ("Чем контролировать RQ-25?", "INS-04"),
        ("Какой риск отказа у станков?", "уровень"),
        ("Что заблокировано?", "Готовность"),
        ("Сколько времени на партию?", "мин"),
        ("Какие вопросы к технологу?", "A4-"),
        ("Что значит правило U03?", "U03:"),
        ("Какой сегодня курс доллара?", "Я отвечаю только по данным этого прогона"),
        ("как примерно должен выглядить файл с Переходы", "transition_id, operation_id"),
        ("Какие столбцы в CSV требований?", "requirement_id"),
        ("Какие файлы нужны для своего комплекта?", "3D-модель STEP"),
        ("Как должен выглядеть файл модели?", "STEP (.step или .stp)"),
    ],
)
def test_offline_answers_from_data(run, db, question, expect):
    """Офлайн-ответ по шаблону: текст из строк запросов, запросы показаны."""
    reply = offline.answer(run, db, question)
    assert expect in reply.text
    if "курс" not in question:
        assert reply.queries


def test_offline_export_by_words(run, db):
    """«Дай МК в PDF» — файл в out/export; формат без документа — вопрос, какой документ."""
    reply = offline.answer(run, db, "Дай МК в PDF")
    assert reply.files and reply.files[0]["name"] == "МК.pdf"
    assert (run / "out" / "export" / "МК.pdf").is_file()
    ask = offline.answer(run, db, "переведи в csv")
    assert not ask.files and "Какой документ" in ask.text


def test_formats_describe_run_inputs(run, db):
    """Таблица formats: все входные файлы, столбцы — как в файле прогона, обязательны STEP, A02 и задание."""
    rows = {r[0]: r for r in query(db, "SELECT code, required, columns, example, template FROM formats")["rows"]}
    assert set(rows) == set(INPUT_FILES)
    assert {code for code, r in rows.items() if r[1]} == {"step", "A02", "order"}
    header, table = read_table(snapshot(run, "A05_03"))
    assert rows["A05_03"][2] == ",".join(header) and table[0]["transition_id"] in rows["A05_03"][3]
    assert rows["order"][2] == "Параметр,Значение" and rows["step"][4] is None


@pytest.mark.parametrize("code", [code for code in INPUT_FILES if code != "step"])
def test_input_template_is_accepted_by_upload(run, code):
    """Шаблон входного файла — копия файла прогона; окно загрузки узнаёт его как тот же вид файла."""
    path = template(run, code)
    assert path.parent == run / "out" / "export" / "templates"
    assert classify(path.name, path.read_bytes()) == code
    if code == "order":
        assert path.read_text(encoding="utf-8-sig").startswith("Параметр,Значение")
    else:
        assert path.read_bytes() == snapshot(run, code).read_bytes()


def test_offline_format_answer_gives_template(run, db):
    """«Как выглядит файл переходов» — столбцы, строки прогона, правило U06 и шаблон.

    МК в PDF — по-прежнему документ.
    """
    reply = offline.answer(run, db, "как примерно должен выглядить файл с Переходы")
    assert "по желанию" in reply.text and "U06" in reply.text
    assert reply.files and reply.files[0]["url"].endswith(".csv") and "/out/export/templates/" in reply.files[0]["url"]
    assert offline.answer(run, db, "Дай МК в PDF").files[0]["name"] == "МК.pdf"
    assert "Режимы" in offline.answer(run, db, "дай файл с режимами для OP60").text


def test_multiline_cell_values_are_evidence(run, db):
    """Код со второй строки многострочной ячейки (пример файла) — из данных, а не выдуман."""
    tools = agent.Tools(run, db)
    text, failed = tools.run("sql", {"query": "SELECT example FROM formats WHERE code = 'A05_03'"})
    code = json.loads(text)["rows"][0][0].split("\n")[1].split(",")[0]
    assert not failed and agent.unverified(f"Пример строки: {code}", " ".join(tools.evidence)) == []


def test_unverified_finds_invented_values():
    """Числа и коды, которых нет в данных, отмечаются; маркеры списка и значения из данных — нет."""
    evidence = '{"rows": [["070", "OP60", "M02", 1330.0, 110.0]]}'
    assert agent.unverified("— 070 OP60 на M02: n 1330 об/мин, F 110 мм/мин", evidence) == []
    assert agent.unverified("OP60 на M07, n 1500 об/мин", evidence) == ["1500", "M07"]


def block(kind: str, **fields):
    """Блок ответа Anthropic: текст или вызов инструмента."""
    return SimpleNamespace(type=kind, **fields)


class FakeClient:
    """Подмена Anthropic: отдаёт заготовленные ответы по очереди и запоминает запросы."""

    def __init__(self, replies):
        """Очередь заготовленных ответов и журнал запросов."""
        self.replies = list(replies)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **request):
        """Подмена messages.create: запоминает запрос, отдаёт следующий ответ."""
        self.calls.append(request)
        return self.replies.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def scripted(monkeypatch, replies) -> FakeClient:
    """Подставляет FakeClient и тестовый ключ вместо настоящего Anthropic."""
    client = FakeClient(replies)
    monkeypatch.setattr(agent, "Anthropic", lambda **kwargs: client)
    monkeypatch.setattr(agent, "settings", lambda: ("test-key", "claude-opus-5-5"))
    return client


def sql_call(sql: str):
    """Ответ модели с вызовом инструмента sql."""
    return SimpleNamespace(
        stop_reason="tool_use", content=[block("tool_use", id="t1", name="sql", input={"query": sql})]
    )


def final(text: str):
    """Итоговый текстовый ответ модели."""
    return SimpleNamespace(stop_reason="end_turn", content=[block("text", text=text)])


def test_grounded_answer_passes(monkeypatch, run):
    """Ответ из данных запроса проходит проверку; запрос и инструменты переданы модели."""
    sql = "SELECT seq, machine_id FROM operations WHERE op_code = 'OP60'"
    seq, machine = query(build(run), sql)["rows"][0]
    client = scripted(monkeypatch, [sql_call(sql), final(f"OP60 (позиция {seq}) стоит на {machine}.")])
    reply = agent.answer(run, [{"role": "user", "content": "Где OP60?"}])
    assert reply["mode"] == "llm" and not reply["blocked"] and machine in reply["answer"]
    assert reply["queries"][0]["sql"] == sql
    assert {tool["name"] for tool in client.calls[0]["tools"]} == {"sql", "export_document", "input_template"}


def test_invented_value_is_blocked(monkeypatch, run):
    """Выдуманное число: одна попытка переписать, затем ответ блокируется и не показывается."""
    sql = "SELECT machine_id FROM operations WHERE op_code = 'OP60'"
    client = scripted(
        monkeypatch, [sql_call(sql), final("Стойкость T05 — 480 мин."), final("Стойкость T05 — 480 мин.")]
    )
    reply = agent.answer(run, [{"role": "user", "content": "Какая стойкость T05?"}])
    assert reply["blocked"] and "480" in reply["unverified"] and "480" not in reply["answer"]
    notes = [
        m["content"] for m in client.calls[-1]["messages"] if m["role"] == "user" and isinstance(m["content"], str)
    ]
    assert any("значения, которых нет" in note for note in notes)


def test_rewrite_after_check_passes(monkeypatch, run):
    """После замечания проверки модель убрала выдуманное — ответ показывается."""
    sql = "SELECT machine_id FROM operations WHERE op_code = 'OP60'"
    scripted(
        monkeypatch, [sql_call(sql), final("Стойкость T05 — 480 мин."), final("В данных прогона стойкости T05 нет.")]
    )
    reply = agent.answer(run, [{"role": "user", "content": "Какая стойкость T05?"}])
    assert not reply["blocked"] and "нет" in reply["answer"]


def test_template_tool_gives_file(monkeypatch, run):
    """Инструмент input_template: шаблон приходит ссылкой, коды файлов не считаются выдуманными."""
    call = SimpleNamespace(
        stop_reason="tool_use", content=[block("tool_use", id="t1", name="input_template", input={"code": "A05_03"})]
    )
    scripted(monkeypatch, [call, final("Шаблон A05_03 — файл ниже: поправьте и загрузите кнопкой «+».")])
    reply = agent.answer(run, [{"role": "user", "content": "Дай шаблон переходов"}])
    assert not reply["blocked"] and reply["files"][0]["name"] == "A05_03_Переходы.csv"


def test_blocked_llm_answer_falls_back_to_offline(monkeypatch, run):
    """Ответ модели не подтвердился, но вопрос из частых — показывается шаблонный ответ по данным, а не блокировка."""
    sql = "SELECT code FROM formats"
    scripted(monkeypatch, [sql_call(sql), final("В файле 12 столбцов."), final("В файле 12 столбцов.")])
    reply = agent.answer(run, [{"role": "user", "content": "как выглядит файл с переходами"}])
    assert not reply["blocked"] and reply["mode"] == "offline" and "transition_id" in reply["answer"]
    assert "12" not in reply["answer"] and reply["files"]


def test_without_key_answers_offline(monkeypatch, run):
    """Без ключа (или CNCPLAN_ASSISTANT=offline) — шаблонный ответ, сеть не нужна."""
    monkeypatch.setenv("CNCPLAN_ASSISTANT", "offline")
    reply = agent.answer(run, [{"role": "user", "content": "Сколько времени на партию?"}])
    assert reply["mode"] == "offline" and "мин" in reply["answer"]


def test_assistant_api(monkeypatch, run):
    """POST /api/assistant: ответ по прогону; неверное тело — 400."""
    monkeypatch.setenv("CNCPLAN_ASSISTANT", "offline")
    server = tw.serve(run.parent, DATA)
    try:
        status, _, body = tw.request(
            server,
            "POST",
            "/api/assistant",
            {
                "run": run.name,
                "messages": [{"role": "user", "content": "Дай МК в Markdown"}],
            },
        )
        reply = json.loads(body)
        assert status == 200 and reply["files"][0]["name"] == "МК.md"
        status, headers, _ = tw.request(server, "GET", reply["files"][0]["url"])
        assert status == 200 and "attachment" in headers["Content-Disposition"]
        status, _, _ = tw.request(server, "POST", "/api/assistant", {"run": run.name, "messages": "что?"})
        assert status == 400
    finally:
        server.shutdown()
        server.server_close()


def test_blocked_run_has_no_batch_time(run):
    """SYNTHETIC: без M01 и M02 часть операций заблокирована — время партии не определено, а не сумма назначенных."""
    blocked = Path(
        tw.cli(
            "rerun",
            "--base",
            run,
            "--set",
            "A05_01.M01.available=no",
            "--set",
            "A05_01.M02.available=no",
            "--llm",
            "none",
        )["run_dir"]
    )
    db = build(blocked)
    total, assigned = query(db, "SELECT total_minutes, assigned_minutes FROM run")["rows"][0]
    assert total is None and assigned > 0
    reply = offline.answer(blocked, db, "Сколько времени на партию?")
    assert "не определено" in reply.text and "это не время партии" in reply.text
    full = query(build(run), "SELECT total_minutes, assigned_minutes FROM run")["rows"][0]
    assert full[0] == full[1] and full[0] > 0


def test_kit_in_other_formats(run):
    """Комплект ТД одним файлом в выбранном формате: PDF, Markdown, CSV; неизвестный формат — 404."""
    from urllib.parse import quote

    server = tw.serve(run.parent, DATA)
    try:
        base = f"/runs/{run.name}/out/{quote('Комплект_ТД')}"
        status, headers, body = tw.request(server, "GET", base + ".pdf")
        assert status == 200 and body.startswith(b"%PDF") and "attachment" in headers["Content-Disposition"]
        status, _, body = tw.request(server, "GET", base + ".md")
        assert status == 200 and "МК" in body.decode("utf-8")
        status, _, body = tw.request(server, "GET", base + ".csv")
        assert status == 200 and body.decode("utf-8-sig").count("\n") > 10
        assert tw.request(server, "GET", base + ".exe")[0] == 404
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "question, expect",
    [
        ("Куда нажать, чтобы загрузить несколько деталей сразу?", "архив .zip"),
        ("Как переключиться на другую деталь?", "вкладка «Детали»"),
        ("Где убрать станок и пересчитать?", "«Условия пересчёта»"),
        ("Где посмотреть, что изменилось после пересчёта?", "«Что изменилось»"),
        ("Как открыть карты?", "ветка «Документы»"),
        ("Где видно, откуда взято число?", "«Источники»"),
        ("С чего начать?", "«Рассчитать»"),
        ("Что тут вообще в окне?", "Окно из четырёх частей"),
    ],
)
def test_offline_explains_window(run, db, question, expect):
    """Вопрос об окне: готовый текст справки с надписями в «ёлочках», без запросов к данным."""
    reply = offline.answer(run, db, question)
    assert expect in reply.text and not reply.queries


def test_window_guide_does_not_take_data_questions():
    """Вопросы о результате расчёта и о файлах справкой по окну не перехватываются."""
    for question in (
        "Почему OP60 на этом станке?",
        "Какие режимы на ОК-070?",
        "Что заблокировано и что уточнить?",
        "Какой риск отказа у станков?",
        "Сколько времени на партию?",
        "Дай МК в PDF",
    ):
        assert interface.guide(question) is None
    # Каждая надпись из ответов есть в перечне мест окна: интерфейс ставит значки по этому перечню
    names = {name for name, _ in interface.PLACES}
    inner = {
        "Условия пересчёта",
        "Что изменилось",
        "История прогонов",
        "Пересчитать",
        "Источники",
        "Документы",
        "Вибрации шпинделя",
        "Открыть карту",
        "Дай МК в PDF",
    }
    quoted = set(re.findall(r"«([^»]+)»", interface.OVERVIEW + " ".join(text for _, text in interface.HOWTO)))
    assert quoted <= names | inner
    assert all(f"«{name}»" in agent.SYSTEM for name in names)


def test_assistant_without_run_explains_window(run):
    """POST /api/assistant с пустым run: расчёта нет — подсказка по окну; о данных — что сначала нужен расчёт."""
    server = tw.serve(run.parent, DATA)

    def ask(text: str) -> dict:
        """Один вопрос ассистенту без выбранного расчёта."""
        return json.loads(
            tw.request(server, "POST", "/api/assistant", {"run": "", "messages": [{"role": "user", "content": text}]})[
                2
            ]
        )

    try:
        assert "архив .zip" in ask("Как загрузить заказ из нескольких деталей?")["answer"]
        reply = ask("Какие режимы на ОК-070?")
        assert "«Рассчитать»" in reply["answer"] and reply["queries"] == []
    finally:
        server.shutdown()
        server.server_close()
