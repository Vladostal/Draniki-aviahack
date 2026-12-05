"""Пишет краткий отчёт бенчмарка из сохранённых метрик."""

import argparse
import json
from math import fsum
from pathlib import Path
from urllib.parse import quote

SUITES = {"route": "Маршруты", "a6-small": "A6 — 48 показаний", "a6-large": "A6 — 720 показаний"}
STATUSES = {
    "complete": "Готово", "blocked": "Есть блокировка", "route_only": "Только маршрут",
    "process_only": "Маршрут и переходы", "invalid": "Проверки не пройдены", "failed": "Ошибка",
    "running": "Не завершён",
}
PHASES = {"run": "Базовый", "rerun": "Пересчёт"}


def usd(amount):
    """Показывает дробные доллары без округления малых расходов до нуля."""
    if amount is None:
        return "неизвестно"
    if not amount:
        return "$0"
    return f"${amount:.8f}".rstrip("0").rstrip(".") if amount >= 1e-8 else f"${amount:.3g}"


def total_cost(entries):
    costs = [entry["estimated_usd"] for entry in entries]
    return fsum(costs) if all(cost is not None for cost in costs) else None


def seconds(value):
    return f"{value / 1000:.2f} с" if value is not None else "—"


def write_summary(root: Path, *, exit_code: int = 0, latest: bool = False) -> Path:
    """Объединяет один отчёт или несколько отчётов в каталоге запуска make."""
    single = root / "metrics.json"
    paths = [single] if single.is_file() else [root / name / "metrics.json" for name in SUITES]
    lines = ["# Результаты бенчмарка", ""]
    console = []
    all_runs = []
    if exit_code:
        lines += [f"Команда завершилась с ошибкой (код {exit_code}). Ниже — результаты, которые успели сохраниться.", ""]
    for path in paths:
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        title = SUITES.get(path.parent.name, "Замер")
        prefix = "" if path == single else f"{quote(path.parent.name)}/"
        rows = data["runs"]
        all_runs.extend(rows)
        api = [row["api"] for row in rows]
        calls = sum(entry["calls"] for entry in api)
        spend = usd(total_cost(api)) if rows else "—"
        console.append(f"{title} — {len(rows)} прогонов, {calls} запросов, {spend}")
        lines += [f"## {title}", "", f"Записано прогонов — **{len(rows)}**. Запросов Claude — **{calls}**. Расход — **{spend}**.", "",
                  "| Деталь | Профиль | Этап | Результат | Эталон маршрута | Время | Токены | Стоимость |",
                  "|---|---|---|---|---|---:|---:|---:|"]
        for row in rows:
            timing = row.get("command_wall_ms", row["timing"].get("wall_ms"))
            reference = {True: "Совпал", False: "Расхождение", None: "—"}.get(row.get("route_matches_reference"))
            tokens = row["api"]["tokens_total"]
            lines.append(f"| {row['part_id'] or '—'} | {row.get('profile', 'сохранённый')} | {PHASES[row['phase']]} | "
                         f"{STATUSES.get(row['status'], row['status'])} | {reference} | {seconds(timing)} | "
                         f"{tokens if tokens is not None else '—'} | {usd(row['api']['estimated_usd'])} |")
        if rows:
            lines += ["", "| Агент | Запросы | Пояснения из кэша | Расход | В среднем за прогон |",
                      "|---|---:|---:|---:|---:|"]
            for name in sorted(rows[0]["agents"]):
                entries = [row["agents"][name]["api"] for row in rows]
                cost = total_cost(entries)
                average = usd(cost / len(rows)) if cost is not None else usd(None)
                lines.append(f"| {name} | {sum(entry['calls'] for entry in entries)} | "
                             f"{sum(entry['reused'] for entry in entries)} | {usd(cost)} | {average} |")
        if failures := data.get("failures"):
            lines += ["", f"Ошибок запуска — **{len(failures)}**. Детали записаны в полном отчёте."]
        lines += ["", f"[Стоимость в JSON]({prefix}costs.json) · [Все метрики]({prefix}metrics.json)", ""]
    if all_runs:
        api = [row["api"] for row in all_runs]
        lines[2:2] = [f"**Всего {len(all_runs)} прогонов · {sum(entry['calls'] for entry in api)} запросов Claude · "
                      f"{usd(total_cost(api))}**", "", "Стоимость оценена по токенам Anthropic. "
                      "Если расход указан как неизвестный, для запроса не хватило данных о токенах или тарифе.", ""]
    elif not console:
        lines += ["Сохранённых отчётов пока нет.", ""]
    destination = root / "summary.md"
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if latest:
        pointer = root.parent / "benchmark-latest.md"
        pointer.write_text(f"# Последний бенчмарк\n\n[Открыть отчёт]({quote(root.name)}/summary.md)\n", encoding="utf-8")
        for line in console:
            print(line)
    return destination.resolve()


def main() -> None:
    parser = argparse.ArgumentParser(description="Понятный отчёт по замерам CNC Plan")
    parser.add_argument("root", type=Path)
    parser.add_argument("--exit-code", type=int, default=0)
    parser.add_argument("--latest", action="store_true")
    args = parser.parse_args()
    print(f"Отчёт для чтения — {write_summary(args.root, exit_code=args.exit_code, latest=args.latest)}")


if __name__ == "__main__":
    main()
