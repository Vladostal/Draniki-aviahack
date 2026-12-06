"""Проверка входных данных кейса: файлы на месте и читаются по правилу U06 (UTF-8 с BOM, запятая)."""

import csv
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "data" / "03_Новые_детали_и_чертежи"
COMMON = KIT / "00_Общие_материалы"

# Ожидаемые первые колонки каждого CSV — ловим подмену файла или кодировки.
CSV_HEADS = {
    "02_Нормативы_и_справочники/!A05_01_Оборудование.csv": "machine_id",
    "02_Нормативы_и_справочники/!A05_02_Операции.csv": "operation_id",
    "02_Нормативы_и_справочники/!A05_03_Переходы.csv": "transition_id",
    "02_Нормативы_и_справочники/!A06_01_Оснастка.csv": "resource_id",
    "02_Нормативы_и_справочники/!A06_02_Режимы.csv": "cutting_resource_id",
    "04_Данные_ML/!A08_История_показаний.csv": "machine_id",
    "04_Данные_ML/!A09_Журнал_событий.csv": "event_id",
}


def read_u06(path: Path) -> list[dict]:
    """Читает CSV по правилу U06: UTF-8 с BOM, разделитель — запятая."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("rel,first_col", CSV_HEADS.items())
def test_common_csv_readable(rel, first_col):
    """Каждый общий CSV читается по U06 и начинается с ожидаемого ключевого столбца."""
    rows = read_u06(COMMON / rel)
    assert rows, f"{rel}: пустой файл"
    assert next(iter(rows[0])) == first_col


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_team_kit_complete(n):
    """Комплект команды содержит STEP, PDF, задание и 30 требований A02."""
    d = KIT / f"Команда_{n}"
    for suffix in (".step", ".pdf", "_Задание.docx", "_Требования.csv"):
        assert (d / f"NP-0{n}{suffix}").is_file()
    rows = read_u06(d / f"NP-0{n}_Требования.csv")
    assert len(rows) == 30 and rows[0]["requirement_id"] == "RQ-01"


def test_no_jury_materials_in_repo():
    """Материалы жюри не должны попасть в репозиторий."""
    bad = [
        p
        for p in ROOT.rglob("*")
        if ".git" not in p.parts
        and ".venv" not in p.parts
        and any(k in p.name for k in ("Kontrol_i_ekspert", "Только_для_жюри", "Rukovodstvo_eksperta", "NP-K"))
    ]
    assert not bad, bad
