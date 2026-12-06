"""Сквозной пайплайн A6: A08/A09 -> отсечка -> метки -> признаки -> split -> модель -> метрики -> прогнозы.

Список станков и момент прогноза приходят снаружи (из комплекта и Задания), в коде их нет.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

import numpy as np
from sklearn.metrics import brier_score_loss

from cncplan.contracts.common import Question
from cncplan.contracts.forecast import Factor, ForecastReport, MachineForecast, ModelInfo, format_risk

from . import evaluate as ev
from .features import RU, feature_names, features_at
from .gaps import CADENCE_S, merge_readings, scan_quality
from .labels import H
from .load import (
    HORIZON_H,
    HOUR,
    Event,
    Series,
    Telemetry,
    active_failure_id,
    cut_events,
    cut_rows,
    data_types,
    fmt_ts,
    parse_ts,
    read_a08,
    read_a09,
    sha256_file,
)
from .model import (
    FEATURE_SET_VERSION,
    build_points,
    contributions,
    cv_select_c,
    fit_model,
    labeled,
    level_of,
    levels_from_oof,
    model_hash,
    split_points,
    xy,
)
from .status import STALE_BLOCK_S, failure_status

# Граница основной проверки из правила U09 ТЗ — общая для всех комплектов, не параметр детали.
DEFAULT_SPLIT = "2026-11-19T00:00:00+03:00"
STALE_FLAG_S = CADENCE_S  # отставание телеметрии > 3 ч — флаг
LEVEL_NAMES = ("low", "medium", "high")


def question(subject: str, code: str, text: str, clarify: str, default: str, severity: str = "warn") -> Question:
    """Вопрос технологу от A6; subject — станок или MODEL для вопросов о модели в целом."""
    return Question(
        qid=f"A6-{subject}-{code}",
        origin_agent="A6",
        severity=severity,
        text=text,
        what_to_clarify=clarify,
        default_assumed=default,
    )


def _iso(value: str | datetime) -> str:
    """Момент времени в ISO-строку (datetime из Задания или строка CLI)."""
    return value.isoformat() if isinstance(value, datetime) else str(value)


def _count_events(pts, events) -> int:
    """Число отдельных отказов, попавших в окна (t, t+24ч] переданных точек."""
    return ev.event_metrics(pts, np.zeros(len(pts), bool), events)["events_total"]


def _model_info(pipe, names, C, table, pts, events, desc) -> ModelInfo:
    """Паспорт обученной модели для отчёта."""
    return ModelInfo(
        feature_set_version=FEATURE_SET_VERSION,
        features=names,
        C=C,
        cv_ap_by_C={str(k): round(v, 6) for k, v in table.items()},
        model_hash=model_hash(pipe, names, C),
        trained_on=desc,
        n_train=len(pts),
        n_pos_train=int(sum(p.y for p in pts)),
        n_events_train=_count_events(pts, events),
    )


def _train(pts) -> tuple | None:
    """Подбор C на временном CV, пороги уровней по OOF и обучение модели.

    None — во временном CV нет ни одного фолда с отказами (мало истории): модель не строится.
    """
    if not pts:
        return None
    try:
        C, table, oof, oof_pts = cv_select_c(pts)
    except ValueError:
        return None
    levels = levels_from_oof(oof, np.array([p.y for p in oof_pts]))
    return C, table, levels, fit_model(pts, C)


def _failure_rate_by_level(pts, risks: np.ndarray, levels: dict) -> dict[str, str]:
    """Фактическая доля отказов в каждом уровне на периоде проверки: «отказов/точек»."""
    out = {}
    names = [level_of(r, levels) for r in risks]
    for name in LEVEL_NAMES:
        ys = [p.y for p, lv in zip(pts, names, strict=True) if lv == name]
        out[name] = f"{sum(ys)}/{len(ys)}"
    return out


def levels_text(levels: dict) -> str:
    """Человеческое описание границ уровней для A07_02 (печатает A5)."""
    lv = levels.get("inference_model")
    if not lv:
        return "Границы уровней не определены: модель не построена."
    text = (
        f"low: риск < {format_risk(lv['medium'])}; medium: {format_risk(lv['medium'])} ≤ риск < "
        f"{format_risk(lv['high'])}; high: риск ≥ {format_risk(lv['high'])}. "
        f"Пороги — квантили OOF-рисков временного CV (бюджет тревог: high — верхние "
        f"{lv['high_share']:.0%}, medium — следующие {lv['medium_share']:.0%}); это ранги риска, "
        "а не калиброванные вероятности."
    )
    rate = (levels.get("validation_model") or {}).get("val_failure_rate")
    if rate:
        text += (
            " На периоде проверки (пороги валидационной модели) отказ в следующие 24 ч был: "
            f"low {rate['low']}, medium {rate['medium']}, high {rate['high']}."
        )
    if lv.get("degenerate"):
        text += f" Пороги ненадёжны: в OOF всего {lv['n_oof_pos']} точек с отказом" + (
            " и полоса medium пуста." if lv["medium"] >= lv["high"] else "."
        )
    return text


def run_a6(
    a08: Path,
    a09: Path,
    as_of: str | datetime,
    machines: list[str],
    *,
    split: str = DEFAULT_SPLIT,
    new_readings: Path | None = None,
    calc_time: datetime | str | None = None,
) -> ForecastReport:
    """Прогноз риска нового FAILURE в (as_of, as_of+24ч] для каждого станка из machines.

    Берутся только строки A08 с timestamp ≤ as_of и события A09 с started_at ≤ as_of (U09).
    Валидационная модель учится на точках с t+24ч < split и проверяется на t ≥ split;
    прогноз выдаёт модель, переобученная на всех размеченных точках. Если проверить модель
    нечем, риск не выдаётся: станки получают status insufficient_data и вопрос технологу.
    """
    as_of_s, split_s = parse_ts(_iso(as_of)), parse_ts(split)
    as_of_txt = fmt_ts(as_of_s)
    rows = read_a08(a08)
    dq: dict = {"duplicates": [], "dropped_after_as_of": {}}
    base_cut = cut_rows(rows, as_of_s)
    labels_until = as_of_s
    inputs = {"a08_sha256": sha256_file(a08), "a09_sha256": sha256_file(a09), "machines": list(machines)}
    data_files = [a08, a09]
    if new_readings:
        new = read_a08(new_readings)
        rows, dq["duplicates"] = merge_readings(base_cut, new)
        inputs["new_readings_sha256"] = sha256_file(new_readings)
        data_files.append(new_readings)
        # журнал A09 покрывает только базовую историю: метки новых строк недостоверны
        labels_until = max([r["ts"] for r in base_cut] or [as_of_s])
    dq["dropped_after_as_of"] = {"a08_rows": sum(1 for r in rows if r["ts"] > as_of_s)}
    rows = cut_rows(rows, as_of_s)
    events_all = read_a09(a09)
    dq["dropped_after_as_of"]["a09_events"] = sum(1 for e in events_all if e.start > as_of_s)
    events = cut_events(events_all, as_of_s)
    dq.update(scan_quality(rows))

    series = Telemetry(rows).series()
    dq["machines_without_forecast"] = sorted(set(series) - set(machines))
    series_ids = sorted(series)
    names = feature_names(series_ids)
    labels_until = min(labels_until, as_of_s)
    pts = build_points(series, events, series_ids, labels_until)

    # ---- валидационная модель (только train до границы) ----
    train, val = split_points(pts, split_s)
    metrics: dict = {
        "n_train": len(train),
        "n_val": len(val),
        "n_val_pos": int(sum(p.y for p in val)),
        "n_train_strict_lt_split": len(train),
        "n_pos_train_strict_lt_split": int(sum(p.y for p in train)),
        "events_val": _count_events(val, events) if val else 0,
    }
    validation = _train(train) if val else None
    problem = None
    if not val:
        problem = (
            f"нет периода проверки: точек с t ≥ {split} и полным 24-ч окном до "
            f"{fmt_ts(labels_until)} нет (момент прогноза раньше границы U09 или сразу после неё)"
        )
    elif validation is None:
        problem = f"до границы {split} в истории слишком мало отказов для временного CV"

    vinfo, base = None, {}
    levels: dict = {}
    if validation:
        C, table, vlevels, vpipe = validation
        vinfo = _model_info(
            vpipe,
            names,
            C,
            table,
            train,
            events,
            f"t+24ч < {split}; валидация t >= {split} и t+24ч <= конца покрытия A09",
        )
        Xv, yv = xy(val)
        pv = vpipe.predict_proba(Xv)[:, 1]
        high = pv >= vlevels["high"]
        med = pv >= vlevels["medium"]
        blk = ev.score_block(val, pv, high, events)
        vlevels["val_failure_rate"] = _failure_rate_by_level(val, pv, vlevels)
        levels["validation_model"] = vlevels
        metrics.update(
            {
                "pr_auc": blk["average_precision"],
                "pr_auc_definition": "Average Precision (sklearn average_precision_score), не трапециевидная AUC",
                "pr_auc_prior": float(yv.mean()),
                "pr_auc_ci90_bootstrap_by_day": ev.bootstrap_ap(val, pv),
                "roc_auc": blk["roc_auc"],
                "brier": float(brier_score_loss(yv, pv)),
                "event_recall_high": blk["event_recall"],
                "events_total": blk["events_total"],
                "events_detected_high": blk["events_detected"],
                "lead_time_h_median_high": blk["lead_time_h_median"],
                "lead_time_h_min_high": blk["lead_time_h_min"],
                "false_high_episodes": blk["false_episodes"],
                "false_high_per_machine_week": blk["false_episodes_per_machine_week"],
                "machine_weeks_val": blk["machine_weeks"],
                "high_alert_share_val": float(high.mean()),
                "medium_or_high_share_val": float(med.mean()),
                "events_detail_high": ev.event_metrics(val, high, events)["events"],
                "event_recall_medium_or_high": ev.event_metrics(val, med, events)["event_recall"],
                "false_medium_or_high_per_machine_week": ev.event_metrics(val, med, events)[
                    "false_episodes_per_machine_week"
                ],
                "episode_rule": "тревоги станка с разрывом <= 6 ч объединяются; "
                "эпизод ложный, если в нём нет точки y=1; "
                "знаменатель — n_val × 3 ч / 168 ч",
            }
        )
        if metrics["pr_auc"] is None:
            metrics["pr_auc_note"] = (
                "в периоде проверки нет ни одного отказа: AP и ROC-AUC не определены "
                "(это не «ноль», модель просто нечем проверить); Brier и ложные тревоги посчитаны"
            )
        base = ev.baselines(train, val, events)

    # ---- итоговая (inference) модель: refit на всех размеченных точках ----
    lab = labeled(pts)
    inference = _train(lab) if problem is None else None
    if problem is None and inference is None:
        problem = "в размеченной истории слишком мало отказов для временного CV"
    iinfo, ipipe = None, None
    if inference:
        C2, table2, levels2, ipipe = inference
        levels2["chosen_on"] = "OOF расширяющегося CV по всем размеченным точкам (t+24ч <= конец покрытия A09)"
        levels["inference_model"] = levels2
        iinfo = _model_info(ipipe, names, C2, table2, lab, events, "все размеченные точки с полным 24-ч окном (refit)")
    if problem:
        metrics["not_validated"] = problem
    levels["summary"] = levels_text(levels)

    # ---- прогнозы ----
    horizon_end = fmt_ts(as_of_s + H)
    trained = {p.machine for p in lab}
    forecasts, questions = [], []
    for m in machines:
        forecast, q = _forecast_machine(
            m,
            series.get(m),
            events,
            as_of_s,
            calc_time,
            horizon_end,
            series_ids,
            names,
            ipipe,
            levels.get("inference_model"),
            trained,
            problem,
        )
        forecasts.append(forecast)
        if q:
            questions.append(q)
    if problem:
        questions.append(
            question(
                "MODEL",
                "NOT_VALIDATED",
                f"Риск отказа на {as_of_txt} не рассчитан ни для одного станка: {problem}.",
                "Подтвердите момент прогноза или дайте историю A08/A09, в которой есть отказы до и после "
                f"границы проверки {split}.",
                "Все станки получают уровень unknown; A3 не считает его нулевым риском.",
            )
        )
    elif levels["inference_model"]["degenerate"]:
        questions.append(
            question(
                "MODEL",
                "LEVELS",
                f"Границы уровней риска ненадёжны: {levels_text({'inference_model': levels['inference_model']})}",
                "Задайте пороги medium и high вручную или подтвердите текущие.",
                "Используются квантильные пороги из отчёта; уровни сравниваются только между станками.",
                "info",
            )
        )
    for r in dq["operating_hours_resets"]:
        if r["machine_id"] in machines:
            questions.append(
                question(
                    r["machine_id"],
                    "HOURS_RESET",
                    f"{r['machine_id']}: наработка operating_hours_h уменьшилась между {r['from']} и {r['at']} "
                    f"({r['hours_before']} → {r['hours_after']} ч). Стык зафиксирован как разрыв ряда наработки.",
                    f"Был ли у {r['machine_id']} сброс счётчика или замена узла/контроллера в этот период?",
                    "Приращение наработки через стык считается пропуском (заполняется медианой train); "
                    "остальные признаки считаются как обычно.",
                )
            )

    dtype = data_types(*data_files)
    rid = hashlib.sha256(
        json.dumps(
            {
                "as_of": as_of_txt,
                "split": split,
                "inputs": inputs,
                "model": iinfo.model_hash if iinfo else None,
                "levels": levels.get("inference_model"),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    inputs.update({"result_id": rid, "labels_until": fmt_ts(labels_until)})
    return ForecastReport(
        agent="A6",
        data_type=dtype,
        as_of=as_of_txt,
        split=split,
        model=vinfo,
        inference_model=iinfo,
        metrics=metrics,
        baselines=base,
        levels=levels,
        forecasts=forecasts,
        data_quality=dq,
        inputs=inputs,
        questions=questions,
        assumptions=_assumptions(dtype, levels, problem),
    )


def _assumptions(dtype: str | None, levels: dict, problem: str | None) -> list[str]:
    """Допущения отчёта: происхождение данных, уровни, разбиение, обработка разрывов наработки."""
    origin = (
        f"Тип данных A08/A09 по столбцу data_type: {dtype}."
        if dtype
        else "В A08/A09 нет столбца data_type: происхождение данных не указано."
    )
    out = [origin, "Уровни: " + levels["summary"]]
    if problem:
        out.append(f"Модель не проверена ({problem}): риск не выдаётся, уровни unknown.")
    out += [
        "Граница train: t+24ч < split (U09); то же правило применяется внутри временного CV.",
        "Метрики относятся к валидационной модели (обучена до split); прогноз выдаёт refit-модель inference_model.",
        "Если operating_hours_h уменьшается (например, на стыке истории и новых показаний), это фиксируется как "
        "разрыв ряда наработки: приращение через стык считается пропуском, остальные признаки не меняются; "
        "абсолютная наработка в признаки не входит.",
        "Время расчёта передаёт вызывающая команда. Момент отсечки as_of задаёт Задание или CLI.",
        "Топ-факторы — вклады coef×z в логит LR, а не физическая причина отказа.",
        "Сеть и LLM в расчёте риска не участвуют.",
    ]
    return out


def _forecast_machine(
    m: str,
    s: Series | None,
    events: list[Event],
    as_of_s: int,
    calc: datetime | str | None,
    horizon_end: str,
    series_ids: list[str],
    names: list[str],
    pipe,
    levels: dict | None,
    trained: set[str],
    problem: str | None,
) -> tuple[MachineForecast, Question | None]:
    """Прогноз одного станка и вопрос технологу, если риск не рассчитан или есть оговорка."""
    as_of = fmt_ts(as_of_s)
    base = {"machine_id": m, "calc_time": calc, "as_of": as_of, "horizon_h": HORIZON_H, "horizon_end": horizon_end}
    unknown_default = f"Риск {m} неизвестен (unknown): A3 не считает его нулевым и предпочитает станок с оценкой."

    def unknown(status, flag, code, text, clarify, default=unknown_default):
        """Прогноз без риска и соответствующий вопрос."""
        q = question(m, code, text, clarify, default)
        return MachineForecast(**base, risk=None, level="unknown", status=status, data_flags=[flag], question=text), q

    if event_id := active_failure_id(events, m, as_of_s):
        return failure_status(m, as_of_s, calc, f"событие A09 {event_id}")
    if s is None or len(s) == 0 or int(s.ts[0]) > as_of_s:
        return unknown(
            "insufficient_data",
            "no_telemetry",
            "NO_TELEMETRY",
            f"{m}: в A08 нет показаний до {as_of}; риск отказа на 24 ч не рассчитан.",
            f"Есть ли показания {m} (A08 или файл новых показаний) и в каком он состоянии на {as_of}?",
        )
    idx = int(np.searchsorted(s.ts, as_of_s, side="right")) - 1
    last_ts = int(s.ts[idx])
    lag = as_of_s - last_ts
    if s.state[idx] == "FAILURE" and lag <= STALE_BLOCK_S:
        return failure_status(m, as_of_s, calc, f"состояние FAILURE в A08 на {fmt_ts(last_ts)}")
    if lag > STALE_BLOCK_S:
        return unknown(
            "insufficient_data",
            "stale_telemetry",
            "STALE_TELEMETRY",
            f"{m}: последнее показание {fmt_ts(last_ts)}, отставание {lag / HOUR:.0f} ч "
            f"(допустимо ≤ {STALE_BLOCK_S / HOUR:.0f} ч); риск не рассчитан.",
            f"Почему нет показаний {m} после {fmt_ts(last_ts)} и работает ли станок?",
        )
    x, flags = features_at(s, as_of_s, series_ids)
    if x is None:
        return unknown(
            "insufficient_data",
            "insufficient_history",
            "SHORT_HISTORY",
            f"{m}: истории показаний до {as_of} меньше 24 ч; риск не рассчитан.",
            f"Есть ли более ранние показания {m}?",
        )
    if problem:
        return MachineForecast(
            **base,
            risk=None,
            level="unknown",
            status="insufficient_data",
            data_flags=["model_not_validated"],
            question=f"{m}: риск не рассчитан — {problem}.",
        ), None
    if lag > STALE_FLAG_S:
        flags.append("stale_telemetry")
    q = None
    if m not in trained:
        flags.append("machine_not_in_training")
        q = question(
            m,
            "NOT_IN_TRAINING",
            f"{m}: в размеченной истории A08/A09 нет точек этого станка; риск посчитан моделью, "
            "обученной на других станках.",
            f"Сопоставим ли {m} по конструкции и режимам со станками из истории?",
            "Риск используется как ориентир, индикатор станка в модели нулевой.",
            "info",
        )
    risk = float(pipe.predict_proba(x.reshape(1, -1))[:, 1][0])
    contrib = [c for c in contributions(pipe, x, names) if not c[0].startswith("machine_")]
    top = sorted(contrib, key=lambda c: -c[2])[:3]
    return MachineForecast(
        **base,
        risk=float(f"{min(max(risk, 1e-12), 1 - 1e-12):.12g}"),
        level=level_of(risk, levels),
        status="ok",
        top_factors=[Factor(feature=n, label_ru=RU[n], value=round(v, 6), contribution=round(c, 6)) for n, v, c in top],
        # Все признаки станка в порядке модели: экран сравнивает станки по одним и тем же строкам,
        # а не по своим трём главным. Дополнительное поле (MachineForecast допускает extra), контракт не меняется
        factors=[
            {"feature": n, "label_ru": RU[n], "value": round(v, 6), "contribution": round(c, 6)}
            for n, v, c in contrib
            if np.isfinite(v)
        ],
        data_flags=flags,
    ), q
