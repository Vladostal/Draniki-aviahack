"""SYNTHETIC: заказ другого цеха — пять новых деталей и свои справочники цеха одним архивом .zip.

Зачем: показать, что программа считает не только выданные комплекты NP. Архив загружается кнопкой «Загрузить»
(заказ цеха): детали встают в очередь, а справочники из архива заменяют стандартные для всех деталей заказа.

Цех 2 отличается от выданного только справочниками (ядро программы не меняется):
- станки: большой центр M01 (зона 520×420×300), малый центр M02 (220×160×200), сверлильный M03;
- инструмент: торцевая фреза Ø50, концевая фреза Ø6, сверло Ø5.5, сверло Ø11.8 и развёртка Ø12;
- режимы под этот инструмент, свои нормы времени, КИМ с зоной 400×300×200.
Поэтому в цехе 2 делаются отверстия Ø5.5 и Ø12, а не Ø6.6 и Ø10, карман — с углами от R3, большая плита
помещается только на M01. Деталь U2-05 с отверстием Ø6.6 в этом цехе блокируется с вопросом технологу.

Справочники получаются из стандартных заменой строк (SHOP ниже): столбцы и остальные строки — как в выданных
файлах. История показаний A08 и журнал A09 в архив не кладутся: для них берутся стандартные.
Детали строит генератор scripts/generate_route_benchmark_data.py (STEP через OpenCascade, A02, задание).
"""

from __future__ import annotations

import argparse
import shutil
import zipfile
from pathlib import Path

from cncplan.io.kit_loader import load_kit, participant_path, read_table, write_table

try:
    from scripts.generate_route_benchmark_data import Part, generate_part
except ModuleNotFoundError:  # запуск файлом: python scripts/make_shop_order.py
    from generate_route_benchmark_data import Part, generate_part

NOTE = "SYNTHETIC: цех 2"
# Детали заказа: габарит, партия, отверстия (X, Y, Ø), карман, уступ, цековка — как в генераторе деталей.
PARTS = {
    "U2-01": Part(
        "Крышка с карманом",
        (140, 90, 14),
        16,
        ((12, 12, 5.5), (128, 12, 5.5), (12, 78, 5.5), (128, 78, 5.5)),
        (70, 45, 60, 36, 5, 4),
    ),
    "U2-02": Part(
        "Кронштейн с точным отверстием и уступом",
        (110, 70, 20),
        30,
        ((15, 15, 5.5), (15, 55, 5.5), (60, 15, 5.5), (86, 48, 12)),
        step=(10, 3),
        precise_dia=12,
    ),
    "U2-03": Part(
        "Плита с цековкой снизу",
        (120, 80, 16),
        12,
        ((20, 20, 5.5), (100, 20, 5.5), (60, 60, 5.5)),
        counterbore=(20, 20, 14, 5),
    ),
    "U2-04": Part(
        "Корпусная плита (только большой центр)",
        (260, 180, 24),
        6,
        tuple((x, y, 5.5) for y in (16, 164) for x in (16, 130, 244)),
        (130, 90, 120, 80, 8, 6),
    ),
    "U2-05": Part(
        "Планка с отверстием вне оснастки цеха",
        (90, 50, 12),
        10,
        ((15, 25, 5.5), (75, 25, 6.6)),
        expected_status="blocked",
    ),
}
# Замены в справочниках: таблица → ключ строки → столбцы. Остальное остаётся как в стандартных файлах.
SHOP: dict[str, dict[str, dict[str, str]]] = {
    "A05_01": {
        "M01": {
            "model": "ВЦ-500",
            "capacity_x_mm": "520",
            "capacity_y_mm": "420",
            "capacity_z_mm": "300",
            "tool_slots": "24",
            "max_spindle_rpm": "12000",
            "max_feed_mm_min": "5000",
            "positioning_limit_mm": "0.008",
        },
        "M02": {
            "model": "ВЦ-200",
            "capacity_x_mm": "220",
            "capacity_y_mm": "160",
            "capacity_z_mm": "200",
            "tool_slots": "16",
            "max_spindle_rpm": "10000",
            "max_feed_mm_min": "4000",
        },
        "M03": {"model": "КС-150", "max_spindle_rpm": "6000", "max_feed_mm_min": "1500"},
        "Q01": {"model": "КИМ-400", "capacity_x_mm": "400", "capacity_y_mm": "300", "capacity_z_mm": "200"},
    },
    "A05_02": {
        "OP10": {"setup_min_per_batch": "12", "piece_min": "3.0"},
        "OP20": {"setup_min_per_batch": "7", "piece_min": "2.2"},
        "OP25": {"setup_min_per_batch": "5", "piece_min": "1.6"},
        "OP30": {"setup_min_per_batch": "6", "piece_min": "4.4"},
        "OP40": {"operation_name": "Обработка отверстий Ø5.5", "setup_min_per_batch": "4", "piece_min": "1.2"},
        "OP60": {"operation_name": "Чистовая обработка отверстия Ø12", "piece_min": "0.9"},
        "OP70": {"setup_min_per_batch": "9", "piece_min": "2.0"},
    },
    "A05_03": {
        "P40A": {"action": "Просверлить сквозные отверстия Ø5.5", "cutting_resource_id": "RES_D55"},
        "P50A": {"cutting_resource_id": "RES_D118"},
    },
    "A06_01": {
        "T01": {"description": "Торцевая фреза Ø50", "diameter_mm": "50"},
        # Вылет фрезы 32 мм: контур заготовки толщиной до 28 мм обходится с выходом инструмента
        "T02": {
            "description": "Концевая твердосплавная фреза Ø6 удлинённая, 3 зуба",
            "diameter_mm": "6",
            "work_length_mm": "32",
        },
        "T03": {"description": "Сверло Ø5.5", "diameter_mm": "5.5", "work_length_mm": "40"},
        "T04": {
            "description": "Сверло Ø11.8",
            "diameter_mm": "11.8",
            "work_length_mm": "40",
            "note": "Предварительное отверстие под развёртку Ø12",
        },
        "T05": {"description": "Машинная развёртка Ø12", "diameter_mm": "12", "work_length_mm": "40"},
        "INS-03": {"description": "Координатно-измерительная машина, 400×300×200 мм"},
        "INS-04": {"description": "Нутромер 10…18 мм, шаг 0.001 мм", "note": "Прецизионный диаметр"},
    },
    "A06_02": {
        "RES_FACE": {"n_min_rpm": "1800", "n_max_rpm": "3200", "feed_min_mm_min": "300", "feed_max_mm_min": "720"},
        "RES_CONT": {"n_min_rpm": "6000", "n_max_rpm": "10000", "feed_min_mm_min": "300", "feed_max_mm_min": "700"},
        "RES_POCK_R": {"n_min_rpm": "5500", "n_max_rpm": "10000", "feed_min_mm_min": "260", "feed_max_mm_min": "600"},
        "RES_POCK_F": {"n_min_rpm": "6500", "n_max_rpm": "11000", "feed_min_mm_min": "220", "feed_max_mm_min": "460"},
        "RES_D66": {
            "cutting_resource_id": "RES_D55",
            "n_min_rpm": "2200",
            "n_max_rpm": "4600",
            "feed_min_mm_min": "110",
            "feed_max_mm_min": "300",
        },
        "RES_D98": {
            "cutting_resource_id": "RES_D118",
            "n_min_rpm": "1200",
            "n_max_rpm": "2800",
            "feed_min_mm_min": "80",
            "feed_max_mm_min": "220",
            "note": "Отверстие под развёртку Ø12",
        },
        "RES_REAM": {"n_min_rpm": "600", "n_max_rpm": "1300", "feed_min_mm_min": "60", "feed_max_mm_min": "150"},
        "RES_CB": {"n_min_rpm": "5500", "n_max_rpm": "9000", "feed_min_mm_min": "220", "feed_max_mm_min": "500"},
    },
}
# Столбец примечания таблицы: в нём изменённая строка помечается SYNTHETIC (правило 7 AGENTS.md).
NOTE_COLUMN = {"A05_01": "constraints", "A05_02": "note", "A06_01": "note", "A06_02": "note"}


def shop_tables(template_paths: dict[str, Path], folder: Path) -> list[Path]:
    """Справочники цеха 2: стандартные таблицы с заменёнными строками, под исходными именами файлов."""
    folder.mkdir()
    result = []
    for code, changes in SHOP.items():
        columns, rows = read_table(template_paths[code])
        known = {row[columns[0]] for row in rows}
        if missing := sorted(set(changes) - known):
            raise ValueError(f"{code}: в стандартном справочнике нет строк {', '.join(missing)}")
        note = NOTE_COLUMN.get(code)
        for row in rows:
            update = changes.get(row[columns[0]])
            if update is None:
                continue
            if unknown := sorted(set(update) - set(columns)):
                raise ValueError(f"{code}: нет столбцов {', '.join(unknown)}")
            row.update(update)
            if note and NOTE not in row[note]:
                row[note] = f"{row[note].rstrip('. ')}. {NOTE}".lstrip(". ")
        target = folder / template_paths[code].name.lstrip("!")
        write_table(target, columns, rows)
        result.append(target)
    return result


def build(kit: Path, out: Path) -> tuple[Path, dict[str, str]]:
    """Папка заказа (детали, справочники) и архив .zip; возвращает путь архива и ожидаемый статус деталей."""
    template = load_kit(kit)
    columns, _ = read_table(template.path("A02"))
    out = participant_path(out)
    out.mkdir(parents=True)
    expected = {}
    for part_id, part in PARTS.items():
        generate_part(out / part_id, part_id, part, columns, template.order.material, template.order.as_of.isoformat())
        expected[part_id] = part.expected_status
    tables = shop_tables({code: template.path(code) for code in SHOP}, out / "Справочники_цеха_2")
    archive = out / "Заказ_цех_2.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for part_id in PARTS:
            for path in sorted((out / part_id).iterdir()):
                bundle.write(path, f"{part_id}/{path.name}")
        for path in tables:
            bundle.write(path, f"Справочники_цеха_2/{path.name}")
    return archive, expected


def kit_folder(order: Path, part_id: str, common: Path, target: Path) -> Path:
    """Комплект детали заказа отдельной папкой: файлы детали, стандартные материалы и поверх них справочники цеха 2."""
    shutil.copytree(order / part_id, target)
    shutil.copytree(common, target / common.name)
    for table in (order / "Справочники_цеха_2").iterdir():
        code = table.name[:6]
        old = next(path for path in (target / common.name).rglob("*.csv") if path.name.lstrip("!").startswith(code))
        shutil.copyfile(table, old)
    return target


def main() -> int:
    """Точка входа: собирает заказ цеха 2 и печатает путь архива."""
    parser = argparse.ArgumentParser(description="SYNTHETIC: заказ другого цеха — детали и справочники одним архивом")
    parser.add_argument(
        "--kit",
        type=Path,
        required=True,
        help="Комплект участника: формат A02, материал, момент прогноза, стандартные справочники",
    )
    parser.add_argument("--out", type=Path, required=True, help="Новая папка для деталей, справочников и архива")
    args = parser.parse_args()
    try:
        archive, expected = build(args.kit, args.out)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Архив заказа: {archive}")
    print("Детали: " + ", ".join(f"{part} ({status})" for part, status in expected.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
