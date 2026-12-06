"""Тесты A6: метки U08, границы U09, отсутствие утечки, сброс наработки, адаптер раннера и крайние случаи.

Модификации входных данных во временных папках помечены SYNTHETIC: это искусственные варианты
выданных A08/A09/A05_01, нужные только для проверки поведения кода.
"""

from __future__ import annotations

import ast
import csv
import json
from contextlib import nullcontext
from pathlib import Path

import numpy as np
import pytest

from cncplan.agents.a6_forecast import agent as a6_agent
from cncplan.agents.a6_forecast.__main__ import main as a6_main
from cncplan.agents.a6_forecast.features import features_at
from cncplan.agents.a6_forecast.labels import H, label_point
from cncplan.agents.a6_forecast.llm_text import explain_with_anthropic, fact_guard
from cncplan.agents.a6_forecast.load import (
    Event,
    Telemetry,
    cut_events,
    data_types,
    fmt_ts,
    parse_ts,
    read_a08,
    read_a09,
)
from cncplan.agents.a6_forecast.model import build_points, expanding_folds, levels_from_oof, split_points
from cncplan.agents.a6_forecast.pipeline import run_a6
from cncplan.agents.a6_forecast.report import a07_02_rows, metrics_markdown, write_outputs
from cncplan.contracts.common import Question
from cncplan.contracts.forecast import ForecastReport, format_risk
from cncplan.io.kit_loader import load_kit, source_ref
from cncplan.orchestrator.checks import check_forecast
from cncplan.orchestrator.runner import RunContext, load_envelope, validated_result

ROOT = Path(__file__).resolve().parents[1]
KITS = ROOT / "data/03_Новые_детали_и_чертежи"
KIT3 = load_kit(KITS / "Команда_3")
A08, A09 = KIT3.path("A08"), KIT3.path("A09")
AS_OF = KIT3.order.as_of.isoformat()
MACHINES = a6_agent.forecast_machines(KIT3)
T0 = parse_ts("2026-11-10T12:00:00+03:00")


def ev(kind, start_h, end_h=None, m="M01"):
    """Событие A09 относительно T0 (часы)."""
    return Event("E", m, T0 + start_h * 3600, None if end_h is None else T0 + end_h * 3600, kind)


def write_csv(path: Path, cols, rows) -> Path:
    """Пишет CSV по правилу U06 (UTF-8 с BOM)."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows(rows)
    return path


def read_csv(path: Path):
    """Строки и столбцы CSV по правилу U06."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        return list(rd), rd.fieldnames


# ---------- метки U08 ----------
def test_label_boundaries_left_open_right_closed():
    """Интервал (t, t+24ч]: start == t+24ч входит, start == t — уже активный отказ."""
    assert label_point([ev("FAILURE", 24)], "M01", T0) == 1
    assert label_point([ev("FAILURE", 24.0001 * 1)], "M01", T0) == 0
    assert label_point([ev("FAILURE", 0, 5)], "M01", T0 - 3 * 3600) == 1
    assert label_point([ev("FAILURE", 0, 5)], "M01", T0) is None


def test_label_active_failure_excluded_and_open_event():
    """Точки с активным отказом исключаются; конец события не включается."""
    f = [ev("FAILURE", -2, 3)]
    assert label_point(f, "M01", T0) is None
    assert label_point(f, "M01", T0 + 3 * 3600) is not None
    assert label_point([ev("FAILURE", -2, None)], "M01", T0 + 99 * 3600) is None
    assert label_point([], "M01", T0, state="FAILURE") is None


def test_planned_maint_and_other_stop_are_not_positive():
    """ТО и прочие остановки не дают y=1 и не исключают точку."""
    for kind in ("PLANNED_MAINT", "OTHER_STOP"):
        assert label_point([ev(kind, 10, 13)], "M01", T0) == 0
    assert label_point([ev("PLANNED_MAINT", 10, 13)], "M01", T0, state="PLANNED_MAINT") == 0
    assert label_point([ev("FAILURE", 10, 13, m="M02")], "M01", T0) == 0


# ---------- отсечка и утечка ----------
def test_cut_events_hides_future_end():
    """События после as_of отбрасываются, будущий ended_at скрывается."""
    e = Event("E", "M01", T0, T0 + 5 * 3600, "FAILURE")
    out = cut_events([e, Event("F", "M01", T0 + 9 * 3600, T0 + 10 * 3600, "FAILURE")], T0 + 3600)
    assert len(out) == 1 and out[0].end is None


def _series():
    """Серии телеметрии выданной A08."""
    return Telemetry(read_a08(A08)).series()


def test_features_do_not_depend_on_future_rows():
    """Признаки в момент t не меняются, если испортить строки после t."""
    s = _series()["M02"]
    machines = sorted(_series())
    t = int(s.ts[200])
    x0, _ = features_at(s, t, machines)
    rng = np.random.default_rng(1)
    s2 = _series()["M02"]
    n = 201
    for arr in (s2.vib, s2.temp, s2.load, s2.warn, s2.hours):
        arr[n:] = rng.normal(size=len(arr) - n) * 1e3
    for i in range(n, len(s2.state)):
        s2.state[i] = "FAILURE"
    x1, _ = features_at(s2, t, machines)
    assert x0.tobytes() == x1.tobytes()


def _copy_with_future_scrambled(tmp_path):
    """SYNTHETIC: копия A08/A09, где всё после as_of заменено на «отказы»."""
    as_of = parse_ts(AS_OF)
    data, cols = read_csv(A08)
    for r in data:
        if parse_ts(r["timestamp"]) > as_of:
            r.update(state="FAILURE", vibration_rms_mm_s="99", spindle_temp_c="999", warning_count="50")
    ev9, cols9 = read_csv(A09)
    for r in ev9:  # меняем только будущее: конец событий, идущих через as_of, и события после as_of
        if parse_ts(r["started_at"]) > as_of:
            r["event_type"] = "FAILURE"
        elif parse_ts(r["ended_at"]) > as_of:
            r["ended_at"] = "2026-12-31T00:00:00+03:00"
    ev9.append(
        {
            **ev9[0],
            "event_id": "X",
            "started_at": "2026-11-29T00:00:00+03:00",
            "ended_at": "2026-11-29T05:00:00+03:00",
            "event_type": "FAILURE",
        }
    )
    return write_csv(tmp_path / "a08.csv", cols, data), write_csv(tmp_path / "a09.csv", cols9, ev9)


@pytest.fixture(scope="module")
def np03_env():
    """Результат адаптера A6 на комплекте NP-03 (момент из Задания)."""
    return a6_agent.forecast_kit(KIT3, KIT3.order.as_of)


@pytest.fixture(scope="module")
def np03(np03_env):
    """Отчёт A6 на NP-03."""
    return np03_env.payload


def test_future_rows_do_not_change_forecast(tmp_path, np03):
    """Строки после as_of не влияют ни на прогноз, ни на модель, ни на метрики."""
    p8, p9 = _copy_with_future_scrambled(tmp_path)
    rep = run_a6(p8, p9, AS_OF, MACHINES, calc_time=np03.forecasts[0].calc_time)
    assert [f.model_dump() for f in rep.forecasts] == [f.model_dump() for f in np03.forecasts]
    assert rep.model.model_hash == np03.model.model_hash
    assert rep.metrics["pr_auc"] == np03.metrics["pr_auc"]


# ---------- разбиение U09 ----------
def test_split_has_complete_windows():
    """Train: t+24ч < split; val: t ≥ split и полное окно до as_of."""
    as_of, split = parse_ts(AS_OF), parse_ts("2026-11-19T00:00:00+03:00")
    series = Telemetry([r for r in read_a08(A08) if r["ts"] <= as_of]).series()
    events = cut_events(read_a09(A09), as_of)
    pts = build_points(series, events, sorted(series), as_of)
    tr, va = split_points(pts, split)
    assert all(p.t + H < split for p in tr)
    assert all(p.t >= split and p.t + H <= as_of for p in va)
    inclusive, _ = split_points(pts, split, train_inclusive=True)
    assert len(inclusive) - len(tr) == 3  # три точки ровно на границе
    assert all(p.y is not None and p.skip is None for p in tr + va)


def test_cv_folds_are_purged():
    """Внутреннее разбиение CV: окна обучающих точек целиком заканчиваются до блока проверки."""
    as_of, split = parse_ts(AS_OF), parse_ts("2026-11-19T00:00:00+03:00")
    series = Telemetry([r for r in read_a08(A08) if r["ts"] <= as_of]).series()
    pts = build_points(series, cut_events(read_a09(A09), as_of), sorted(series), as_of)
    tr_all, _ = split_points(pts, split)
    folds = list(expanding_folds(tr_all))
    assert folds
    for tr, va in folds:
        assert max(p.t + H for p in tr) < min(p.t for p in va)


# ---------- сквозной прогноз NP-03 ----------
def test_np03_forecasts_for_kit_machines(np03):
    """Прогноз есть для каждого станка комплекта, время — из Задания."""
    assert [f.machine_id for f in np03.forecasts] == MACHINES == KIT3.machine_tool_ids()
    for f in np03.forecasts:
        assert f.as_of == KIT3.order.as_of and f.calc_time and f.calc_time != f.as_of and f.horizon_h == 24
        assert f.horizon_end.isoformat() == "2026-11-29T09:00:00+03:00"
        assert f.status == "ok" and 0 <= f.risk <= 1 and f.level in ("low", "medium", "high")
        assert len(f.top_factors) == 3


def test_np03_counts_and_metrics(np03):
    """Размеры выборок и метрики на выданных данных."""
    m = np03.metrics
    assert (m["n_train"], np03.model.n_pos_train, np03.model.n_events_train) == (1080, 168, 21)
    assert m["n_train_strict_lt_split"] == 1080
    assert (m["n_val"], m["n_val_pos"], m["events_val"]) == (195, 32, 4)
    assert m["pr_auc"] > 5 * m["pr_auc_prior"]
    assert m["pr_auc"] > np03.baselines["warning_rule"]["average_precision"]
    assert m["events_total"] == 4 and m["event_recall_high"].endswith("/4")


def test_risk_never_serialized_as_exact_zero_or_one(np03):
    """Риск строго внутри (0, 1)."""
    assert all(0.0 < f.risk < 1.0 for f in np03.forecasts)


def test_a07_02_rows_print_small_risk_and_bounds(np03):
    """Малый риск печатается через format_risk (не «0.000»), границы уровней и тип данных — в строке."""
    rows = a07_02_rows(np03)
    assert len(rows) == len(MACHINES)
    for row, f in zip(rows, np03.forecasts, strict=True):
        assert not row["Риск 0–1 / уровень"].startswith("0.000")
        assert row["Границы уровней"] == np03.levels["summary"] and row["Тип данных"] == "SYNTHETIC"
        if f.risk < 0.001:
            assert "e-" in row["Риск 0–1 / уровень"]


def test_levels_described_with_failure_rates(np03):
    """Границы уровней объяснены текстом и фактической частотой отказов на периоде проверки."""
    lv = np03.levels
    assert lv["inference_model"]["degenerate"] is False
    assert set(lv["validation_model"]["val_failure_rate"]) == {"low", "medium", "high"}
    assert "low:" in lv["summary"] and "high:" in lv["summary"] and "На периоде проверки" in lv["summary"]


def test_levels_degenerate_with_few_positives():
    """Мало отказов в OOF или совпавшие квантили — пороги помечены как вырожденные."""
    oof = np.array([0.1] * 50 + [0.9] * 2)
    assert levels_from_oof(oof, np.array([0] * 50 + [1] * 2))["degenerate"] is True
    flat = levels_from_oof(np.full(100, 0.3), np.array([1] * 20 + [0] * 80))
    assert flat["degenerate"] is True and flat["medium"] >= flat["high"]


def test_data_type_from_columns(np03, tmp_path):
    """data_type читается из столбца A08/A09; смешанные значения перечисляются."""
    assert np03.data_type == "SYNTHETIC"
    assert np03.assumptions[0].endswith("SYNTHETIC.")
    rows, cols = read_csv(A09)
    rows[0]["data_type"] = "REAL"  # SYNTHETIC-модификация для проверки смешения
    mixed = write_csv(tmp_path / "SYNTHETIC_a09.csv", cols, rows)
    assert data_types(A08, mixed) == "REAL|SYNTHETIC"


def test_deterministic(np03):
    """Два запуска дают побайтно одинаковый отчёт."""
    again = run_a6(A08, A09, KIT3.order.as_of, MACHINES, calc_time=np03.forecasts[0].calc_time)
    assert again.inputs["result_id"] == np03.inputs["result_id"]
    assert again.inference_model.model_hash == np03.inference_model.model_hash
    assert again.model_dump_json() == np03.model_dump_json()


def test_result_identity_changes_with_as_of(np03):
    """Другой момент прогноза — другой result_id."""
    other = run_a6(A08, A09, "2026-11-26T12:00:00+03:00", MACHINES)
    assert other.inputs["result_id"] != np03.inputs["result_id"]


# ---------- адаптер раннера и конверт ----------
@pytest.mark.parametrize("team", ["Команда_1", "Команда_2", "Команда_4"])
def test_agent_run_on_other_kits(team, tmp_path):
    """Адаптер работает на чужих комплектах: момент из их Задания, станки из их A05_01."""
    kit = load_kit(KITS / team)
    env = validated_result("A6", a6_agent.run(RunContext(kit, kit.order.as_of, tmp_path)))
    check_forecast(kit, kit.order.as_of, env.payload)
    assert env.agent == "A6" and {s.file for s in env.sources} == {str(kit.path("A08")), str(kit.path("A09"))}
    assert (tmp_path / "a6" / "a6_metrics_report.md").is_file()


def test_envelope_file_accepted_by_runner(np03_env, tmp_path):
    """06_forecast.json, который пишет A6, принимает `cncplan run --forecast` (load_envelope + check_forecast)."""
    paths = write_outputs(np03_env, tmp_path)
    env = load_envelope(paths["forecast"], "A6")
    check_forecast(KIT3, KIT3.order.as_of, env.payload)
    assert env.version and env.payload.data_type == "SYNTHETIC"


def test_cli_with_kit(tmp_path, capsys, monkeypatch):
    """CLI берёт момент из Задания и использует Anthropic с ключом из .env по умолчанию."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("QWEN_API_KEY", raising=False)
    monkeypatch.delenv("CNCPLAN_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("A6_LLM_MODEL", raising=False)
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=a6-test-key\nA6_LLM_MODEL=test-model\n", encoding="utf-8")
    fake = _FakeClient("Оценка риска рассчитана.")

    def client(*, api_key, **kwargs):
        assert api_key == "a6-test-key"
        return nullcontext(fake)

    monkeypatch.setattr("anthropic.Anthropic", client)
    assert a6_main(["--kit", str(KITS / "Команда_3"), "--out", str(tmp_path)]) == 0
    env = load_envelope(tmp_path / "06_forecast.json", "A6")
    assert env.payload.as_of == KIT3.order.as_of
    assert "M01" in capsys.readouterr().out
    assert fake.calls and all(call["model"] == "test-model" for call in fake.calls)
    assert "[LLM] Оценка риска рассчитана." in (tmp_path / "a07_02_rows.csv").read_text(encoding="utf-8-sig")


def test_cli_qwen_explanations(tmp_path, monkeypatch, np03_env):
    """Записывает пояснение Qwen по станку и использует локальный текст при сбое API."""
    from cncplan.agents.a6_forecast import __main__ as cli
    from cncplan.llm.provider import LLMResult

    monkeypatch.setenv("CNCPLAN_LLM_PROVIDER", "qwen")
    monkeypatch.setenv("QWEN_API_KEY", "test-qwen-key")
    monkeypatch.setenv("QWEN_MODEL", "test-qwen-model")
    monkeypatch.setenv("QWEN_BASE_URL", "https://qwen.test/v1")
    monkeypatch.setattr(cli, "forecast_kit", lambda kit, as_of: np03_env)
    machines = []

    def explain(model, task, facts, *, api_key, base_url):
        assert (model, api_key, base_url) == ("test-qwen-model", "test-qwen-key", "https://qwen.test/v1")
        machine = facts["machine_id"]
        machines.append(machine)
        answer = (
            {"status": "ok", "text": "Оценка выполнена."}
            if machine == "M01"
            else {
                "status": "fallback",
                "reason": "HTTP_503",
            }
        )
        return LLMResult(provider="qwen", model=model, prompt_sha256="test", **answer)

    monkeypatch.setattr(cli, "explain_qwen", explain)
    assert a6_main(["--kit", str(KITS / "Команда_3"), "--out", str(tmp_path)]) == 0
    assert "M01" in machines and len(machines) > 1
    report = (tmp_path / "a07_02_rows.csv").read_text(encoding="utf-8-sig")
    assert report.count("[LLM] Оценка выполнена.") == 1


def test_cli_requires_as_of_without_kit():
    """Без --kit момент прогноза обязателен: значения по умолчанию под конкретную деталь нет."""
    with pytest.raises(SystemExit):
        a6_main(["--a08", str(A08), "--a09", str(A09)])


def test_init_is_docstring_only():
    """В __init__.py пакета A6 только докстринг."""
    import cncplan.agents.a6_forecast as pkg

    body = ast.parse(Path(pkg.__file__).read_text(encoding="utf-8")).body
    assert len(body) == 1 and isinstance(body[0], ast.Expr)


def _questions_ok(questions: list[Question]):
    """Каждый вопрос A6 конкретен: qid A6-…, текст, что уточнить и что принято по умолчанию."""
    for q in questions:
        assert isinstance(q, Question) and q.qid.startswith("A6-") and q.origin_agent == "A6"
        assert q.text and q.what_to_clarify and q.default_assumed


# ---------- крайние случаи ----------
def test_machine_without_telemetry_gets_unknown(np03):
    """SYNTHETIC: в A05_01 добавлен станок M04 без телеметрии — прогноз unknown и вопрос, прогон не падает."""
    kit = KIT3.model_copy(deep=True)
    kit.machines["M04"] = kit.machines["M02"].model_copy(update={"machine_id": "M04"})
    env = a6_agent.forecast_kit(kit, kit.order.as_of)
    check_forecast(kit, kit.order.as_of, env.payload)
    m04 = next(f for f in env.payload.forecasts if f.machine_id == "M04")
    assert m04.risk is None and m04.level == "unknown" and m04.status == "insufficient_data"
    assert [q.qid for q in env.questions] == ["A6-M04-NO_TELEMETRY"]
    _questions_ok(env.questions)


def test_telemetry_machine_outside_kit_not_forecast():
    """SYNTHETIC: станок убран из A05_01 — прогноза по нему нет, это отмечено в качестве данных."""
    kit = KIT3.model_copy(deep=True)
    removed = kit.machine_tool_ids()[-1]
    del kit.machines[removed]
    env = a6_agent.forecast_kit(kit, kit.order.as_of)
    check_forecast(kit, kit.order.as_of, env.payload)
    assert removed not in {f.machine_id for f in env.payload.forecasts}
    assert env.payload.data_quality["machines_without_forecast"] == [removed]


@pytest.mark.parametrize("as_of", ["2026-10-04T09:00:00+03:00", "2026-11-18T09:00:00+03:00"])
def test_early_as_of_gives_insufficient_data(as_of, tmp_path):
    """Момент раньше границы проверки или мало истории: без падения, unknown и вопрос о модели."""
    rep = run_a6(A08, A09, as_of, MACHINES)
    assert rep.model is None and rep.inference_model is None and rep.metrics["not_validated"]
    assert all(
        f.risk is None and f.level == "unknown" and f.status in ("insufficient_data", "in_failure")
        for f in rep.forecasts
    )
    assert "A6-MODEL-NOT_VALIDATED" in {q.qid for q in rep.questions}
    _questions_ok(rep.questions)
    metrics_markdown(rep)  # отчёт строится и без модели


def test_no_failures_in_validation_gives_undefined_metric():
    """В периоде проверки нет отказов: AP и ROC-AUC = None с пояснением, а не «0.0»; прогноз есть."""
    rep = run_a6(A08, A09, "2026-11-20T15:00:00+03:00", MACHINES)
    assert rep.metrics["n_val"] > 0 and rep.metrics["n_val_pos"] == 0
    assert rep.metrics["pr_auc"] is None and rep.metrics["roc_auc"] is None and rep.metrics["pr_auc_note"]
    assert rep.baselines["warning_rule"]["average_precision"] is None
    assert {f.machine_id: f.level for f in rep.forecasts}["M01"] == "high"  # сценарий для показа влияния риска


def test_active_failure_gives_explicit_null_risk_and_question():
    """Отказ активен на as_of: risk None, in_failure, вопрос с номером события A09."""
    rep = run_a6(A08, A09, "2026-11-20T18:00:00+03:00", MACHINES)
    by = {f.machine_id: f for f in rep.forecasts}
    assert len(by) == len(MACHINES)
    assert by["M01"].risk is None and by["M01"].status == "in_failure" and by["M01"].level == "unknown"
    assert by["M01"].failed and by["M02"].status == "ok"
    q = next(q for q in rep.questions if q.qid == "A6-M01-IN_FAILURE")
    assert "E0" in q.text
    _questions_ok(rep.questions)


def test_high_scenario_exists_for_a3_demo():
    """За 3 ч до отказа M01 уровень high — сценарий для демонстрации влияния риска в A3."""
    rep = run_a6(A08, A09, "2026-11-26T09:00:00+03:00", MACHINES)
    assert {f.machine_id: f.level for f in rep.forecasts}["M01"] == "high"


# ---------- сброс счётчика наработки ----------
def test_operating_hours_reset_is_flagged(tmp_path):
    """SYNTHETIC: новые показания со сброшенной наработкой — разрыв зафиксирован, вопрос задан."""
    as_of = parse_ts(AS_OF)
    data, cols = read_csv(A08)
    cut = parse_ts("2026-11-28T00:00:00+03:00")
    h = [r for r in data if parse_ts(r["timestamp"]) < cut]
    n = [dict(r) for r in data if cut <= parse_ts(r["timestamp"]) <= as_of]
    for r in n:
        r["operating_hours_h"] = str(float(r["operating_hours_h"]) - 1000)  # счётчик сброшен
    hist = write_csv(tmp_path / "SYNTHETIC_hist.csv", cols, h)
    new = write_csv(tmp_path / "SYNTHETIC_new.csv", cols, n)
    kit = load_kit(KITS / "Команда_3", telemetry=new)
    kit.files["A08"] = source_ref(hist)
    env = a6_agent.forecast_kit(kit, AS_OF)
    rep = env.payload
    resets = rep.data_quality["operating_hours_resets"]
    assert {r["machine_id"] for r in resets} == set(MACHINES)
    assert all(r["kind"] == "разрыв ряда наработки" for r in resets)
    assert all(f.status == "ok" and "operating_hours_reset" in f.data_flags for f in rep.forecasts)
    assert {q.qid for q in env.questions} == {f"A6-{m}-HOURS_RESET" for m in MACHINES}
    _questions_ok(env.questions)
    assert any("разрыв ряда наработки" in a for a in rep.assumptions)
    assert str(new) in {s.file for s in env.sources}
    # метки по новым строкам не строятся: журнала A09 на этот период у нас нет в «новых показаниях»
    assert rep.inputs["labels_until"] == fmt_ts(max(parse_ts(r["timestamp"]) for r in h))


# ---------- LLM (Anthropic) ----------
class _Block:
    """Текстовый блок ответа-заглушки."""

    type = "text"

    def __init__(self, t):
        """Запоминает текст."""
        self.text = t


class _FakeClient:
    """Заглушка клиента Anthropic: возвращает заданный ответ без сети."""

    def __init__(self, answer):
        """Запоминает ответ и вызовы."""
        self.answer, self.calls = answer, []

    @property
    def messages(self):
        """Имитация client.messages."""
        return self

    def create(self, **kw):
        """Имитация messages.create."""
        self.calls.append(kw)
        return type("M", (), {"content": [_Block(self.answer)]})()


def test_fact_guard_and_llm_fallback(np03):
    """Ответ LLM с числами не из фактов отбрасывается."""
    f = np03.forecasts[0]
    good = _FakeClient(f"Станок {f.machine_id}: риск {format_risk(f.risk)}, горизонт 24 ч.")
    out = explain_with_anthropic(np03, client=good)
    assert out[f.machine_id].startswith("[LLM]") and good.calls[0]["model"] == "claude-sonnet-5-5"
    assert explain_with_anthropic(np03, client=_FakeClient("Риск 97 процентов, станок M09.")) == {}
    assert not fact_guard("риск 0.99", "риск 0.123")


def test_report_json_roundtrip(np03):
    """Отчёт сериализуется и читается обратно; pr_auc — это Average Precision."""
    ForecastReport.model_validate_json(np03.model_dump_json())
    assert json.loads(np03.model_dump_json())["metrics"]["pr_auc_definition"].startswith("Average Precision")
