"""Общие фикстуры pytest: тесты работают офлайн, без ключей LLM."""

import pytest


@pytest.fixture(autouse=True)
def isolate_llm_credentials(monkeypatch):
    """По умолчанию тесты не используют реальные ключи и не обращаются к LLM."""
    monkeypatch.setenv("CNCPLAN_LLM_PROVIDER", "none")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("QWEN_API_KEY", "")
    monkeypatch.setenv("LLM_API_KEY", "")
