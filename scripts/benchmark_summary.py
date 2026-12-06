"""Пишет краткий отчёт бенчмарка из сохранённых метрик."""

import argparse
import json
import os
from collections.abc import Iterable
from html import escape
from pathlib import Path
from statistics import median
from urllib.parse import quote

SUITES = {"route": "Маршруты", "a6-small": "A6 — 48 показаний", "a6-large": "A6 — 720 показаний"}
STATUSES = {
    "complete": "Готово",
    "blocked": "Есть блокировка",
    "route_only": "Только маршрут",
    "process_only": "Маршрут и переходы",
    "invalid": "Проверки не пройдены",
    "failed": "Ошибка",
    "running": "Не завершён",
}
PHASES = {"run": "Базовый", "rerun": "Пересчёт"}
EXPLANATIONS = {
    "A1": ("Нормативы", "01_norms"),
    "A3": ("Выбор маршрута", "03_route"),
    "A6": ("Прогноз риска", "06_forecast"),
}


def seconds(value: float | None) -> str:
    """Миллисекунды в строку «1,23 с»; пропуск — прочерк."""
    return f"{value / 1000:.2f}".replace(".", ",") + " с" if value is not None else "—"


def median_seconds(values: Iterable[float | None]) -> str:
    """Медиана известных замеров в секундах."""
    times = [value for value in values if value is not None]
    return seconds(median(times)) if times else "—"


def wall_ms(row: dict) -> float | None:
    """Время прогона: замер команды, а если его нет — время из манифеста."""
    command = row.get("command_wall_ms")
    return command if command is not None else row["timing"].get("wall_ms")


def duration_medians(rows: list[dict]) -> str:
    """Строка с медианами времени: всего, для базового запуска и для пересчёта."""

    def for_phase(phase: str | None = None) -> str:
        """Медиана для этапа; None — по всем прогонам."""
        return median_seconds(wall_ms(row) for row in rows if phase is None or row["phase"] == phase)

    return (
        f"Медиана времени — **{for_phase()}**. Базовый запуск — **{for_phase('run')}**. "
        f"Пересчёт — **{for_phase('rerun')}**."
    )


def explanation_lines(root: Path, suite: Path, rows: list[dict]) -> list[str]:
    """Выводит сохранённые пояснения по порядку прогонов и агентов."""
    lines = []
    for row in rows:
        original_dir = Path(row["run_dir"])
        local_dir = suite / "runs" / original_dir.name
        run_dir = local_dir if local_dir.is_dir() else original_dir
        notes = []
        for agent, (title, stem) in EXPLANATIONS.items():
            candidates = (run_dir / f"{stem}.{provider}.json" for provider in ("qwen", "anthropic"))
            path = next((candidate for candidate in candidates if candidate.is_file()), None)
            api = row["agents"].get(agent, {}).get("api", {})
            if path is None:
                if api.get("calls") or api.get("reused"):
                    notes += [f"**{agent} — {title}.** Файл пояснения отсутствует.", ""]
                continue
            link = quote(os.path.relpath(path, root))
            notes += [f"**{agent} — {title}.** [Файл ответа]({link})", ""]
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("Ожидается объект JSON")
            except (OSError, ValueError):
                notes += ["Файл пояснения не удалось прочитать.", ""]
                continue
            status, text = data.get("status"), data.get("text")
            if status == "ok" and isinstance(text, str) and text.strip():
                if api.get("reused"):
                    notes += ["Пояснение из кэша.", ""]
                notes += [f"> {escape(line, quote=False)}" for line in text.strip().splitlines()]
            elif status == "fallback":
                notes.append(f"Ответ отклонён. Причина — `{data.get('reason') or 'не указана'}`.")
                if agent == "A6" and isinstance(text, str) and text.strip():
                    notes += ["", "Пояснение по локальному прогнозу.", ""]
                    notes += [f"> {escape(line, quote=False)}" for line in text.strip().splitlines()]
            elif status == "stub":
                notes.append("Использована локальная заглушка.")
            else:
                notes.append("Текст пояснения отсутствует.")
            notes.append("")
        if notes:
            repeat = f" · повтор {row['repeat']}" if row.get("repeat") else ""
            profile = row.get("profile", "сохранённый")
            lines += [
                f"#### {row['part_id'] or run_dir.name} · {PHASES[row['phase']]} · {profile}{repeat}",
                "",
                *notes,
            ]
    return ["### Пояснения LLM по прогонам", "", *lines] if lines else []


def write_summary(root: Path, *, exit_code: int = 0, latest: bool = False) -> Path:
    """Объединяет один отчёт или несколько отчётов в каталоге запуска make."""
    single = root / "metrics.json"
    paths = [single] if single.is_file() else [root / name / "metrics.json" for name in SUITES]
    lines = ["# Результаты бенчмарка", ""]
    console = []
    all_runs = []
    if exit_code:
        lines += [
            f"Команда завершилась с ошибкой (код {exit_code}). Ниже — результаты, которые успели сохраниться.",
            "",
        ]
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
        medians = duration_medians(rows)
        console.append(f"{title} — {len(rows)} прогонов, {calls} запросов. {medians.replace('**', '')}")
        lines += [
            f"## {title}",
            "",
            f"Записано прогонов — **{len(rows)}**. Запросов LLM — **{calls}**.",
            "",
            medians,
            "",
            "| Деталь | Профиль | Этап | Результат | Эталон маршрута | Время | Токены |",
            "|---|---|---|---|---|---:|---:|",
        ]
        for row in rows:
            timing = wall_ms(row)
            reference = {True: "Совпал", False: "Расхождение", None: "—"}.get(row.get("route_matches_reference"))
            tokens = row["api"]["tokens_total"]
            lines.append(
                f"| {row['part_id'] or '—'} | {row.get('profile', 'сохранённый')} | {PHASES[row['phase']]} | "
                f"{STATUSES.get(row['status'], row['status'])} | {reference} | {seconds(timing)} | "
                f"{tokens if tokens is not None else '—'} |"
            )
        for group, metrics in data.get("summary", {}).items():
            readiness = metrics.get("readiness", {})
            if readiness.get("observed"):
                statuses = ", ".join(f"`{status}` — {count}" for status, count in readiness["statuses"].items())
                lines += [
                    "",
                    f"Готовность, **{group}** ({readiness['observed']} из {metrics['runs']} замеров) — {statuses}.",
                ]
        if rows:
            lines += [
                "",
                "| Агент | Запросы | Пояснения из кэша | Медиана расчёта | Медиана запроса LLM |",
                "|---|---:|---:|---:|---:|",
            ]
            for name in sorted(rows[0]["agents"]):
                stages = [row["agents"][name] for row in rows]
                entries = [stage["api"] for stage in stages]
                compute_time = median_seconds(stage.get("local_wall_ms") for stage in stages)
                api_time = median_seconds(ms for entry in entries for ms in entry.get("durations_ms", []))
                lines.append(
                    f"| {name} | {sum(entry['calls'] for entry in entries)} | "
                    f"{sum(entry['reused'] for entry in entries)} | {compute_time} | {api_time} |"
                )
        if failures := data.get("failures"):
            lines += ["", f"Ошибок запуска — **{len(failures)}**. Детали записаны в полном отчёте."]
        lines += ["", f"[Все метрики]({prefix}metrics.json)", ""]
        lines += explanation_lines(root, path.parent, rows)
    if all_runs:
        api = [row["api"] for row in all_runs]
        lines[2:2] = [
            f"**Всего {len(all_runs)} прогонов · {sum(entry['calls'] for entry in api)} запросов LLM**",
            "",
            duration_medians(all_runs),
            "",
        ]
    elif not console:
        lines += ["Сохранённых отчётов пока нет.", ""]
    destination = root / "summary.md"
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if latest:
        pointer = root.parent / "benchmark-latest.md"
        pointer.write_text(
            f"# Последний бенчмарк\n\n[Открыть отчёт]({quote(root.name)}/summary.md)\n", encoding="utf-8"
        )
        for line in console:
            print(line)
    return destination.resolve()


def main() -> None:
    """Точка входа: пишет summary.md для папки бенчмарка."""
    parser = argparse.ArgumentParser(description="Понятный отчёт по замерам CNC Plan")
    parser.add_argument("root", type=Path)
    parser.add_argument("--exit-code", type=int, default=0)
    parser.add_argument("--latest", action="store_true")
    args = parser.parse_args()
    try:
        summary = write_summary(args.root, exit_code=args.exit_code, latest=args.latest)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Отчёт для чтения — {summary}")


if __name__ == "__main__":
    main()
