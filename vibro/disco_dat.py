"""Чтение .dat-файлов цифрового осциллографа DiSco (режим «Самописец»).

Формат восстановлен по файлам из архива АВИА и сверен со скриншотами DiSco
(описание формата — docs/DISCO_DAT_format.md). Зависимость: numpy.

    from vibro.disco_dat import read_disco
    rec = read_disco("MAHO-500-(09-2) новые пластины.dat")
    rec.fs, rec.channels["A"], rec.time()

CLI: python -m vibro.disco_dat FILE.dat [--csv out.csv]
"""
from __future__ import annotations

import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# Код шага дискретизации (байт 0x12 заголовка) -> шаг, с.
# Известны только коды, подтверждённые скриншотами; при новом коде — сверить с ручкой «Дискретизация».
SAMPLE_PERIOD_BY_CODE = {
    0x32: 50e-6,  # MAHO 09-2 / 09-6 / 10-1: 20 кГц
    0x36: 10e-6,  # MAHO 02 холостой ход: 100 кГц
    0x37: 9e-6,   # AXILE G6: ~111,1 кГц
}

HEADER_TAG = 0xA0
CHANNEL_TAGS = {0xA1: "A", 0xA2: "B"}


@dataclass
class DiscoRecord:
    """Запись осциллографа DiSco: частота дискретизации, сигналы каналов в вольтах и служебные поля заголовка."""

    path: Path
    fs: float | None                      # Гц; None, если код дискретизации неизвестен
    channels: dict[str, np.ndarray]       # имя канала -> сигнал, В (float64)
    period_code: int
    range_codes: dict[str, int]           # код диапазона В/дел по каналам (для справки)
    display_strings: list[str] = field(default_factory=list)  # строки с экрана DiSco (Umax/Umin/Uср)

    @property
    def n(self) -> int:
        """Число отсчётов в канале."""
        return len(next(iter(self.channels.values())))

    @property
    def duration(self) -> float | None:
        """Длительность записи, с (None, если fs неизвестна)."""
        return self.n / self.fs if self.fs else None

    def time(self) -> np.ndarray:
        """Ось времени, с: массив длины n с шагом 1/fs."""
        if not self.fs:
            raise ValueError(f"неизвестен код дискретизации {self.period_code:#x}")
        return np.arange(self.n) / self.fs


def _pascal_strings(buf: bytes) -> list[str]:
    """Разбирает подряд идущие Pascal-строки cp1251 (байт длины + текст), пропуская нулевые разделители."""
    out, i = [], 0
    while i < len(buf):
        ln = buf[i]
        if not ln:  # строки разделены нулевыми байтами
            i += 1
            continue
        out.append(buf[i + 1:i + 1 + ln].decode("cp1251", "replace").strip())
        i += 1 + ln
    return out


def read_disco(path: str | Path) -> DiscoRecord:
    """Читает .dat DiSco и возвращает DiscoRecord с сигналами каналов в вольтах.

    Для перевода в ускорение: a [м/с²] = (U - U.mean()) / 0.0039 (датчик KD13, 3,9 мВ/(м/с²)).
    Канал A — вдоль оси шпинделя, канал B — радиальный (фото на слайде 3 задания).
    """
    path = Path(path)
    b = path.read_bytes()
    if b[0] != HEADER_TAG:
        raise ValueError(f"{path.name}: не похоже на DiSco .dat (первый байт {b[0]:#x})")
    hdr_len = struct.unpack_from("<I", b, 1)[0]          # 0x3B7B у всех известных файлов
    period_code = b[0x12]
    range_codes = {"A": b[0x14], "B": b[0x16]}
    strings = _pascal_strings(b[0x48:0x90])

    # После заголовка: 9 байт (01 09 00 ...), затем блоки каналов
    # [тег 0xA1/0xA2][u32 len = n*8 + 9][u32 n][n x float64 LE]
    pos = hdr_len + 9
    channels: dict[str, np.ndarray] = {}
    while pos + 9 <= len(b) and b[pos] in CHANNEL_TAGS:
        tag = b[pos]
        blen, n = struct.unpack_from("<II", b, pos + 1)
        if blen != n * 8 + 9:
            raise ValueError(f"{path.name}: блок {tag:#x} длина {blen} != {n}*8+9")
        channels[CHANNEL_TAGS[tag]] = np.frombuffer(b, "<f8", n, pos + 9).copy()
        pos += 9 + n * 8
    if not channels:
        raise ValueError(f"{path.name}: блоки каналов не найдены")

    return DiscoRecord(
        path=path,
        fs=(1 / SAMPLE_PERIOD_BY_CODE[period_code]) if period_code in SAMPLE_PERIOD_BY_CODE else None,
        channels=channels,
        period_code=period_code,
        range_codes=range_codes,
        display_strings=strings,
    )


def _main(argv: list[str]) -> None:
    """CLI: печатает параметры записи и статистику каналов; с --csv сохраняет t и каналы в CSV."""
    if not argv:
        print(__doc__)
        return
    rec = read_disco(argv[0])
    print(f"{rec.path.name}: fs={rec.fs} Гц, n={rec.n}, длительность={rec.duration} с, "
          f"код дискр.={rec.period_code:#x}, экран: {rec.display_strings}")
    for name, y in rec.channels.items():
        print(f"  канал {name}: min={y.min():.4f} max={y.max():.4f} mean={y.mean():.4f} "
              f"СКЗ(без пост.)={y.std():.4f} В")
    if "--csv" in argv:
        out = argv[argv.index("--csv") + 1]
        cols = [rec.time()] + list(rec.channels.values())
        np.savetxt(out, np.column_stack(cols), delimiter=",", fmt="%.7g",
                   header="t_s," + ",".join(f"{k}_V" for k in rec.channels), comments="")
        print(f"  -> {out}")


if __name__ == "__main__":
    _main(sys.argv[1:])
