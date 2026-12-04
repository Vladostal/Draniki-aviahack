"""Отдельный запуск A6: uv run --locked python scripts/run_a6.py --kit <папка детали> [--out runs/a6].

Аргументы те же, что у `python -m cncplan.agents.a6_forecast` (см. --help).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cncplan.agents.a6_forecast.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
