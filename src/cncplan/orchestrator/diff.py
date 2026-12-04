"""Смысловое сравнение назначений по устойчивым ключам операций."""

from pathlib import Path

from cncplan.contracts.route import RoutePlan

from .runner import FILES, load_envelope, read_route

FIELDS = ("machine_id", "status", "reason_code", "requirement_ids", "t_batch")


def route_diff(before: RoutePlan, after: RoutePlan) -> dict:
    old = {op.key: op for op in before.ops}
    new = {op.key: op for op in after.ops}
    added = [new[key].model_dump(mode="json") for key in new.keys() - old.keys()]
    removed = [old[key].model_dump(mode="json") for key in old.keys() - new.keys()]
    changed = []
    for key in sorted(old.keys() & new.keys()):
        fields = {
            field: {"before": getattr(old[key], field), "after": getattr(new[key], field)}
            for field in FIELDS if getattr(old[key], field) != getattr(new[key], field)
        }
        if fields:
            changed.append({"key": key, "op_code": new[key].op_code, "changes": fields})
    return {
        "added": sorted(added, key=lambda op: op["seq"]),
        "removed": sorted(removed, key=lambda op: op["seq"]),
        "changed": changed,
        "total_minutes": {"before": before.total_planned_minutes, "after": after.total_planned_minutes},
    }


def process_cards(run_dir: Path, route: RoutePlan) -> dict[str, dict]:
    path = run_dir / FILES["A4"]
    if not path.is_file():
        return {}
    report = load_envelope(path, "A4").payload
    keys = {op.seq: op.key for op in route.ops}
    cards = {
        keys[str(card["seq"])]: {field: value for field, value in card.items() if field != "seq"}
        for card in report.op_cards if str(card.get("seq")) in keys
    }
    if report.inspection_card:
        cards["OP80"] = {
            field: value for field, value in report.inspection_card.items() if field != "seq"
        }
    return cards


def diff_runs(before: Path, after: Path) -> dict:
    old_route, new_route = read_route(before), read_route(after)
    result = route_diff(old_route, new_route)
    old_cards = process_cards(before, old_route)
    new_cards = process_cards(after, new_route)
    result["process_cards"] = [
        {"key": key, "before": old_cards.get(key), "after": new_cards.get(key)}
        for key in sorted(old_cards.keys() | new_cards.keys()) if old_cards.get(key) != new_cards.get(key)
    ]
    return result
