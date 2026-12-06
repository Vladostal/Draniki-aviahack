"""Пробные пересчёты: как снять блокировку и какие ещё маршруты выполнимы.

Обе функции ничего не придумывают: каждое предложение — это набор обычных изменений условий (тех же,
что принимает `cncplan rerun --change`), и оно проверяется настоящим пересчётом всех агентов
(A1, A2, A6 → A3 ⇄ A4 → A5) в отдельной папке. В ответ попадает то, что показал пересчёт.

1. Снятие блокировки (unblock). Для каждой заблокированной операции итогового маршрута собираются
   кандидаты-изменения:
   - отменить одно из изменений условий, применённых в этом прогоне (убранный станок, удалённый
     инструмент, ограничение шпинделя): пересчёт от базового прогона без этого изменения;
   - для станка, который A3 отклонил по доступности (NOT_AVAILABLE), — вернуть его в работу;
   - для станка, в зону которого не помещается заготовка (ENVELOPE), — рабочая зона не меньше заготовки
     по нужным осям (числа из задания и A05_01).
   Отказы, которые изменением справочника не снять (активный отказ станка в журнале A09), выдаются
   как действие в цехе без пробного пересчёта и так и помечаются.
2. Альтернативные маршруты (alternatives). Условия, при которых A3 выбрал бы другой маршрут: операции
   закрепляются за другим допустимым станком (A05_02.machine_ids) или станок маршрута исключается
   (A05_01.available = no). Если пересчёт проходит без заблокированных операций, это выполнимый
   вариант (переходы и контроль проверены A4): станки, переносы, время партии и первое отличие от
   выбранного маршрута с причиной выбора по правилу U03 (доступность → применимость → риск).

Пробные прогоны пишутся во временную папку и удаляются: история прогонов не засоряется. Принять
снятие блокировки — обычный rerun с теми же изменениями.
"""

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any

from cncplan.contracts.forecast import format_risk
from cncplan.io.change_applier import AppliedChange, Change, describe

# Сколько вариантов перебирать и показывать: пробный пересчёт идёт 2–5 секунд.
MAX_UNBLOCK_TRIALS = 8
MAX_ALTERNATIVES = 3
TRIAL_TIMEOUT_S = 300
# Служебные рабочие места: их не исключаем, переносы и контроль есть в любом варианте.
SERVICE_MACHINES_PREFIX = ("LOG", "Q")


@dataclass
class TrialRoute:
    """Итог пробного пересчёта: маршрут, заблокированные операции, готовность, время."""

    ok: bool
    error: str = ""
    status: str | None = None
    readiness: str | None = None
    minutes: float | None = None
    ops: list[dict] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        """Для JSON-ответа."""
        return {
            "ok": self.ok,
            "error": self.error,
            "status": self.status,
            "readiness": self.readiness,
            "minutes": self.minutes,
            "ops": self.ops,
            "blocked": self.blocked,
        }


def read_json(path: Path, default: Any = None) -> Any:
    """JSON-файл или default."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def route_of(run_dir: Path) -> TrialRoute:
    """Маршрут прогона: операции (номер, код, название, станок, статус, время), заблокированные, готовность."""
    manifest = read_json(run_dir / "manifest.json", {}) or {}
    payload = (read_json(run_dir / "03_route.json", {}) or {}).get("payload") or {}
    ops = [
        {
            "key": op["key"],
            "seq": op.get("seq"),
            "op_code": op.get("op_code"),
            "name": op.get("name"),
            "machine": op.get("machine_id"),
            "status": op.get("status"),
            "t_batch": op.get("t_batch"),
        }
        for op in payload.get("ops") or []
    ]
    return TrialRoute(
        ok=True,
        status=manifest.get("status"),
        readiness=(manifest.get("readiness") or {}).get("status"),
        minutes=payload.get("total_planned_minutes"),
        ops=ops,
        blocked=[op["key"] for op in ops if op["status"] == "blocked"],
    )


def run_trial(base: Path, changes: list[Change], repo_root: Path) -> TrialRoute:
    """Пересчёт от base с изменениями во временной папке (LLM и КЭ выключены): итог маршрута."""
    if not changes:
        # Без изменений rerun не запускается: итог — сам базовый прогон
        return route_of(base)
    with tempfile.TemporaryDirectory(prefix="cncplan-trial-") as folder:
        patch = Path(folder) / "patch.json"
        patch.write_text(
            json.dumps(
                [change.model_dump(include={"table", "key", "field", "value", "op"}) for change in changes],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        output = Path(folder) / "runs"
        command = [
            sys.executable,
            "-m",
            "cncplan.cli",
            "rerun",
            "--base",
            str(base),
            "--output",
            str(output),
            "--llm",
            "none",
            "--sketch",
            "none",
            "--change",
            str(patch),
        ]
        env = dict(
            os.environ,
            CNCPLAN_LLM_PROVIDER="none",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            PYTHONUTF8="1",
            PYTHONIOENCODING="utf-8",
        )
        try:
            done = subprocess.run(
                command,
                cwd=repo_root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TRIAL_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return TrialRoute(ok=False, error=f"пробный пересчёт дольше {TRIAL_TIMEOUT_S} с")
        try:
            result = json.loads(done.stdout) if done.stdout.strip() else {}
        except ValueError:
            result = {}
        run_dir = result.get("run_dir")
        if not run_dir or not Path(run_dir).is_dir():
            lines = [line for line in done.stderr.splitlines() if line.strip()]
            return TrialRoute(ok=False, error=(lines[-1] if lines else f"код {done.returncode}")[:300])
        return route_of(Path(run_dir))


def applied_changes(manifest: dict) -> list[AppliedChange]:
    """Изменения условий, применённые в прогоне (по манифесту)."""
    result = []
    for item in manifest.get("changes") or []:
        try:
            result.append(AppliedChange.model_validate(item))
        except ValueError:
            continue
    return result


def plain(change: Change) -> Change:
    """Изменение без старого значения: в таком виде его принимает rerun --change."""
    return Change(table=change.table, key=change.key, field=change.field, value=change.value, op=change.op)


def machine_rows(run_dir: Path) -> dict[str, dict[str, str]]:
    """Строки A05_01 в состоянии прогона (исходный файл плюс применённые изменения)."""
    # Импорт по месту: модуль cli при загрузке настраивает потоки численных библиотек
    from cncplan.cli import base_editor
    from cncplan.orchestrator.runner import read_manifest

    editor, _ = base_editor(run_dir, read_manifest(run_dir))
    return editor.table("A05_01").rows


def blank_of(run_dir: Path) -> dict[str, float]:
    """Заготовка из задания прогона, мм."""
    kit = read_json(run_dir / "00_kit.json", {}) or {}
    blank = (kit.get("order") or {}).get("blank") or {}
    return {axis: float(blank[axis]) for axis in ("x", "y", "z") if axis in blank}


def number(text: object) -> float | None:
    """Число из ячейки или None."""
    try:
        return float(str(text).replace(",", "."))
    except ValueError:
        return None


def fix_candidates(run_dir: Path, blocked_ops: list[dict]) -> tuple[list[dict], list[dict]]:
    """Кандидаты на снятие блокировки: (проверяемые изменениями, действия в цехе без пересчёта)."""
    manifest = read_json(run_dir / "manifest.json", {}) or {}
    options: list[dict] = []
    actions: list[dict] = []
    seen: set[str] = set()

    def add(text: str, base: Path, changes: list[Change], why: str) -> None:
        """Добавляет кандидата, если такого набора изменений от той же базы ещё нет."""
        key = json.dumps([str(base), [c.model_dump() for c in changes]], ensure_ascii=False, sort_keys=True)
        if key in seen:
            return
        seen.add(key)
        options.append({"text": text, "why": why, "base": base, "changes": changes})

    # 1. Отменить одно из изменений условий этого прогона
    applied = applied_changes(manifest)
    base_path = Path(manifest["reused_from"]) if manifest.get("reused_from") else None
    if base_path is not None and base_path.is_dir():
        for index, change in enumerate(applied):
            rest = [plain(other) for i, other in enumerate(applied) if i != index]
            add(f"Отменить изменение: {describe(change)}", base_path, rest, "изменение условий этого прогона")

    # 2. Станки, отклонённые по доступности или по рабочей зоне. Станок, выключенный изменением этого
    # прогона, уже покрыт отменой изменения (п. 1): второй раз его не предлагаем
    switched_off = {c.key for c in applied if c.table == "A05_01" and c.field == "available"}
    rows = machine_rows(run_dir)
    blank = blank_of(run_dir)
    for op in blocked_ops:
        for candidate in op.get("candidates") or []:
            machine, reason = candidate.get("machine"), candidate.get("reason_code")
            row = rows.get(machine or "")
            if row is None:
                continue
            if reason == "NOT_AVAILABLE" and machine not in switched_off:
                add(
                    f"Вернуть станок {machine} в работу (A05_01.available = yes)",
                    run_dir,
                    [Change(table="A05_01", key=machine, field="available", value="yes")],
                    f"{op['seq']} {op['name']}: {candidate.get('detail') or 'станок недоступен'}",
                )
            elif reason == "ENVELOPE" and blank:
                changes = []
                for axis in ("x", "y", "z"):
                    column = f"capacity_{axis}_mm"
                    have = number(row.get(column))
                    if have is not None and axis in blank and have < blank[axis]:
                        changes.append(Change(table="A05_01", key=machine, field=column, value=f"{blank[axis]:g}"))
                if changes:
                    sizes = ", ".join(f"{c.field.split('_')[1].upper()} ≥ {c.value} мм" for c in changes)
                    add(
                        f"Рабочая зона {machine}: {sizes}",
                        run_dir,
                        changes,
                        f"{op['seq']} {op['name']}: {candidate.get('detail') or 'заготовка не помещается'}",
                    )
            elif reason == "ACTIVE_FAILURE":
                actions.append(
                    {
                        "text": f"Устранить активный отказ станка {machine} (журнал A09) и пересчитать",
                        "why": f"{op['seq']} {op['name']}: {candidate.get('detail') or 'отказ активен'}",
                    }
                )
    return options[:MAX_UNBLOCK_TRIALS], actions


def unblock(run_dir: Path, repo_root: Path) -> dict:
    """Как снять блокировку: проверенные пересчётом изменения и действия в цехе."""
    current = route_of(run_dir)
    payload = (read_json(run_dir / "03_route.json", {}) or {}).get("payload") or {}
    blocked_ops = [op for op in payload.get("ops") or [] if op.get("status") == "blocked"]
    if not blocked_ops:
        return {"run": run_dir.name, "blocked": [], "options": [], "actions": []}
    options, actions = fix_candidates(run_dir, blocked_ops)
    before = set(current.blocked)
    names = {op["key"]: f"{op.get('seq')} {op.get('name')}" for op in current.ops}
    results = []
    for option in options:
        trial = run_trial(option["base"], option["changes"], repo_root)
        after = set(trial.blocked)
        unblocked = sorted(before - after) if trial.ok else []
        results.append(
            {
                "text": option["text"],
                "why": option["why"],
                "base": option["base"].name,
                "changes": [c.model_dump(include={"table", "key", "field", "value", "op"}) for c in option["changes"]],
                "change_texts": [describe(c) for c in option["changes"]],
                "verified": trial.ok,
                "error": trial.error,
                "solves": trial.ok and not after,
                "unblocked": [names.get(key, key) for key in unblocked],
                "still_blocked": [names.get(key, key) for key in sorted(after & before)],
                "new_blocked": sorted(after - before),
                "readiness": trial.readiness,
                "minutes_before": current.minutes,
                "minutes_after": trial.minutes,
            }
        )
    # Полностью снимающие блокировку — первыми, среди них — с меньшим числом изменений и меньшим временем
    results.sort(key=lambda r: (not r["solves"], -len(r["unblocked"]), len(r["changes"]), r["minutes_after"] or 0))
    return {
        "run": run_dir.name,
        "blocked": [names.get(op["key"], op["key"]) for op in blocked_ops],
        "options": results,
        "actions": actions,
    }


def priority_reason(run_dir: Path, seq_key: str, alternative_machine: str | None) -> str:
    """Почему в маршруте выбран свой станок, а не станок варианта: по кандидатам A3 этого прогона (U03)."""
    payload = (read_json(run_dir / "03_route.json", {}) or {}).get("payload") or {}
    op = next((item for item in payload.get("ops") or [] if item.get("key") == seq_key), None)
    if op is None:
        return ""
    chosen = next((c for c in op.get("candidates") or [] if c.get("machine") == op.get("machine_id")), None)
    other = next((c for c in op.get("candidates") or [] if c.get("machine") == alternative_machine), None)
    if other is None:
        return f"{alternative_machine} нет среди кандидатов A3"
    if other.get("verdict") == "rejected":
        return f"{alternative_machine} отклонён: {other.get('detail') or other.get('reason_code')}"
    risk_chosen, risk_other = (chosen or {}).get("risk"), other.get("risk")
    if risk_chosen is not None and risk_other is not None:
        return (
            f"оба станка доступны и применимы; выбран {op.get('machine_id')}: риск отказа за 24 ч "
            f"{format_risk(risk_chosen)} против {format_risk(risk_other)} у {alternative_machine} "
            "(U03: доступность → применимость → риск)"
        )
    return f"оба станка допустимы; выбран {op.get('machine_id')} по порядку U03 (доступность → применимость → риск)"


def variant_conditions(run_dir: Path) -> list[tuple[str, list[Change]]]:
    """Условия, при которых A3 выберет другой маршрут: (подпись варианта, изменения для пробного пересчёта).

    1. Перенос на другой допустимый станок: операции, для которых станок X допустим (кандидат A3 «feasible»),
       но выбран другой, закрепляются за X (A05_02.machine_ids = X).
    2. Без станка: станок маршрута исключается целиком (A05_01.available = no), A3 подбирает замену сам.
    """
    payload = (read_json(run_dir / "03_route.json", {}) or {}).get("payload") or {}
    ops = [
        op
        for op in payload.get("ops") or []
        if op.get("op_code") and op.get("machine_id") and not str(op["machine_id"]).startswith(SERVICE_MACHINES_PREFIX)
    ]
    conditions: list[tuple[str, list[Change]]] = []
    others: dict[str, list[dict]] = {}
    for op in ops:
        for candidate in op.get("candidates") or []:
            machine = candidate.get("machine")
            if candidate.get("verdict") == "feasible" and machine and machine != op["machine_id"]:
                others.setdefault(machine, []).append(op)
    for machine, moved in sorted(others.items()):
        codes = sorted({op["op_code"] for op in moved})
        seqs = ", ".join(sorted({op["seq"] for op in moved}))
        conditions.append(
            (
                f"Операции {seqs} на {machine}",
                [Change(table="A05_02", key=code, field="machine_ids", value=machine) for code in codes],
            )
        )
    used = sorted({op["machine_id"] for op in ops})
    for excluded in [(m,) for m in used] + list(combinations(used, 2)):
        conditions.append(
            (
                f"Без {', '.join(excluded)}",
                [Change(table="A05_01", key=m, field="available", value="no") for m in excluded],
            )
        )
    return conditions


def alternatives(run_dir: Path, repo_root: Path) -> dict:
    """До MAX_ALTERNATIVES выполнимых маршрутов, отличных от выбранного, с причиной выбора текущего."""
    current = route_of(run_dir)
    summary = current.as_dict() | {
        "machines": sorted({op["machine"] for op in current.ops if op["machine"]}),
        "transfers": sum(1 for op in current.ops if (op["op_code"] or "") == "OP15"),
    }
    if current.blocked:
        return {
            "run": run_dir.name,
            "current": summary,
            "variants": [],
            "tried": [],
            "note": "В маршруте есть заблокированные операции: сначала снимите блокировку.",
        }
    seen = {tuple((op["key"], op["machine"]) for op in current.ops)}
    by_key = {op["key"]: op for op in current.ops}
    variants, tried = [], []
    for title, changes in variant_conditions(run_dir):
        if len(variants) >= MAX_ALTERNATIVES:
            break
        trial = run_trial(run_dir, changes, repo_root)
        tried.append({"title": title, "ok": trial.ok, "blocked": len(trial.blocked), "error": trial.error})
        if not trial.ok or trial.blocked:
            continue
        mark = tuple((op["key"], op["machine"]) for op in trial.ops)
        if mark in seen:
            continue
        seen.add(mark)
        first = next(
            (op for op in trial.ops if op["key"] in by_key and by_key[op["key"]]["machine"] != op["machine"]), None
        )
        variants.append(
            {
                "title": title,
                "condition": [describe(c) for c in changes],
                "machines": sorted({op["machine"] for op in trial.ops if op["machine"]}),
                "transfers": sum(1 for op in trial.ops if (op["op_code"] or "") == "OP15"),
                "minutes": trial.minutes,
                "readiness": trial.readiness,
                "ops": trial.ops,
                "first_difference": first
                and {
                    "op": f"{first['seq']} {first['name']}",
                    "current": by_key[first["key"]]["machine"],
                    "variant": first["machine"],
                    "why_current": priority_reason(run_dir, first["key"], first["machine"]),
                },
            }
        )
    return {"run": run_dir.name, "current": summary, "variants": variants, "tried": tried}
