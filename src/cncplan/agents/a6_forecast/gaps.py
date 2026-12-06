"""Качество входа: дубли, разрывы каденции, сброс счётчика наработки, слияние новых показаний."""

from __future__ import annotations

from itertools import pairwise

from .load import HOUR, fmt_ts

CADENCE_S = 3 * HOUR  # штатный шаг A08 по правилу U07


def merge_readings(history: list[dict], new: list[dict]) -> tuple[list[dict], list[dict]]:
    """Склейка истории и новых показаний по (станок, время). При дубле побеждает новая строка.
    Возвращает (строки, список дублей для data_quality)."""
    seen: dict[tuple, dict] = {}
    dups = []
    for src_rows, origin in ((history, "history"), (new, "new")):
        for r in src_rows:
            k = (r["machine_id"], r["ts"])
            if k in seen:
                dups.append({"machine_id": k[0], "timestamp": fmt_ts(k[1]), "kept": origin})
            seen[k] = r
    merged = sorted(seen.values(), key=lambda r: (r["machine_id"], r["ts"]))
    return merged, dups


def scan_quality(rows: list[dict]) -> dict:
    """Ищет разрывы каденции (шаг != 3 ч) и уменьшения operating_hours_h на стыках соседних строк.

    Уменьшение наработки фиксируется как разрыв ряда наработки (требование ТЗ к стыку
    истории и новых показаний): приращение через стык считается пропуском.
    """
    gaps, resets = [], []
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["machine_id"], []).append(r)
    for m, rs in sorted(by.items()):
        rs.sort(key=lambda r: r["ts"])
        for a, b in pairwise(rs):
            if b["ts"] - a["ts"] != CADENCE_S:
                gaps.append(
                    {
                        "machine_id": m,
                        "from": fmt_ts(a["ts"]),
                        "to": fmt_ts(b["ts"]),
                        "step_h": (b["ts"] - a["ts"]) / HOUR,
                    }
                )
            if b["hours"] < a["hours"]:
                resets.append(
                    {
                        "machine_id": m,
                        "kind": "разрыв ряда наработки",
                        "from": fmt_ts(a["ts"]),
                        "at": fmt_ts(b["ts"]),
                        "hours_before": a["hours"],
                        "hours_after": b["hours"],
                        "handling": "приращение наработки на стыке = пропуск (NaN), "
                        "заполняется медианой train; остальные признаки без изменений",
                    }
                )
    return {"time_gaps": gaps, "operating_hours_resets": resets}
