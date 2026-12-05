"""Совместимость: декодер DAT перенесён в пакет cncplan (cncplan.vibro.disco_dat), чтобы его видел веб-сервер.

Команда из AGENTS.md продолжает работать: python -m vibro.disco_dat FILE.dat [--csv out.csv]
"""

import sys

from cncplan.vibro.disco_dat import SAMPLE_PERIOD_BY_CODE, DiscoRecord, _main, read_disco

__all__ = ["SAMPLE_PERIOD_BY_CODE", "DiscoRecord", "read_disco"]

if __name__ == "__main__":
    _main(sys.argv[1:])
