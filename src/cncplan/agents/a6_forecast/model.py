"""Датасет, временное разбиение, расширяющийся CV с очисткой окон, L2-логрегрессия, хеш модели."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .features import features_at
from .labels import H, label_point
from .load import Event, Series

C_GRID = (0.01, 0.03, 0.1, 0.3, 1.0)  # верхняя граница 1.0: при больших C вероятности вырождаются в 0/1
N_SPLITS = 4
AP_TOL = 0.002  # допуск по CV-AP, внутри которого C различаются по Brier
FEATURE_SET_VERSION = "fs1"
MIN_LEVEL_POS = 5  # меньше отказов в OOF — квантильные пороги уровней считаются ненадёжными


@dataclass
class Point:
    """Точка датасета: станок, момент t, признаки и метка U08."""

    machine: str
    t: int
    x: np.ndarray | None
    y: int | None  # None — точка не годится для обучения/оценки
    skip: str | None = None  # причина исключения: активный отказ, неполное окно, мало истории
    flags: list[str] = field(default_factory=list)


def build_points(series: dict[str, Series], events: list[Event], machines: list[str], labels_until: int) -> list[Point]:
    """Точки на каждой строке A08. Признаки — только из строк <= t; метка — по A09 (U08).
    Метка известна лишь если t+24ч <= labels_until (конец периода, покрытого журналом A09)."""
    pts: list[Point] = []
    for m, s in series.items():
        for i, t in enumerate(s.ts.tolist()):
            x, flags = features_at(s, t, machines)
            if x is None:
                pts.append(Point(m, t, None, None, "insufficient_history", flags))
                continue
            y = label_point(events, m, t, s.state[i])
            if y is None:
                pts.append(Point(m, t, x, None, "active_failure", flags))
            elif t + H > labels_until:
                pts.append(Point(m, t, x, None, "incomplete_window", flags))
            else:
                pts.append(Point(m, t, x, y, None, flags))
    return sorted(pts, key=lambda p: (p.t, p.machine))


def labeled(pts: list[Point]) -> list[Point]:
    """Только точки с известной меткой (годятся для обучения и проверки)."""
    return [p for p in pts if p.y is not None]


def split_points(pts: list[Point], split: int, train_inclusive: bool = False) -> tuple[list[Point], list[Point]]:
    """Train: полное 24-ч окно строго до границы; train_inclusive=True — сравнение со старым разбиением.
    val: t >= split (полнота окна до as_of уже учтена в labeled)."""
    lab = labeled(pts)
    tr = [p for p in lab if (p.t + H <= split if train_inclusive else p.t + H < split)]
    va = [p for p in lab if p.t >= split]
    return tr, va


def make_pipe(C: float) -> Pipeline:
    """Конвейер: медианное заполнение пропусков, стандартизация, L2-логрегрессия."""
    return Pipeline(
        [
            ("imp", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("sc", StandardScaler()),
            ("lr", LogisticRegression(C=C, max_iter=5000)),
        ]
    )


def xy(pts: list[Point]) -> tuple[np.ndarray, np.ndarray]:
    """Матрица признаков и вектор меток."""
    return np.vstack([p.x for p in pts]), np.array([p.y for p in pts], int)


def expanding_folds(pts: list[Point], n_splits: int = N_SPLITS) -> Iterator[tuple[list[Point], list[Point]]]:
    """Расширяющиеся временные фолды. Пример k проверяется на k-м блоке времени, обучается на
    точках, чьё окно (t, t+24ч] целиком закончилось до начала проверочного блока (очистка пересечений)."""
    times = np.array(sorted({p.t for p in pts}))
    edges = np.array_split(times, n_splits + 1)
    for k in range(1, n_splits + 1):
        if not len(edges[k]):
            continue
        v0, v1 = edges[k][0], edges[k][-1]
        va = [p for p in pts if v0 <= p.t <= v1]
        tr = [p for p in pts if p.t + H < v0]
        if tr and va and {p.y for p in tr} == {0, 1} and any(p.y for p in va):
            yield tr, va


def cv_select_c(pts: list[Point]) -> tuple[float, dict, np.ndarray, list[Point]]:
    """Подбор C по среднему AP на расширяющемся CV внутри переданной выборки.
    Возвращает (C, таблица AP по C, OOF-риски выбранного C, точки OOF в том же порядке)."""
    folds = list(expanding_folds(pts))
    if not folds:
        raise ValueError("Недостаточно положительных примеров для временного CV")
    arrays = [(xy(tr), xy(va)) for tr, va in folds]
    table: dict[float, float] = {}
    brier: dict[float, float] = {}
    predictions: dict[float, list[np.ndarray]] = {}
    for C in C_GRID:
        aps, brs = [], []
        predictions[C] = []
        for (Xt, yt), (Xv, yv) in arrays:
            p = make_pipe(C).fit(Xt, yt).predict_proba(Xv)[:, 1]
            predictions[C].append(p)
            aps.append(average_precision_score(yv, p))
            brs.append(brier_score_loss(yv, p))
        table[C], brier[C] = float(np.mean(aps)), float(np.mean(brs))
    # AP у потолка: все C с AP в пределах AP_TOL от лучшего считаются равными,
    # среди них берём наименьший Brier на CV (лучшие вероятности); при равенстве — меньшее C.
    top = max(table.values())
    best_c = min((C for C in C_GRID if table[C] >= top - AP_TOL), key=lambda C: (brier[C], C))
    return best_c, table, np.concatenate(predictions[best_c]), [point for _, val in folds for point in val]


def levels_from_oof(oof: np.ndarray, y_oof: np.ndarray, high_share: float = 0.10, medium_share: float = 0.20) -> dict:
    """Пороги по бюджету тревог: high — верхние 10 % OOF-рисков, medium — следующие 20 % (допущение).

    Пороги вырождены, если в OOF меньше MIN_LEVEL_POS отказов или квантили совпали
    (полоса medium пуста): тогда уровни ненадёжны, это отмечается в отчёте и вопросе технологу.
    """
    high = float(np.quantile(oof, 1 - high_share))
    medium = float(np.quantile(oof, 1 - high_share - medium_share))
    n_pos = int(np.sum(y_oof))
    return {
        "high": high,
        "medium": medium,
        "high_share": high_share,
        "medium_share": medium_share,
        "n_oof": len(oof),
        "n_oof_pos": n_pos,
        "degenerate": n_pos < MIN_LEVEL_POS or medium >= high,
        "chosen_on": "OOF расширяющегося временного CV внутри обучающей выборки",
    }


def level_of(risk: float, lv: dict) -> str:
    """Уровень риска по порогам: high ≥ порога high, medium ≥ порога medium, иначе low."""
    return "high" if risk >= lv["high"] else "medium" if risk >= lv["medium"] else "low"


def fit_model(pts: list[Point], C: float) -> Pipeline:
    """Обучает конвейер на переданных точках."""
    X, y = xy(pts)
    return make_pipe(C).fit(X, y)


def model_hash(pipe: Pipeline, names: list[str], C: float) -> str:
    """Хеш обученной модели: версия набора признаков, имена, медианы, масштаб, коэффициенты."""
    payload = {
        "fs": FEATURE_SET_VERSION,
        "features": names,
        "C": C,
        "median": np.round(pipe["imp"].statistics_, 10).tolist(),
        "mean": np.round(pipe["sc"].mean_, 10).tolist(),
        "scale": np.round(pipe["sc"].scale_, 10).tolist(),
        "coef": np.round(pipe["lr"].coef_[0], 10).tolist(),
        "intercept": round(float(pipe["lr"].intercept_[0]), 10),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def contributions(pipe: Pipeline, x: np.ndarray, names: list[str]) -> list[tuple[str, float, float]]:
    """Вклад признака в логит = coef_i * z_i (z — стандартизованное значение). Не причинность отказа."""
    z = pipe["sc"].transform(pipe["imp"].transform(x.reshape(1, -1)))[0]
    c = pipe["lr"].coef_[0] * z
    return [(n, float(x[i]), float(c[i])) for i, n in enumerate(names)]
