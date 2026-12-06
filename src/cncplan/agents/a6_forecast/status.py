"""Статус подтверждённого отказа для штатного и резервного расчёта A6."""

from datetime import datetime

from cncplan.contracts.common import Question
from cncplan.contracts.forecast import MachineForecast

from .gaps import CADENCE_S
from .load import HORIZON_H, HOUR, fmt_ts

STALE_BLOCK_S = 2 * CADENCE_S


def failure_status(
    machine: str, as_of: int, calc_time: datetime | str | None, source: str
) -> tuple[MachineForecast, Question]:
    """Фиксирует уже начавшийся отказ с источником и вопросом технологу."""
    moment = fmt_ts(as_of)
    text = f"{machine}: на {moment} активен отказ ({source}); вероятность нового отказа не считается."
    return MachineForecast(
        machine_id=machine,
        as_of=moment,
        calc_time=calc_time,
        horizon_end=fmt_ts(as_of + HORIZON_H * HOUR),
        status="in_failure",
        level="unknown",
        data_flags=["in_failure_at_as_of"],
        question=text,
    ), Question(
        qid=f"A6-{machine}-IN_FAILURE",
        origin_agent="A6",
        severity="warn",
        text=text,
        what_to_clarify=f"Когда {machine} будет восстановлен и можно ли планировать на него операции?",
        default_assumed=f"{machine} не назначается до подтверждения восстановления.",
    )
