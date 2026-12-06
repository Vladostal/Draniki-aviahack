"""Запись результатов A6: 06_forecast.json (Envelope), a07_02_rows.csv, a6_metrics_report.md."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from cncplan.contracts.common import Envelope, SourceRef
from cncplan.contracts.forecast import ForecastReport, format_risk

AGENT_VERSION = "a6-0.2.3"
LEVEL_RU = {"low": "низкий", "medium": "средний", "high": "высокий", "unknown": "не определён"}


def envelope(rep: ForecastReport, sources: list[SourceRef]) -> Envelope[ForecastReport]:
    """Результат A6 в общем конверте: его принимает и раннер (`--forecast`), и адаптер `agent:run`."""
    return Envelope[ForecastReport](
        agent="A6", version=AGENT_VERSION, payload=rep, questions=rep.questions, sources=sources
    )


def a07_02_rows(rep: ForecastReport, explain: dict[str, str] | None = None) -> list[dict]:
    """Строки формы A07_02: станок, горизонт, риск/уровень, ключевые признаки, влияние на рекомендацию.
    «Влияние на рекомендацию» заполняет А5 из decision.risk_effect (А3); здесь — пометка-источник."""
    rows = []
    bounds = rep.levels.get("summary") or "не определены"
    dq = rep.data_quality
    dq_txt = dq.get("forecast_unavailable") or (
        f"сбросов наработки: {len(dq.get('operating_hours_resets', []))}; "
        f"разрывов каденции: {len(dq.get('time_gaps', []))}; дублей: {len(dq.get('duplicates', []))}"
    )
    for f in rep.forecasts:
        if f.risk is None:
            risk_txt = f"нет оценки ({f.status})"
            feats = f.question or ""
        else:
            risk_txt = f"{format_risk(f.risk)} / {LEVEL_RU[f.level]}"
            feats = (explain or {}).get(f.machine_id) or "; ".join(
                f"{x.label_ru} = {x.value:g} (вклад {x.contribution:+.2f})" for x in f.top_factors
            )
        rows.append(
            {
                "Станок ID": f.machine_id,
                "Горизонт, ч": f.horizon_h,
                "Время расчёта": f.calc_time.isoformat() if f.calc_time else "",
                "Риск 0–1 / уровень": risk_txt,
                "Ключевые признаки": feats,
                "Границы уровней": bounds,
                "Качество данных": dq_txt + ("; флаги: " + ", ".join(f.data_flags) if f.data_flags else ""),
                "Тип данных": rep.data_type or "не указан",
                "Влияние на рекомендацию": "<заполняется А5 из decision.risk_effect (А3)>",
            }
        )
    return rows


def _num(v) -> str:
    """Число для отчёта; «—», если метрика не определена."""
    return "—" if v is None else (f"{v:.4f}" if isinstance(v, float) else str(v))


def metrics_markdown(rep: ForecastReport) -> str:
    """Отчёт для жюри: разбиение, метрики, пороги, прогнозы, качество данных, допущения, вопросы."""
    m, b, f = rep.metrics, rep.baselines, _num
    L = [
        f"# Отчёт А6 · as_of = {rep.as_of.isoformat() if rep.as_of else '—'}",
        "",
        f"Тип данных: {rep.data_type or 'не указан'}  ",
    ]
    if result_id := rep.inputs.get("result_id"):
        L.append(f"result_id: `{result_id}`  ")
    if rep.model:
        L.append(
            f"Модель (валидация): `{rep.model.model_hash}` · C={rep.model.C} · признаков "
            f"{len(rep.model.features)} ({rep.model.feature_set_version})  "
        )
    if rep.inference_model:
        L.append(f"Модель (прогноз, refit): `{rep.inference_model.model_hash}` · C={rep.inference_model.C}")
    if m.get("not_validated"):
        L += ["", f"**Модель не проверена:** {m['not_validated']}. Риск не выдаётся."]
    n_pos_train = rep.model.n_pos_train if rep.model else "—"
    n_ev_train = rep.model.n_events_train if rep.model else "—"
    if "n_train" in m:
        L += [
            "",
            "## Разбиение",
            "",
            f"- граница: {rep.split.isoformat() if rep.split else '—'}; train: t+24ч < split → {m['n_train']} точек, "
            f"{n_pos_train} положительных, {n_ev_train} отдельных отказов",
            f"- проверка: t ≥ split и t+24ч ≤ конец покрытия A09 ({rep.inputs['labels_until']}) → {m['n_val']} точек, "
            f"{m['n_val_pos']} положительных, {m['events_val']} отдельных отказов",
            "",
        ]
    if rep.model:
        wr, vr, pr = b.get("warning_rule", {}), b.get("vibration_rule", {}), b.get("prior", {})
        L += [
            "## Метрики позднего периода (валидационная модель)",
            "",
            "| метрика | LogReg L2 | prior | правило предупреждений | правило вибрации |",
            "|---|---|---|---|---|",
            f"| Average Precision | {f(m['pr_auc'])} | {f(pr.get('average_precision'))} "
            f"| {f(wr.get('average_precision'))} | {f(vr.get('average_precision'))} |",
            f"| ROC-AUC | {f(m['roc_auc'])} | — | {f(wr.get('roc_auc'))} | {f(vr.get('roc_auc'))} |",
            f"| Brier | {f(m['brier'])} | {f(pr.get('brier'))} | — | — |",
            f"| найдено отказов (high) | {m['event_recall_high']} | — "
            f"| {wr.get('event_recall')} | {vr.get('event_recall')} |",
            f"| ложные эпизоды на станко-неделю | {f(m['false_high_per_machine_week'])} | — "
            f"| {f(wr.get('false_episodes_per_machine_week'))} "
            f"| {f(vr.get('false_episodes_per_machine_week'))} |",
            "",
        ]
        if m.get("pr_auc_note"):
            L += [f"Примечание: {m['pr_auc_note']}.", ""]
        L += [
            f"AP — это Average Precision; уровень угадывания = доля положительных = {f(m['pr_auc_prior'])}. "
            f"90 % интервал (бутстреп по суткам): {m['pr_auc_ci90_bootstrap_by_day']}. "
            f"Упреждение (high), медиана/минимум, ч: {f(m['lead_time_h_median_high'])} / "
            f"{f(m['lead_time_h_min_high'])}. "
            f"Доля high-тревог на val: {m['high_alert_share_val']:.3f} (цель по OOF — 0.10), medium и выше: "
            f"{m['medium_or_high_share_val']:.3f} (цель 0.30). {m['episode_rule']}.",
            "",
            "Отдельные отказы периода проверки:",
            "",
        ]
        L += [
            f"- {e['event_id']} {e['machine_id']}: {'найден' if e['detected'] else 'пропущен'}"
            + (f", упреждение {e['lead_h']:.0f} ч" if e["detected"] else "")
            for e in m["events_detail_high"]
        ]
    L += ["", "## Пороги риска", "", rep.levels.get("summary", "—")]
    for key, title in (
        ("validation_model", "валидационная модель (по OOF train)"),
        ("inference_model", "прогнозная модель"),
    ):
        lv = rep.levels.get(key)
        if lv:
            L.append(
                f"- {title}: high ≥ {format_risk(lv['high'])}, medium ≥ {format_risk(lv['medium'])}, "
                f"отказов в OOF {lv['n_oof_pos']}/{lv['n_oof']}" + (" — пороги вырождены" if lv["degenerate"] else "")
            )
    L += ["", "## Прогнозы", "", "| станок | риск | уровень | статус | топ-факторы |", "|---|---|---|---|---|"]
    for x in rep.forecasts:
        L.append(
            f"| {x.machine_id} | {format_risk(x.risk)} | {x.level} | {x.status} | "
            + "; ".join(f"{t.label_ru} ({t.contribution:+.2f})" for t in x.top_factors)
            + " |"
        )
    dq = rep.data_quality
    L += ["", "## Качество данных", ""]
    if reason := dq.get("forecast_unavailable"):
        L.append(f"- прогноз недоступен: {reason}")
        L.extend(f"- {key}: {error}" for key, error in dq.get("input_errors", {}).items())
    else:
        L += [
            f"- отсечено после as_of: {dq['dropped_after_as_of']}",
            f"- сбросы наработки: {len(dq['operating_hours_resets'])}",
            f"- разрывы каденции: {len(dq['time_gaps'])}; дубли: {len(dq['duplicates'])}",
            f"- станки с телеметрией, но вне списка прогноза: {', '.join(dq['machines_without_forecast']) or 'нет'}",
        ]
    L += ["", "## Допущения", ""]
    L += [f"- {a}" for a in rep.assumptions]
    if rep.questions:
        L += ["", "## Вопросы технологу", ""] + [
            f"- [{q.qid}] {q.text} Уточнить: {q.what_to_clarify} По умолчанию: {q.default_assumed}"
            for q in rep.questions
        ]
    return "\n".join(L) + "\n"


def write_outputs(env: Envelope[ForecastReport], out: Path, explain: dict[str, str] | None = None) -> dict[str, Path]:
    """Пишет 06_forecast.json (Envelope для `cncplan run --forecast`), строки A07_02 и отчёт по метрикам."""
    rep = env.payload
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "forecast": out / "06_forecast.json",
        "a07_02": out / "a07_02_rows.csv",
        "report": out / "a6_metrics_report.md",
    }
    paths["forecast"].write_text(
        json.dumps(env.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    rows = a07_02_rows(rep, explain)
    with paths["a07_02"].open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["Станок ID"])
        w.writeheader()
        w.writerows(rows)
    paths["report"].write_text(metrics_markdown(rep), encoding="utf-8")
    return paths
