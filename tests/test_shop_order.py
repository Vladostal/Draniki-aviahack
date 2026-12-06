"""Заказ другого цеха (scripts/make_shop_order.py): новые детали в своих справочниках считаются тем же ядром.

Детали U2-01…U2-05 и справочники цеха 2 — SYNTHETIC. Проверяется, что архив разбирается как заказ и что
полный расчёт (все шесть агентов, без LLM) строит маршрут по справочникам цеха 2, а не выданного цеха.
"""

import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import pytest

from cncplan.cli import main
from cncplan.io.kit_loader import find_inputs, load_kit
from cncplan.orchestrator.runner import load_envelope, read_route
from cncplan.web.orders import split_archive
from scripts.make_shop_order import PARTS, SHOP, build, kit_folder

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
KIT = DATA / "Команда_3"


@pytest.fixture(scope="module")
def order(tmp_path_factory) -> tuple[Path, Path, dict[str, str]]:
    """Собранный заказ: папка, архив и ожидаемый статус деталей."""
    out = tmp_path_factory.mktemp("order") / "shop2"
    archive, expected = build(KIT, out)
    return out, archive, expected


@pytest.fixture(scope="module")
def kits(order, tmp_path_factory) -> dict[str, Path]:
    """Комплект каждой детали заказа со справочниками цеха 2."""
    out, _, _ = order
    _, common, _ = find_inputs(KIT)
    root = tmp_path_factory.mktemp("kits")
    return {part: kit_folder(out, part, common, root / part) for part in PARTS}


@pytest.fixture(scope="module")
def runs(kits, tmp_path_factory) -> dict[str, Path]:
    """Полный расчёт каждой детали заказа (все агенты, LLM выключена): папка прогона."""
    root = tmp_path_factory.mktemp("runs")
    result = {}
    for part, folder in kits.items():
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["run", "--kit", str(folder), "--llm", "none", "--output", str(root)])
        assert code in (0, 1), err.getvalue()
        result[part] = Path(json.loads(out.getvalue())["run_dir"])
    return result


def plan(kits: dict[str, Path], runs: dict[str, Path], part: str):
    """Комплект, отчёт A2 и итоговый маршрут A3 ⇄ A4 детали из её прогона."""
    return load_kit(kits[part]), load_envelope(runs[part] / "02_geometry.json", "A2").payload, read_route(runs[part])


def test_archive_is_an_order(order):
    """Архив разбирается как заказ: пять деталей с тремя файлами и пять справочников цеха на весь заказ."""
    _, archive, _ = order
    parts, shop, skipped = split_archive(archive.read_bytes())
    assert [part.label for part in parts] == list(PARTS) and all(
        len(part.files) == 3 and not part.missing for part in parts
    )
    assert len(shop) == len(SHOP) and skipped == []


def test_shop_tables_are_other_shop(kits):
    """Цех 2 — другой инструмент: диаметры сверл и развёрток не те, что у выданного цеха; строки помечены."""
    kit, standard = load_kit(kits["U2-01"]), load_kit(KIT)
    own = {float(row["diameter_mm"]) for row in kit.resources.values() if row["diameter_mm"]}
    issued = {float(row["diameter_mm"]) for row in standard.resources.values() if row["diameter_mm"]}
    assert own != issued
    assert all("SYNTHETIC" in kit.resources[tool]["note"] for tool in SHOP["A06_01"])


@pytest.mark.parametrize("part", list(PARTS))
def test_parts_are_routed_by_shop_tables(order, kits, runs, part):
    """A2 связывает все элементы с требованиями; маршрут A3 ⇄ A4 готов или заблокирован — как ожидается для детали."""
    _, _, expected = order
    kit, geometry, route = plan(kits, runs, part)
    assert not geometry.unmatched_features and not geometry.unmatched_requirements
    blocked = [op for op in route.ops if op.status == "blocked"]
    if expected[part] == "blocked":
        # Отверстие под сверло, которого в цехе 2 нет: одна заблокированная позиция с числами в вопросе
        assert [op.reason_code for op in blocked] == ["NO_TOOL_FOR_DIA"]
        assert any("A06_01" in question.text for question in route.questions if question.severity == "blocker")
    else:
        assert not blocked
    # Каждая операция назначена на станок, в зону которого помещается заготовка (у контроля — деталь)
    for op in route.ops:
        if op.machine_id and op.op_code not in {"OP15", "OP80"}:
            assert kit.order.blank.fits(kit.machines[op.machine_id].capacity)


def test_big_part_fits_one_machine_only(kits, runs):
    """Корпусная плита не помещается в малый центр: отказ с габаритами из A05_01, все операции на большом."""
    kit, _, route = plan(kits, runs, "U2-04")
    fitting = {key for key, machine in kit.machines.items() if kit.order.blank.fits(machine.capacity)}
    cutting = [op for op in route.ops if op.op_code in {"OP10", "OP20", "OP30", "OP40"}]
    assert cutting and {op.machine_id for op in cutting} <= fitting
    refused = [c for op in cutting for c in op.candidates if c.reason_code == "ENVELOPE"]
    assert refused and all("A05_01" in candidate.detail for candidate in refused)
