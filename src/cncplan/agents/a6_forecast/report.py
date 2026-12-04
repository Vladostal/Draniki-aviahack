"""Запись результатов А6: 06_forecast.json (Envelope), a07_02_rows.csv, a6_metrics_report.md."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from cncplan.contracts.forecast import ForecastReport

AGENT_VERSION = "a6-0.1.0"
LEVEL_RU = {"low": "низкий", "medium": "средний", "high": "высокий", "unknown": "не определён"}


def envelope(rep: ForecastReport) -> dict:
    """Минимальная обёртка в духе Envelope[ForecastReport] (черновик до общих контрактов R5)."""
    return {"agent": rep.agent, "agent_version": AGENT_VERSION, "result_id": rep.inputs["result_id"],
            "payload": json.loads(rep.model_dump_json())}


def a07_02_rows(rep: ForecastReport, explain: dict[str, str] | None = None) -> list[dict]:
    """Строки формы A07_02: станок, горизонт, риск/уровень, ключевые признаки, влияние на рекомендацию.
    «Влияние на рекомендацию» заполняет А5 из decision.risk_effect (А3); здесь — пометка-источник."""
    rows = []
    lv = rep.levels["inference_model"]
    bounds = (f"low < {lv['medium']:.3g} ≤ medium < {lv['high']:.6g} ≤ high "
              f"(порог — по бюджету тревог: high 10 %, medium +20 % OOF)")
    dq = rep.data_quality
    dq_txt = (f"сбросов наработки: {len(dq['operating_hours_resets'])}; разрывов каденции: {len(dq['time_gaps'])}; "
              f"дублей: {len(dq['duplicates'])}")
    for f in rep.forecasts:
        if f.risk is None:
            risk_txt = f"нет оценки ({f.status})"
            feats = f.question or ""
        else:
            risk_txt = f"{'<0.001' if f.risk < 0.001 else format(f.risk, '.3f')} / {LEVEL_RU[f.level]}"
            feats = (explain or {}).get(f.machine_id) or "; ".join(
                f"{x.label_ru} = {x.value:g} (вклад {x.contribution:+.2f})" for x in f.top_factors)
        rows.append({"Станок ID": f.machine_id, "Горизонт, ч": f.horizon_h, "Время расчёта": f.calc_time,
                     "Риск 0–1 / уровень": risk_txt, "Ключевые признаки": feats, "Границы уровней": bounds,
                     "Качество данных": dq_txt + ("; флаги: " + ", ".join(f.data_flags) if f.data_flags else ""),
                     "Влияние на рекомендацию": "<заполняется А5 из decision.risk_effect (А3)>"})
    return rows


def metrics_markdown(rep: ForecastReport) -> str:
    m, b = rep.metrics, rep.baselines
    f = lambda v: "—" if v is None else (f"{v:.4f}" if isinstance(v, float) else str(v))
    L = [f"# Отчёт А6 · as_of = {rep.as_of}", "",
         f"result_id: `{rep.inputs['result_id']}`  ",
         f"Модель (валидация): `{rep.model.model_hash}` · C={rep.model.C} · признаков {len(rep.model.features)} ({rep.model.feature_set_version})  ",
         f"Модель (прогноз, refit): `{rep.inference_model.model_hash}` · C={rep.inference_model.C}", "",
         "## Разбиение", "",
         f"- граница: {rep.split}; train: t+24ч ≤ split → {m['n_train']} точек, {rep.model.n_pos_train} положительных, "
         f"{rep.model.n_events_train} отдельных отказов; строгий вариант t+24ч < split → {m['n_train_strict_lt_split']} точек, "
         f"{m['n_pos_train_strict_lt_split']} положительных",
         f"- проверка: t ≥ split и t+24ч ≤ конец покрытия A09 ({rep.inputs['labels_until']}) → {m['n_val']} точек, "
         f"{m['n_val_pos']} положительных, {m['events_val']} отдельных отказов", "",
         "## Метрики позднего периода (валидационная модель)", "",
         "| метрика | LogReg L2 | prior | правило предупреждений | правило вибрации |", "|---|---|---|---|---|"]
    if m.get("pr_auc") is not None or "pr_auc" in m:
        wr, vr, pr = b.get("warning_rule", {}), b.get("vibration_rule", {}), b.get("prior", {})
        L += [f"| Average Precision | {f(m['pr_auc'])} | {f(pr.get('average_precision'))} | {f(wr.get('average_precision'))} | {f(vr.get('average_precision'))} |",
              f"| ROC-AUC | {f(m['roc_auc'])} | — | {f(wr.get('roc_auc'))} | {f(vr.get('roc_auc'))} |",
              f"| Brier | {f(m['brier'])} | {f(pr.get('brier'))} | — | — |",
              f"| найдено отказов (high) | {m['event_recall_high']} | — | {wr.get('event_recall')} | {vr.get('event_recall')} |",
              f"| ложные эпизоды на станко-неделю | {f(m['false_high_per_machine_week'])} | — | {f(wr.get('false_episodes_per_machine_week'))} | {f(vr.get('false_episodes_per_machine_week'))} |",
              "", f"AP — это Average Precision; уровень угадывания = доля положительных = {f(m['pr_auc_prior'])}. "
              f"90 % интервал (бутстреп по суткам): {m['pr_auc_ci90_bootstrap_by_day']}. "
              f"Упреждение (high), медиана/минимум, ч: {f(m['lead_time_h_median_high'])} / {f(m['lead_time_h_min_high'])}. "
              f"Доля high-тревог на val: {m['high_alert_share_val']:.3f} (цель по OOF — 0.10), medium и выше: {m['medium_or_high_share_val']:.3f} (цель 0.30). {m['episode_rule']}.", "",
              "Отдельные отказы периода проверки:", ""]
        L += [f"- {e['event_id']} {e['machine_id']}: {'найден' if e['detected'] else 'пропущен'}"
              + (f", упреждение {e['lead_h']:.0f} ч" if e['detected'] else "") for e in m["events_detail_high"]]
    L += ["", "## Пороги риска", "",
          f"- валидационная модель: high ≥ {rep.levels['validation_model']['high']:.4f}, medium ≥ {rep.levels['validation_model']['medium']:.4f} (по OOF train)",
          f"- прогнозная модель: high ≥ {rep.levels['inference_model']['high']:.4f}, medium ≥ {rep.levels['inference_model']['medium']:.4f}", "",
          "## Прогнозы", "", "| станок | риск | уровень | статус | топ-факторы |", "|---|---|---|---|---|"]
    for x in rep.forecasts:
        L.append(f"| {x.machine_id} | {f(x.risk)} | {x.level} | {x.status} | "
                 + "; ".join(f"{t.label_ru} ({t.contribution:+.2f})" for t in x.top_factors) + " |")
    dq = rep.data_quality
    L += ["", "## Качество данных", "",
          f"- отсечено после as_of: {dq['dropped_after_as_of']}", f"- сбросы наработки: {len(dq['operating_hours_resets'])}",
          f"- разрывы каденции: {len(dq['time_gaps'])}; дубли: {len(dq['duplicates'])}", "", "## Допущения", ""]
    L += [f"- {a}" for a in rep.assumptions]
    if rep.questions:
        L += ["", "## Вопросы технологу", ""] + [f"- {q}" for q in rep.questions]
    return "\n".join(L) + "\n"


def write_outputs(rep: ForecastReport, out: Path, explain: dict[str, str] | None = None) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = {"forecast": out / "06_forecast.json", "a07_02": out / "a07_02_rows.csv", "report": out / "a6_metrics_report.md"}
    paths["forecast"].write_text(json.dumps(envelope(rep), ensure_ascii=False, indent=2), encoding="utf-8")
    rows = a07_02_rows(rep, explain)
    with paths["a07_02"].open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    paths["report"].write_text(metrics_markdown(rep), encoding="utf-8")
    return paths
