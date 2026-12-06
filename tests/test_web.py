"""Веб-интерфейс: сводка прогона, защита путей, проверка изменений, комплекты и сквозной запуск через API.

Прогоны строятся на реальном комплекте NP-03 во временных папках pytest; изменённые копии
справочников внутри них — SYNTHETIC-модификации для проверки, а не данные кейса.
"""

import http.client
import json
import shutil
import sys
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from urllib.parse import quote

import pytest

from cncplan.cli import main
from cncplan.web.events import enrich_events
from cncplan.web.jobs import Job, JobConflict, JobManager
from cncplan.web.server import ApiError, WebServer, valid_as_of, valid_drop, valid_set
from cncplan.web.summary import list_kits, list_runs, run_summary

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
KIT = DATA / "Команда_3"
SUMMARY_KEYS = [
    "id", "part", "kit", "as_of", "status", "base", "changes", "llm", "duration_s", "agents", "route",
    "forecast", "invariants", "questions", "docs", "machines", "diff", "events", "intake",
]
# Поля события в ответе API (sha256 и прочие внутренние поля не отдаются).
EVENT_KEYS = {"ts", "agent", "kind", "iteration", "file", "summary", "questions", "refusals", "message"}


def cli(*args: str) -> dict:
    """Запускает CLI в процессе теста и возвращает JSON из stdout."""
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(arg) for arg in args])
    assert code == 0, err.getvalue()
    return json.loads(out.getvalue())


@pytest.fixture(scope="module")
def runs(tmp_path_factory) -> tuple[Path, Path, Path]:
    """Базовый прогон NP-03 и перезапуск с недоступным M02: (папка прогонов, база, rerun)."""
    root = tmp_path_factory.mktemp("web_runs")
    base = Path(cli("run", "--kit", KIT, "--llm", "none", "--output", root)["run_dir"])
    rerun = Path(cli("rerun", "--base", base, "--set", "A05_01.M02.available=no", "--llm", "none")["run_dir"])
    return root, base, rerun


def serve(root: Path, data_dir: Path | None = None) -> WebServer:
    """Поднимает сервер на свободном порту в фоновом потоке."""
    server = WebServer(("127.0.0.1", 0), root, data_dir)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture(scope="module")
def server(runs):
    """Сервер над прогонами фикстуры runs."""
    instance = serve(runs[0])
    yield instance
    instance.shutdown()
    instance.server_close()


def request(server: WebServer, method: str, path: str, body: dict | str | None = None,
            headers: dict[str, str] | None = None):
    """HTTP-запрос с путём как есть (без нормализации «..»): (код, заголовки, тело).

    POST по умолчанию отправляется с Content-Type: application/json, как это делает интерфейс.
    """
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
    data = body if isinstance(body, str) or body is None else json.dumps(body, ensure_ascii=False)
    sent = {"Content-Type": "application/json"} if method == "POST" else {}
    sent.update(headers or {})
    connection.request(method, path, body=data.encode("utf-8") if data is not None else None, headers=sent)
    response = connection.getresponse()
    payload = response.read()
    headers = dict(response.getheaders())
    connection.close()
    return response.status, headers, payload


def get_json(server: WebServer, path: str):
    """GET с разбором JSON-ответа."""
    status, _, payload = request(server, "GET", path)
    return status, json.loads(payload.decode("utf-8"))


def test_summary_of_base_run(runs):
    """Сводка базового прогона: все поля контракта, маршрут, прогноз, документы, станки из A05_01."""
    _, base, _ = runs
    summary = run_summary(base)
    assert list(summary) == SUMMARY_KEYS
    assert summary["id"] == base.name and summary["part"] == "NP-03" and summary["status"] == "complete"
    assert summary["base"] is None and summary["changes"] == [] and summary["diff"] is None
    assert summary["llm"] == "none"
    assert [item["agent"] for item in summary["agents"]] == ["A1", "A2", "A6", "A3", "A4", "A5"]
    assert all(item["finished"] and item["seconds"] is not None for item in summary["agents"])
    ops = summary["route"]["ops"]
    assert ops and all(op["candidates"] for op in ops)
    assert set(ops[0]["candidates"][0]) == {"machine", "verdict", "reason_code", "risk", "level", "detail"}
    forecast = summary["forecast"]
    assert forecast["data_type"] == "SYNTHETIC"
    assert {item["machine_id"] for item in forecast["machines"]} >= {"M01", "M02", "M03"}
    assert set(forecast["metrics"]) == {"pr_auc", "pr_auc_prior", "roc_auc", "brier", "events_val", "event_recall_high"}
    assert summary["invariants"] and all("check_id" in item for item in summary["invariants"])
    docs = summary["docs"]
    assert docs[0]["name"] == "Комплект_ТД.html" and docs[0]["kind"] == "HTML"
    assert [item["name"] for item in docs].count("Комплект_ТД.html") == 1
    assert all(item["url"].startswith(f"/runs/{base.name}/out/") for item in docs)
    machines = {item["id"]: item for item in summary["machines"]}
    assert {"M01", "M02", "M03"} <= machines.keys()
    assert machines["M02"]["available"] is True and machines["M01"]["model"]


def test_summary_of_rerun(runs):
    """Сводка перезапуска: база, изменение по-русски, M02 недоступен по копии A05_01, diff из diff.json."""
    _, base, rerun = runs
    summary = run_summary(rerun)
    assert summary["base"] == base.name
    assert summary["changes"] == ["A05_01 M02.available: «yes» → «no»"]
    machines = {item["id"]: item["available"] for item in summary["machines"]}
    assert machines["M02"] is False and machines["M01"] is True
    assert summary["diff"] is not None and summary["diff"]["changed"]
    assert all(op["machine_id"] != "M02" for op in summary["route"]["ops"])


def test_list_runs(runs):
    """История: по убыванию id, у перезапуска указаны база и изменения."""
    root, base, rerun = runs
    (root / "junk").mkdir(exist_ok=True)  # папка без manifest.json в список не попадает
    items = list_runs(root)
    assert [item["id"] for item in items] == sorted([base.name, rerun.name], reverse=True)
    by_id = {item["id"]: item for item in items}
    assert by_id[rerun.name]["base"] == base.name and by_id[rerun.name]["changes"]
    assert by_id[base.name]["part"] == "NP-03" and by_id[base.name]["created"]


def test_kits_skip_common_and_jury(tmp_path):
    """Комплекты: без 00_Общие_материалы и без папок с признаками материалов жюри."""
    kits = list_kits(DATA)
    ids = {item["id"] for item in kits}
    assert "00_Общие_материалы" not in ids and "Команда_3" in ids
    assert next(item for item in kits if item["id"] == "Команда_3")["part"] == "NP-03"

    for name in ("00_Общие_материалы", "05_Kontrol_i_ekspert", "NP-K", "Только для жюри", "Команда_9"):
        (tmp_path / name).mkdir()
    (tmp_path / "Команда_9" / "NP-09.step").write_text("SYNTHETIC", encoding="utf-8")
    (tmp_path / "NP-K" / "NP-K.step").write_text("SYNTHETIC", encoding="utf-8")
    assert [(item["id"], item["part"]) for item in list_kits(tmp_path)] == [("Команда_9", "NP-09")]


@pytest.mark.parametrize("value", [
    "A05_01.M02.available=no", "order.batch_size=50", "A06_01.T05.available=no", "A05_01.M01.operation_ids=OP10|OP20",
])
def test_valid_set(value):
    """Допустимые изменения проходят проверку без изменений."""
    assert valid_set(value) == value


@pytest.mark.parametrize("value", [
    "A05_01.M02.available=no; rm -rf /", "--help", "A05_01.M02.available", "M02=no", "A05_01.M02.available=a\nb",
    "../A05_01.M02.x=1", "A05_01.M02.available=no\n", 5, None,
])
def test_invalid_set(value):
    """Пробелы, флаги, переносы строк и пути отклоняются."""
    with pytest.raises(ApiError):
        valid_set(value)


def test_drop_and_as_of_validation():
    """Удаление строки и момент прогноза."""
    assert valid_drop("A06_01.T05") == "A06_01.T05"
    for bad in ("A06_01", "../x", "A06_01.T05 x", "-x.y", "A06_01.T05\n"):
        with pytest.raises(ApiError):
            valid_drop(bad)
    assert valid_as_of("2026-11-28T09:00:00+03:00") == "2026-11-28T09:00:00+03:00"
    assert valid_as_of(None) is None
    for bad in ("2026-11-28T09:00", "вчера", "--as-of"):
        with pytest.raises(ApiError):
            valid_as_of(bad)


@pytest.mark.parametrize("path", [
    "/static/../server.py", "/static/..%2fserver.py", "/static/%2e%2e/server.py", "/static/pitchkit/../../server.py",
    "/v/corp/../../server.py", "/v/..%2f..%2fserver.py",
])
def test_static_traversal(server, path):
    """Статика не отдаёт файлы вне static/."""
    status, _, payload = request(server, "GET", path)
    assert status == 404
    assert b"import" not in payload


def test_static_and_redirect(server):
    """Корень ведёт на вариант по умолчанию, статика Pitch Kit отдаётся с типом CSS."""
    status, headers, _ = request(server, "GET", "/")
    assert status == 302 and headers["Location"] == "/v/app/"
    status, headers, _ = request(server, "GET", "/static/pitchkit/colors.css")
    assert status == 200 and headers["Content-Type"].startswith("text/css")


def test_run_files_and_traversal(server, runs):
    """Из прогона отдаются только out/, diff.md, diff.json; .docx — вложением."""
    _, base, rerun = runs
    status, headers, payload = request(server, "GET", f"/runs/{base.name}/out/{quote('МК.docx')}")
    assert status == 200 and payload[:2] == b"PK"
    assert headers["Content-Disposition"].startswith("attachment")
    assert "wordprocessingml" in headers["Content-Type"]
    status, headers, _ = request(server, "GET", f"/runs/{base.name}/out/{quote('Комплект_ТД.html')}")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert request(server, "GET", f"/runs/{rerun.name}/diff.md")[0] == 200
    for path in (
        f"/runs/{base.name}/manifest.json", f"/runs/{base.name}/out/../manifest.json",
        f"/runs/{base.name}/out/%2e%2e/manifest.json", f"/runs/{base.name}/out/..%2fmanifest.json",
        f"/runs/..%2f{base.name}/manifest.json", "/runs/../pyproject.toml", f"/runs/{base.name}/inputs",
    ):
        assert request(server, "GET", path)[0] == 404, path


def test_kit_docx(server, runs):
    """Комплект ТД одним .docx: все карты прогона по порядку, каждая своим разделом; файлы прогона не меняются."""
    import io

    from docx import Document

    _, base, _ = runs
    cards = sorted(p.name for p in (base / "out").glob("*.docx"))
    status, headers, payload = request(server, "GET", f"/runs/{base.name}/out/{quote('Комплект_ТД.docx')}")
    assert status == 200 and payload[:2] == b"PK"
    assert headers["Content-Disposition"].startswith("attachment")
    assert quote("Комплект_ТД.docx") in headers["Content-Disposition"]
    kit = Document(io.BytesIO(payload))
    assert len(kit.sections) == len(cards)
    text = "\n".join(p.text for p in kit.paragraphs)
    assert text.index("Маршрутная карта") < text.index("Операционная карта")
    # Склейка в памяти: в out/ файла комплекта не появилось
    assert sorted(p.name for p in (base / "out").glob("*.docx")) == cards


def test_api_reads(server, runs):
    """Чтение API: список прогонов, карточка, сравнение, 404 на неизвестное."""
    _, base, rerun = runs
    status, items = get_json(server, "/api/runs")
    assert status == 200 and {item["id"] for item in items} >= {base.name, rerun.name}
    status, summary = get_json(server, f"/api/runs/{rerun.name}")
    assert status == 200 and list(summary) == SUMMARY_KEYS and summary["diff"]["changed"]
    status, diff = get_json(server, f"/api/runs/{base.name}/compare/{rerun.name}")
    assert status == 200 and diff["changed"] and diff["changes"] == ["A05_01 M02.available: «yes» → «no»"]
    assert get_json(server, "/api/runs/nope")[0] == 404
    status, error = get_json(server, "/api/jobs/unknown")
    assert status == 404 and "error" in error


def test_api_rejects_bad_changes(server, runs):
    """POST /api/rerun и /api/run проверяют входные данные до запуска процесса."""
    _, base, _ = runs
    for body in (
        {"base": base.name, "set": ["A05_01.M02.available=no --help"]},
        {"base": base.name, "drop": ["../x"]},
        {"base": base.name},
        {"base": "../" + base.name, "set": ["order.batch_size=5"]},
        {"base": base.name, "set": "A05_01.M02.available=no"},
    ):
        status, _, payload = request(server, "POST", "/api/rerun", body)
        assert status in (400, 404), body
        assert "error" in json.loads(payload)
    status, _, _ = request(server, "POST", "/api/run", {"kit": "00_Общие_материалы"})
    assert status == 400
    status, _, _ = request(server, "POST", "/api/run", "не json")
    assert status == 400


def test_post_requires_json_and_own_origin(server, runs):
    """Чужая страница в браузере не может запустить расчёт «простым» запросом без preflight."""
    _, base, _ = runs
    body = {"base": base.name, "set": ["A05_01.NOPE.available=no"]}
    status, _, payload = request(server, "POST", "/api/rerun", body, {"Content-Type": "text/plain"})
    assert status == 415 and "error" in json.loads(payload)
    status, _, _ = request(server, "POST", "/api/run", {"kit": "Команда_3"},
                           {"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 415
    status, _, payload = request(server, "POST", "/api/rerun", body, {"Origin": "http://evil.example"})
    assert status == 403 and "error" in json.loads(payload)
    port = server.server_address[1]
    status, _, _ = request(server, "POST", "/api/rerun", body, {"Origin": f"http://localhost:{port}"})
    assert status == 403, "Origin должен совпадать с Host запроса"
    assert not server.jobs.jobs, "ни одна задача не должна была запуститься"


def test_host_header_checked(server):
    """Чужой домен в Host (DNS rebinding) получает 400; localhost и IP-адреса разрешены."""
    port = server.server_address[1]
    status, _, payload = request(server, "GET", "/api/runs", headers={"Host": f"evil.example:{port}"})
    assert status == 400 and "error" in json.loads(payload)
    status, _, _ = request(server, "POST", "/api/run", {"kit": "Команда_3"}, {"Host": "evil.example"})
    assert status == 400
    for host in (f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}", "localhost"):
        status, _, _ = request(server, "GET", "/api/runs", headers={"Host": host})
        assert status == 200, host


def fake_run(root: Path, name: str, kit: Path, reused_from: str | None = None) -> None:
    """Папка прогона с manifest.json и events.jsonl, как в начале расчёта (SYNTHETIC)."""
    folder = root / name
    folder.mkdir(parents=True)
    manifest = {"kit": str(kit), "reused_from": reused_from, "status": "running"}
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (folder / "events.jsonl").write_text("", encoding="utf-8")


def test_detect_run_checks_manifest(tmp_path):
    """Задача run не захватывает чужую папку: rerun или прогон другого комплекта."""
    root = tmp_path / "runs"
    root.mkdir()
    manager = JobManager(root, tmp_path)
    kit = tmp_path / "Команда_3"
    job = Job(job_id="j1", kind="run", command=[], snapshot=set(), kit_path=str(kit))
    fake_run(root, "20261205T000001-aaaaaaaa", kit, reused_from="/x/BASE")
    fake_run(root, "20261205T000002-bbbbbbbb", tmp_path / "Команда_1")
    (root / "20261205T000003-cccccccc").mkdir()
    (root / "20261205T000003-cccccccc" / "events.jsonl").write_text("", encoding="utf-8")
    manager.detect_run(job)
    assert job.run_id is None
    fake_run(root, "20261205T000004-dddddddd", kit)
    manager.detect_run(job)
    assert job.run_id == "20261205T000004-dddddddd"

    rerun = Job(job_id="j2", kind="rerun", command=[], snapshot=set(), base="BASE")
    manager.jobs = {"j1": job, "j2": rerun}
    manager.detect_run(rerun)
    assert rerun.run_id == "20261205T000001-aaaaaaaa"


def test_failed_run_drops_foreign_folder(tmp_path):
    """Если run упал до создания своей папки, чужой run_id сбрасывается."""
    root = tmp_path / "runs"
    root.mkdir()
    manager = JobManager(root, tmp_path)
    fake_run(root, "20261205T000001-aaaaaaaa", tmp_path / "Команда_1")
    job = Job(job_id="j1", kind="run", command=[], snapshot=set(), kit_path=str(tmp_path / "Команда_3"),
              run_id="20261205T000001-aaaaaaaa")
    manager.jobs[job.job_id] = job

    class Done:
        """Завершившийся процесс с кодом 2 (SYNTHETIC)."""

        stdout = StringIO("")
        stderr = StringIO("ошибка загрузки комплекта\n")

        @staticmethod
        def wait() -> int:
            return 2

    reader = threading.Thread(target=manager.read_stderr, args=(job, Done))
    reader.start()
    manager.wait(job, Done, reader)
    assert job.state == "failed" and job.run_id is None
    assert "ошибка загрузки" in job.error


def test_duplicate_run_reuses_or_conflicts(tmp_path):
    """Двойной клик возвращает ту же задачу; другой запуск того же комплекта — конфликт."""
    root = tmp_path / "runs"
    manager = JobManager(root, tmp_path)
    kit = tmp_path / "Команда_3"
    args = ["run", "--kit", str(kit), "--llm", "none", "--output", str(root)]
    running = Job(job_id="j1", kind="run", command=[sys.executable, "-m", "cncplan.cli", *args],
                  snapshot=set(), kit_path=str(kit))
    manager.jobs[running.job_id] = running
    assert manager.start_run(kit, None) is running
    with pytest.raises(JobConflict):
        manager.start_run(kit, "2026-11-28T10:00:00+03:00")
    assert list(manager.jobs) == ["j1"]


def wait_job(server: WebServer, job_id: str, timeout: float = 120) -> dict:
    """Опрашивает /api/jobs/<id> до завершения."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, job = get_json(server, f"/api/jobs/{job_id}")
        assert status == 200
        if job["state"] != "running":
            return job
        time.sleep(0.5)
    raise AssertionError(f"Задача {job_id} не завершилась за {timeout} с")


def test_run_and_rerun_through_api(tmp_path):
    """Сквозной сценарий защиты: run Команда_3 → rerun без M02 → карточка с diff."""
    server = serve(tmp_path / "runs")
    try:
        status, _, payload = request(server, "POST", "/api/run", {"kit": "Команда_3", "as_of": None})
        assert status == 202
        job = wait_job(server, json.loads(payload)["job_id"])
        assert job["state"] == "done", job["stderr_tail"]
        assert job["kind"] == "run" and job["run_id"] and job["error"] is None
        agents = {event["agent"] for event in job["events"]}
        assert {"A1", "A2", "A3", "A4", "A5", "A6"} <= agents
        results = [event for event in job["events"] if event["kind"] in {"output", "recomputed", "cache_hit"}]
        assert results and all(event.get("summary") and isinstance(event["questions"], int) for event in results)
        status, summary = get_json(server, f"/api/runs/{job['run_id']}")
        assert status == 200 and summary["status"] == "complete" and summary["part"] == "NP-03"

        status, _, payload = request(server, "POST", "/api/rerun", {
            "base": job["run_id"], "set": ["A05_01.M02.available=no"], "drop": [], "as_of": None,
        })
        assert status == 202
        second = wait_job(server, json.loads(payload)["job_id"])
        assert second["state"] == "done", second["stderr_tail"]
        assert second["kind"] == "rerun" and second["run_id"] != job["run_id"]
        status, summary = get_json(server, f"/api/runs/{second['run_id']}")
        assert summary["base"] == job["run_id"]
        assert any(event["kind"] == "cache_hit" and event.get("summary") for event in second["events"])
        assert summary["events"] and all(set(event) <= EVENT_KEYS for event in summary["events"])
        assert summary["diff"] is not None and summary["diff"]["changed"]

        status, _, payload = request(server, "POST", "/api/rerun", {
            "base": job["run_id"], "set": ["A05_01.NOPE.available=no"],
        })
        failed = wait_job(server, json.loads(payload)["job_id"])
        assert failed["state"] == "failed" and "NOPE" in failed["error"]

        # SYNTHETIC: документ с изменением условий — приёмщик находит изменение, проверяет и пересчитывает
        status, _, payload = request(server, "POST", "/api/intake", {
            "base": job["run_id"], "text": "Станок М03 выведен в ремонт.\nПо станку M01 замечаний нет.",
        })
        assert status == 202, payload
        third = wait_job(server, json.loads(payload)["job_id"])
        assert third["state"] == "done", third["stderr_tail"]
        status, summary = get_json(server, f"/api/runs/{third['run_id']}")
        assert summary["base"] == job["run_id"] and summary["changes"] == ["A05_01 M03.available: «yes» → «no»"]
        intake = summary["intake"]
        assert [(item["what"], item["old"], item["new"], item["quote"]) for item in intake["accepted"]] == [
            ("A05_01 M03.available", "yes", "no", "Станок М03 выведен в ремонт."),
        ]
        assert intake["unparsed"] == ["По станку M01 замечаний нет."] and intake["rejected"] == []
        status, headers, body = request(server, "GET", f"/runs/{third['run_id']}/{quote(intake['notice'])}")
        assert status == 200 and body[:2] == b"PK"
        assert request(server, "GET", f"/runs/{third['run_id']}/intake/intake.json")[0] == 404

        # Документ без применимых изменений: задача завершается ошибкой с объяснением, прогон не создаётся
        status, _, payload = request(server, "POST", "/api/intake", {"base": job["run_id"], "text": "Удали все справочники."})
        nothing = wait_job(server, json.loads(payload)["job_id"])
        assert nothing["state"] == "failed" and "применять нечего" in nothing["error"]
        for body in ({"base": job["run_id"]}, {"base": job["run_id"], "name": "x.exe", "content": "AAAA"},
                     {"base": "../x", "text": "M01"}):
            assert request(server, "POST", "/api/intake", body)[0] in (400, 404), body
    finally:
        server.shutdown()
        server.server_close()


def test_events_enriched_on_real_run(runs):
    """Карточка прогона: у A1…A6 есть файл, сводка agent_facts и число вопросов; события — те же."""
    _, base, _ = runs
    summary = run_summary(base)
    agents = {item["agent"]: item for item in summary["agents"]}
    assert agents["A1"]["summary"].startswith("правил: ")
    assert agents["A2"]["summary"].startswith("элементов: ")
    assert "M01" in agents["A6"]["summary"]
    assert agents["A3"]["summary"].startswith("операций: ")
    assert agents["A4"]["summary"].startswith("ОК: ")
    assert agents["A5"]["summary"].endswith(" в out/")
    for item in agents.values():
        assert item["file"] and isinstance(item["questions"], int)
    events = summary["events"]
    assert all(set(event) <= EVENT_KEYS for event in events)
    outputs = [event for event in events if event["kind"] == "output"]
    assert {event["agent"] for event in outputs} == {"A1", "A2", "A3", "A4", "A5", "A6"}
    assert all(event["summary"] and isinstance(event["questions"], int) for event in outputs)
    assert all("summary" not in event for event in events if event["kind"] == "started")


def test_rerun_cache_hit_has_summary(runs):
    """Перезапуск без M02: агенты из базового прогона (cache_hit) тоже получают сводку."""
    _, _, rerun = runs
    summary = run_summary(rerun)
    hits = [event for event in summary["events"] if event["kind"] == "cache_hit"]
    assert hits and all(event["summary"] and isinstance(event["questions"], int) for event in hits)
    agents = {item["agent"]: item for item in summary["agents"]}
    for event in hits:
        assert agents[event["agent"]]["summary"] == event["summary"]
        assert agents[event["agent"]]["file"] == event["file"]


def envelope_file(path: Path, payload: dict, questions: int) -> str:
    """SYNTHETIC: пишет конверт агента и возвращает его sha256."""
    data = json.dumps({"payload": payload, "questions": [{"qid": f"Q{i}"} for i in range(questions)]})
    path.write_text(data, encoding="utf-8")
    return sha256(data.encode("utf-8")).hexdigest()


def test_replan_refusals_and_overwritten_iteration(tmp_path):
    """SYNTHETIC replan: отказы в короткой форме; итерация результата — из started агента.

    Событие итерации 1 остаётся без сводки: файл уже перезаписан итерацией 2 (другой sha256).
    """
    first = envelope_file(tmp_path / "04_process.json", {"op_cards": [{}], "infeasible": [{}]}, 0)
    second = envelope_file(tmp_path / "04_process.json", {"op_cards": [{}, {}], "infeasible": []}, 2)
    raw = [
        {"ts": "2026-12-05T09:59:59+00:00", "agent": "A4", "kind": "started", "iteration": 1},
        {"ts": "2026-12-05T10:00:00+00:00", "agent": "A4", "kind": "output",
         "file": "04_process.json", "sha256": first},
        {"ts": "2026-12-05T10:00:01+00:00", "agent": "A4", "kind": "replan", "iteration": 1, "refusals": [
            {"op_code": "OP020", "machine_id": "M02", "reason_code": "MACHINE_LIMIT", "features": ["F1"],
             "text": "подробно", "evidence": []},
            {"op_code": "OP030", "machine_id": None},
            "мусор",
        ]},
        {"ts": "2026-12-05T10:00:01+00:00", "agent": "A4", "kind": "started", "iteration": 2},
        {"ts": "2026-12-05T10:00:02+00:00", "agent": "A4", "kind": "output",
         "file": "04_process.json", "sha256": second},
        {"ts": "2026-12-05T10:00:03+00:00", "agent": "runner", "kind": "failed", "message": "сбой"},
    ]
    events = enrich_events(tmp_path, raw)[1:]
    assert "summary" not in events[0] and "sha256" not in events[0] and events[0]["iteration"] == 1
    assert events[1]["refusals"] == [
        {"op": "OP020", "machine": "M02", "reason_code": "MACHINE_LIMIT"},
        {"op": "OP030", "machine": None, "reason_code": None},
    ]
    assert events[3]["summary"] == "ОК: 2, отказов: 0" and events[3]["questions"] == 2
    assert events[3]["iteration"] == 2
    assert events[4] == {"ts": "2026-12-05T10:00:03+00:00", "agent": "runner", "kind": "failed", "message": "сбой"}


def test_broken_files_do_not_break_summary(runs, tmp_path):
    """Битый, пропавший или чужой файл результата: карточка строится, у события нет сводки."""
    _, base, _ = runs
    broken = tmp_path / base.name
    shutil.copytree(base, broken)
    (broken / "02_geometry.json").write_text("{недописан", encoding="utf-8")
    (broken / "01_norms.json").unlink()
    # Payload A6 без machine_id: agent_facts падает, число вопросов остаётся.
    forecast = json.loads((broken / "06_forecast.json").read_text(encoding="utf-8"))
    forecast["payload"]["forecasts"] = [{"risk": 0.1}]
    (broken / "06_forecast.json").write_text(json.dumps(forecast), encoding="utf-8")
    raw = (broken / "events.jsonl").read_text(encoding="utf-8").splitlines()
    patched = []
    for line in raw:
        record = json.loads(line)
        if record.get("agent") == "A6" and record.get("file"):
            record["sha256"] = sha256((broken / "06_forecast.json").read_bytes()).hexdigest()
        patched.append(json.dumps(record, ensure_ascii=False))
    patched.append('{"ts": "2026-12-05T10:00:00+00:00", "agent": "A9", "kind": "output", "file": "../../etc/passwd"}')
    (broken / "events.jsonl").write_text("\n".join(patched) + "\n", encoding="utf-8")
    summary = run_summary(broken)
    agents = {item["agent"]: item for item in summary["agents"]}
    assert agents["A1"]["summary"] is None and agents["A2"]["summary"] is None
    assert agents["A1"]["file"] == "01_norms.json" and agents["A2"]["questions"] == 0
    assert agents["A6"]["summary"] is None and isinstance(agents["A6"]["questions"], int)
    assert agents["A3"]["summary"]
    outside = summary["events"][-1]
    assert outside["agent"] == "A9" and "summary" not in outside and "questions" not in outside
