"""Сквозной пайплайн А6 v0: A08/A09 -> отсечка -> метки -> признаки -> split -> модель -> метрики -> 3 прогноза."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss

from cncplan.contracts.forecast import Factor, ForecastReport, MachineForecast, ModelInfo

from . import evaluate as ev
from .features import RU, feature_names, features_at
from .gaps import CADENCE_S, merge_readings, scan_quality
from .labels import H, active_failure
from .load import (HORIZON_H, HOUR, cut_events, cut_rows, fmt_ts, parse_ts, read_a08, read_a09, sha256_file,
                   Telemetry)
from .model import (FEATURE_SET_VERSION, build_points, contributions, cv_select_c, fit_model, labeled, level_of,
                    levels_from_oof, model_hash, split_points, xy)

DEFAULT_SPLIT = "2026-11-19T00:00:00+03:00"
DEFAULT_AS_OF_NP03 = "2026-11-28T09:00:00+03:00"
REQUIRED_MACHINES = ("M01", "M02", "M03")
STALE_FLAG_S = CADENCE_S           # отставание телеметрии > 3 ч — флаг
STALE_BLOCK_S = 2 * CADENCE_S      # > 6 ч — недостаточно данных


def _count_events(pts, events) -> int:
    return ev.event_metrics(pts, np.zeros(len(pts), bool), events)["events_total"]


def _model_info(pipe, names, C, table, pts, events, desc) -> ModelInfo:
    return ModelInfo(feature_set_version=FEATURE_SET_VERSION, features=names, C=C,
                     cv_ap_by_C={str(k): round(v, 6) for k, v in table.items()},
                     model_hash=model_hash(pipe, names, C), trained_on=desc, n_train=len(pts),
                     n_pos_train=int(sum(p.y for p in pts)), n_events_train=_count_events(pts, events))


def run_a6(a08: Path, a09: Path, as_of: str = DEFAULT_AS_OF_NP03, split: str = DEFAULT_SPLIT,
           new_readings: Path | None = None, calc_time: str | None = None) -> ForecastReport:
    as_of_s, split_s = parse_ts(as_of), parse_ts(split)
    rows = read_a08(a08)
    dq: dict = {"duplicates": [], "dropped_after_as_of": {}}
    base_cut = cut_rows(rows, as_of_s)
    labels_until = as_of_s
    inputs = {"a08_sha256": sha256_file(a08), "a09_sha256": sha256_file(a09)}
    if new_readings:
        new = read_a08(new_readings)
        rows, dq["duplicates"] = merge_readings(base_cut, new)
        inputs["new_readings_sha256"] = sha256_file(new_readings)
        # журнал A09 покрывает только базовую историю: метки новых строк недостоверны
        labels_until = max([r["ts"] for r in base_cut] or [as_of_s])
    dq["dropped_after_as_of"] = {"a08_rows": sum(1 for r in rows if r["ts"] > as_of_s)}
    rows = cut_rows(rows, as_of_s)
    events_all = read_a09(a09)
    dq["dropped_after_as_of"]["a09_events"] = sum(1 for e in events_all if e.start > as_of_s)
    events = cut_events(events_all, as_of_s)
    dq.update(scan_quality(rows))

    series = Telemetry(rows).series()
    machines = sorted(series)
    names = feature_names(machines)
    pts = build_points(series, events, machines, min(labels_until, as_of_s))

    # ---- валидационная модель (только train до границы) ----
    train, val = split_points(pts, split_s, train_inclusive=True)
    train_strict, _ = split_points(pts, split_s, train_inclusive=False)
    C, table, oof, _ = cv_select_c(train)
    levels = levels_from_oof(oof)
    vpipe = fit_model(train, C)
    vinfo = _model_info(vpipe, names, C, table, train, events,
                        f"t+24ч <= {split}; валидация t >= {split} и t+24ч <= конца покрытия A09")
    metrics: dict = {"n_train": len(train), "n_val": len(val), "n_val_pos": int(sum(p.y for p in val)),
                     "n_train_strict_lt_split": len(train_strict),
                     "n_pos_train_strict_lt_split": int(sum(p.y for p in train_strict)),
                     "events_val": _count_events(val, events) if val else 0}
    base: dict = {}
    if val:
        Xv, yv = xy(val)
        pv = vpipe.predict_proba(Xv)[:, 1]
        high = pv >= levels["high"]
        med = pv >= levels["medium"]
        ap = ev.safe(average_precision_score, yv, pv)
        blk = ev.score_block(val, pv, high, events)
        metrics.update({
            "pr_auc": ap, "pr_auc_definition": "Average Precision (sklearn average_precision_score), не трапециевидная AUC",
            "pr_auc_prior": float(yv.mean()), "pr_auc_ci90_bootstrap_by_day": ev.bootstrap_ap(val, pv),
            "roc_auc": blk["roc_auc"], "brier": float(brier_score_loss(yv, pv)),
            "event_recall_high": blk["event_recall"], "events_total": blk["events_total"],
            "events_detected_high": blk["events_detected"], "lead_time_h_median_high": blk["lead_time_h_median"],
            "lead_time_h_min_high": blk["lead_time_h_min"], "false_high_episodes": blk["false_episodes"],
            "false_high_per_machine_week": blk["false_episodes_per_machine_week"],
            "machine_weeks_val": blk["machine_weeks"],
            "high_alert_share_val": float(high.mean()), "medium_or_high_share_val": float(med.mean()),
            "events_detail_high": ev.event_metrics(val, high, events)["events"],
            "event_recall_medium_or_high": ev.event_metrics(val, med, events)["event_recall"],
            "false_medium_or_high_per_machine_week": ev.event_metrics(val, med, events)["false_episodes_per_machine_week"],
            "episode_rule": "тревоги станка с разрывом <= 6 ч объединяются; эпизод ложный, если в нём нет точки y=1; "
                            "знаменатель — n_val × 3 ч / 168 ч",
        })
        base = ev.baselines(train, val, events)

    # ---- итоговая (inference) модель: refit на всех размеченных точках ----
    lab = labeled(pts)
    C2, table2, oof2, _ = cv_select_c(lab)
    levels2 = levels_from_oof(oof2)
    levels2["chosen_on"] = "OOF расширяющегося CV по всем размеченным точкам (t+24ч <= конец покрытия A09)"
    ipipe = fit_model(lab, C2)
    iinfo = _model_info(ipipe, names, C2, table2, lab, events, "все размеченные точки с полным 24-ч окном (refit)")

    # ---- прогнозы ----
    calc = calc_time or as_of
    horizon_end = fmt_ts(as_of_s + H)
    forecasts, questions = [], []
    for m in sorted(set(REQUIRED_MACHINES) | set(series)):
        forecasts.append(_forecast_machine(m, series.get(m), events, as_of_s, calc, as_of, horizon_end,
                                           machines, names, ipipe, levels2))
        if forecasts[-1].question:
            questions.append(forecasts[-1].question)
    for r in dq["operating_hours_resets"]:
        questions.append(f"{r['machine_id']}: наработка уменьшилась в {r['at']} ({r['hours_before']} → {r['hours_after']} ч). "
                         "Подтвердите замену/сброс счётчика; приращение на стыке считалось пропуском.")

    rid = hashlib.sha256(json.dumps({"as_of": as_of, "split": split, "inputs": inputs,
                                     "model": iinfo.model_hash, "levels": levels2}, sort_keys=True).encode()).hexdigest()
    inputs.update({"result_id": rid, "labels_until": fmt_ts(min(labels_until, as_of_s))})
    return ForecastReport(
        as_of=as_of, split=split, model=vinfo, inference_model=iinfo, metrics=metrics, baselines=base,
        levels={"validation_model": levels, "inference_model": levels2}, forecasts=forecasts,
        data_quality=dq, inputs=inputs, questions=questions,
        assumptions=[
            "Данные A08/A09 синтетические (SYNTHETIC).",
            "Уровни: high — верхние 10 %, medium — следующие 20 % OOF-рисков (допущение «бюджет тревог»); "
            "доля тревог на новых данных измеряется отдельно.",
            "Граница train: t+24ч <= split (U09); строгий вариант t+24ч < split приведён в metrics (…_strict_lt_split).",
            "Метрики относятся к валидационной модели (обучена до split); прогноз выдаёт refit-модель inference_model.",
            "calc_time по умолчанию равно as_of (детерминизм); ended_at после as_of скрывается.",
            "Топ-факторы — вклады coef×z в логит LR, а не физическая причина отказа.",
            "Сеть и LLM в расчёте риска не участвуют.",
        ])


def _forecast_machine(m, s, events, as_of_s, calc, as_of, horizon_end, machines, names, pipe, levels) -> MachineForecast:
    base = dict(machine_id=m, calc_time=calc, as_of=as_of, horizon_h=HORIZON_H, horizon_end=horizon_end)

    def unknown(status, flag, q):
        return MachineForecast(**base, risk=None, level="unknown", status=status, data_flags=[flag], question=q)

    if s is None or len(s) == 0 or int(s.ts[0]) > as_of_s:
        return unknown("insufficient_data", "no_telemetry",
                       f"{m}: нет показаний до {as_of}; риск не рассчитан. Считать станок непроверенным и уточнить состояние.")
    idx = int(np.searchsorted(s.ts, as_of_s, side="right")) - 1
    last_ts = int(s.ts[idx])
    lag = as_of_s - last_ts
    state = s.state[idx] if lag == 0 else None
    if (s.state[idx] == "FAILURE" and lag <= STALE_BLOCK_S) or active_failure(events, m, as_of_s, state):
        return unknown("in_failure", "in_failure_at_as_of",
                       f"{m}: на {as_of} отказ активен; вероятность нового отказа не считается. "
                       "Станок недоступен до восстановления — подтвердите срок.")
    if lag > STALE_BLOCK_S:
        return unknown("insufficient_data", "stale_telemetry",
                       f"{m}: последнее показание {fmt_ts(last_ts)}, отставание {lag / HOUR:.0f} ч; риск не рассчитан.")
    x, flags = features_at(s, as_of_s, machines)
    if x is None:
        return unknown("insufficient_data", "insufficient_history",
                       f"{m}: истории меньше 24 ч; риск не рассчитан.")
    if m not in machines:
        flags.append("machine_not_in_training")
    if lag > STALE_FLAG_S:
        flags.append("stale_telemetry")
    risk = float(pipe.predict_proba(x.reshape(1, -1))[:, 1][0])
    contrib = [c for c in contributions(pipe, x, names) if not c[0].startswith("machine_")]
    top = sorted(contrib, key=lambda c: -c[2])[:3]
    return MachineForecast(
        **base, risk=float(f"{min(max(risk, 1e-12), 1 - 1e-12):.12g}"), level=level_of(risk, levels), status="ok",
        top_factors=[Factor(feature=n, label_ru=RU[n], value=round(v, 6), contribution=round(c, 6)) for n, v, c in top],
        data_flags=flags)
