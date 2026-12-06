"""Профиль импорта заводских таблиц: свои столбцы и названия цеха → схема комплекта.

Заводская таблица — SYNTHETIC: требования NP-03 с русскими заголовками, сокращениями «Отв.», «Диам.»,
разделителем «;» и кодировкой Windows-1251, как их сохраняет Excel. Профиль возвращает её к схеме A02.
"""

import csv
import io
import zipfile
from pathlib import Path

import pytest
import test_web as tw
import test_web_upload as tu

from cncplan.io.import_profile import ProfileError, apply, is_profile, parse
from cncplan.io.kit_loader import load_kit
from cncplan.orchestrator.kit_check import check_kit
from cncplan.web.orders import split_archive
from cncplan.web.uploads import IMPORT_DIR, JOURNAL, UploadError, save_kit

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
KIT = DATA / "Команда_3"
# Заводские названия столбцов → схема A02.
HEADERS = {
    "requirement_id": "Обозначение",
    "part_id": "Деталь",
    "element_id": "Элемент",
    "feature_type": "Вид",
    "parameter": "Параметр",
    "nominal_or_limit": "Номинал",
    "lower_deviation": "Нижн. откл.",
    "upper_deviation": "Верхн. откл.",
}
VALUES = {"feature_type": {"Сквозное отверстие": "Отв."}, "parameter": {"Диаметр": "Диам."}}


def factory_requirements() -> bytes:
    """SYNTHETIC: требования NP-03 в «заводском» виде (Excel: «;», Windows-1251)."""
    rows = list(csv.DictReader(next(KIT.glob("*_Требования.csv")).open(encoding="utf-8-sig")))
    stream = io.StringIO()
    writer = csv.writer(stream, delimiter=";", lineterminator="\r\n")
    columns = list(rows[0])
    writer.writerow([HEADERS.get(column, column) for column in columns])
    for row in rows:
        writer.writerow([VALUES.get(column, {}).get(row[column], row[column]) for column in columns])
    return stream.getvalue().encode("cp1251")


def profile() -> bytes:
    """Профиль импорта для заводской таблицы."""
    lines = ["что,было,стало"] + [f"столбец,{old},{new}" for new, old in HEADERS.items()]
    lines += ["вид,Отв.,Сквозное отверстие", "параметр,Диам.,Диаметр"]
    return ("﻿" + "\n".join(lines) + "\n").encode("utf-8")


def test_profile_restores_schema():
    """Заводская таблица после профиля совпадает с выданной: столбцы, значения, U06."""
    rules = parse("профиль.csv", profile())
    data, log = apply(rules, "треб.csv", factory_requirements())
    assert data.startswith("﻿".encode())
    original = list(csv.DictReader(next(KIT.glob("*_Требования.csv")).open(encoding="utf-8-sig")))
    restored = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert restored == original
    assert any("«Отв.» → «Сквозное отверстие»" in line for line in log)
    assert any("столбец «Номинал» → «nominal_or_limit»" in line for line in log)


def test_profile_errors():
    """Профиль без сопоставлений или с пустым «стало» не принимается; обычный CSV — не профиль."""
    assert is_profile(profile()) and not is_profile(next(KIT.glob("*_Требования.csv")).read_bytes())
    with pytest.raises(ProfileError, match="нет ни одного"):
        parse("п.csv", "что,было,стало\n".encode())
    with pytest.raises(ProfileError, match="строка 2"):
        parse("п.csv", "что,было,стало\nвид,Отв.,\n".encode())


def test_upload_with_profile(tmp_path):
    """Загрузка заводской таблицы с профилем: комплект собран, проверка данных чистая, исходник и журнал сохранены."""
    files = [*tu.kit_files(**{"требования.csv": factory_requirements()}), ("профиль.csv", profile())]
    folder = save_kit(tmp_path / "uploads", DATA, files)
    assert load_kit(folder).requirements["RQ-25"]["feature_type"] == "Сквозное отверстие"
    assert check_kit(folder)["errors"] == 0
    journal = (folder / IMPORT_DIR / JOURNAL).read_text(encoding="utf-8")
    assert "профиль.csv" in journal and "«Диам.» → «Диаметр»" in journal
    assert (folder / IMPORT_DIR / "требования.csv").read_bytes() == factory_requirements()
    # Без профиля та же таблица не узнаётся
    with pytest.raises(UploadError):
        save_kit(tmp_path / "uploads2", DATA, tu.kit_files(**{"требования.csv": factory_requirements()}))


def test_order_archive_with_profile(tmp_path):
    """Профиль в архиве заказа действует на все детали; два профиля — отказ."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in tu.kit_files(**{"требования.csv": factory_requirements()}):
            archive.writestr(f"NP-03/{name}", data)
        archive.writestr("профиль_импорта.csv", profile())
    parts, shared, skipped = split_archive(stream.getvalue())
    assert len(parts) == 1 and not parts[0].missing and not skipped
    assert [name for name, _ in shared] == ["профиль_импорта.csv"]
    server = tw.serve(tmp_path / "runs", DATA)
    try:
        status, kit = tu.post_kit(
            server, [*tu.kit_files(**{"требования.csv": factory_requirements()}), ("профиль.csv", profile())]
        )
        assert status == 201 and any("Диаметр" in line for line in kit["import_log"])
        assert kit["check"]["errors"] == 0
    finally:
        server.shutdown()
        server.server_close()
    with zipfile.ZipFile(stream, "a") as archive:
        archive.writestr("ещё_профиль.csv", profile())
    with pytest.raises(Exception, match="два профиля"):
        split_archive(stream.getvalue())
