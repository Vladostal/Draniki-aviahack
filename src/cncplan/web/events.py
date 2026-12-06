"""События прогона для веб-интерфейса: короткая форма events.jsonl со сводкой результата агента.

Событие результата (output, recomputed, cache_hit, external) ссылается на файл конверта и его sha256.
К такому событию добавляются summary (runner.agent_facts по payload) и questions (число вопросов
конверта). Файл читается лениво, результат кэшируется по (папка прогона, файл, sha256).

A3 и A4 перезаписывают свои файлы на каждой итерации A3 ⇄ A4: если sha256 файла уже не совпадает
с событием, содержимое принадлежит другой итерации и сводка этому событию не выдаётся.
Ошибки чтения не ломают ответ: событие просто остаётся без summary.
"""

import json
import threading
from hashlib import sha256
from pathlib import Path

from cncplan.orchestrator.runner import agent_facts

# Поля события, которые отдаёт интерфейсу API (остальное — внутреннее: sha256, provider …).
EVENT_FIELDS = ("ts", "agent", "kind", "iteration", "file", "message")
# Виды событий, у которых есть файл результата агента.
RESULT_KINDS = {"output", "recomputed", "cache_hit", "external"}
# Предел числа записей в кэше сводок (прогон даёт около десятка событий с файлами).
CACHE_LIMIT = 4096

# Кэш: (папка прогона, файл, sha256) → (summary | None, questions) или None, если файл уже другой.
facts_cache: dict[tuple[str, str, str], tuple[str | None, int] | None] = {}
facts_lock = threading.Lock()


def facts_for(run_dir: Path, agent: str, file: str, digest: str | None) -> tuple[str | None, int] | None:
    """Сводка и число вопросов для события результата (с кэшем)."""
    key = (str(run_dir), file, digest or "")
    with facts_lock:
        if key in facts_cache:
            return facts_cache[key]
    path = run_dir / file
    result: tuple[str | None, int] | None = None
    cacheable = False
    try:
        inside = path.resolve().is_relative_to(run_dir.resolve())
        data = path.read_bytes() if inside else None
        envelope = json.loads(data.decode("utf-8")) if data is not None else None
    except (OSError, ValueError, RuntimeError):
        envelope = None
    if isinstance(envelope, dict):
        # JSON цел: результат окончательный (и совпадение, и промах по sha256 уже не изменятся).
        cacheable = bool(digest)
        if not digest or sha256(data).hexdigest() == digest:
            result = summarize(agent, envelope)
    if cacheable:
        with facts_lock:
            if len(facts_cache) >= CACHE_LIMIT:
                facts_cache.clear()
            facts_cache[key] = result
    return result


def summarize(agent: str, envelope: dict) -> tuple[str | None, int]:
    """(agent_facts по payload или None, число вопросов конверта)."""
    questions = envelope.get("questions")
    count = len(questions) if isinstance(questions, list) else 0
    agent_payload = envelope.get("payload")
    summary = None
    if isinstance(agent_payload, dict):
        try:
            summary = agent_facts(agent, agent_payload)
        except Exception:
            # Сводка необязательна: payload чужой версии не должен ломать ленту событий
            summary = None
    return summary, count


def refusal_items(refusals: object) -> list[dict]:
    """Короткая форма отказов A4 из события replan: операция, станок, код причины."""
    items = []
    for item in refusals if isinstance(refusals, list) else []:
        if not isinstance(item, dict):
            continue
        items.append(
            {
                "op": str(item.get("op_code") or ""),
                "machine": item.get("machine_id"),
                "reason_code": item.get("reason_code"),
            }
        )
    return items


def enrich_event(run_dir: Path, event: dict) -> dict:
    """Одно событие events.jsonl в форме API: поля контракта, summary/questions, refusals."""
    result = {key: event[key] for key in EVENT_FIELDS if key in event}
    file = event.get("file")
    if event.get("kind") in RESULT_KINDS and isinstance(file, str) and file:
        digest = event.get("sha256") if isinstance(event.get("sha256"), str) else None
        facts = facts_for(run_dir, str(event.get("agent")), file, digest)
        if facts is not None:
            summary, questions = facts
            if summary is not None:
                result["summary"] = summary
            result["questions"] = questions
    if "refusals" in event:
        result["refusals"] = refusal_items(event.get("refusals"))
    return result


def enrich_events(run_dir: Path, events: list[dict]) -> list[dict]:
    """Все события прогона в форме API.

    Раннер пишет iteration только в started и replan, а результат A3/A4 — без неё. Итерацию
    результата берём из последнего started того же агента: A3 ⇄ A4 идут последовательно.
    """
    result = []
    iterations: dict[str, int] = {}
    for event in events:
        item = enrich_event(run_dir, event)
        agent = str(event.get("agent"))
        if event.get("kind") == "started":
            if isinstance(event.get("iteration"), int):
                iterations[agent] = event["iteration"]
            else:
                iterations.pop(agent, None)
        elif event.get("kind") in RESULT_KINDS and "iteration" not in item and agent in iterations:
            item["iteration"] = iterations[agent]
        result.append(item)
    return result
