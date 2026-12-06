"""Необязательная LLM-формулировка пояснений для A07_02 — только через Anthropic (Claude).

LLM не считает риск и не выбирает станок (AGENTS.md, п. 4): она лишь пересказывает уже готовые числа.
Фильтр фактов: любое число или ID в ответе обязано присутствовать во входных данных, иначе ответ
отбрасывается и остаётся шаблонный текст. Отдельный CLI A6 использует Anthropic по умолчанию
при наличии ANTHROPIC_API_KEY. Флаг --llm none оставляет только шаблонный текст.
"""

from __future__ import annotations

import os
import re

from cncplan.contracts.forecast import ForecastReport, MachineForecast, format_risk

DEFAULT_MODEL = "claude-sonnet-5-5"
SYSTEM = (
    "Ты помощник технолога машиностроительного цеха. Пиши по-русски, 1–2 предложения. "
    "Используй ТОЛЬКО числа и идентификаторы из входных данных, ничего не добавляй и не округляй иначе. "
    "Не давай рекомендаций по выбору станка и не называй причину отказа — только опиши, "
    "какие признаки сильнее всего подняли оценку риска."
)
_NUM = re.compile(r"[A-Z]+\d+|\d+(?:[.,]\d+)?")


def facts_text(f: MachineForecast) -> str:
    """Факты одного прогноза, которые LLM разрешено пересказать."""
    lines = [f"Станок {f.machine_id}; горизонт {f.horizon_h} ч; риск {format_risk(f.risk)} (уровень {f.level})."]
    lines += [f"Фактор: {x.label_ru}; значение {x.value:g}; вклад {x.contribution:+.2f}." for x in f.top_factors]
    return "\n".join(lines)


def fact_guard(answer: str, facts: str) -> bool:
    """True, если все числа и ID из ответа есть во входных фактах."""

    def norm(text: str) -> set[str]:
        """Числа и ID текста в единой записи: десятичная точка, без знака «+»."""
        return {t.replace(",", ".").lstrip("+") for t in _NUM.findall(text)}

    return norm(answer) <= norm(facts) | {"0", "1", "2", "3"}


def explain_with_anthropic(report: ForecastReport, client=None, model: str | None = None) -> dict[str, str]:
    """Возвращает {machine_id: текст «[LLM] …»} только для станков, где ответ прошёл фильтр фактов."""
    if client is None:
        import anthropic  # импорт отложен: офлайн-режим не требует SDK и ключа

        client = anthropic.Anthropic()
    model = model or os.environ.get("A6_LLM_MODEL", DEFAULT_MODEL)
    out: dict[str, str] = {}
    for f in report.forecasts:
        if f.risk is None:
            continue
        facts = facts_text(f)
        try:
            msg = client.messages.create(
                model=model, max_tokens=300, system=SYSTEM, messages=[{"role": "user", "content": facts}]
            )
            text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
        except Exception:  # сеть/ключ/лимиты: откат на шаблон
            continue
        if text and fact_guard(text, facts):
            out[f.machine_id] = "[LLM] " + text
    return out
