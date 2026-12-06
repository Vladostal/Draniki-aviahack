"""Полный прогон встроенными агентами и перезапуск с изменёнными условиями (сценарий защиты).

Комплект NP-03 и общие справочники — реальные. Все изменённые копии файлов во временных папках
pytest — SYNTHETIC-модификации для проверки, а не данные кейса.
"""

import json
import shutil
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import pytest
from docx import Document

from cncplan.agents.a6_forecast import pipeline as a6_pipeline
from cncplan.cli import main
from cncplan.contracts.forecast import ForecastReport, MachineForecast
from cncplan.contracts.route import RoutePlan
from cncplan.io.change_applier import KitEditor, parse_drop
from cncplan.io.kit_loader import build_kit, load_kit, read_order, read_table, write_table
from cncplan.orchestrator.checks import check_forecast, check_kit, check_route
from cncplan.orchestrator.runner import DEFAULT_PLUGINS, code_hash, load_envelope

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
KIT = DATA / "Команда_3"
COMMON = DATA / "00_Общие_материалы"


def cli(*args: str) -> tuple[int, dict | list | None, str]:
    """Запускает CLI и возвращает (код, JSON из stdout или None, stderr)."""
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(arg) for arg in args])
    text = out.getvalue()
    return code, json.loads(text) if text.strip() else None, err.getvalue()


def read_json(path: Path):
    """Читает JSON-файл прогона."""
    return json.loads(path.read_text(encoding="utf-8"))


def events(run_dir: Path) -> list[dict]:
    """События прогона из events.jsonl."""
    return [json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]


def kinds(run_dir: Path, agent: str) -> set[str]:
    """Виды событий одного агента."""
    return {item["kind"] for item in events(run_dir) if item["agent"] == agent}


def ops(run_dir: Path) -> dict[str, dict]:
    """Операции итогового маршрута по ключу."""
    return {op["key"]: op for op in read_json(run_dir / "03_route.json")["payload"]["ops"]}


@pytest.fixture(scope="module")
def base(tmp_path_factory) -> Path:
    """Базовый прогон NP-03 одной командой без флагов адаптеров (все шесть агентов)."""
    root = tmp_path_factory.mktemp("runs")
    code, result, err = cli("run", "--kit", KIT, "--llm", "none", "--output", root, "--require-ready")
    assert code == 0, err
    assert result["status"] == "complete", err
    assert result["readiness"] == {"status": "ready", "reasons": []}, err
    return Path(result["run_dir"])


def rerun(base: Path, tmp_path: Path, *args) -> tuple[Path, dict, str]:
    """Перезапуск базового прогона с изменениями; возвращает папку, JSON ответа и stderr."""
    code, result, err = cli("rerun", "--base", base, "--output", tmp_path / "rerun", *args)
    assert code == 0, err
    return Path(result["run_dir"]), result, err


def test_default_run_uses_builtin_adapters(base):
    """`cncplan run --kit X` без флагов: встроенные A2/A4/A5/A6, цепочка в манифесте и файлах."""
    manifest = read_json(base / "manifest.json")
    assert manifest["plugins"] == DEFAULT_PLUGINS
    assert set(manifest["outputs"]) >= {"A1", "A2", "A3", "A4", "A5", "A6"}
    assert all(check["ok"] for check in read_json(base / "invariants.json"))
    assert (base / "out").is_dir() and (base / "a6" / "06_forecast.json").is_file()
    started = [item["agent"] for item in events(base) if item["kind"] == "started"]
    assert started[:3] == ["A1", "A2", "A6"]
    # Прогноз выдан для каждого станка со шпинделем из A05_01.
    forecast = read_json(base / "06_forecast.json")["payload"]["forecasts"]
    kit = load_kit(KIT)
    assert {item["machine_id"] for item in forecast} >= set(kit.machine_tool_ids())


def test_a6_model_failure_preserves_facts_and_retries(tmp_path, monkeypatch):
    """SYNTHETIC: сбой обучения оставляет подтверждённый отказ, маршрут и документы."""

    def broken_model(_points):
        raise RuntimeError("SYNTHETIC: сбой обучения A6")

    moment = "2026-11-20T18:00:00+03:00"
    with monkeypatch.context() as model:
        model.setattr(a6_pipeline, "_train", broken_model)
        code, result, err = cli(
            "run",
            "--kit",
            KIT,
            "--llm",
            "none",
            "--as-of",
            moment,
            "--output",
            tmp_path,
            "--require-ready",
        )
    assert code == 3 and result["status"] == "complete", err
    assert result["readiness"]["status"] == "review_required"
    run_dir = Path(result["run_dir"])
    forecast = read_json(run_dir / "06_forecast.json")["payload"]
    by_machine = {item["machine_id"]: item for item in forecast["forecasts"]}
    assert by_machine["M01"]["status"] == "in_failure"
    for machine in ("M02", "M03"):
        assert by_machine[machine]["status"] == "insufficient_data"
        assert by_machine[machine]["level"] == "unknown" and by_machine[machine]["risk"] is None
    assert all(op["machine_id"] != "M01" for op in ops(run_dir).values())
    assert any(op["reason_code"] == "RISK_UNCONFIRMED" for op in ops(run_dir).values())
    assert {"failed", "forecast_degraded", "output"} <= kinds(run_dir, "A6")
    assert any("сбой обучения A6" in issue for issue in read_json(run_dir / "issues.json"))
    assert read_json(run_dir / "05_docs.json")["payload"]["links_ok"]
    assert all(check["ok"] for check in read_json(run_dir / "invariants.json"))

    retried, _, _ = rerun(run_dir, tmp_path, "--set", "order.batch_size=25")
    assert "recomputed" in kinds(retried, "A6")
    assert "cache_hit" not in kinds(retried, "A6")
    after = read_json(retried / "06_forecast.json")["payload"]
    assert "forecast_unavailable" not in after["data_quality"]
    assert any(item["status"] == "ok" for item in after["forecasts"])


@pytest.mark.parametrize("a08", ["missing", "empty", "damaged"])
def test_a09_excludes_failed_machine_without_usable_a08(tmp_path, a08):
    """SYNTHETIC: отсутствие файла, пустая история и ошибка чтения A08 сохраняют отказ A09."""
    common = shutil.copytree(COMMON, tmp_path / "common")
    history = next(common.rglob("!A08*.csv"))
    if a08 == "missing":
        history.unlink()
    elif a08 == "empty":
        columns, _ = read_table(history)
        write_table(history, columns, [])
    else:
        history.write_bytes(b"\xff")

    code, result, err = cli(
        "run",
        "--kit",
        KIT,
        "--common",
        common,
        "--llm",
        "none",
        "--as-of",
        "2026-11-20T18:00:00+03:00",
        "--output",
        tmp_path / "runs",
    )
    assert code == 0 and result["status"] == "complete", err
    run_dir = Path(result["run_dir"])
    forecast = read_json(run_dir / "06_forecast.json")["payload"]
    failure = next(item for item in forecast["forecasts"] if item["machine_id"] == "M01")
    assert failure["status"] == "in_failure" and "событие A09 E032" in failure["question"]
    assert all(op["machine_id"] != "M01" for op in ops(run_dir).values())
    assert any(c["reason_code"] == "ACTIVE_FAILURE" for c in ops(run_dir)["OP10"]["candidates"])
    assert all(check["ok"] for check in read_json(run_dir / "invariants.json"))
    if a08 == "missing":
        assert not any(name == "A08" for name in read_json(run_dir / "manifest.json")["input_hashes"])
        assert (run_dir / "a6" / "a6_metrics_report.md").is_file()
    if a08 == "damaged":
        assert "A08" in forecast["data_quality"]["input_errors"]


def test_chain_summary_printed(tmp_path):
    """В stderr печатается сводка цепочки «агент → файл → статус»."""
    code, result, err = cli("run", "--kit", KIT, "--llm", "none", "--output", tmp_path, "--agent", "A4=none")
    assert code == 0, err
    assert result["status"] == "route_only"
    assert "Цепочка агентов" in err and "A3 Маршрут" in err and "03_route.json" in err
    assert "A4 Переходы    → не запускался" in err


def test_rerun_machine_unavailable(base, tmp_path):
    """Убран станок: изменённая A05_01 материализована под тем же именем, A2/A6 из кэша, A1 пересчитан, есть diff.md."""
    run_dir, result, err = rerun(base, tmp_path, "--set", "A05_01.M02.available=no")
    manifest = read_json(run_dir / "manifest.json")
    change = manifest["changes"][0]
    assert (change["table"], change["key"], change["field"], change["old"], change["value"]) == (
        "A05_01",
        "M02",
        "available",
        "yes",
        "no",
    )
    original = load_kit(KIT).path("A05_01")
    copy = run_dir / "inputs" / original.name
    assert copy.is_file()
    assert manifest["source_inputs"]["A05_01"]["file"] == str(original)
    rows = {row["machine_id"]: row for row in read_table(copy)[1]}
    assert rows["M02"]["available"] == "no"
    # Остальные столбцы и строки не потеряны.
    assert read_table(copy)[0] == read_table(original)[0]
    assert all(op["machine_id"] != "M02" for op in ops(run_dir).values())
    for agent in ("A2", "A6"):
        assert "cache_hit" in kinds(run_dir, agent)
    # A1 не кэшируется: причины применимости строятся по изменённым таблицам комплекта.
    assert "recomputed" in kinds(run_dir, "A1") and "cache_hit" not in kinds(run_dir, "A1")
    assert Path(result["diff_md"]).parent == run_dir
    assert "M02 → M01" in Path(result["diff_md"]).read_text(encoding="utf-8")
    assert "Сравнение с базовым прогоном" in err
    assert result["readiness"]["status"] == "ready"


def test_rerun_after_code_change_recomputes(base, tmp_path):
    """Базовый прогон сделан другой версией кода: rerun не падает, агенты пересчитываются, кэш не берётся."""
    old = tmp_path / "old_base"
    shutil.copytree(base, old)
    manifest = read_json(old / "manifest.json")
    manifest["code_sha256"] = "0" * 64  # SYNTHETIC: имитация прогона прежней версией кода
    (old / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    run_dir, _, _ = rerun(old, tmp_path, "--set", "A05_01.M02.available=no")
    result = read_json(run_dir / "manifest.json")
    assert result["code_sha256"] == code_hash()
    for agent in ("A2", "A6"):
        assert "cache_hit" not in kinds(run_dir, agent)
        assert result["agents"][agent] == "пересчёт (изменилась версия кода)"
    assert all(op["machine_id"] != "M02" for op in ops(run_dir).values())


@pytest.mark.parametrize(
    ("changes", "status", "code", "reason"),
    [
        (
            ["--set", "A05_01.M02.available=no", "--as-of", "2026-11-20T15:00:00+03:00"],
            "complete",
            "review_required",
            "conditional_operations",
        ),
        (
            [
                "--set",
                "A05_01.M01.available=no",
                "--set",
                "A05_01.M02.available=no",
                "--set",
                "A05_01.M03.available=no",
            ],
            "blocked",
            "blocked",
            "blocked_operations",
        ),
        (
            ["--set", "A06_01.INS-04.description=Нутромер 10.01…12 мм, шаг 0.001 мм"],
            "complete",
            "review_required",
            "technologist_review",
        ),
        (
            ["--set", "A06_01.INS-04.description=SYNTHETIC без диапазона и шага"],
            "complete",
            "review_required",
            "technologist_review",
        ),
    ],
)
def test_require_ready_uses_post_document_assessment(base, tmp_path, changes, status, code, reason):
    """Строгий CLI сохраняет пакет и причины для условного или заблокированного расчёта."""
    rc, result, err = cli("rerun", "--base", base, "--output", tmp_path, "--require-ready", *changes)
    assert rc == 3, err
    assert result["status"] == status and result["readiness"]["status"] == code
    findings = {item["code"]: item["details"] for item in result["readiness"]["reasons"]}
    assert findings[reason]
    if "INS-04" in changes[-1]:
        assert "A4-SI-RQ-25" in findings[reason]
    run_dir = Path(result["run_dir"])
    assert (run_dir / "out" / "МК.docx").is_file()
    diff = read_json(run_dir / "diff.json")
    assert diff["readiness"] == {"before": "ready", "after": code}
    if status == "blocked":
        assert diff["total_minutes"]["after"] is None and diff["partial_minutes"]["after"] > 0
        assert "Время на готовую партию" in " ".join(
            paragraph.text for paragraph in Document(run_dir / "out" / "МК.docx").paragraphs
        )


def test_invalid_artifact_overrides_complete_status(monkeypatch, tmp_path):
    """SYNTHETIC: A5 сообщил об успешном выпуске, но содержимое одного документа изменилось."""
    from cncplan.agents.a5_docs import agent

    original_run = agent.run

    def corrupt_route_card(ctx):
        """Меняет МК после фиксации её SHA-256 в отчёте A5."""
        result = original_run(ctx)
        route_card = next(item for item in result.payload.files if item["kind"] == "МК")
        (ctx.run_dir / route_card["path"]).write_text("SYNTHETIC", encoding="utf-8")
        return result

    monkeypatch.setattr(agent, "run", corrupt_route_card)
    rc, result, err = cli("run", "--kit", KIT, "--output", tmp_path, "--llm", "none")
    assert rc == 1, err
    assert result["status"] == "invalid" and result["readiness"]["status"] == "blocked"
    assert any(
        item["code"] == "documents_verified" and "SHA-256" in str(item["details"])
        for item in result["readiness"]["reasons"]
    )


def test_rerun_spindle_limit_reaches_a4(base, tmp_path):
    """Снижен предел оборотов: A4 видит изменённую A05_01, режимы не выше нового предела."""
    run_dir, result, _ = rerun(
        base,
        tmp_path,
        "--set",
        "A05_01.M01.available=no",
        "--set",
        "A05_01.M02.max_spindle_rpm=2500",
    )
    checks = {check["check_id"]: check for check in read_json(run_dir / "invariants.json")}
    assert checks["mode_within_machine_limits"]["ok"], checks
    cards = read_json(run_dir / "04_process.json")["payload"]["op_cards"]
    for card in cards:
        if card.get("machine") == "M02":
            for transition in card.get("transitions") or []:
                n = ((transition.get("mode") or {}).get("n") or {}).get("value")
                assert n is None or n <= 2500
    assert result["status"] in {"complete", "blocked"}
    assert any(op["status"] == "blocked" for op in ops(run_dir).values())


def test_rerun_drop_tool_blocks_operation(base, tmp_path):
    """Удалён инструмент из A06_01: прогон не падает, операция заблокирована, есть замечание и вопрос."""
    kit = load_kit(KIT)
    tool = next(
        row["tool_id"] for row in kit.transitions.values() if row["tool_id"] and row["operation_id"] in {"OP50", "OP60"}
    )
    run_dir, result, _ = rerun(base, tmp_path, "--drop", f"A06_01.{tool}")
    assert result["status"] == "blocked"
    assert any(tool in issue for issue in read_json(run_dir / "issues.json"))
    assert any(op["status"] == "blocked" for op in ops(run_dir).values())
    diff = read_json(run_dir / "diff.json")
    assert diff["questions"]["added"] and diff["blocked"]
    assert f"A06_01: строка {tool} удалена" in diff["changes"]


def test_rerun_as_of_recomputes_only_a6(base, tmp_path):
    """Новый момент прогноза: A6 и A1 пересчитаны (причины A1 называют новый момент), A2 из базы."""
    run_dir, _, _ = rerun(base, tmp_path, "--as-of", "2026-11-20T15:00:00+03:00")
    assert "recomputed" in kinds(run_dir, "A6")
    assert "recomputed" in kinds(run_dir, "A1") and "cache_hit" in kinds(run_dir, "A2")
    norms = (run_dir / "01_norms.json").read_text(encoding="utf-8")
    assert "20.11.2026" in norms and "28.11.2026" not in norms
    forecast = read_json(run_dir / "06_forecast.json")["payload"]
    assert {item["as_of"][:16] for item in forecast["forecasts"]} == {"2026-11-20T15:00"}
    diff = read_json(run_dir / "diff.json")
    assert diff["forecast"], "изменение прогноза должно попасть в diff"
    order = read_json(run_dir / "00_kit.json")["order"]
    assert order["as_of"].startswith("2026-11-20T15:00")


def test_rerun_batch_size(base, tmp_path):
    """Изменена партия в задании: задание материализовано, время на партию пересчитано."""
    run_dir, _, _ = rerun(base, tmp_path, "--set", "order.batch_size=50")
    assert read_json(run_dir / "00_kit.json")["order"]["batch_size"] == 50
    assert any(path.suffix == ".docx" for path in (run_dir / "inputs").iterdir())
    diff = read_json(run_dir / "diff.json")
    assert diff["total_minutes"]["before"] != diff["total_minutes"]["after"]
    assert "cache_hit" in kinds(run_dir, "A6")


def test_csv_replacement_keeps_all_columns(base, tmp_path):
    """CSV-замена A05_01 (SYNTHETIC): изменения столбцов вне модели Machine и новая строка не теряются."""
    original = load_kit(KIT).path("A05_01")
    columns, rows = read_table(original)
    rows = [dict(row) for row in rows]
    target = next(row for row in rows if row["machine_id"] == "M02")
    target["positioning_limit_mm"] = "0.5"
    target["constraints"] = "SYNTHETIC: контурное фрезерование недоступно"
    rows.append(dict(rows[0], machine_id="M99"))
    replacement = tmp_path / original.name
    write_table(replacement, columns, rows)

    code, changes, err = cli("rerun", "--base", base, "--change", replacement, "--dry-run")
    assert code == 0, err
    fields = {(item["key"], item.get("field"), item["op"]) for item in changes}
    assert ("M02", "positioning_limit_mm", "set") in fields
    assert ("M02", "constraints", "set") in fields
    assert ("M99", None, "add") in fields

    run_dir, result, err = rerun(base, tmp_path, "--change", replacement)
    assert result["status"] != "failed", err
    forecast = {item["machine_id"]: item for item in read_json(run_dir / "06_forecast.json")["payload"]["forecasts"]}
    assert forecast["M99"]["level"] == "unknown"


def test_json_patch_and_unknown_table(base, tmp_path):
    """JSON-патч любой таблицы применяется; неизвестная таблица — понятная ошибка."""
    patch = tmp_path / "patch.json"
    patch.write_text(
        json.dumps(
            [
                {"table": "A05_02", "key": "OP25", "field": "piece_min", "value": "9.5"},
            ]
        ),
        encoding="utf-8",
    )
    code, changes, err = cli("rerun", "--base", base, "--change", patch, "--dry-run")
    assert code == 0, err
    assert changes[0]["old"] != "9.5" and changes[0]["value"] == "9.5"
    code, _, err = cli("rerun", "--base", base, "--set", "A99.X.y=1", "--dry-run")
    assert code == 2 and "Неизвестная таблица" in err


def test_diff_command_writes_markdown(base, tmp_path):
    """`cncplan diff A B --out` сохраняет компактный diff.json и diff.md."""
    run_dir, _, _ = rerun(base, tmp_path, "--set", "A05_01.M02.available=no")
    code, diff, err = cli("diff", base, run_dir, "--out", tmp_path / "cmp")
    assert code == 0, err
    assert (tmp_path / "cmp" / "diff.md").is_file()
    # Без полных дампов карт: только изменившиеся поля.
    assert all(set(card) == {"key", "card_before", "card_after", "fields"} for card in diff["process_cards"])
    assert "Статус: complete → complete" in err


def synthetic_kit(tmp_path: Path, name: str) -> Path:
    """SYNTHETIC-копия комплекта NP-03 в папке с заданным именем (модель в подпапке model/)."""
    folder = tmp_path / name
    (folder / "model").mkdir(parents=True)
    for path in KIT.iterdir():
        target = folder / "model" / path.name if path.suffix == ".step" else folder / path.name
        shutil.copyfile(path, target)
    return folder


def test_control_kit_flag(tmp_path):
    """Комплект с именем контрольной детали читается только с --allow-control-kit; факт — в манифесте."""
    folder = synthetic_kit(tmp_path, "NP-K")
    code, _, err = cli("doctor", "--kit", folder, "--common", COMMON)
    assert code == 2 and "--allow-control-kit" in err
    code, result, err = cli("doctor", "--kit", folder, "--common", COMMON, "--allow-control-kit")
    assert code == 0 and result["status"] == "ok", err
    code, result, err = cli(
        "run",
        "--kit",
        folder,
        "--common",
        COMMON,
        "--allow-control-kit",
        "--llm",
        "none",
        "--agent",
        "A4=none",
        "--output",
        tmp_path / "runs",
    )
    assert code == 0, err
    run_dir = Path(result["run_dir"])
    assert read_json(run_dir / "manifest.json")["control_kit_allowed"] is True
    # Повторный расчёт наследует разрешение базового прогона.
    code, _, err = cli("rerun", "--base", run_dir, "--set", "A05_01.M01.available=no", "--dry-run")
    assert code == 0, err


def test_recursive_search_and_common_hint(tmp_path):
    """STEP ищется в подпапках; без справочников сообщение подсказывает --common."""
    folder = synthetic_kit(tmp_path, "new_part")
    with pytest.raises(ValueError, match="--common"):
        load_kit(folder)
    kit = load_kit(folder, COMMON)
    assert kit.path("step").parent.name == "model"


def test_doctor_reports_missing_tool(tmp_path):
    """Убранный инструмент (SYNTHETIC-копия A06_01) не роняет doctor: проблемы выводятся списком."""
    kit = load_kit(KIT)
    tool = next(row["tool_id"] for row in kit.transitions.values() if row["tool_id"])
    editor = KitEditor({key: kit.path(key) for key in kit.files})
    editor.apply(parse_drop(f"A06_01.{tool}"))
    changed = build_kit(kit.folder, kit.common, editor.materialize(tmp_path / "inputs"))
    issues = check_kit(changed)
    assert issues and all(isinstance(issue, str) for issue in issues)
    assert any(tool in issue for issue in issues)

    common = tmp_path / "common"
    shutil.copytree(COMMON, common)
    target = next(common.rglob("*A06_01*.csv"))
    shutil.copyfile(tmp_path / "inputs" / target.name, target)
    code, result, err = cli("doctor", "--kit", KIT, "--common", common)
    assert code == 0, err
    assert result["status"] == "issues" and any(tool in issue for issue in result["issues"])


def test_check_forecast_missing_machine_is_issue():
    """Нет прогноза станка — замечание, лишний станок — замечание, другой as_of — ошибка."""
    kit = load_kit(KIT)
    machines = kit.machine_tool_ids()
    as_of = kit.order.as_of
    report = ForecastReport(
        data_type="SYNTHETIC",
        forecasts=[
            MachineForecast(machine_id=machines[0], as_of=as_of, risk=0.1, level="low"),
            MachineForecast(machine_id="X-SYNTHETIC", as_of=as_of, risk=0.1, level="low"),
        ],
    )
    issues = check_forecast(kit, as_of, report)
    assert any(machines[1] in issue for issue in issues)
    assert any("X-SYNTHETIC" in issue for issue in issues)
    shifted = ForecastReport(
        data_type="SYNTHETIC",
        forecasts=[
            MachineForecast(machine_id=machines[0], as_of=as_of.replace(hour=12), risk=0.1, level="low"),
        ],
    )
    with pytest.raises(ValueError, match="момент прогноза"):
        check_forecast(kit, as_of, shifted)


def test_op15_check_skips_blocked_operation(base):
    """Проверка OP15 сравнивает соседние операции со станком, пропуская заблокированные."""
    kit = load_kit(KIT)
    route = RoutePlan.model_validate(read_json(base / "03_route.json")["payload"])
    work = [op for op in route.ops if op.op_code not in {"OP15", "OP80"}]
    control = next(op for op in route.ops if op.op_code == "OP15")
    first, middle, last = (op.model_copy(deep=True) for op in work[:3])
    middle.status, middle.machine_id = "blocked", None
    last.machine_id = next(m for m in kit.machine_tool_ids() if m != first.machine_id)

    def sequence(ops_list) -> list[str]:
        """Замечания проверки последовательности для набора операций."""
        plan = route.model_copy(update={"ops": ops_list})
        return next(c for c in check_route(kit, plan, None) if c.check_id == "sequence_and_control").details

    assert any("отсутствует OP15" in item for item in sequence([first, middle, last]))
    assert not any("отсутствует OP15" in item for item in sequence([first, control, middle, last]))


def test_replan_limit_blocks_with_question(tmp_path, monkeypatch):
    """SYNTHETIC-A4 отклоняет одну пару на каждой итерации: по лимиту — blocked с вопросом, не invalid."""
    module = tmp_path / "synthetic_a4.py"
    module.write_text(
        '"""SYNTHETIC: A4, который каждую итерацию отклоняет первую назначенную пару."""\n'
        "def check(ctx):\n"
        '    """Отклоняет первую назначенную операцию."""\n'
        '    ops = ctx.results["A3"].payload.ops\n'
        '    work = [op for op in ops if op.machine_id and op.op_code not in {"OP15", "OP80"}]\n'
        '    rejected = [{"op_code": work[0].op_code, "machine_id": work[0].machine_id,\n'
        '                 "reason_code": "SYNTHETIC", "text": "SYNTHETIC отказ"}] if work else []\n'
        '    inspection = next(op for op in ops if op.op_code == "OP80")\n'
        '    return {"op_cards": [{"seq": op.seq, "machine": op.machine_id} for op in work],\n'
        '            "inspection_card": {"seq": inspection.seq, "workplace": inspection.workplace},\n'
        '            "infeasible": rejected}\n',
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    code, result, err = cli(
        "run",
        "--kit",
        KIT,
        "--llm",
        "none",
        "--output",
        tmp_path / "runs",
        "--agent",
        "A4=synthetic_a4:check",
        "--agent",
        "A5=none",
    )
    run_dir = Path(result["run_dir"])
    assert code == 0, err
    assert result["status"] == "blocked"
    questions = read_json(run_dir / "questions.json")
    assert any(item["qid"].startswith("runner-") and item["what_to_clarify"] for item in questions)
    assert any("остановлено" in issue for issue in read_json(run_dir / "issues.json"))


def test_external_a6_envelope_accepted(tmp_path):
    """Файл 06_forecast.json, записанный A6, принимается раннером как --forecast."""
    from cncplan.agents.a6_forecast.agent import forecast_kit
    from cncplan.agents.a6_forecast.report import write_outputs

    kit = load_kit(KIT)
    write_outputs(forecast_kit(kit, kit.order.as_of), tmp_path / "a6")
    envelope = load_envelope(tmp_path / "a6" / "06_forecast.json", "A6")
    assert envelope.agent == "A6" and envelope.payload.forecasts


@pytest.mark.parametrize(
    "text, label",
    [
        ("28.11.2026 9:00 мск", "Момент прогноза"),
        ("2026-11-28T09:00+03:00", "Момент прогноза"),
        ("28.11.2026 09:00 мск", "Момент прогноза (МСК)"),
    ],
)
def test_read_order_variants(tmp_path, text, label):
    """SYNTHETIC-варианты записи момента прогноза в задании разбираются одинаково."""
    target = tmp_path / "Задание.docx"
    shutil.copyfile(load_kit(KIT).path("order"), target)
    doc = Document(target)
    for table in doc.tables:
        for row in table.rows:
            if row.cells[0].text.strip().startswith("Момент прогноза"):
                row.cells[0].text, row.cells[1].text = label, text
    doc.save(target)
    assert read_order(target).as_of.isoformat() == "2026-11-28T09:00:00+03:00"


def test_read_order_override(tmp_path):
    """Нераспознанный момент прогноза: понятная ошибка с подсказкой, --as-of её обходит."""
    target = tmp_path / "Задание.docx"
    shutil.copyfile(load_kit(KIT).path("order"), target)
    doc = Document(target)
    for table in doc.tables:
        for row in table.rows:
            if row.cells[0].text.strip().startswith("Момент прогноза"):
                row.cells[1].text = "SYNTHETIC: утром"
    doc.save(target)
    with pytest.raises(ValueError, match="--as-of"):
        read_order(target)
    order = read_order(target, load_kit(KIT).order.as_of)
    assert order.as_of == load_kit(KIT).order.as_of


def test_code_hash_is_stable():
    """Хеш кода детерминирован (учитываются только *.py и uv.lock, не __pycache__)."""
    assert code_hash() == code_hash()


def test_replan_limit_reruns_a4_on_blocked_route(tmp_path, monkeypatch):
    """SYNTHETIC: настоящий A4 + отказ на всю OP25 на назначенном станке, лимит итераций 1.

    После блокировки по лимиту раннер ещё раз вызывает A4: в 04_process нет ОК и отказов для
    заблокированной операции, вместо ОК — заглушка с исходной причиной, документы согласованы.
    """
    from cncplan.orchestrator import runner

    module = tmp_path / "syn_a4_limit.py"
    module.write_text(
        '"""SYNTHETIC: настоящий A4 плюс отказ на всю OP25 на назначенном станке."""\n'
        "from cncplan.agents.a4_process.agent import run as real_run\n"
        "from cncplan.contracts.route import Infeasibility\n\n\n"
        "def check(ctx):\n"
        '    """Результат A4 с дополнительным SYNTHETIC-отказом и записью в журнал отказов."""\n'
        "    envelope = real_run(ctx)\n"
        '    extra = [Infeasibility(op_code=op.op_code, machine_id=op.machine_id, reason_code="TOOL_DIA_GT_WIDTH",\n'
        '                           text="SYNTHETIC: фреза шире уступа")\n'
        '             for op in ctx.results["A3"].payload.ops if op.op_code == "OP25" and op.machine_id]\n'
        "    envelope.payload.infeasible.extend(extra)\n"
        "    envelope.payload.refusal_log = [*envelope.payload.refusal_log,\n"
        '                                    *(item.model_dump(mode="json") for item in extra)]\n'
        "    return envelope\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(runner, "MAX_ITERATIONS", 1)
    code, result, err = cli(
        "run",
        "--kit",
        KIT,
        "--llm",
        "none",
        "--output",
        tmp_path / "runs",
        "--agent",
        "A4=syn_a4_limit:check",
    )
    assert code == 0, err
    run_dir = Path(result["run_dir"])
    assert result["status"] == "blocked"
    op = next(op for op in ops(run_dir).values() if op["op_code"] == "OP25")
    assert op["status"] == "blocked" and op["reason_code"] == "REPLAN_LIMIT"
    process = read_json(run_dir / "04_process.json")["payload"]
    assert process["infeasible"] == []
    assert op["seq"] not in {card["seq"] for card in process["op_cards"]}
    stub = next(card for card in process["blocked_cards"] if card["seq"] == op["seq"])
    assert stub["block_reason"] == "REPLAN_LIMIT (TOOL_DIA_GT_WIDTH)"
    assert "replan_limit" in kinds(run_dir, "A4")
    assert all(check["ok"] for check in read_json(run_dir / "invariants.json"))
    docs = read_json(run_dir / "05_docs.json")["payload"]
    assert docs["links_ok"]
    text = "\n".join([p.text for p in Document(run_dir / "out" / f"{stub['card_id']}_ЗАБЛОКИРОВАНО.docx").paragraphs])
    assert "лимиту итераций" in text and "диаметр инструмента больше ширины" in text
    assert "REPLAN_LIMIT" not in text and "None" not in text


def test_card_for_blocked_operation_breaks_invariant(base):
    """ОК для операции, заблокированной в маршруте, — нарушение process_matches_route."""
    from cncplan.contracts.route import ProcessPlan

    kit = load_kit(KIT)
    route = RoutePlan.model_validate(read_json(base / "03_route.json")["payload"])
    process = ProcessPlan.model_validate(read_json(base / "04_process.json")["payload"])
    target = next(op for op in route.ops if op.op_code not in {"OP15", "OP80"})
    target.status, target.machine_id = "blocked", None
    checks = {check.check_id: check for check in check_route(kit, route, process)}
    assert not checks["process_matches_route"].ok
    assert any(target.seq in item and "заблокирована" in item for item in checks["process_matches_route"].details)


def test_mode_limits_checked_on_every_transition(base):
    """n > max_spindle_rpm или F > max_feed_mm_min в любом переходе любой ОК — нарушение инварианта."""
    from cncplan.contracts.route import ProcessPlan

    kit = load_kit(KIT)
    route = RoutePlan.model_validate(read_json(base / "03_route.json")["payload"])
    original = read_json(base / "04_process.json")["payload"]

    def limits(edit) -> list[str]:
        """Замечания проверки пределов станка после правки копии ОК."""
        payload = json.loads(json.dumps(original))
        edit(payload["op_cards"])
        checks = check_route(kit, route, ProcessPlan.model_validate(payload))
        return next(c for c in checks if c.check_id == "mode_within_machine_limits").details

    assert limits(lambda cards: None) == []
    index, card = next(
        (i, c) for i, c in reversed(list(enumerate(original["op_cards"]))) if any(tr["mode"] for tr in c["transitions"])
    )
    last = next(i for i, tr in reversed(list(enumerate(card["transitions"]))) if tr["mode"])
    machine = kit.machines[card["machine"]]

    def raise_n(cards):
        """SYNTHETIC: n последнего перехода с режимом последней такой ОК выше предела станка."""
        cards[index]["transitions"][last]["mode"]["n"]["value"] = machine.max_spindle_rpm + 1

    def raise_feed(cards):
        """SYNTHETIC: F первого перехода с режимом первой ОК выше предела станка."""
        first = next(tr for tr in cards[0]["transitions"] if tr["mode"])
        first["mode"]["F"]["value"] = kit.machines[cards[0]["machine"]].max_feed_mm_min + 1

    assert any(card["seq"] in item and "n=" in item for item in limits(raise_n))
    assert any(original["op_cards"][0]["seq"] in item and "F=" in item for item in limits(raise_feed))


def test_a1_explanation_reused_only_if_norms_unchanged(base, tmp_path):
    """LLM-пояснение A1 берётся из базы, только если пересчитанный результат A1 совпал с базовым."""
    from cncplan.contracts.common import Envelope
    from cncplan.contracts.norms import NormsReport
    from cncplan.orchestrator.runner import same_norms

    current = Envelope[NormsReport].model_validate_json((base / "01_norms.json").read_text(encoding="utf-8"))
    assert same_norms(base, current)
    assert not same_norms(None, current)
    changed = current.model_copy(deep=True)
    changed.payload.rules = changed.payload.rules[1:]
    assert not same_norms(base, changed)


def test_rerun_tolerance_change_shows_in_cards(base, tmp_path):
    """SYNTHETIC: сужен допуск строки A02 — diff показывает новые пределы в ОК ТК и в переходе ОК."""
    process = read_json(base / "04_process.json")["payload"]
    controls = "\n".join(
        tr.get("control_text") or "" for card in process["op_cards"] for tr in card.get("transitions") or []
    )
    line = next(
        item
        for item in process["inspection_card"]["lines"]
        if item.get("lower") is not None
        and item.get("upper") is not None
        and item["upper"] > item["lower"]
        and f"{item['requirement_id']} " in controls
    )
    rq = line["requirement_id"]
    row = next(row for row in read_table(load_kit(KIT).path("A02"))[1] if row["requirement_id"] == rq)
    upper = float(row["lower_deviation"] or 0) + 0.001
    run_dir, _, err = rerun(base, tmp_path, "--set", f"A02.{rq}.upper_deviation={upper}")
    diff = read_json(run_dir / "diff.json")
    fields = {(card["key"], item["field"]) for card in diff["process_cards"] for item in card["fields"]}
    assert any(name == f"{rq} критерий годности" for _, name in fields), fields
    assert any(name.endswith("требование и контроль") for _, name in fields), fields
    markdown = (run_dir / "diff.md").read_text(encoding="utf-8")
    assert f"{rq} критерий годности" in markdown and "требование и контроль" in markdown
    assert "Изменились карты" in err


def test_machine_change_reason_uses_route_decision(base, tmp_path):
    """Причина смены станка в diff — текст решения A3 (risk_effect), а не общая заглушка."""
    from cncplan.contracts.route import RouteDecision, RouteOperation
    from cncplan.orchestrator.diff import change_reason

    route = RoutePlan.model_validate(read_json(base / "03_route.json")["payload"])
    op = next(op for op in route.ops if op.machine_id and len(op.candidates) > 1)
    other = next(c.machine for c in op.candidates if c.machine != op.machine_id)
    old = op.model_copy(deep=True, update={"machine_id": other})
    for candidate in op.candidates:
        if candidate.machine == other:
            candidate.verdict = "feasible"
    new = RouteOperation.model_validate(
        op.model_dump()
        | {
            "decision": RouteDecision(rule_ids=[], risk_effect="SYNTHETIC: меньше перемещений OP15").model_dump(),
        }
    )
    reason = change_reason(old, new)
    assert "SYNTHETIC: меньше перемещений OP15" in reason and "риск/порядок выбора" not in reason


def test_relative_telemetry_path_saved_absolute(base, tmp_path, monkeypatch):
    """Относительный --telemetry сохраняется абсолютным: rerun от этого прогона работает из другого каталога."""
    telemetry = load_kit(KIT).path("A08")
    (tmp_path / "chg").mkdir()
    shutil.copyfile(telemetry, tmp_path / "chg" / "tele.csv")
    monkeypatch.chdir(tmp_path)
    code, result, err = cli(
        "rerun",
        "--base",
        base,
        "--output",
        tmp_path / "rerun",
        "--telemetry",
        "chg/tele.csv",
        "--dry-run",
    )
    assert code == 0, err
    change = next(item for item in result if item["table"] != "order")
    assert Path(change["value"]).is_absolute()
    assert Path(change["value"]) == (tmp_path / "chg" / "tele.csv").resolve()


def test_telemetry_replay_preserves_input_bytes(base, tmp_path):
    """SYNTHETIC: изменение внешнего файла после rerun не меняет исторический снимок следующего запуска."""
    telemetry = tmp_path / "SYNTHETIC_A08.csv"
    original = load_kit(KIT).path("A08").read_bytes()
    telemetry.write_bytes(original)
    first, _, _ = rerun(base, tmp_path, "--telemetry", telemetry)
    manifest = read_json(first / "manifest.json")
    assert (first / manifest["telemetry_snapshot"]).read_bytes() == original
    telemetry.write_text("SYNTHETIC invalid after capture", encoding="utf-8")
    followup, _, _ = rerun(first, tmp_path, "--set", "A05_01.M02.available=no")
    updated = read_json(followup / "manifest.json")
    assert updated["input_hashes"]["telemetry"] == manifest["input_hashes"]["telemetry"]
    assert (followup / updated["telemetry_snapshot"]).read_bytes() == original
    assert "cache_hit" in kinds(followup, "A6")


def test_changed_cached_result_is_recomputed(base, tmp_path):
    """Изменённый JSON A2 повторно вычисляется при совпавших входах."""
    copy = tmp_path / "base_copy"
    shutil.copytree(base, copy)
    path = copy / "02_geometry.json"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    updated, _, _ = rerun(copy, tmp_path, "--set", "A05_01.M02.available=no")
    assert "recomputed" in kinds(updated, "A2")
    assert "cache_hit" in kinds(updated, "A6")


def test_rerun_uses_relocated_input_snapshots(base, tmp_path):
    """Манифест и снимки запускаются после переноса без доступа к исходной папке."""
    copy = tmp_path / "moved_run"
    shutil.copytree(base, copy)
    path = copy / "manifest.json"
    manifest = read_json(path)
    for ref in manifest["source_inputs"].values():
        ref["file"] = str(tmp_path / "originals_not_available" / Path(ref["file"]).name)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    updated, result, _ = rerun(copy, tmp_path, "--set", "A05_01.M02.available=no")
    assert result["readiness"]["status"] == "ready"
    assert {"cache_hit"} <= kinds(updated, "A2") & kinds(updated, "A6")
    for name in ("02_geometry.json", "06_forecast.json"):
        assert all(Path(ref["file"]).is_relative_to(updated / "inputs") for ref in read_json(updated / name)["sources"])
