"""Метрики позднего периода: AP, ROC-AUC, Brier, события, упреждение, ложные эпизоды, бутстреп."""

from __future__ import annotations

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

from .features import BASE_FEATURES
from .labels import H
from .load import HOUR, Event
from .model import Point, xy

CADENCE = 3 * HOUR
MERGE_GAP = 2 * CADENCE  # соседние тревоги (разрыв до 6 ч) объединяются в один эпизод
DAY = 24 * HOUR


def safe(f, y_true, score) -> float | None:
    """Метрика по меткам y_true; None, если в выборке один класс и метрика не определена.

    Без этой проверки sklearn для выборки без отказов возвращает AP = 0.0 с предупреждением,
    и в отчёт попадал бы «ноль», хотя модель просто нечем проверить.
    """
    if len(set(np.asarray(y_true).tolist())) < 2:
        return None
    return float(f(y_true, score))


def event_metrics(pts: list[Point], alert: np.ndarray, events: list[Event]) -> dict:
    """Событийные метрики по тревожным точкам.

    * событие — отдельный FAILURE, попавший в окно (t, t+24ч] хотя бы одной оценочной точки;
    * найдено, если хотя бы одна тревожная точка того же станка имеет его в своём окне;
    * упреждение — разница между началом отказа и самой ранней такой тревогой;
    * эпизод — серия тревог станка с разрывом <= 6 ч; ложный, если в нём нет ни одной точки y=1;
    * знаменатель «станко-недели» = число оценочных точек × 3 ч / 168 ч.
    """
    fails = [e for e in events if e.type == "FAILURE"]
    found, lead, total = 0, [], 0
    detail = []
    for e in fails:
        cover = [i for i, p in enumerate(pts) if p.machine == e.machine_id and p.t < e.start <= p.t + H]
        if not cover:
            continue
        total += 1
        hits = [pts[i].t for i in cover if alert[i]]
        if hits:
            found += 1
            lead.append((e.start - min(hits)) / HOUR)
        detail.append(
            {
                "event_id": e.event_id,
                "machine_id": e.machine_id,
                "detected": bool(hits),
                "lead_h": (e.start - min(hits)) / HOUR if hits else None,
            }
        )
    eps_total = eps_false = 0
    for m in sorted({p.machine for p in pts}):
        idx = [i for i, p in enumerate(pts) if p.machine == m]
        prev_t = None
        episodes: list[list[int]] = []
        for i in idx:
            if not alert[i]:
                continue
            if prev_t is not None and pts[i].t - prev_t <= MERGE_GAP:
                episodes[-1].append(i)
            else:
                episodes.append([i])
            prev_t = pts[i].t
        for ep in episodes:
            eps_total += 1
            eps_false += int(not any(pts[i].y == 1 for i in ep))
    weeks = len(pts) * CADENCE / HOUR / 168
    return {
        "events_total": total,
        "events_detected": found,
        "event_recall": f"{found}/{total}",
        "lead_time_h_median": float(np.median(lead)) if lead else None,
        "lead_time_h_min": float(min(lead)) if lead else None,
        "alert_episodes": eps_total,
        "false_episodes": eps_false,
        "false_episodes_per_machine_week": round(eps_false / weeks, 4) if weeks else None,
        "machine_weeks": round(weeks, 3),
        "events": detail,
    }


def bootstrap_ap(pts: list[Point], score: np.ndarray, n: int = 1000, seed: int = 0) -> list[float] | None:
    """90 % интервал AP бутстрепом по суткам (повторная выборка суток с возвращением)."""
    days: dict[int, list[int]] = {}
    for i, p in enumerate(pts):
        days.setdefault(p.t // DAY, []).append(i)
    keys = sorted(days)
    y = np.array([p.y for p in pts])
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n):
        idx = np.concatenate([days[keys[k]] for k in rng.integers(0, len(keys), len(keys))])
        if y[idx].sum() == 0:
            continue
        vals.append(average_precision_score(y[idx], score[idx]))
    return [round(float(np.quantile(vals, 0.05)), 4), round(float(np.quantile(vals, 0.95)), 4)] if vals else None


def score_block(pts: list[Point], score: np.ndarray, alert: np.ndarray, events: list[Event]) -> dict:
    """AP, ROC-AUC и событийные метрики одного набора оценок на периоде проверки."""
    y = np.array([p.y for p in pts])
    out = {"average_precision": safe(average_precision_score, y, score), "roc_auc": safe(roc_auc_score, y, score)}
    out.update({k: v for k, v in event_metrics(pts, alert, events).items() if k != "events"})
    return out


def baselines(train: list[Point], val: list[Point], events: list[Event]) -> dict:
    """Бейзлайны: постоянная априорная частота; правила warn_sum_24h >= q и vib_ratio_7d >= q (q — по train)."""
    Xt, yt = xy(train)
    Xv, yv = xy(val)
    prior = float(yt.mean())
    out = {
        "prior": {
            "constant_risk": round(prior, 4),
            "average_precision": safe(average_precision_score, yv, np.full(len(yv), prior)),
            "brier": float(brier_score_loss(yv, np.full(len(yv), prior))),
        }
    }
    for name, feat in (("warning_rule", "warn_sum_24h"), ("vibration_rule", "vib_ratio_7d")):
        j = BASE_FEATURES.index(feat)
        st = np.nan_to_num(Xt[:, j], nan=0.0)
        sv = np.nan_to_num(Xv[:, j], nan=0.0)
        best_q, best_f1 = None, -1.0
        for q in sorted(set(st.tolist())):  # порог — максимум F1 на train
            a = st >= q
            tp = int((a & (yt == 1)).sum())
            f1 = 2 * tp / max(int(a.sum()) + int((yt == 1).sum()), 1)
            if f1 > best_f1 + 1e-12:
                best_q, best_f1 = q, f1
        blk = score_block(val, sv, sv >= best_q, events)
        blk.update({"feature": feat, "threshold_from_train": float(best_q), "train_f1": round(best_f1, 4)})
        out[name] = blk
    return out
