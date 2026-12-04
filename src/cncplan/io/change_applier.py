"""Изменения справочника оборудования для повторного прогона."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, TypeAdapter

from .kit_loader import Kit, Machine, parse_machine, participant_path, rows_by

FIELDS = set(Machine.model_fields) - {"machine_id"}


class Change(BaseModel):
    table: Literal["A05_01"] = "A05_01"
    key: str
    field: str
    value: str | float | list[str] | None


class AppliedChange(Change):
    old: str | float | list[str] | None


def parse_set(value: str) -> Change:
    address, delimiter, new_value = value.partition("=")
    fields = address.split(".")
    if not delimiter or len(fields) != 3:
        raise ValueError("--set ожидает A05_01.<станок>.<поле>=<значение>")
    table, key, field = fields
    return Change(table=table, key=key, field=field, value=new_value)


def read_changes(path: Path, kit: Kit) -> list[Change]:
    path = participant_path(path)
    if path.suffix.lower() == ".json":
        return TypeAdapter(list[Change]).validate_json(path.read_text(encoding="utf-8-sig"))
    if path.suffix.lower() != ".csv":
        raise ValueError("Файл изменения должен быть JSON-патчем или заменой A05_01 в CSV")
    rows = rows_by(path, "machine_id")
    extra = rows.keys() - kit.machines.keys()
    if extra:
        raise ValueError(f"В замене A05_01 появились неизвестные рабочие места: {', '.join(sorted(extra))}")
    changes = []
    for key, original in sorted(kit.machines.items()):
        if key not in rows:
            changes.append(Change(key=key, field="available", value="no"))
            continue
        replacement = parse_machine(rows[key])
        new_fields = replacement.model_dump(mode="json")
        for field in sorted(FIELDS):
            if new_fields[field] != original.model_dump(mode="json")[field]:
                changes.append(Change(key=key, field=field, value=new_fields[field]))
    return changes


def apply_changes(kit: Kit, changes: list[Change]) -> tuple[Kit, list[AppliedChange]]:
    machines = kit.machines.copy()
    applied = []
    for change in changes:
        if change.key not in machines or change.field not in FIELDS:
            raise ValueError(f"Неизвестное поле оборудования: {change.key}.{change.field}")
        values = machines[change.key].model_dump(mode="json")
        old = values[change.field]
        value = change.value
        if change.field == "operation_ids" and isinstance(value, str):
            value = value.split("|") if value else []
        values[change.field] = None if value == "" else value
        machines[change.key] = Machine.model_validate(values)
        new = machines[change.key].model_dump(mode="json")[change.field]
        if new != old:
            applied.append(AppliedChange(key=change.key, field=change.field, value=new, old=old))
    return kit.model_copy(update={"machines": machines}), applied
