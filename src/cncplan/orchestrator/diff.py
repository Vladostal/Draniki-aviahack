"""Сравнение двух прогонов: что изменили, как поменялись маршрут, карты, вопросы и прогноз.

Результат компактный: только изменившиеся значения, без полных дампов карт.
"""

import json
from pathlib import Path

from cncplan.agents.a5_docs.content import humanize, reason_text
from cncplan.contracts.forecast import format_risk
from cncplan.contracts.route import RouteOperation, RoutePlan
from cncplan.io.change_applier import describe

from .runner import FILES, read_manifest, read_route

FIELDS = ("machine_id", "status", "reason_code", "requirement_ids", "t_batch")


def read_payload(run_dir: Path, agent: str) -> dict:
    """Payload результата агента или пустой словарь, если агент не запускался."""
    path = run_dir / FILES[agent]
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("payload") or {}


def chosen_risk(op: RouteOperation | None) -> str | None:
    """Риск выбранного станка операции в виде «M01 0.050 (low)»."""
    if op is None or op.machine_id is None:
        return None
    chosen = next((c for c in op.candidates if c.verdict == "chosen"), None)
    if chosen is None:
        return op.machine_id
    return f"{op.machine_id} {format_risk(chosen.risk)} ({chosen.level or 'unknown'})"


def change_reason(old: RouteOperation, new: RouteOperation) -> str | None:
    """Почему прежний станок больше не выбран: отказ кандидата в новом маршруте или код причины."""
    if old.machine_id and old.machine_id != new.machine_id:
        candidate = next((c for c in new.candidates if c.machine == old.machine_id), None)
        if candidate is not None and candidate.verdict == "rejected":
            # Текст A3 (detail) уже называет причину по-русски; код — только если текста нет.
            return f"{old.machine_id}: {candidate.detail or candidate.reason_code}"
        if candidate is not None:
            # Решающий критерий выбора называет сам A3 в decision.risk_effect новой операции.
            effect = new.decision.risk_effect
            return f"{old.machine_id} допустим, выбран {new.machine_id}" + (f": {effect}" if effect else "")
    return new.reason_code


def short_op(op: RouteOperation) -> dict:
    """Краткая запись операции для списков добавленных и снятых."""
    return {"key": op.key, "seq": op.seq, "op_code": op.op_code, "machine_id": op.machine_id, "status": op.status}


def route_diff(before: RoutePlan, after: RoutePlan) -> dict:
    """Изменения маршрута по устойчивым ключам операций."""
    old = {op.key: op for op in before.ops}
    new = {op.key: op for op in after.ops}
    changed = []
    for key in sorted(old.keys() & new.keys(), key=lambda item: new[item].seq):
        fields = {
            name: {"before": getattr(old[key], name), "after": getattr(new[key], name)}
            for name in FIELDS
            if getattr(old[key], name) != getattr(new[key], name)
        }
        risk = {"before": chosen_risk(old[key]), "after": chosen_risk(new[key])}
        if fields or risk["before"] != risk["after"]:
            changed.append(
                {
                    "key": key,
                    "seq": new[key].seq,
                    "op_code": new[key].op_code,
                    "name": new[key].name,
                    "changes": fields,
                    "risk": risk,
                    "reason": change_reason(old[key], new[key]),
                }
            )
    return {
        "added": [short_op(new[key]) for key in sorted(new.keys() - old.keys(), key=lambda k: new[k].seq)],
        "removed": [short_op(old[key]) for key in sorted(old.keys() - new.keys(), key=lambda k: old[k].seq)],
        "changed": changed,
        "total_minutes": {"before": before.full_batch_minutes, "after": after.full_batch_minutes},
        "partial_minutes": {
            side: plan.total_planned_minutes
            for side, plan in (("before", before), ("after", after))
            if plan.full_batch_minutes is None
        },
    }


def scalar(value: object) -> str | None:
    """Значение поля карты строкой: у величин с источником берём только value."""
    if isinstance(value, dict):
        value = value.get("value")
    if value is None or value == "":
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def card_summary(card: dict) -> dict[str, str]:
    """Поля карты, которые показываем в diff: станок, установ, инструмент, режимы, нормы времени,
    требования и пределы переходов, критерий годности и пригодность СИ строк ОК ТК."""
    fields = {
        "станок": card.get("machine"),
        "статус": card.get("status"),
        "причина блокировки": card.get("block_reason"),
        "установ": card.get("setup_text"),
        "Тпз, мин": card.get("t_pz"),
        "Тшт, мин": card.get("t_sht"),
        "риск": card.get("risk_note"),
        "рабочее место": card.get("workplace"),
    }
    for transition in card.get("transitions") or []:
        tid = transition.get("tid") or transition.get("tr_no")
        mode = transition.get("mode") or {}
        fields[f"{tid} инструмент"] = transition.get("tooling_text") or transition.get("tool_id")
        fields[f"{tid} режим"] = mode.get("cutting_resource_id")
        for name in ("n", "F", "ap", "passes"):
            fields[f"{tid} {name}"] = mode.get(name)
        # Графа «Требование и контроль»: требования A02 с пределами (меняются при правке допуска).
        fields[f"{tid} требование и контроль"] = (transition.get("control_text") or "").replace("\n", "; ")
    for line in card.get("lines") or []:
        rq = line.get("requirement_id")
        fields[f"{rq} СИ"] = line.get("instrument_id")
        fields[f"{rq} критерий годности"] = line.get("criterion_text")
        fit = line.get("instrument_ok")
        if fit is not None:
            note = line.get("instrument_note") or ""
            fields[f"{rq} СИ пригодно"] = "да" if fit else "нет" + (f": {note}" if note else "")
    return {name: text for name, value in fields.items() if (text := scalar(value)) is not None}


def process_cards(run_dir: Path, route: RoutePlan) -> dict[str, tuple[str, dict[str, str]]]:
    """Карты A4 по ключу операции: (номер карты, краткая сводка полей)."""
    report = read_payload(run_dir, "A4")
    keys = {op.seq: op.key for op in route.ops}
    cards = {}
    for card in [*(report.get("op_cards") or []), *(report.get("blocked_cards") or [])]:
        key = keys.get(str(card.get("seq")))
        if key is not None:
            cards[key] = (card.get("card_id") or str(card.get("seq")), card_summary(card))
    inspection = report.get("inspection_card")
    if inspection:
        key = keys.get(str(inspection.get("seq")), "OP80")
        cards[key] = (inspection.get("card_id") or "ОК ТК", card_summary(inspection))
    return cards


def cards_diff(before: dict, after: dict) -> list[dict]:
    """Изменившиеся поля карт: только пары «до → после»."""
    result = []
    for key in sorted(before.keys() | after.keys()):
        old_id, old = before.get(key, (None, {}))
        new_id, new = after.get(key, (None, {}))
        names = old.keys() | new.keys()
        if old_id is None or new_id is None:
            # Карта появилась или снята целиком: показываем только станок, статус и причину блокировки.
            names &= {"станок", "статус", "причина блокировки"}
        fields = [
            {"field": name, "before": old.get(name), "after": new.get(name)}
            for name in sorted(names)
            if old.get(name) != new.get(name)
        ]
        if fields or old_id != new_id:
            result.append({"key": key, "card_before": old_id, "card_after": new_id, "fields": fields})
    return result


def questions_diff(before: Path, after: Path) -> dict:
    """Вопросы технологу: добавленные и снятые (по qid)."""

    def read(run_dir: Path) -> dict[str, str]:
        """Вопросы прогона: qid → «[важность] текст»."""
        path = run_dir / "questions.json"
        items = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        return {item["qid"]: f"[{item['severity']}] {item['text']}" for item in items}

    old, new = read(before), read(after)
    return {
        "added": [{"qid": qid, "text": new[qid]} for qid in sorted(new.keys() - old.keys())],
        "removed": [{"qid": qid, "text": old[qid]} for qid in sorted(old.keys() - new.keys())],
    }


# Статус прогноза A6 по-русски для diff.
FORECAST_STATUS_RU = {"ok": "оценка есть", "in_failure": "станок в отказе", "insufficient_data": "мало данных"}


def forecast_diff(before: Path, after: Path) -> list[dict]:
    """Изменения прогноза A6 по станкам (риск, уровень, статус)."""

    def read(run_dir: Path) -> dict[str, str]:
        """Прогноз прогона по станкам: риск, уровень и статус строкой."""
        return {
            item["machine_id"]: (
                f"{format_risk(item.get('risk'))} ({humanize(item.get('level') or 'unknown')}, "
                f"{FORECAST_STATUS_RU.get(item.get('status') or 'ok', item.get('status'))})"
            )
            for item in read_payload(run_dir, "A6").get("forecasts") or []
        }

    old, new = read(before), read(after)
    return [
        {"machine_id": machine, "before": old.get(machine), "after": new.get(machine)}
        for machine in sorted(old.keys() | new.keys())
        if old.get(machine) != new.get(machine)
    ]


def docs_diff(before: Path, after: Path) -> dict:
    """Выпущенные документы: появившиеся и пропавшие файлы."""

    def read(run_dir: Path) -> set[str]:
        """Имена выпущенных файлов прогона."""
        return {Path(item.get("path", "")).name for item in read_payload(run_dir, "A5").get("files") or []}

    old, new = read(before), read(after)
    return {"added": sorted(new - old), "removed": sorted(old - new)}


def diff_runs(before: Path, after: Path) -> dict:
    """Компактный diff двух прогонов."""
    old_manifest, new_manifest = read_manifest(before), read_manifest(after)
    old_route, new_route = read_route(before), read_route(after)
    prefix = len(old_manifest.changes)
    changes = (
        new_manifest.changes[prefix:] if new_manifest.changes[:prefix] == old_manifest.changes else new_manifest.changes
    )
    return {
        "before": str(before),
        "after": str(after),
        "changes": [describe(change) for change in changes],
        "status": {"before": old_manifest.status, "after": new_manifest.status},
        "readiness": {
            "before": old_manifest.readiness.status if old_manifest.readiness is not None else None,
            "after": new_manifest.readiness.status if new_manifest.readiness is not None else None,
        },
        **route_diff(old_route, new_route),
        "blocked": [
            {
                "seq": op.seq,
                "op_code": op.op_code,
                "name": op.name,
                "reason_code": op.reason_code,
                "features": op.features,
            }
            for op in new_route.ops
            if op.status == "blocked"
        ],
        "process_cards": cards_diff(process_cards(before, old_route), process_cards(after, new_route)),
        "questions": questions_diff(before, after),
        "forecast": forecast_diff(before, after),
        "docs": docs_diff(before, after),
    }


def batch_minutes_text(diff: dict, side: str) -> str:
    """Показывает статус суммы без выдачи частичной нормы за время партии."""
    total = diff["total_minutes"][side]
    if total is None:
        partial = (diff.get("partial_minutes") or {}).get(side)
        return f"не определено (назначенные операции: {partial:g} мин)" if partial is not None else "не определено"
    status = (diff.get("readiness") or {}).get(side)
    return f"{total:g} мин" + (" (условно)" if status == "review_required" else "")


def summary_lines(diff: dict) -> list[str]:
    """Краткая сводка diff для консоли."""
    lines = [f"Статус: {diff['status']['before']} → {diff['status']['after']}"]
    readiness = diff.get("readiness") or {}
    if readiness.get("before") or readiness.get("after"):
        lines.append(f"Готовность к исполнению: {readiness.get('before') or '—'} → {readiness.get('after') or '—'}")
    lines.extend(f"Изменение: {text}" for text in diff["changes"])
    for op in diff["changed"]:
        machine = op["changes"].get("machine_id")
        if machine:
            lines.append(
                f"{op['seq']} {op['op_code']}: {machine['before'] or '—'} → {machine['after'] or '—'}"
                + (f" ({op['reason']})" if op.get("reason") else "")
            )
    lines.extend(f"Добавлена {op['seq']} {op['op_code'] or op['key']}" for op in diff["added"])
    lines.extend(f"Снята {op['seq']} {op['op_code'] or op['key']}" for op in diff["removed"])
    lines.extend(
        f"Заблокирована {op['seq']} {op['op_code'] or op['name']}: {op['reason_code']}" for op in diff["blocked"]
    )
    changed_cards = sorted(
        {card["card_after"] or card["card_before"] for card in diff["process_cards"] if card["fields"]}
    )
    if changed_cards:
        lines.append(f"Изменились карты: {', '.join(changed_cards)}")
    questions = diff["questions"]
    lines.append(f"Вопросы технологу: +{len(questions['added'])} / −{len(questions['removed'])}")
    lines.extend(
        f"Прогноз {item['machine_id']}: {item['before'] or '—'} → {item['after'] or '—'}" for item in diff["forecast"]
    )
    lines.append(f"Время на партию: {batch_minutes_text(diff, 'before')} → {batch_minutes_text(diff, 'after')}")
    return lines


# Статус операции и карты по-русски для diff.md.
STATUS_RU = {"planned": "назначена", "conditional": "условно", "blocked": "заблокирована"}


def card_value(value: str | None) -> str:
    """Значение поля карты для diff.md: коды причин и статусы по-русски, пустое — «—»."""
    if not value:
        return "—"
    return STATUS_RU.get(value) or humanize(value)


def render_markdown(diff: dict) -> str:
    """Лист изменений в Markdown для жюри (diff.md)."""
    out = ["# Лист изменений", "", f"До: `{diff['before']}`  ", f"После: `{diff['after']}`", ""]
    out.append(f"**Статус:** {diff['status']['before']} → {diff['status']['after']}")
    readiness = diff.get("readiness") or {}
    if readiness.get("before") or readiness.get("after"):
        out += ["", f"**Готовность к исполнению:** {readiness.get('before') or '—'} → {readiness.get('after') or '—'}"]
    out += ["", "## Применённые изменения", ""]
    out += [f"- {text}" for text in diff["changes"]] or ["- нет"]
    out += [
        "",
        "## Маршрут",
        "",
        "| № | Операция | Станок до → после | Риск до → после | Причина |",
        "|---|---|---|---|---|",
    ]
    for op in diff["changed"]:
        machine = op["changes"].get("machine_id") or {"before": None, "after": None}
        machine_text = (
            f"{machine['before'] or '—'} → {machine['after'] or '—'}"
            if op["changes"].get("machine_id")
            else "без изменений"
        )
        status = op["changes"].get("status")
        if status:
            machine_text += f"; {card_value(status['before'])} → {card_value(status['after'])}"
        out.append(
            f"| {op['seq']} | {op['op_code'] or op['key']} {op['name']} | {machine_text} | "
            f"{card_value(op['risk']['before'])} → {card_value(op['risk']['after'])} | {humanize(op.get('reason'))} |"
        )
    for title, items in (("Добавлены операции", diff["added"]), ("Сняты операции", diff["removed"])):
        if items:
            out += ["", f"**{title}:** " + ", ".join(f"{op['seq']} {op['op_code'] or op['key']}" for op in items)]
    out += [
        "",
        f"Время на партию: {batch_minutes_text(diff, 'before')} → {batch_minutes_text(diff, 'after')}",
        "",
        "## Заблокированные операции",
        "",
    ]
    out += [
        f"- {op['seq']} {op['op_code'] or ''} {op['name']}: {op['reason_code']} — {reason_text(op['reason_code'])}"
        for op in diff["blocked"]
    ] or ["- нет"]
    out += ["", "## Изменения карт", ""]
    for card in diff["process_cards"]:
        out.append(f"**{card['card_after'] or card['card_before']}** ({card['key']})")
        if card["card_before"] != card["card_after"]:
            out.append(f"- карта: {card['card_before'] or '—'} → {card['card_after'] or '—'}")
        out += [
            f"- {item['field']}: {card_value(item['before'])} → {card_value(item['after'])}" for item in card["fields"]
        ]
        out.append("")
    if not diff["process_cards"]:
        out += ["- нет", ""]
    questions = diff["questions"]
    out += ["## Вопросы технологу", ""]
    out += [f"- добавлен {item['qid']}: {humanize(item['text'])}" for item in questions["added"]]
    out += [f"- снят {item['qid']}: {humanize(item['text'])}" for item in questions["removed"]]
    if not questions["added"] and not questions["removed"]:
        out.append("- без изменений")
    out += ["", "## Прогноз A6", ""]
    out += [f"- {item['machine_id']}: {item['before'] or '—'} → {item['after'] or '—'}" for item in diff["forecast"]]
    if not diff["forecast"]:
        out.append("- без изменений")
    docs = diff["docs"]
    if docs["added"] or docs["removed"]:
        out += ["", "## Документы", ""]
        out += [f"- новый: {name}" for name in docs["added"]] + [f"- снят: {name}" for name in docs["removed"]]
    return "\n".join(out) + "\n"
