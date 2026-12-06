"""Метки по U08: y(t)=1, если новый FAILURE начинается в (t, t+24ч]; активный отказ исключается."""

from __future__ import annotations

from .load import HORIZON_H, HOUR, Event

H = HORIZON_H * HOUR


def active_failure(events: list[Event], machine: str, t: int, state: str | None = None) -> bool:
    """Отказ активен в t: состояние FAILURE в телеметрии либо t внутри [started_at, ended_at).
    Событие без ended_at считается продолжающимся."""
    if state == "FAILURE":
        return True
    return any(
        e.type == "FAILURE" and e.machine_id == machine and e.start <= t and (e.end is None or t < e.end)
        for e in events
    )


def label_point(events: list[Event], machine: str, t: int, state: str | None = None) -> int | None:
    """1/0 или None, если точка исключается (активный отказ).

    Интервал открыт слева и закрыт справа: start == t не считается «новым» отказом
    (в t он уже активен), start == t+24ч считается. PLANNED_MAINT и OTHER_STOP не дают y=1.
    """
    if active_failure(events, machine, t, state):
        return None
    return int(any(e.type == "FAILURE" and e.machine_id == machine and t < e.start <= t + H for e in events))
