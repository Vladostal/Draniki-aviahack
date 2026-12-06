"""Интеграционная проверка A1/A3 на комплекте участника и учебных выходах A2/A6."""

import json
import subprocess
import sys
from pathlib import Path

import httpx
from anthropic import Anthropic

from cncplan.cli import main
from cncplan.io.kit_loader import load_kit
from cncplan.llm import provider
from cncplan.orchestrator import runner

KIT = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи" / "Команда_3"


def write_report(path, report):
    """Записывает JSON-отчёт в файл и возвращает путь."""
    path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    return path


def agent_inputs(tmp_path):
    """SYNTHETIC-результаты A2 и A6 для NP-03: геометрия по A02 и прогноз с тремя уровнями риска."""
    kit = load_kit(KIT)
    features = {
        "H01": "through_hole",
        "H02": "through_hole",
        "H03": "through_hole",
        "H04": "through_hole",
        "P01": "pocket",
        "S01": "step",
    }
    geometry_path = write_report(
        tmp_path / "geometry.json",
        {
            "step_sha256": kit.files["step"].sha256,
            "units": "mm",
            "bbox": {"x": 102, "y": 72, "z": 16},
            "data_type": "SYNTHETIC",
            "features": [{"fid": part, "kind": kind, "access_dirs": ["+Z"]} for part, kind in features.items()],
            "links": [
                {
                    "fid": part,
                    "element_id": part,
                    "requirement_ids": [key for key, row in kit.requirements.items() if row["element_id"] == part],
                }
                for part in features
            ],
        },
    )
    forecast_path = write_report(
        tmp_path / "forecast.json",
        {
            "data_type": "SYNTHETIC",
            "forecasts": [
                {"machine_id": machine, "as_of": kit.order.as_of.isoformat(), "risk": risk, "level": level}
                for machine, risk, level in (("M01", 0.05, "low"), ("M02", 0.2, "medium"), ("M03", 0.8, "high"))
            ],
        },
    )
    return geometry_path, forecast_path


def cli_run(tmp_path, capsys, *options):
    """Прогон на SYNTHETIC-результатах A2/A6; без явных --agent A4/A5 отключены (только маршрут)."""
    geometry, forecast = agent_inputs(tmp_path)
    agents = [] if "--agent" in options else ["--agent", "A4=none"]
    status = main(
        [
            "run",
            "--kit",
            str(KIT),
            "--geometry",
            str(geometry),
            "--forecast",
            str(forecast),
            "--output",
            str(tmp_path / "runs"),
            *agents,
            *options,
        ]
    )
    captured = capsys.readouterr()
    assert status == 0, captured.err
    return json.loads(captured.out)


def read_json(path):
    """Читает JSON-файл прогона."""
    return json.loads(path.read_text(encoding="utf-8"))


def test_auto_prefers_claude_over_qwen():
    """auto: Claude при наличии его ключа; Qwen — без ключа Claude или явно (--llm qwen)."""
    from argparse import Namespace

    from cncplan.cli import llm_settings

    auto = provider.LLMSettings(provider="auto")
    assert auto.effective_provider("claude-key", "qwen-key") == "anthropic"
    assert auto.effective_provider("", "qwen-key") == "qwen"
    assert auto.effective_provider("", "") == "stub"
    assert provider.LLMSettings(provider="qwen").effective_provider("claude-key", "qwen-key") == "qwen"
    env = dict.fromkeys(
        (
            "CNCPLAN_LLM_PROVIDER",
            "CNCPLAN_NORMS_MODEL",
            "CNCPLAN_ROUTE_MODEL",
            "A6_LLM_MODEL",
            "QWEN_BASE_URL",
            "QWEN_MODEL",
        ),
        "",
    )
    both = llm_settings(
        Namespace(llm="auto", forecast_provider=None, forecast_model=None),
        {**env, "ANTHROPIC_API_KEY": "claude-key", "QWEN_API_KEY": "qwen-key"},
    )
    assert not both.auto_uses_qwen and both.route_model.startswith("claude")
    only_qwen = llm_settings(
        Namespace(llm="auto", forecast_provider=None, forecast_model=None),
        {**env, "ANTHROPIC_API_KEY": "", "QWEN_API_KEY": "qwen-key"},
    )
    assert only_qwen.auto_uses_qwen and only_qwen.route_model == provider.QWEN_MODEL


def test_qwen_run_and_rerun(tmp_path, capsys, monkeypatch):
    """Запрашивает Qwen по Chat Completions, записывает токены и переиспользует пояснения."""
    monkeypatch.setenv("QWEN_API_KEY", "qwen-test-key")
    monkeypatch.setenv("QWEN_BASE_URL", "https://qwen.test/v1")
    monkeypatch.setenv("QWEN_MODEL", "qwen-test-model")
    requests = []

    def respond(request):
        assert str(request.url) == "https://qwen.test/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer qwen-test-key"
        body = json.loads(request.content)
        assert body["model"] == "qwen-test-model"
        assert body["response_format"] == {"type": "json_object"}
        requests.append(body)
        return httpx.Response(
            200,
            json={
                "id": "test-qwen",
                "model": body["model"],
                "choices": [{"finish_reason": "stop", "message": {"content": '{"text":"Расчёт выполнен."}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "prompt_tokens_details": {"cached_tokens": 3}},
            },
        )

    client = httpx.Client
    monkeypatch.setattr(
        provider.httpx,
        "Client",
        lambda **kwargs: client(
            transport=httpx.MockTransport(respond),
            **kwargs,
        ),
    )
    result = cli_run(tmp_path, capsys, "--llm", "qwen")
    assert result["llm_status"] == {"A1": "ok", "A3": "ok", "A6": "ok"}
    assert len(requests) == 3
    base = Path(result["run_dir"])
    forecast = read_json(base / "06_forecast.qwen.json")
    assert forecast["usage"] == {"input_tokens": 7, "output_tokens": 4, "cache_read_input_tokens": 3}
    assert "qwen-test-key" not in (base / "manifest.json").read_text(encoding="utf-8")
    assert main(["rerun", "--base", str(base), "--set", "A05_01.M01.available=no"]) == 0
    updated = Path(json.loads(capsys.readouterr().out)["run_dir"])
    assert len(requests) == 4
    assert read_json(updated / "06_forecast.qwen.json") == forecast
    events = [json.loads(line) for line in (updated / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {event["agent"] for event in events if event["kind"] == "llm_cache_hit"} == {"A1", "A6"}
    monkeypatch.setenv("CNCPLAN_LLM_PROVIDER", "none")
    forecast_only = cli_run(tmp_path, capsys, "--forecast-provider", "qwen")
    assert forecast_only["llm_status"] == {"A6": "ok"}
    assert len(requests) == 5


def operation_map(run):
    """Операции итогового маршрута по ключу."""
    return {op["key"]: op for op in read_json(run / "03_route.json")["payload"]["ops"]}


def test_route_and_machine_shutdown(tmp_path, capsys):
    """Маршрут NP-03 и последовательное отключение M01, затем M02 через rerun."""
    initial = cli_run(tmp_path, capsys, "--llm", "none")
    assert initial["status"] == "route_only"
    run_dir = Path(initial["run_dir"])
    route = operation_map(run_dir)
    assert route["OP25"]["machine_id"] == "M01"
    assert route["OP50"]["machine_id"] == route["OP60"]["machine_id"] == "M01"
    assert route["OP50"]["setup_id"] == route["OP60"]["setup_id"]
    assert "RQ-25" in route["OP60"]["requirement_ids"]
    assert route["OP60"]["t_batch"] == 19.8
    assert list(route)[-2:] == ["OP15:OP75:OP80", "OP80"]
    assert all(check["ok"] for check in read_json(run_dir / "invariants.json"))
    norms = read_json(run_dir / "01_norms.json")["payload"]
    rule = next(rule for rule in norms["rules"] if rule["rule_id"] == "U03")
    assert rule["source"]["row_key"] == "U03"

    assert main(["rerun", "--base", str(run_dir), "--set", "A05_01.M01.available=no", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["old"] == "yes"
    assert len(list(run_dir.parent.iterdir())) == 1

    assert main(["rerun", "--base", str(run_dir), "--set", "A05_01.M01.available=no"]) == 0
    result = json.loads(capsys.readouterr().out)
    next_dir = Path(result["run_dir"])
    updated = operation_map(next_dir)
    assert updated["OP25"]["machine_id"] == "M02"
    assert all(op["machine_id"] != "M01" for op in updated.values())
    changes = read_json(next_dir / "diff.json")["changed"]
    assert any(op["key"] == "OP25" and "machine_id" in op["changes"] for op in changes)
    events = [json.loads(line) for line in (next_dir / "events.jsonl").read_text().splitlines()]
    # A1 зависит от данных комплекта и пересчитывается всегда; A2 и A6 берутся из базового прогона.
    assert {event["agent"] for event in events if event["kind"] == "cache_hit"} == {"A2", "A6"}

    assert main(["rerun", "--base", str(next_dir), "--set", "A05_01.M02.available=no"]) == 0
    final = json.loads(capsys.readouterr().out)
    assert final["status"] == "blocked"
    blocked = operation_map(Path(final["run_dir"]))["OP25"]
    assert blocked["status"] == "blocked" and blocked["machine_id"] is None and blocked["reason_code"]


def test_forecast_must_match_run_time(tmp_path, capsys):
    """Прогноз с другим as_of отклоняется с понятной ошибкой."""
    geometry, forecast = agent_inputs(tmp_path)
    assert (
        main(
            [
                "run",
                "--kit",
                str(KIT),
                "--geometry",
                str(geometry),
                "--forecast",
                str(forecast),
                "--as-of",
                "2026-11-28T12:00+03:00",
                "--output",
                str(tmp_path / "runs"),
                "--llm",
                "none",
            ]
        )
        == 2
    )
    assert "момент прогноза" in capsys.readouterr().err


def test_a4_can_reject_selected_machine(tmp_path, capsys, monkeypatch):
    """Отказ A4 от пары «операция—станок» приводит к переназначению в A3."""
    module = tmp_path / "integration_fixture.py"
    module.write_text(
        """
def check(ctx):
    ops = ctx.results["A3"].payload.ops
    rejected = [
        {"op_code": op.op_code, "machine_id": op.machine_id, "reason_code": "FIXTURE_TEST"}
        for op in ops if op.op_code == "OP25" and op.machine_id == "M01"
    ]
    cards = [
        {"seq": op.seq, "machine": op.machine_id}
        for op in ops if op.machine_id and op.op_code not in {"OP15", "OP80"}
    ]
    inspection = next(op for op in ops if op.op_code == "OP80")
    return {
        "op_cards": cards,
        "inspection_card": {"seq": inspection.seq, "workplace": inspection.workplace},
        "infeasible": rejected,
    }
""",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    result = cli_run(
        tmp_path,
        capsys,
        "--agent",
        "A4=integration_fixture:check",
        "--agent",
        "A5=none",
        "--llm",
        "none",
    )
    run_dir = Path(result["run_dir"])
    assert result["status"] == "process_only"
    assert (run_dir / "03_route.iter2.json").is_file()
    assert operation_map(run_dir)["OP25"]["machine_id"] == "M02"
    assert operation_map(run_dir)["OP60"]["machine_id"] != "M03"

    patch = write_report(
        tmp_path / "change.json",
        [
            {"table": "A05_01", "key": "M02", "field": "available", "value": "no"},
        ],
    )
    assert main(["rerun", "--base", str(run_dir), "--change", str(patch)]) == 0
    rerun = json.loads(capsys.readouterr().out)
    assert rerun["status"] == "blocked"
    diff = read_json(Path(rerun["diff"]))
    assert any(card["key"] == "OP25" and card["card_after"] is None for card in diff["process_cards"])


def test_claude_messages_and_rerun(tmp_path, capsys, monkeypatch):
    """Пояснения Claude (заглушка HTTP) и их переиспользование при rerun."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-only-key")
    requests = []
    a6_reply = "По состоянию на 28.11.2026 в 09:00. Оценка риска рассчитана на 24 ч."

    def respond(request):
        """Поддельный ответ API сообщений."""
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "test-only-key"
        body = json.loads(request.content)
        assert body["output_config"]["format"]["type"] == "json_schema"
        assert body["output_config"]["effort"] == "low"
        assert body["max_tokens"] == 1600
        model = body["model"]
        prompt = body["messages"][0]["content"]
        if prompt.startswith("Кратко опиши готовые оценки риска"):
            text = a6_reply
        elif prompt.startswith("Объясни, какие группы нормативных правил"):
            text = "Применимо правило U03."
        elif any(item["messages"][0]["content"].startswith("Объясни выбор оборудования") for item in requests):
            text = "Для уступа нужна фреза Ø999."
        else:
            text = "OP25 назначена на M01."
        requests.append(body)
        return httpx.Response(
            200,
            headers={"request-id": "req_test"},
            json={
                "id": f"msg_{len(requests)}",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [{"type": "text", "text": json.dumps({"text": text})}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 10},
            },
        )

    monkeypatch.setattr(
        provider,
        "Anthropic",
        lambda **kwargs: Anthropic(
            **kwargs,
            http_client=httpx.Client(transport=httpx.MockTransport(respond)),
        ),
    )
    result = cli_run(tmp_path, capsys, "--llm", "anthropic", "--forecast-model", "claude-haiku-5-5")
    run_dir = Path(result["run_dir"])
    assert result["llm_status"] == {"A1": "ok", "A3": "ok", "A6": "ok"}
    assert sorted(item["model"] for item in requests) == ["claude-haiku-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"]
    forecast_prompt = requests[2]["messages"][0]["content"]
    assert '"horizon_h": 24' in forecast_prompt
    assert '"machine_id": "M01"' in forecast_prompt
    assert read_json(run_dir / "06_forecast.anthropic.json")["status"] == "ok"
    assert read_json(run_dir / "03_route.anthropic.json")["text"] == "OP25 назначена на M01."
    assert {stage["stage"] for stage in read_json(run_dir / "timing.json")["stages"]} >= {
        "load_kit",
        "A1",
        "A2",
        "A3",
        "A6",
    }

    collector = Path(__file__).resolve().parents[1] / "scripts" / "measure_run.py"

    assert main(["rerun", "--base", str(run_dir), "--set", "A05_01.M01.available=no"]) == 0
    next_run = json.loads(capsys.readouterr().out)
    next_dir = Path(next_run["run_dir"])
    assert len(requests) == 4
    assert next_run["llm_status"] == {"A1": "ok", "A3": "fallback", "A6": "ok"}
    assert read_json(next_dir / "03_route.anthropic.json")["reason"] == "UNKNOWN_FACT_TOKEN"
    assert read_json(next_dir / "06_forecast.anthropic.json") == read_json(run_dir / "06_forecast.anthropic.json")
    assert operation_map(next_dir)["OP25"]["machine_id"] == "M02"
    assert "diff" in {stage["stage"] for stage in read_json(next_dir / "timing.json")["stages"]}
    report_dir = tmp_path / "metrics"
    subprocess.run([sys.executable, str(collector), str(run_dir), str(next_dir), "--out", str(report_dir)], check=True)
    metrics = read_json(report_dir / "metrics.json")
    initial, updated = metrics["runs"]
    assert initial["api"]["calls"] == 3
    assert initial["api"]["tokens_total"] == 60
    assert initial["timing"]["wall_ms"] > 0
    assert len(initial["api"]["durations_ms"]) == 3
    assert updated["agents"]["A1"]["api"]["reused"] == 1
    assert updated["agents"]["A3"]["api"]["fallback"]["passed"] == 1
    a6_api = updated["agents"]["A6"]["api"]
    assert (a6_api["calls"], a6_api["reused"], a6_api["tokens_total"]) == (0, 1, 0)
    assert updated["api"]["tokens_total"] == 20
    assert metrics["rerun_comparison"]["saved"]["speedup"]["n"] == 1
    assert "estimated_usd" not in json.dumps(metrics)
    assert not (report_dir / "costs.json").exists()

    summary_script = collector.with_name("benchmark_summary.py")
    subprocess.run([sys.executable, str(summary_script), str(report_dir)], check=True)
    summary = (report_dir / "summary.md").read_text(encoding="utf-8")
    assert "Медиана времени" in summary and "Медиана запроса LLM" in summary
    assert "Стоимость" not in summary and "₽" not in summary
    assert summary.index("Применимо правило U03.") < summary.index("OP25 назначена на M01.")
    baseline, repeated = summary.split("#### NP-03 · Пересчёт", 1)
    assert "Оценка риска рассчитана на 24 ч." in baseline
    assert "Пояснение из кэша." in repeated and "UNKNOWN_FACT_TOKEN" in repeated
    assert "Оценка риска рассчитана на 24 ч." in repeated

    def rerun_with_new_a6(*flags):
        """Запрашивает пересчёт и проверяет, что отправлен новый запрос A6."""
        before = len(requests)
        assert main(["rerun", "--base", str(run_dir), "--set", "A05_01.M01.available=no", *flags]) == 0
        rerun_dir = Path(json.loads(capsys.readouterr().out)["run_dir"])
        assert len(requests) == before + 2
        assert requests[-1]["messages"][0]["content"].startswith("Кратко опиши готовые оценки риска")
        return read_json(rerun_dir / "06_forecast.anthropic.json")

    cached = read_json(run_dir / "06_forecast.anthropic.json")
    assert rerun_with_new_a6("--refresh-forecast-explanation")["prompt_sha256"] == cached["prompt_sha256"]
    assert rerun_with_new_a6("--forecast-model", "claude-sonnet-5-5")["model"] == "claude-sonnet-5-5"
    facts = runner.forecast_facts
    monkeypatch.setattr(runner, "forecast_facts", lambda report: facts(report) | {"data_type": report.data_type})
    assert rerun_with_new_a6()["prompt_sha256"] != cached["prompt_sha256"]
    a6_reply = "По состоянию на 28.11.2026 в 09:01 риск составляет 99.1234."
    fallback = rerun_with_new_a6("--refresh-forecast-explanation")
    assert fallback["status"] == "fallback" and fallback["reason"] == "UNKNOWN_FACT_TOKEN"
    assert "M01 — риск отказа" in fallback["text"] and "99.1234" not in fallback["text"]


def test_fact_guard_compares_the_whole_timestamp():
    """Проверка фактов LLM сравнивает дату, время и часовой пояс целиком."""
    facts = provider.fact_tokens("2026-11-28T09:00:00+03:00")
    assert provider.fact_tokens("28.11.2026 в 09:00") <= facts
    assert provider.fact_tokens("2026-11-28 09:00+03:00") <= facts
    for wrong in ("11.11.2026 в 09:00", "28.11.2026 09:01", "2026-11-28T09:00:00+00:00"):
        assert provider.fact_tokens(wrong) - facts


def test_claude_mode_requires_api_key(tmp_path, capsys, monkeypatch):
    """Режим anthropic без ключа API — ошибка входных данных, прогон не создаётся."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    geometry, forecast = agent_inputs(tmp_path)
    assert (
        main(
            [
                "run",
                "--kit",
                str(KIT),
                "--geometry",
                str(geometry),
                "--forecast",
                str(forecast),
                "--output",
                str(tmp_path / "runs"),
                "--llm",
                "anthropic",
            ]
        )
        == 2
    )
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


def test_dotenv_auto_uses_stub_then_claude(tmp_path, capsys, monkeypatch):
    """Режим auto: без ключа — заглушка, с ключом из .env — вызов Claude."""
    monkeypatch.chdir(tmp_path)
    for name in (
        "ANTHROPIC_API_KEY",
        "QWEN_API_KEY",
        "CNCPLAN_LLM_PROVIDER",
        "CNCPLAN_NORMS_MODEL",
        "CNCPLAN_ROUTE_MODEL",
        "A6_LLM_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    config = "CNCPLAN_LLM_PROVIDER=auto\nCNCPLAN_NORMS_MODEL=test-haiku\n"
    env.write_text(config + "ANTHROPIC_API_KEY=\n", encoding="utf-8")
    calls = []

    def explain(model, task, facts, *, api_key):
        """Подмена explain: без ключа — заглушка, с ключом — фиксированный ответ."""
        if api_key is None:
            return provider.explain(model, task, facts, api_key=None)
        assert api_key == "env-test-key"
        calls.append(model)
        return provider.ClaudeResult(model=model, status="ok", text="Пояснение", prompt_sha256="test")

    monkeypatch.setattr(runner, "explain", explain)
    initial = cli_run(tmp_path, capsys)
    assert initial["llm_status"] == {"A1": "stub", "A3": "stub", "A6": "missing_api_key"}
    assert not calls
    run_dir = Path(initial["run_dir"])
    note = read_json(run_dir / "01_norms.anthropic.json")
    assert (note["provider"], note["model"], note["request_id"]) == ("stub", "test-haiku", None)

    env.write_text(config + "ANTHROPIC_API_KEY=env-test-key\n", encoding="utf-8")
    assert main(["rerun", "--base", str(run_dir), "--set", "A05_01.M01.available=no"]) == 0
    updated = json.loads(capsys.readouterr().out)
    assert updated["llm_status"] == {"A1": "ok", "A3": "ok", "A6": "ok"}
    assert sorted(calls) == ["claude-sonnet-5-5", "claude-sonnet-5-5", "test-haiku"]
    assert "env-test-key" not in (Path(updated["run_dir"]) / "manifest.json").read_text(encoding="utf-8")

    env.write_text(
        "CNCPLAN_LLM_PROVIDER=none\nA6_LLM_MODEL=test-forecast\nANTHROPIC_API_KEY=env-test-key\n", encoding="utf-8"
    )
    result = cli_run(tmp_path, capsys)
    assert result["llm_status"] == {"A6": "ok"}
    assert calls[-1] == "test-forecast"
