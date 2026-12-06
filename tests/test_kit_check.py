"""Проверка данных комплекта до расчёта: CSV требований против STEP, формат U06, API.

Комплекты NP-01…NP-04 — выданные. Изменённые копии требований во временных папках — SYNTHETIC-модификации
для проверки (диаметр, координата, запятая в числе), а не данные кейса.
"""

import csv
import io
import shutil
from pathlib import Path
from urllib.parse import quote

import pytest
import test_web as tw
import test_web_upload as tu

from cncplan.orchestrator.kit_check import check_cached, check_kit

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
KIT = DATA / "Команда_3"


def edited_requirements(changes: dict[tuple[str, str], str]) -> bytes:
    """SYNTHETIC: требования NP-03, где (requirement_id, столбец) заменены на новое значение."""
    path = next(KIT.glob("*_Требования.csv"))
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    for row in rows:
        for (rid, column), value in changes.items():
            if row["requirement_id"] == rid:
                row[column] = value
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return ("﻿" + stream.getvalue()).encode("utf-8")


def kit_copy(tmp_path: Path, requirements: bytes) -> Path:
    """Копия комплекта NP-03 (с общими справочниками рядом) с заменёнными требованиями."""
    root = tmp_path / "data"
    shutil.copytree(KIT, root / KIT.name)
    shutil.copytree(DATA / "00_Общие_материалы", root / "00_Общие_материалы")
    next((root / KIT.name).glob("*_Требования.csv")).write_bytes(requirements)
    return root / KIT.name


@pytest.mark.parametrize("team", ["Команда_1", "Команда_2", "Команда_3", "Команда_4"])
def test_issued_kits_have_no_errors(team):
    """Выданные комплекты согласованы: CSV и STEP не расходятся."""
    result = check_kit(DATA / team)
    assert result["errors"] == 0, result["findings"]


def test_hole_diameter_mismatch_found(tmp_path):
    """В CSV отверстие H04 Ø11, в STEP Ø10: ошибка с обоими значениями, строкой и столбцом."""
    folder = kit_copy(tmp_path, edited_requirements({("RQ-25", "nominal_or_limit"): "11"}))
    result = check_kit(folder)
    assert not result["ok"] and result["errors"] == 1
    item = result["findings"][0]
    assert (item["level"], item["row"], item["column"], item["csv"], item["step"]) == (
        "error",
        "RQ-25",
        "nominal_or_limit",
        "11",
        "10",
    )
    assert "в CSV 11 мм, в STEP 10 мм" in item["text"]


def test_coordinate_and_format_errors(tmp_path):
    """Сдвинутая ось отверстия и запятая вместо точки (U06) — две отдельные ошибки."""
    folder = kit_copy(
        tmp_path,
        edited_requirements(
            {
                ("RQ-20", "nominal_or_limit"): "88",
                ("RQ-29", "lower_deviation"): "-0,1",
            }
        ),
    )
    result = check_kit(folder)
    rows = {(item["row"], item["column"]) for item in result["findings"] if item["level"] == "error"}
    assert rows == {("RQ-20", "nominal_or_limit"), ("RQ-29", "lower_deviation")}
    assert any("U06" in item["text"] for item in result["findings"])


def test_check_is_cached_by_file_hashes(tmp_path):
    """Повторная проверка того же комплекта берётся из кэша; изменённый файл — новая проверка."""
    folder = kit_copy(tmp_path, edited_requirements({}))
    cache = tmp_path / "checks"
    assert check_cached(folder, cache)["ok"]
    assert len(list(cache.iterdir())) == 1
    next(folder.glob("*_Требования.csv")).write_bytes(edited_requirements({("RQ-25", "nominal_or_limit"): "11"}))
    assert not check_cached(folder, cache)["ok"]
    assert len(list(cache.iterdir())) == 2


def test_upload_returns_check_and_api(tmp_path):
    """Загрузка комплекта сразу возвращает проверку; GET /api/kits/<id>/check отдаёт её же."""
    server = tw.serve(tmp_path / "runs", DATA)
    try:
        bad = edited_requirements({("RQ-25", "nominal_or_limit"): "11"})
        status, kit = tu.post_kit(server, tu.kit_files(**{"требования.csv": bad}))
        assert status == 201 and kit["check"]["errors"] == 1
        status, check = tw.get_json(server, f"/api/kits/{kit['id']}/check")
        assert status == 200 and check == kit["check"]
        status, check = tw.get_json(server, f"/api/kits/{quote('Команда_3')}/check")
        assert status == 200 and check["ok"]
    finally:
        server.shutdown()
        server.server_close()
