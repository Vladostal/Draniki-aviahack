"""Тесты А6 v0: метки U08, границы U09, отсутствие утечки, сброс счётчика, контракт для А3."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from cncplan.agents.a6_forecast import run_a6
from cncplan.agents.a6_forecast.a3_adapter import choose_machine
from cncplan.agents.a6_forecast.features import features_at
from cncplan.agents.a6_forecast.labels import H, label_point
from cncplan.agents.a6_forecast.llm_text import explain_with_anthropic, fact_guard
from cncplan.agents.a6_forecast.load import (Event, Telemetry, cut_events, fmt_ts, parse_ts, read_a08, read_a09)
from cncplan.agents.a6_forecast.model import build_points, split_points
from cncplan.contracts.forecast import ForecastReport, MachineForecast

ROOT = Path(__file__).resolve().parents[1]
ML = ROOT / "data/03_Новые_детали_и_чертежи/00_Общие_материалы/04_Данные_ML"
A08, A09 = ML / "!A08_История_показаний.csv", ML / "!A09_Журнал_событий.csv"
AS_OF = "2026-11-28T09:00:00+03:00"
T0 = parse_ts("2026-11-10T12:00:00+03:00")


def ev(kind, start_h, end_h=None, m="M01"):
    return Event("E", m, T0 + start_h * 3600, None if end_h is None else T0 + end_h * 3600, kind)


# ---------- метки U08 ----------
def test_label_boundaries_left_open_right_closed():
    assert label_point([ev("FAILURE", 24)], "M01", T0) == 1            # start == t+24ч входит
    assert label_point([ev("FAILURE", 24.0001 * 1)], "M01", T0) == 0   # чуть позже окна
    assert label_point([ev("FAILURE", 0, 5)], "M01", T0 - 3 * 3600) == 1  # t < start
    assert label_point([ev("FAILURE", 0, 5)], "M01", T0) is None       # start == t: уже активный отказ


def test_label_active_failure_excluded_and_open_event():
    f = [ev("FAILURE", -2, 3)]
    assert label_point(f, "M01", T0) is None
    assert label_point(f, "M01", T0 + 3 * 3600) is not None            # end не включается
    assert label_point([ev("FAILURE", -2, None)], "M01", T0 + 99 * 3600) is None   # событие ещё идёт
    assert label_point([], "M01", T0, state="FAILURE") is None          # по состоянию в телеметрии


def test_planned_maint_and_other_stop_are_not_positive():
    for kind in ("PLANNED_MAINT", "OTHER_STOP"):
        assert label_point([ev(kind, 10, 13)], "M01", T0) == 0
    assert label_point([ev("PLANNED_MAINT", 10, 13)], "M01", T0, state="PLANNED_MAINT") == 0  # точка не исключается
    assert label_point([ev("FAILURE", 10, 13, m="M02")], "M01", T0) == 0   # другой станок


# ---------- отсечка и утечка ----------
def test_cut_events_hides_future_end():
    e = Event("E", "M01", T0, T0 + 5 * 3600, "FAILURE")
    out = cut_events([e, Event("F", "M01", T0 + 9 * 3600, T0 + 10 * 3600, "FAILURE")], T0 + 3600)
    assert len(out) == 1 and out[0].end is None


def _series():
    rows = [r for r in read_a08(A08)]
    return Telemetry(rows).series()


def test_features_do_not_depend_on_future_rows():
    s = _series()["M02"]
    machines = ["M01", "M02", "M03"]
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
    as_of = parse_ts(AS_OF)
    rows = read_a08(A08)
    with A08.open(encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        data = list(rd)
        cols = rd.fieldnames
    for r in data:
        if parse_ts(r["timestamp"]) > as_of:
            r.update(state="FAILURE", vibration_rms_mm_s="99", spindle_temp_c="999", warning_count="50")
    p8 = tmp_path / "a08.csv"
    with p8.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows(data)
    with A09.open(encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        ev9 = list(rd)
        cols9 = rd.fieldnames
    for r in ev9:   # меняем только будущее: конец событий, идущих через as_of, и события после as_of
        if parse_ts(r["started_at"]) > as_of:
            r["event_type"] = "FAILURE"
        elif parse_ts(r["ended_at"]) > as_of:
            r["ended_at"] = "2026-12-31T00:00:00+03:00"
    ev9.append({**ev9[0], "event_id": "X", "started_at": "2026-11-29T00:00:00+03:00", "ended_at": "2026-11-29T05:00:00+03:00",
                "event_type": "FAILURE"})
    p9 = tmp_path / "a09.csv"
    with p9.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols9)
        w.writeheader()
        w.writerows(ev9)
    return p8, p9


@pytest.fixture(scope="module")
def np03():
    return run_a6(A08, A09, AS_OF)


def test_future_rows_do_not_change_forecast(tmp_path, np03):
    p8, p9 = _copy_with_future_scrambled(tmp_path)
    rep = run_a6(p8, p9, AS_OF)
    assert [f.model_dump() for f in rep.forecasts] == [f.model_dump() for f in np03.forecasts]
    assert rep.model.model_hash == np03.model.model_hash
    assert rep.metrics["pr_auc"] == np03.metrics["pr_auc"]


# ---------- разбиение U09 ----------
def test_split_has_complete_windows():
    as_of, split = parse_ts(AS_OF), parse_ts("2026-11-19T00:00:00+03:00")
    series = _series()
    series = Telemetry([r for r in read_a08(A08) if r["ts"] <= as_of]).series()
    events = cut_events(read_a09(A09), as_of)
    pts = build_points(series, events, sorted(series), as_of)
    tr, va = split_points(pts, split)
    assert all(p.t + H <= split for p in tr)
    assert all(p.t >= split and p.t + H <= as_of for p in va)
    trs, _ = split_points(pts, split, train_inclusive=False)
    assert len(tr) - len(trs) == 3                       # три точки ровно на границе
    assert all(p.y is not None and p.skip is None for p in tr + va)


# ---------- сквозной прогноз NP-03 ----------
def test_np03_three_forecasts(np03):
    assert [f.machine_id for f in np03.forecasts] == ["M01", "M02", "M03"]
    for f in np03.forecasts:
        assert f.as_of == AS_OF and f.calc_time and f.horizon_h == 24
        assert f.horizon_end == "2026-11-29T09:00:00+03:00"
        assert f.status == "ok" and 0 <= f.risk <= 1 and f.level in ("low", "medium", "high")
        assert len(f.top_factors) == 3


def test_np03_counts_and_metrics(np03):
    m = np03.metrics
    assert (m["n_train"], np03.model.n_pos_train, np03.model.n_events_train) == (1083, 168, 21)
    assert m["n_train_strict_lt_split"] == 1080
    assert (m["n_val"], m["n_val_pos"], m["events_val"]) == (195, 32, 4)
    assert m["pr_auc"] > 5 * m["pr_auc_prior"]
    assert m["pr_auc"] > np03.baselines["warning_rule"]["average_precision"]
    assert m["events_total"] == 4 and m["event_recall_high"].endswith("/4")


def test_risk_never_serialized_as_exact_zero_or_one(np03):
    assert all(0.0 < f.risk < 1.0 for f in np03.forecasts)


def test_a07_02_rows_have_level_bounds_and_data_quality(np03):
    from cncplan.agents.a6_forecast.report import a07_02_rows
    rows = a07_02_rows(np03)
    assert len(rows) == 3 and all("Границы уровней" in r and "Качество данных" in r for r in rows)


def test_deterministic(np03):
    again = run_a6(A08, A09, AS_OF)
    assert again.inputs["result_id"] == np03.inputs["result_id"]
    assert again.inference_model.model_hash == np03.inference_model.model_hash
    assert again.model_dump_json() == np03.model_dump_json()


def test_result_identity_changes_with_as_of(np03):
    other = run_a6(A08, A09, "2026-11-26T12:00:00+03:00")
    assert other.inputs["result_id"] != np03.inputs["result_id"]


# ---------- активный отказ и контракт для А3 ----------
def test_active_failure_gives_explicit_null_risk():
    rep = run_a6(A08, A09, "2026-11-20T18:00:00+03:00")      # M01: FAILURE начался в as_of
    by = {f.machine_id: f for f in rep.forecasts}
    assert len(by) == 3
    assert by["M01"].risk is None and by["M01"].status == "in_failure" and by["M01"].level == "unknown"
    assert by["M01"].question and any("M01" in q for q in rep.questions)
    assert by["M02"].status == "ok"


def _fc(m, risk, level, status="ok"):
    return MachineForecast(machine_id=m, calc_time=AS_OF, as_of=AS_OF, horizon_end=AS_OF, risk=risk, level=level, status=status)


def _rep(*fcs, base):
    return base.model_copy(update={"forecasts": list(fcs)})


def test_a3_excludes_high_and_compares_risk(np03):
    r = _rep(_fc("M01", 0.9, "high"), _fc("M02", 0.2, "medium"), _fc("M03", 0.05, "low"), base=np03)
    c = choose_machine(["M01", "M02"], r)
    assert c.machine_id == "M02" and c.excluded_high == ["M01"] and "high" in c.risk_effect
    assert choose_machine(["M02", "M03"], r).machine_id == "M03"
    only_high = choose_machine(["M01"], r)
    assert only_high.machine_id == "M01"                    # замены нет — high не блокирует


def test_a3_unknown_risk_is_not_zero(np03):
    r = _rep(_fc("M01", None, "unknown", "in_failure"), _fc("M02", 0.3, "medium"), base=np03)
    assert choose_machine(["M01", "M02"], r).machine_id == "M02"
    assert choose_machine(["M01"], r).machine_id == "M01" and "не определён" in choose_machine(["M01"], r).risk_effect


def test_high_scenario_exists_for_a3_demo():
    rep = run_a6(A08, A09, "2026-11-26T09:00:00+03:00")      # за 3 ч до отказа M01 (E037 в 12:00)
    by = {f.machine_id: f for f in rep.forecasts}
    assert by["M01"].level == "high"
    c = choose_machine(["M01", "M02"], rep)
    assert c.machine_id != "M01" or by["M02"].level == "high"


# ---------- сброс счётчика наработки ----------
def test_operating_hours_reset_is_flagged(tmp_path):
    as_of = parse_ts(AS_OF)
    with A08.open(encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        data = list(rd)
        cols = rd.fieldnames
    hist = tmp_path / "hist.csv"
    new = tmp_path / "new.csv"
    cut = parse_ts("2026-11-28T00:00:00+03:00")
    h = [r for r in data if parse_ts(r["timestamp"]) < cut]
    n = [dict(r) for r in data if cut <= parse_ts(r["timestamp"]) <= as_of]
    for r in n:
        r["operating_hours_h"] = str(float(r["operating_hours_h"]) - 1000)   # счётчик сброшен
    for p, rows in ((hist, h), (new, n)):
        with p.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, cols)
            w.writeheader()
            w.writerows(rows)
    rep = run_a6(hist, A09, AS_OF, new_readings=new)
    resets = rep.data_quality["operating_hours_resets"]
    assert {r["machine_id"] for r in resets} == {"M01", "M02", "M03"}
    assert all(f.status == "ok" and "operating_hours_reset" in f.data_flags for f in rep.forecasts)
    assert any("наработка уменьшилась" in q for q in rep.questions)
    # метки по новым строкам не строятся: журнала A09 на этот период у нас нет в «новых показаниях»
    assert rep.inputs["labels_until"] == fmt_ts(max(parse_ts(r["timestamp"]) for r in h))


# ---------- LLM (Anthropic) ----------
class _Block:
    type = "text"
    def __init__(self, t): self.text = t


class _FakeClient:
    def __init__(self, answer): self.answer, self.calls = answer, []
    @property
    def messages(self): return self
    def create(self, **kw):
        self.calls.append(kw)
        return type("M", (), {"content": [_Block(self.answer)]})()


def test_fact_guard_and_llm_fallback(np03):
    f = np03.forecasts[0]
    good = _FakeClient(f"Станок {f.machine_id}: риск {f.risk:.3f}, горизонт 24 ч.")
    out = explain_with_anthropic(np03, client=good)
    assert out[f.machine_id].startswith("[LLM]") and good.calls[0]["model"] == "claude-sonnet-5-5"
    assert explain_with_anthropic(np03, client=_FakeClient("Риск 97 процентов, станок M09.")) == {}
    assert not fact_guard("риск 0.99", "риск 0.123")


def test_report_json_roundtrip(np03):
    ForecastReport.model_validate_json(np03.model_dump_json())
    assert json.loads(np03.model_dump_json())["metrics"]["pr_auc_definition"].startswith("Average Precision")
