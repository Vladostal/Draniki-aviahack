"""Проверяет математические свойства агентов по артефактам офлайн-бенчмарка."""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from decimal import Decimal
from itertools import pairwise, product
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score

from cncplan.agents.a6_forecast import evaluate, load, model
from cncplan.agents.a6_forecast.features import features_at
from cncplan.agents.a6_forecast.labels import H
from cncplan.io.kit_loader import participant_path
from cncplan.orchestrator.runner import FILES

if __package__:
    from .measure_run import fraction
else:
    from measure_run import fraction


RISK_RANK = {"low": 0, "medium": 1, "unknown": 2, "high": 3}
PAIR = {"OP50", "OP60"}


def read(path: Path) -> dict:
    """Читает JSON-файл прогона."""
    return json.loads(path.read_text(encoding="utf-8"))


def payload(run: Path, agent: str) -> dict:
    """Возвращает полезную нагрузку сохранённого ответа агента."""
    return read(run / FILES[agent])["payload"]


def snapshot(run: Path, manifest: dict, key: str) -> Path:
    """Путь к снимку входного справочника, с которым работал прогон."""
    return participant_path(run / manifest["input_snapshots"][key])


def score_route(machine_ids: tuple[str | None, ...], choices: list[dict]) -> tuple:
    """Ключ сравнения маршрутов: высокие риски, сумма уровней, переустановки, сумма риска, станки."""
    assigned = [item[machine] for machine, item in zip(machine_ids, choices, strict=True) if machine is not None]
    sequence = [item["machine"] for item in assigned]
    return (
        sum(item["level"] == "high" for item in assigned),
        sum(RISK_RANK.get(item["level"], 0) for item in assigned),
        sum(a != b for a, b in pairwise(sequence)),
        sum((Decimal(str(item["risk"])) for item in assigned if item["risk"] is not None), Decimal(0)),
        tuple(machine or "" for machine in machine_ids),
    )


def exhaustive_route(route: dict, max_variants: int, forecast: dict) -> dict:
    """Сравнивает записанный выбор A3 с полным перебором той же области допустимости."""
    ops = [op for op in route["ops"] if op["op_code"] not in (None, "OP15")]
    choices = [
        {item["machine"]: item for item in op["candidates"] if item["verdict"] in {"feasible", "chosen"}} for op in ops
    ]
    options = [tuple(item) or (None,) for item in choices]
    pair = [i for i, op in enumerate(ops) if op["op_code"] in PAIR]
    if len(pair) == 2:
        a, b = pair
        common = tuple(sorted(choices[a].keys() & choices[b].keys())) or (None,)
        options[a] = options[b] = common
    combinations = math.prod(len(row) for row in options)
    if combinations > max_variants:
        raise ValueError(f"Для полного перебора нужно {combinations} вариантов, предел {max_variants}")
    # Сравниваем выбор решателя в снимке итерации до финальной блокировки по лимиту.
    recorded = tuple(
        next((machine for machine, item in row.items() if item["verdict"] == "chosen"), None) for row in choices
    )
    actual = score_route(recorded, choices)
    scored = []
    for candidate in product(*options):
        if len(pair) == 2 and candidate[pair[0]] != candidate[pair[1]]:
            continue
        scored.append(score_route(candidate, choices))
    best = min(scored)
    eligible = all(machine in row for machine, row in zip(recorded, options, strict=True))
    return {
        "iteration": route["iteration"],
        "candidates_checked": len(scored),
        "chosen_key": [*actual[:3], str(actual[3]), list(actual[4])],
        "optimal_key": [*best[:3], str(best[3]), list(best[4])],
        "exact": eligible and actual == best,
        "local_risk_switches": local_risk_switches(ops, best, scored, forecast),
    }


def local_risk_switches(ops: list[dict], best: tuple, scored: list[tuple], forecast: dict) -> list[dict]:
    """Первый порог смены маршрута при росте p одного станка внутри его текущего уровня."""
    levels = forecast.get("levels", {}).get("inference_model", {})
    same_priority = [score for score in scored if score[:3] == best[:3]]
    switches = []
    for item in forecast["forecasts"]:
        machine, probability, level = item["machine_id"], item["risk"], item["level"]
        count = best[4].count(machine)
        upper = levels.get({"low": "medium", "medium": "high"}.get(level), 1 if level == "high" else None)
        if not count or probability is None or upper is None or probability >= upper:
            continue
        p = Decimal(str(probability))
        limit = Decimal(str(upper))
        rivals = [
            (p + (score[3] - best[3]) / (count - score[4].count(machine)), score[4])
            for score in same_priority
            if score[4].count(machine) < count
        ]
        if not rivals or min(rivals)[0] >= limit:
            continue
        threshold = min(rivals)[0]
        below = (p + threshold) / 2
        above = threshold + min((limit - threshold) / 2, max(threshold, Decimal("1e-12")) / 1000)

        # Проверяем смену при росте риска полным перебором без перехода на новый уровень.
        winner = best_at_risk(same_priority, machine, p, above)
        switches.append(
            {
                "machine": machine,
                "risk": float(p),
                "threshold": float(threshold),
                "factor": float(threshold / p) if p else None,
                "checked_risks": [float(below), float(above)],
                "exact": best_at_risk(same_priority, machine, p, below) == best and winner != best,
                "changed_operations_above": [
                    op["key"] for op, before, after in zip(ops, best[4], winner[4], strict=True) if before != after
                ],
            }
        )
    return switches


def best_at_risk(scored: list[tuple], machine: str, base: Decimal, risk: Decimal) -> tuple:
    """Лучший маршрут, если риск станка вырастет с base до risk при прочих равных."""
    return min(scored, key=lambda score: (score[3] + score[4].count(machine) * (risk - base), score[4]))


def cutting_audit(run: Path, manifest: dict, process: dict) -> dict:
    """Сверяет режимы резания A4 с политикой выбора внутри интервала A06_02 и паспорта станка."""
    machines = {row["machine_id"]: row for row in load.read_u06(snapshot(run, manifest, "A05_01"))}
    modes = {row["cutting_resource_id"]: row for row in load.read_u06(snapshot(run, manifest, "A06_02"))}
    tools = {row["resource_id"]: row for row in load.read_u06(snapshot(run, manifest, "A06_01"))}
    actions = {
        row["transition_id"]: row["action"].casefold() for row in load.read_u06(snapshot(run, manifest, "A05_03"))
    }
    checks = []
    speeds = []
    for card in process["op_cards"]:
        machine = machines[card["machine"]]
        for transition in card["transitions"]:
            if not (mode := transition["mode"]):
                continue
            limits = modes[mode["cutting_resource_id"]]
            action = actions[transition["tid"]]
            finish = "чистов" in action or "разверн" in action
            for name, low, high, cap, fraction_rough, fraction_finish, quantum in (
                ("n", "n_min_rpm", "n_max_rpm", "max_spindle_rpm", 0.5, 2 / 3, 10),
                ("F", "feed_min_mm_min", "feed_max_mm_min", "max_feed_mm_min", 0.5, 1 / 3, 5),
            ):
                lower, upper = float(limits[low]), float(limits[high])
                if machine[cap]:
                    upper = min(upper, float(machine[cap]))
                weight = fraction_finish if finish else fraction_rough
                target = lower + weight * (upper - lower)
                expected = min(upper, max(lower, quantum * round(target / quantum)))
                value = mode[name]["value"]
                checks.append(lower <= value <= upper and math.isclose(value, expected, abs_tol=1e-9))
            diameter = tools.get(transition["tool_id"], {}).get("diameter_mm")
            if diameter:
                speeds.append(
                    {
                        "seq": card["seq"],
                        "transition": transition["tid"],
                        "vc_m_min": round(math.pi * float(diameter) * mode["n"]["value"] / 1000, 6),
                    }
                )
    return {"policy_and_interval": fraction(sum(checks), len(checks)), "surface_speeds": speeds}


def calibration(y: np.ndarray, p: np.ndarray) -> dict:
    """Считает компоненты Brier на укрупнённых прогнозах и эффект биннинга."""
    uncertainty = float(y.mean() * (1 - y.mean()))
    rel = res = 0.0
    grouped = np.empty_like(p)
    bins = []
    indices = np.minimum((10 * p).astype(int), 9)
    for k in sorted(set(indices)):
        mask = indices == k
        pk, ok = float(p[mask].mean()), float(y[mask].mean())
        count = int(mask.sum())
        weight = count / len(y)
        grouped[mask] = pk
        rel += weight * (pk - ok) ** 2
        res += weight * (ok - float(y.mean())) ** 2
        bins.append({"bin": int(k), "n": count, "mean_risk": pk, "observed_rate": ok})
    brier = float(np.mean((p - y) ** 2))
    grouped_score = float(np.mean((grouped - y) ** 2))
    return {
        "brier_raw": brier,
        "brier_grouped": grouped_score,
        "grouping_delta": brier - grouped_score,
        "reliability": rel,
        "resolution": res,
        "uncertainty": uncertainty,
        "bins": bins,
        "identity_error": grouped_score - (rel - res + uncertainty),
    }


def stationarity(fitted, train: list, c: float) -> dict:
    """Проверяет градиент выпуклой функции обучения при зафиксированных признаках и C."""
    x, y = model.xy(train)
    features = fitted[:-1].transform(x)
    estimator = fitted[-1]
    weights = estimator.coef_[0]
    logits = estimator.decision_function(features)
    residuals = estimator.predict_proba(features)[:, 1] - y
    strength = 1 / (c * len(train))
    gradient = features.T @ residuals / len(train) + strength * weights
    return {
        "objective": float(np.mean(np.logaddexp(0, logits) - y * logits) + strength * (weights @ weights) / 2),
        "gradient_inf": float(max(np.max(np.abs(gradient)), abs(residuals.mean()))),
        "solver_tolerance": estimator.tol,
        "iterations": int(estimator.n_iter_[0]),
    }


def bootstrap_risks(points: list, report: dict, series: dict, as_of: int, n: int = 200) -> dict:
    """Оценивает разброс риска при повторном обучении на календарных блоках при фиксированном C."""
    machines = [item["machine_id"] for item in report["forecasts"] if item["risk"] is not None]
    if not machines:
        return {"samples": 0, "by_machine": {}}
    x_target = np.vstack([features_at(series[machine], as_of, sorted(series))[0] for machine in machines])
    labeled = model.labeled(points)
    x, y = model.xy(labeled)
    blocks = defaultdict(list)
    for i, point in enumerate(labeled):
        blocks[point.t // evaluate.DAY].append(i)
    days = list(blocks.values())
    rng = np.random.default_rng(42)
    predictions = []
    for indices in rng.integers(len(days), size=(n, len(days))):
        sample = np.concatenate([days[index] for index in indices])
        if y[sample].min() == y[sample].max():
            continue
        fitted = model.make_pipe(report["inference_model"]["C"]).fit(x[sample], y[sample])
        predictions.append(fitted.predict_proba(x_target)[:, 1])
    intervals = np.quantile(predictions, [0.05, 0.95], axis=0).T.tolist() if predictions else [None] * len(machines)
    return {
        "samples": len(predictions),
        "requested": n,
        "blocks": len(days),
        "confidence": 0.90,
        "by_machine": dict(zip(machines, intervals, strict=True)),
    }


def forecast_audit(run: Path, manifest: dict, report: dict) -> dict:
    """Повторяет CV на срезе входов и пересчитывает метрики на проверочном периоде."""
    source = report["metrics"]
    if not report.get("model") or report["inputs"].get("new_readings_sha256"):
        return {"model_audited": False, "reported_metrics": source}
    as_of, split = load.parse_ts(report["as_of"]), load.parse_ts(report["split"])
    history = load.cut_rows(load.read_a08(snapshot(run, manifest, "A08")), as_of)
    events = load.cut_events(load.read_a09(snapshot(run, manifest, "A09")), as_of)
    series = load.Telemetry(history).series()
    points = model.build_points(series, events, sorted(series), as_of)
    train, val = model.split_points(points, split)
    cv = []
    folds = list(model.expanding_folds(train))
    arrays = [(model.xy(tr), model.xy(va)) for tr, va in folds]
    for c in model.C_GRID:
        scores = []
        for (x_tr, y_tr), (x_va, y_va) in arrays:
            p = model.make_pipe(c).fit(x_tr, y_tr).predict_proba(x_va)[:, 1]
            scores.append((average_precision_score(y_va, p), float(np.mean((p - y_va) ** 2))))
        ap, brier = map(float, np.mean(scores, axis=0))
        cv.append({"C": c, "AP": ap, "Brier": brier})
    best_ap = max(item["AP"] for item in cv)
    best = min((item for item in cv if item["AP"] >= best_ap - model.AP_TOL), key=lambda x: (x["Brier"], x["C"]))
    c = report["model"]["C"]
    x, y = model.xy(val)
    fitted = model.fit_model(train, c)
    p = fitted.predict_proba(x)[:, 1]
    cal = calibration(y, p)
    ap = float(average_precision_score(y, p)) if 0 < y.sum() < len(y) else None
    alerts = evaluate.event_metrics(val, p >= report["levels"]["validation_model"]["high"], events)
    return {
        "model_audited": True,
        "cv_folds": len(folds),
        "cv_grid": cv,
        "reported_C": c,
        "best_C_by_policy": best["C"],
        "AP": ap,
        "calibration": cal,
        "stationarity": stationarity(fitted, train, c),
        "risk_bootstrap": bootstrap_risks(points, report, series, as_of),
        "events": alerts,
        "baseline_metrics": report["baselines"],
        "points": {
            "train": len(train),
            "validation": len(val),
            "positive_validation": int(y.sum()),
            "train_window_overlap": sum(point.t + H >= split for point in train),
            "validation_outside_window": sum(not split <= point.t <= as_of - H for point in val),
        },
        "exact": c == best["C"]
        and all(point.t + H < split for point in train)
        and all(split <= point.t <= as_of - H for point in val)
        and math.isclose(cal["brier_raw"], source["brier"], abs_tol=1e-10)
        and (source["pr_auc"] is None if ap is None else math.isclose(ap, source["pr_auc"], abs_tol=1e-10))
        and alerts["event_recall"] == source["event_recall_high"]
        and alerts["false_episodes_per_machine_week"] == source["false_high_per_machine_week"]
        and abs(cal["identity_error"]) < 1e-12,
    }


def stable(value):
    """Убирает расположение входного снимка, сохраняя его хеш, строку и столбец."""
    if isinstance(value, dict):
        return {key: stable(item) for key, item in value.items() if not (key == "file" and "sha256" in value)}
    if isinstance(value, list):
        return [stable(item) for item in value]
    return value


def repeated_values(data: dict) -> dict:
    """Исключает время расчёта A6 и хеши выпускаемых файлов A5 из сравнения решений."""
    normalized = {agent: stable(value) for agent, value in data.items()}
    for forecast in normalized["A6"]["forecasts"]:
        forecast.pop("calc_time", None)
    for document in normalized["A5"]["files"]:
        document.pop("sha256", None)
    return normalized


def main() -> int:
    """Проверяет прогоны из metrics.json и пишет отчёт аудита; код 1, если найдено расхождение."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metrics", type=Path, help="metrics.json из scripts/benchmark.py")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-variants", type=int, default=1_000_000)
    args = parser.parse_args()
    bench = read(participant_path(args.metrics))
    rows = bench["runs"]
    if not rows or bench.get("failures") or any(row["api"]["calls"] or row["exit_code"] for row in rows):
        parser.error("Нужны завершённые прогоны без вызовов LLM")
    results, forecasts = [], {}
    groups = defaultdict(list)
    for row in rows:
        run = participant_path(Path(row["run_dir"]))
        manifest = read(run / "manifest.json")
        data = {agent: payload(run, agent) for agent in FILES}
        forecast = data["A6"]
        forecast_key = json.dumps([forecast["inputs"], forecast["as_of"], forecast["split"]], sort_keys=True)
        if forecast_key not in forecasts:
            forecasts[forecast_key] = forecast_audit(run, manifest, forecast)
        geometry = data["A2"]
        blank = read(run / "00_kit.json")["order"]["blank"]
        blank_volume = math.prod(blank[axis] for axis in "xyz")
        iterations = [
            exhaustive_route(read(path)["payload"], args.max_variants, forecast)
            for path in sorted(run.glob("03_route.iter*.json"))
        ]
        results.append(
            {
                "run": run.name,
                "part": row["part_id"],
                "phase": row["phase"],
                "code_sha256": manifest["code_sha256"],
                "removed_volume_mm3": blank_volume - geometry["volume_mm3"],
                "A3_exhaustive": iterations,
                "A4_cutting": cutting_audit(run, manifest, data["A4"]),
            }
        )
        key = (row["part_id"], row["phase"], row["input_signature"], manifest["code_sha256"])
        groups[key].append((repeated_values(data), data["A5"]["files"]))

    repeats = []
    for (part, phase, _, _), group in groups.items():
        if len(group) > 1:
            samples, files = zip(*group, strict=True)
            repeats.append(
                {
                    "part": part,
                    "phase": phase,
                    "n": len(samples),
                    "same_decisions": {
                        agent: all(s[agent] == samples[0][agent] for s in samples[1:]) for agent in FILES
                    },
                    "same_document_bytes": all(s == files[0] for s in files[1:]),
                }
            )
    report = {"runs": results, "repeated_payloads": repeats, "forecasts": list(forecasts.values())}
    out = participant_path(args.out)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ok = all(row["validated"] for row in rows) and all(
        row["A3_exhaustive"]
        and all(
            item["exact"] and all(switch["exact"] for switch in item["local_risk_switches"])
            for item in row["A3_exhaustive"]
        )
        and row["A4_cutting"]["policy_and_interval"]["rate"] in {None, 1.0}
        for row in results
    )
    ok &= all(item["exact"] for item in forecasts.values() if item["model_audited"])
    ok &= all(all(item["same_decisions"].values()) for item in repeats)
    print(out)
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
