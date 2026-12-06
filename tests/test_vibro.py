"""Вибродиагностика: чтение DAT DiSco, виброскорость, СКЗ и пики по окнам, пик-фактор, зона, качество канала, API.

Записи в тестах SYNTHETIC: DAT собирается по формату из docs/DISCO_DAT_format.md, сигнал — синус с известной
амплитудой, поэтому виброскорость и пик-фактор известны точно. Реальные записи (data/vibro) проверяются, если лежат
на диске: в git их нет.
"""

import json
import struct
import threading
from pathlib import Path

import numpy as np
import pytest
import test_web as tw

from cncplan.vibro import analysis as va
from cncplan.vibro.disco_dat import read_disco, read_header
from cncplan.web.server import WebServer

HEADER_LEN = 0x3B7B
REAL = Path(__file__).resolve().parents[1] / "data" / "vibro"


def write_dat(path: Path, channels: dict[str, np.ndarray], code: int = 0x32) -> Path:
    """SYNTHETIC: файл DiSco с заданным кодом дискретизации и сигналами каналов в вольтах."""
    header = bytearray(HEADER_LEN)
    header[0] = 0xA0
    struct.pack_into("<I", header, 1, HEADER_LEN)
    header[0x10], header[0x11] = int("A" in channels), int("B" in channels)
    header[0x12] = code
    body = bytearray(header) + bytes([1, 9, 0, 0, 0, 0, 0, 0, 0])
    for tag, name in ((0xA1, "A"), (0xA2, "B")):
        if name in channels:
            values = np.asarray(channels[name], dtype="<f8")
            body += bytes([tag]) + struct.pack("<II", len(values) * 8 + 9, len(values)) + values.tobytes()
    path.write_bytes(bytes(body) + bytes(5))
    return path


def sine_volts(fs: float, seconds: float, freq: float, acc_amp: float, bias: float = 0.0) -> np.ndarray:
    """Напряжение датчика для синусоидального ускорения амплитудой acc_amp, м/с² (KD13: 3,9 мВ/(м/с²))."""
    t = np.arange(int(fs * seconds)) / fs
    return bias + acc_amp * va.SENSITIVITY_V_PER_MS2 * np.sin(2 * np.pi * freq * t)


def test_reader_and_header(tmp_path):
    """Заголовок даёт шаг и число отсчётов без чтения сигнала; новые коды 0x2E, 0x34, 0x35 известны."""
    volts = sine_volts(20_000, 1.0, 50, 5.0)
    path = write_dat(tmp_path / "a.dat", {"A": volts, "B": -volts})
    record = read_disco(path)
    assert record.fs == pytest.approx(20_000) and set(record.channels) == {"A", "B"}
    assert np.allclose(record.channels["A"], volts)
    assert read_header(path) == {
        "period_code": 0x32,
        "fs": pytest.approx(20_000),
        "samples": 20_000,
        "channels": ["A", "B"],
    }
    for code, period in ((0x2E, 90e-6), (0x34, 30e-6), (0x35, 20e-6)):
        header = read_header(write_dat(tmp_path / f"{code}.dat", {"A": volts[:100]}, code))
        assert header["fs"] == pytest.approx(1 / period)


def test_velocity_of_sine_is_exact():
    """Синус ускорения A на частоте f: виброскорость A/(2πf), СКЗ = пик/√2, пик-фактор √2.

    Смещение датчика не мешает.
    """
    fs, freq, amp = 20_000, 100.0, 10.0
    volts = sine_volts(fs, 4.0, freq, amp, bias=11.9)
    vel = va.velocity(va.acceleration(volts), fs)
    inner = vel[int(0.2 * fs) : -int(0.2 * fs)]
    expected_peak = amp / (2 * np.pi * freq) * 1000
    assert np.abs(inner).max() == pytest.approx(expected_peak, rel=0.01)
    assert np.sqrt(np.mean(inner**2)) == pytest.approx(expected_peak / np.sqrt(2), rel=0.01)
    # Вне полосы 10 Гц…5 кГц: 5 Гц не попадает в скорость
    slow = va.velocity(va.acceleration(sine_volts(fs, 4.0, 5.0, amp)), fs)[int(0.2 * fs) : -int(0.2 * fs)]
    assert np.abs(slow).max() < 0.05 * amp / (2 * np.pi * 5) * 1000


def test_windows_rms_peak_crest():
    """Окно 0,5 с с шагом 0,1 с: СКЗ, пик и пик-фактор; удар в середине поднимает пик-фактор только в своих окнах."""
    fs = 10_000
    t = np.arange(3 * fs) / fs
    signal = np.sin(2 * np.pi * 50 * t)
    signal[int(1.5 * fs)] = 8.0
    series = va.windows(signal, fs)
    assert len(series["t"]) == 26 and series["t"][0] == pytest.approx(0.25)
    crest = np.array(series["crest"])
    centers = np.array(series["t"])
    hit = (centers - 0.25 <= 1.5) & (centers + 0.25 > 1.5)  # окна, в которые попал удар
    assert crest[hit].min() > 5 and crest[~hit].max() == pytest.approx(np.sqrt(2), rel=0.01)
    assert series["rms"][0] == pytest.approx(1 / np.sqrt(2), rel=0.01)


@pytest.mark.parametrize("rms, expected", [(0.5, "A"), (1.1, "B"), (2.79, "B"), (5.0, "C"), (7.1, "D"), (30, "D")])
def test_zone_boundaries(rms, expected):
    """Границы зон 1,1 / 2,8 / 7,1 мм/с (слайд 6 задания)."""
    assert va.zone(rms) == expected


def test_unreliable_channels():
    """Мало уровней квантования и импульсный сигнал (отметчик) — канал ненадёжен, причина словами."""
    rng = np.random.default_rng(1)
    coarse = np.round(rng.normal(0, 1, 50_000) * 2) * 0.012
    assert va.channel_notes(coarse)[0] is False and "уровней квантования" in va.channel_notes(coarse)[1][0]
    pulses = np.where((np.arange(50_000) // 600) % 8 == 0, 0.0, 5.06) + rng.normal(0, 0.01, 50_000)
    reliable, notes = va.channel_notes(np.round(pulses, 3))
    assert reliable is False and any("импульсный" in note for note in notes)
    good = sine_volts(20_000, 2.0, 120, 30.0) + rng.normal(0, 0.002, 40_000)
    assert va.channel_notes(good) == (True, [])


def test_mode_from_name_and_slide():
    """Режим — из имени файла или из таблицы слайда 5 для архива; частота вращения и зубцовая."""
    mode = va.mode_from_name("Фреза_40мм_4_зуба_обороты_800_об_мин_подача_1800_мм_мин01")
    assert mode | {} == {
        "rpm": 800,
        "teeth": 4,
        "diameter_mm": 40,
        "feed_mm_min": 1800,
        "source": "имя файла",
        "rotation_hz": 13.33,
        "tooth_hz": 53.33,
    }
    maho = va.mode_from_name("MAHO-500-(09-2) новые пластины")
    assert maho["teeth"] == 2 and maho["tooth_hz"] == 53.33 and maho["source"] == "слайд 5 задания"
    assert va.mode_from_name("03") == {}


def test_analyze_and_cache(tmp_path):
    """Полный расчёт: итоги по каналу, сигналы по окнам, метод с источниками; второй раз — из кэша."""
    fs = 20_000
    path = write_dat(
        tmp_path / "Фреза_20мм_4_зуба_обороты_1300_об_мин.dat",
        {"A": sine_volts(fs, 3.0, 86.67, 8.0) + 0.0001 * np.random.default_rng(2).normal(size=3 * fs)},
    )
    result = va.analyze_cached(path, tmp_path / "cache")
    channel = result["channels"][0]
    expected_rms = 8.0 / (2 * np.pi * 86.67) * 1000 / np.sqrt(2)
    assert channel["vel_rms_mm_s"] == pytest.approx(expected_rms, rel=0.02) and channel["zone"] == "D"
    assert channel["crest"] == pytest.approx(np.sqrt(2), rel=0.03) and channel["reliable"]
    assert (
        result["method"]["band_hz"] == [10.0, 5000.0] and "ГОСТ Р 72040.1-2025" in result["method"]["sources"]["band"]
    )
    assert len(channel["series"]["t"]) == len(channel["series"]["rms"]) > 10 and result["mode"]["tooth_hz"] == 86.67
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1
    assert va.analyze_cached(path, tmp_path / "cache") == result


def test_unknown_sampling_code(tmp_path):
    """Неизвестный код дискретизации — понятная ошибка, а не неверные числа."""
    path = write_dat(tmp_path / "x.dat", {"A": sine_volts(20_000, 1.0, 50, 1.0)}, code=0x20)
    with pytest.raises(ValueError, match="неизвестен шаг"):
        va.analyze(path)


def test_vibro_api(tmp_path):
    """GET /api/vibro — список записей по заголовкам; /api/vibro/<id> — расчёт; чужой id — 404."""
    vibro = tmp_path / "vibro"
    (vibro / "05.12").mkdir(parents=True)
    write_dat(vibro / "05.12" / "rec.dat", {"A": sine_volts(20_000, 2.0, 100, 5.0)})
    server = WebServer(("127.0.0.1", 0), tmp_path / "runs", vibro_dir=vibro)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, _, body = tw.request(server, "GET", "/api/vibro")
        records = json.loads(body)
        assert status == 200 and records[0]["folder"] == "05.12" and records[0]["duration_s"] == 2.0
        status, _, body = tw.request(server, "GET", f"/api/vibro/{records[0]['id']}")
        assert status == 200 and json.loads(body)["channels"][0]["zone"] == "C"
        assert tw.request(server, "GET", "/api/vibro/000000000000")[0] == 404
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not any(REAL.rglob("*.dat")), reason="записей data/vibro нет на диске (в git их не храним)")
def test_real_records_have_known_sampling():
    """Все записи архива АВИА и эксперта читаются: шаг известен, по каждой есть СКЗ виброскорости."""
    for item in va.list_records(REAL):
        assert item.get("fs_hz"), item
    axile = next(REAL.glob("AXILE*.dat"), None)
    if axile is not None:
        channel = va.analyze(axile)["channels"][0]
        assert channel["vel_rms_mm_s"] == pytest.approx(0.456, abs=0.01) and channel["zone"] == "A"


def test_vibro_upload(tmp_path):
    """POST /api/vibro: запись сохраняется в data/vibro/загружено и сразу есть в списке.

    Файл не DiSco и неизвестный шаг дискретизации — 400.
    """
    import base64

    vibro = tmp_path / "vibro"
    server = WebServer(("127.0.0.1", 0), tmp_path / "runs", vibro_dir=vibro)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    good = write_dat(tmp_path / "src.dat", {"A": sine_volts(20_000, 1.0, 80, 4.0)}).read_bytes()
    unknown = write_dat(tmp_path / "unk.dat", {"A": sine_volts(20_000, 1.0, 80, 4.0)}, code=0x20).read_bytes()

    def post(name: str, data: bytes) -> tuple:
        """Загружает запись через API."""
        return tw.request(server, "POST", "/api/vibro", {"name": name, "content": base64.b64encode(data).decode()})

    try:
        status, _, body = post("Фреза_Ø10_обороты_2000.dat", good)
        record = json.loads(body)
        assert status == 201 and record["folder"] == "загружено" and record["duration_s"] == 1.0
        assert record["mode"]["rpm"] == 2000
        status, _, body = post("Фреза_Ø10_обороты_2000.dat", good)
        assert status == 201 and json.loads(body)["name"] == "Фреза_Ø10_обороты_2000 (2).dat"
        assert tw.request(server, "GET", f"/api/vibro/{record['id']}")[0] == 200
        status, _, body = post("notes.txt", good)
        assert status == 400 and ".dat" in json.loads(body)["error"]
        status, _, body = post("x.dat", b"not disco")
        assert status == 400 and "не запись DiSco" in json.loads(body)["error"]
        status, _, body = post("y.dat", unknown)
        assert status == 400 and "неизвестен шаг" in json.loads(body)["error"]
        assert sorted(p.name for p in (vibro / "загружено").iterdir()) == [
            "Фреза_Ø10_обороты_2000 (2).dat",
            "Фреза_Ø10_обороты_2000.dat",
        ]
    finally:
        server.shutdown()
        server.server_close()
