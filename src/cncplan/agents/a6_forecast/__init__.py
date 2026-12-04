"""Агент А6: прогноз риска отказа M01–M03 на 24 ч (детерминированный ML, без LLM в расчёте)."""
from .pipeline import DEFAULT_AS_OF_NP03, DEFAULT_SPLIT, run_a6

__all__ = ["run_a6", "DEFAULT_AS_OF_NP03", "DEFAULT_SPLIT"]
