"""Запуск А6 из корня репозитория: uv run python scripts/run_a6.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cncplan.agents.a6_forecast.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
