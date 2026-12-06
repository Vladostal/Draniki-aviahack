"""Виброскорость шпинделя по записи DiSco: ускорение → виброскорость, СКЗ и пики по окнам, пик-фактор, зона.

Задание эксперта (05.12.2026, минимум): пересчитать виброускорения из телеметрии в виброскорость, сформировать
сигналы СКЗ и пиковых (максимальных) значений виброскорости, рассчитать пик-фактор и вывести на экран — не
исходный сигнал. Здесь только расчёт; на экран его выводит веб-интерфейс (GET /api/vibro/<id>).

Как считается, у каждого шага — источник:
1. Ускорение, м/с²: a = (U − Ū) / Ba, Ba = 3,9 мВ/(м/с²) — коэффициент передачи датчика KD13 с кабелем
   (слайд 4 задания). Постоянная составляющая (смещение датчика) убирается вычитанием среднего.
2. Виброскорость, мм/с: интегрирование в частотной области v̂(f) = â(f) / (j·2πf) в полосе 10 Гц…5 кГц,
   вне полосы спектр обнуляется (ГОСТ Р 72040.1-2025, п. 6.1: СКЗ скорости «в широкой полосе частот — обычно
   от 10 Гц до 5 кГц»). Верх полосы не выше 0,45·fs. Края записи сглаживаются и отбрасываются по EDGE_S:
   интегрирование через БПФ считает сигнал периодическим, и скачок на стыке концов дал бы ложную низкую частоту.
3. Сигналы по окнам: окно WINDOW_S с шагом STEP_S; в окне СКЗ = √(mean v²), пик = max |v|, пик-фактор =
   пик / СКЗ (ГОСТ Р 72040.1-2025, А.2.3: «отношение пикового значения сигнала на заданном интервале времени
   к его среднеквадратичному значению»).
4. По записи: СКЗ, пик и пик-фактор виброскорости, СКЗ ускорения; зона A–D по СКЗ виброскорости — границы
   ZONES_MM_S (слайд 6 задания, пример по ГОСТ Р 72040.1-2025). Зоны ГОСТ относятся к оценке шпинделя на
   установившемся режиме; для записи во время резания зона — ориентир, а не вердикт.
5. Качество канала: мало уровней квантования (шум младшего разряда) или импульсный сигнал (отметчик оборотов,
   а не акселерометр) — канал помечается ненадёжным, числа остаются для справки.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

from .disco_dat import read_disco, read_header

SENSITIVITY_V_PER_MS2 = 0.0039  # KD13 с кабелем, слайд 4 задания
BAND_HZ = (10.0, 5000.0)  # ГОСТ Р 72040.1-2025, п. 6.1
WINDOW_S = 0.5  # окно СКЗ и пика
STEP_S = 0.1  # шаг окна
EDGE_S = 0.1  # сглаживаемый и отбрасываемый край записи (1 / нижняя граница полосы)
ZONES_MM_S = (("A", 1.1), ("B", 2.8), ("C", 7.1))  # верхние границы зон A, B, C; выше — D (слайд 6)
MIN_LEVELS = 64  # меньше уровней квантования — сигнал на уровне шума разряда
AXES = {"A": "вдоль оси шпинделя", "B": "радиально"}  # docs/DISCO_DAT_format.md, слайд 3 задания
# Режимы файлов архива АВИА: слайд 5 задания (обороты, глубина, подача, диаметр фрезы, число зубьев).
KNOWN_MODES = {
    "AXILE_G6-кадры-420-450": {"rpm": 1300, "depth_mm": 1, "feed_mm_min": 300, "diameter_mm": 16, "teeth": 4},
    "MAHO-500-(02)": {"rpm": 1600},
    "MAHO-500-(09-2)": {"rpm": 1600, "depth_mm": 2, "feed_mm_min": 160, "diameter_mm": 16, "teeth": 2},
    "MAHO-500-(09-6)": {"rpm": 1600, "depth_mm": 2, "feed_mm_min": 160, "diameter_mm": 16, "teeth": 2},
    "MAHO-500-(10-1)": {"rpm": 1600, "depth_mm": 2, "feed_mm_min": 160, "diameter_mm": 16, "teeth": 2},
}
# Версия расчёта: меняется при изменении метода, чтобы не брать старые результаты из кэша.
METHOD_VERSION = "2"


def acceleration(volts: np.ndarray) -> np.ndarray:
    """Ускорение, м/с²: напряжение без постоянной составляющей, делённое на коэффициент передачи KD13."""
    return (volts - volts.mean()) / SENSITIVITY_V_PER_MS2


def edge_taper(n: int, edge: int) -> np.ndarray:
    """Окно Тьюки: косинусный подъём и спад длиной edge отсчётов по краям, единица в середине."""
    taper = np.ones(n)
    if edge > 0 and 2 * edge < n:
        ramp = 0.5 * (1 - np.cos(np.pi * np.arange(edge) / edge))
        taper[:edge], taper[-edge:] = ramp, ramp[::-1]
    return taper


def velocity(acc: np.ndarray, fs: float, band: tuple[float, float] = BAND_HZ) -> np.ndarray:
    """Виброскорость, мм/с: интегрирование ускорения в частотной области в полосе band (п. 2 описания модуля)."""
    n = len(acc)
    spectrum = np.fft.rfft(acc * edge_taper(n, int(EDGE_S * fs)))
    freq = np.fft.rfftfreq(n, 1 / fs)
    low, high = band[0], min(band[1], 0.45 * fs)
    keep = (freq >= low) & (freq <= high)
    result = np.zeros_like(spectrum)
    result[keep] = spectrum[keep] / (2j * np.pi * freq[keep])
    return np.fft.irfft(result, n) * 1000.0


def windows(signal: np.ndarray, fs: float, window_s: float = WINDOW_S, step_s: float = STEP_S) -> dict:
    """СКЗ, пик и пик-фактор в скользящем окне: окно — k блоков по step_s, время — середина окна."""
    step = max(1, round(step_s * fs))
    k = max(1, round(window_s / step_s))
    blocks = len(signal) // step
    if blocks < k:
        return {"t": [], "rms": [], "peak": [], "crest": []}
    body = signal[: blocks * step].reshape(blocks, step)
    energy = np.einsum("ij,ij->i", body, body)  # сумма v² по блоку
    peak = np.abs(body).max(axis=1)
    cumulative = np.concatenate([[0.0], np.cumsum(energy)])
    rms = np.sqrt((cumulative[k:] - cumulative[:-k]) / (k * step))
    peaks = np.lib.stride_tricks.sliding_window_view(peak, k).max(axis=1)
    centers = (np.arange(blocks - k + 1) * step + k * step / 2) / fs
    crest = np.divide(peaks, rms, out=np.zeros_like(rms), where=rms > 0)
    return {"t": centers.tolist(), "rms": rms.tolist(), "peak": peaks.tolist(), "crest": crest.tolist()}


def zone(rms_mm_s: float) -> str:
    """Зона A–D по СКЗ виброскорости (границы ZONES_MM_S)."""
    for name, top in ZONES_MM_S:
        if rms_mm_s < top:
            return name
    return "D"


def channel_notes(volts: np.ndarray) -> tuple[bool, list[str]]:
    """Надёжен ли канал и почему нет: мало уровней квантования, импульсный сигнал, упор в край шкалы."""
    notes: list[str] = []
    reliable = True
    levels = int(np.unique(volts).size)
    if levels < MIN_LEVELS:
        reliable = False
        notes.append(f"всего {levels} уровней квантования: сигнал на уровне шума младшего разряда, оценка ненадёжна")
    low, high = float(volts.min()), float(volts.max())
    span = high - low
    if span > 0:
        edges = float(np.mean((volts <= low + 0.1 * span) | (volts >= high - 0.1 * span)))
        if edges > 0.5:
            reliable = False
            notes.append(
                "сигнал импульсный, значения у краёв диапазона: похоже на отметчик оборотов, а не на акселерометр"
            )
        clipped = max(float(np.mean(volts == high)), float(np.mean(volts == low)))
        if reliable and clipped > 0.001:
            notes.append(f"{clipped:.1%} отсчётов на краю шкалы: возможно ограничение сигнала")
    return reliable, notes


def mode_from_name(name: str) -> dict:
    """Режим записи: из таблицы слайда 5 (файлы архива) или из имени файла (обороты, зубья, диаметр, подача).

    Добавляются частота вращения и зубцовая частота, Гц; source — откуда режим.
    """
    known = next((mode for prefix, mode in KNOWN_MODES.items() if name.startswith(prefix)), None)
    if known is not None:
        mode = dict(known, source="слайд 5 задания")
        return mode | frequencies(mode)
    text = name.lower().replace(" ", "_")
    found = {
        "rpm": re.search(r"обороты_?(\d+)", text) or re.search(r"(\d+)_об", text),
        "teeth": re.search(r"(\d+)_зуб", text),
        "diameter_mm": re.search(r"фреза_(\d+)\s*мм", text),
        "feed_mm_min": re.search(r"подача_?(\d+)", text),
    }
    mode = {key: int(next(g for g in match.groups() if g)) for key, match in found.items() if match}
    if mode:
        mode["source"] = "имя файла"
    return mode | frequencies(mode)


def frequencies(mode: dict) -> dict:
    """Частота вращения и зубцовая частота, Гц, если известны обороты (и число зубьев)."""
    if "rpm" not in mode:
        return {}
    result = {"rotation_hz": round(mode["rpm"] / 60, 2)}
    if "teeth" in mode:
        result["tooth_hz"] = round(mode["rpm"] / 60 * mode["teeth"], 2)
    return result


def analyze(path: Path) -> dict:
    """Полный расчёт записи: параметры, метод с источниками и по каждому каналу — итоги и сигналы по окнам."""
    record = read_disco(path)
    if not record.fs:
        raise ValueError(f"{path.name}: неизвестен шаг дискретизации (код {record.period_code:#x}), см. disco_dat.py")
    fs = record.fs
    edge = int(EDGE_S * fs)
    channels = []
    for name, volts in record.channels.items():
        acc = acceleration(volts)
        vel = velocity(acc, fs)[edge : len(acc) - edge]
        acc_inner = acc[edge : len(acc) - edge]
        reliable, notes = channel_notes(volts)
        rms = float(np.sqrt(np.mean(vel**2))) if len(vel) else 0.0
        peak = float(np.abs(vel).max()) if len(vel) else 0.0
        series = windows(vel, fs)
        series["t"] = [round(t + EDGE_S, 4) for t in series["t"]]
        channels.append(
            {
                "name": name,
                "axis": AXES.get(name, ""),
                "reliable": reliable,
                "notes": notes,
                "acc_rms_m_s2": round(float(np.sqrt(np.mean(acc_inner**2))), 4) if len(acc_inner) else 0.0,
                "vel_rms_mm_s": round(rms, 4),
                "vel_peak_mm_s": round(peak, 4),
                "crest": round(peak / rms, 3) if rms > 0 else None,
                "zone": zone(rms),
                "series": {key: [round(v, 5) for v in values] for key, values in series.items()},
            }
        )
    return {
        "name": path.name,
        "fs_hz": round(fs, 3),
        "samples": record.n,
        "duration_s": round(record.n / fs, 3),
        "mode": mode_from_name(path.stem),
        "method": {
            "sensitivity_mv_per_ms2": SENSITIVITY_V_PER_MS2 * 1000,
            "band_hz": [BAND_HZ[0], round(min(BAND_HZ[1], 0.45 * fs), 1)],
            "window_s": WINDOW_S,
            "step_s": STEP_S,
            "edge_s": EDGE_S,
            "zones_mm_s": [top for _, top in ZONES_MM_S],
            "sources": {
                "sensitivity": "KD13 с кабелем, Ba = 3,9 мВ/(м/с²), слайд 4 задания",
                "band": "ГОСТ Р 72040.1-2025, п. 6.1: СКЗ скорости в полосе 10 Гц…5 кГц",
                "crest": "ГОСТ Р 72040.1-2025, А.2.3: пик-фактор: пик на интервале / СКЗ",
                "zones": "слайд 6 задания: 1,1 / 2,8 / 7,1 мм/с (пример по ГОСТ Р 72040.1-2025)",
            },
        },
        "channels": channels,
    }


def record_id(root: Path, path: Path) -> str:
    """Короткий постоянный идентификатор записи по пути внутри папки записей."""
    return hashlib.sha1(path.relative_to(root).as_posix().encode("utf-8")).hexdigest()[:12]


def list_records(root: Path) -> list[dict]:
    """Записи .dat в папке и вложенных папках: id, имя, папка, размер; шаг и длительность — по заголовку."""
    result = []
    if not root.is_dir():
        return result
    for path in sorted(root.rglob("*.dat"), key=lambda p: p.relative_to(root).as_posix().lower()):
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        item = {
            "id": record_id(root, path),
            "name": path.name,
            "folder": path.parent.relative_to(root).as_posix() if path.parent != root else "",
            "size_bytes": path.stat().st_size,
            "mode": mode_from_name(path.stem),
        }
        try:
            header = read_header(path)
            item |= {
                "fs_hz": header["fs"] and round(header["fs"], 3),
                "samples": header["samples"],
                "channels": header["channels"],
                "duration_s": round(header["samples"] / header["fs"], 3) if header["fs"] else None,
            }
        except (OSError, ValueError) as error:
            item["error"] = str(error)
        result.append(item)
    return result


# Папка внутри data/vibro для записей, загруженных через интерфейс.
UPLOAD_FOLDER = "загружено"
# Допустимое имя файла: буквы, цифры, пробел и . , _ - ( ) + ; остальное заменяется на «_».
NAME_CHARS = re.compile(r"[^\w .,()+\-]", re.UNICODE)


def save_record(root: Path, name: str, data: bytes) -> Path:
    """Сохраняет загруженную запись DiSco в root/загружено: проверка заголовка и шага; занятое имя — с номером.

    ValueError с понятным текстом: не .dat, не DiSco, нет блоков каналов, неизвестный шаг дискретизации.
    """
    clean = NAME_CHARS.sub("_", Path(name).name).strip(" .") or "запись.dat"
    if not clean.lower().endswith(".dat"):
        raise ValueError(f"{name}: нужен файл .dat осциллографа DiSco")
    if not data or data[0] != 0xA0:
        raise ValueError(f"{name}: это не запись DiSco (нет заголовка 0xA0)")
    folder = root / UPLOAD_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / clean
    stem, number = target.stem, 2
    while target.exists():
        target = folder / f"{stem} ({number}).dat"
        number += 1
    temporary = target.with_suffix(".part")
    temporary.write_bytes(data)
    try:
        header = read_header(temporary)
        if not header["fs"]:
            raise ValueError(
                f"{name}: неизвестен шаг дискретизации (код {header['period_code']:#x}), "
                "сверьте с ручкой «Дискретизация» на скриншоте DiSco"
            )
    except ValueError as error:
        temporary.unlink(missing_ok=True)
        raise ValueError(str(error).replace(temporary.name, name)) from None
    temporary.replace(target)
    return target


def find_record(root: Path, record: str) -> Path:
    """Путь записи по id из list_records; нет такой — KeyError."""
    for path in root.rglob("*.dat") if root.is_dir() else []:
        if record_id(root, path) == record:
            return path
    raise KeyError(record)


def analyze_cached(path: Path, cache_dir: Path) -> dict:
    """Расчёт записи с кэшем на диске: ключ — полный путь, размер, время изменения файла и версия метода."""
    stat = path.stat()
    fingerprint = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{METHOD_VERSION}"
    key = hashlib.sha256(fingerprint.encode()).hexdigest()[:24]
    cached = cache_dir / f"{key}.json"
    if cached.is_file():
        try:
            return json.loads(cached.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    result = analyze(path)
    cache_dir.mkdir(parents=True, exist_ok=True)
    temporary = cached.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    temporary.replace(cached)
    return result


def _main(argv: list[str]) -> None:
    """CLI: таблица по файлам и каналам; --json путь — полный результат последнего файла в JSON."""
    if not argv:
        print(__doc__)
        return
    target = Path(argv[0])
    files = sorted(target.rglob("*.dat")) if target.is_dir() else [target]
    last = None
    for path in files:
        try:
            last = analyze(path)
        except ValueError as error:
            print(f"{path.name}: {error}")
            continue
        print(f"{path.name}: fs={last['fs_hz']} Гц, {last['duration_s']} с, режим {last['mode'] or '—'}")
        for ch in last["channels"]:
            flag = "" if ch["reliable"] else "  [ненадёжен]"
            print(
                f"  {ch['name']} ({ch['axis']}): a СКЗ {ch['acc_rms_m_s2']:.3f} м/с², "
                f"v СКЗ {ch['vel_rms_mm_s']:.3f} мм/с, "
                f"v пик {ch['vel_peak_mm_s']:.3f} мм/с, пик-фактор {ch['crest']}, зона {ch['zone']}{flag}"
            )
            for note in ch["notes"]:
                print(f"     — {note}")
    if "--json" in argv and last is not None:
        out = Path(argv[argv.index("--json") + 1])
        out.write_text(json.dumps(last, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"-> {out}")


if __name__ == "__main__":
    _main(sys.argv[1:])
