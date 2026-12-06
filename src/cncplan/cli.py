"""Команды проверки, запуска, пересчёта и сравнения маршрутов."""

import os

# Детерминизм A6: численные библиотеки в один поток (иначе на Windows возможны расхождения в
# последних знаках). Должно стоять до импорта numpy/sklearn.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import argparse  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from zipfile import BadZipFile  # noqa: E402

from pydantic import AwareDatetime, TypeAdapter  # noqa: E402

from .io.change_applier import (  # noqa: E402
    ORDER, TELEMETRY, Change, KitEditor, describe, parse_drop, parse_set, read_changes,
)
from .io.kit_loader import allow_control_kit, build_kit, load_kit, participant_path, source_ref  # noqa: E402
from .llm.provider import API_PROVIDERS, LLM_PROVIDERS, QWEN_BASE_URL, QWEN_MODEL, LLMSettings, read_llm_environment  # noqa: E402
from .orchestrator.checks import check_kit  # noqa: E402
from .orchestrator.diff import diff_runs, render_markdown, summary_lines  # noqa: E402
from .orchestrator.runner import (  # noqa: E402
    DEFAULT_PLUGINS, MODELS, Manifest, chain_summary, execute, new_run_dir, read_manifest, release_documents, save,
)
from .orchestrator.timing import RunTiming  # noqa: E402

CONTROL_HELP = "Разрешить комплект контрольной детали и файлы изменения, выданные жюри на защите"
READY_HELP = "Вернуть код 3, если комплект требует решения технолога или не выпущен полностью"


def operation_number(value: str) -> str:
    """Приводит номер операции к формату маршрута."""
    if not value.isascii() or not value.isdecimal() or not value.lstrip("0"):
        raise argparse.ArgumentTypeError("Укажите положительный фактический номер операции")
    return value.lstrip("0").zfill(3)


def sketch_mode(value: str) -> str:
    """Принимает автоматический выбор, отключение либо фактический номер."""
    return value if value in ("auto", "none") else operation_number(value)


def parser() -> argparse.ArgumentParser:
    """Аргументы командной строки."""
    cli = argparse.ArgumentParser(prog="cncplan", description="Учебный маршрут изготовления детали")
    commands = cli.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Проверить входной комплект и справочники")
    run = commands.add_parser("run", help="Запустить все шесть агентов на комплекте")
    for command in (run, doctor):
        command.add_argument("--kit", required=True, type=Path)
        command.add_argument("--common", type=Path, help="Папка 00_Общие_материалы, если она не рядом")
        command.add_argument("--as-of", help="Момент прогноза ISO с поясом; заменяет значение из задания")
        command.add_argument("--allow-control-kit", action="store_true", help=CONTROL_HELP)
    run.add_argument("--geometry", type=Path, help="Готовый JSON-результат A2 вместо встроенного агента")
    run.add_argument("--forecast", type=Path, help="Готовый JSON-результат A6 вместо встроенного агента")
    run.add_argument("--telemetry", type=Path, help="Новые показания A08 для A6")
    run.add_argument(
        "--agent", action="append", default=[], metavar="A2=модуль:функция",
        help="Заменить встроенный адаптер; A4=none отключает A4 и A5",
    )
    run.add_argument("--llm", choices=LLM_PROVIDERS, help="По умолчанию режим из .env")
    run.add_argument("--norms-model")
    run.add_argument("--route-model")
    run.add_argument("--forecast-model", help="Модель для пояснения A6")
    run.add_argument("--forecast-provider", choices=API_PROVIDERS, help="Провайдер специально для пояснения A6")
    run.add_argument("--output", type=Path, default=Path("runs"))
    run.add_argument("--sketch", type=sketch_mode, metavar="auto|НОМЕР|none", help="Выбор операции для КЭ")
    run.add_argument("--require-ready", action="store_true", help=READY_HELP)

    rerun = commands.add_parser("rerun", help="Повторить расчёт после изменения условий")
    rerun.add_argument("--base", type=Path, required=True)
    rerun.add_argument(
        "--change", type=Path, action="append", default=[],
        help="JSON-патч или CSV-замена любой таблицы (A02, A05_01…A06_02, A09; A08 — новые показания)",
    )
    rerun.add_argument("--set", action="append", default=[], metavar="ТАБЛИЦА.КЛЮЧ.ПОЛЕ=ЗНАЧЕНИЕ",
                       help="Например A05_01.M01.available=no или order.batch_size=50")
    rerun.add_argument("--drop", action="append", default=[], metavar="ТАБЛИЦА.КЛЮЧ",
                       help="Удалить строку справочника, например A06_01.T05")
    rerun.add_argument("--as-of", help="Новый момент прогноза (ISO с поясом)")
    rerun.add_argument("--telemetry", type=Path, help="Новые показания A08")
    rerun_mode = rerun.add_mutually_exclusive_group()
    rerun_mode.add_argument("--dry-run", action="store_true")
    rerun_mode.add_argument("--require-ready", action="store_true", help=READY_HELP)
    rerun.add_argument("--llm", choices=LLM_PROVIDERS, help="По умолчанию режим базового прогона")
    rerun.add_argument("--forecast-model", help="Замена модели для A6 из базового прогона")
    rerun.add_argument("--forecast-provider", choices=API_PROVIDERS, help="Провайдер специально для пояснения A6")
    rerun.add_argument("--refresh-forecast-explanation", action="store_true",
                       help="Запросить новое пояснение A6, даже если сохранённое ещё подходит")
    rerun.add_argument("--output", type=Path)
    rerun.add_argument("--sketch", type=sketch_mode, metavar="auto|НОМЕР|none", help="По умолчанию выбор из базы")
    rerun.add_argument("--allow-control-kit", action="store_true", help=CONTROL_HELP)

    intake = commands.add_parser("intake", help="Прочитать документ с изменением условий и пересчитать")
    intake.add_argument("--base", type=Path, required=True)
    intake_source = intake.add_mutually_exclusive_group(required=True)
    intake_source.add_argument("--doc", type=Path, help="Документ: txt, md, docx, pdf (csv и json уходят в rerun --change)")
    intake_source.add_argument("--text", help="Текст изменения прямо в команде")
    intake.add_argument("--llm", choices=LLM_PROVIDERS, help="По умолчанию режим из .env; none — только правила")
    intake.add_argument("--dry-run", action="store_true", help="Показать решения и извещение без пересчёта")
    intake.add_argument("--require-ready", action="store_true", help=READY_HELP)
    intake.add_argument("--output", type=Path)
    intake.add_argument("--allow-control-kit", action="store_true", help=CONTROL_HELP)

    diff = commands.add_parser("diff", help="Сравнить два сохранённых прогона")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    diff.add_argument("--out", type=Path, help="Папка для diff.json и diff.md")
    sketch = commands.add_parser("sketch", help="Выпустить КЭ и документы по готовому прогону")
    sketch.add_argument("--base", required=True, type=Path)
    sketch.add_argument("--op", required=True, type=operation_number)
    sketch.add_argument("--output", type=Path, help="По умолчанию соседняя папка sketches")
    sketch.add_argument("--allow-control-kit", action="store_true", help=CONTROL_HELP)
    return cli


def parse_plugins(values: list[str]) -> dict[str, str]:
    """`--agent A4=модуль:функция` → {агент: адаптер}; значение none отключает агента."""
    plugins = {}
    for value in values:
        agent, delimiter, spec = value.partition("=")
        if not delimiter or agent not in MODELS or agent in plugins or (":" not in spec and spec != "none"):
            raise ValueError(
                "--agent ожидает уникальное назначение A2, A4, A5 или A6 в виде A2=модуль:функция (или A4=none)"
            )
        plugins[agent] = spec
    return plugins


def output(value: dict | list) -> None:
    """Печатает результат команды в stdout как JSON."""
    print(json.dumps(value, ensure_ascii=False, indent=2))


def report(lines: list[str]) -> None:
    """Печатает человекочитаемую сводку в stderr (stdout остаётся JSON)."""
    print("\n".join(lines), file=sys.stderr)


def report_sketch(result: dict | None) -> None:
    """Печатает путь к эскизу или причину, по которой его нельзя выпустить."""
    if result:
        report([f"Карта эскизов: {result.get('path') or result['reason']}"])


def parse_as_of(value: str | None):
    """Момент прогноза из CLI (ISO с часовым поясом) или None."""
    return TypeAdapter(AwareDatetime).validate_python(value) if value else None


def write_diff(diff: dict, folder: Path) -> tuple[Path, Path]:
    """Сохраняет diff.json и diff.md в папку."""
    folder.mkdir(parents=True, exist_ok=True)
    save(folder / "diff.json", diff)
    (folder / "diff.md").write_text(render_markdown(diff), encoding="utf-8")
    return folder / "diff.json", folder / "diff.md"


def run_exit_code(manifest: Manifest, require_ready: bool) -> int:
    """Код завершения сохраняет прежнюю семантику при отсутствии --require-ready."""
    if manifest.status == "invalid":
        return 1
    if require_ready and (manifest.readiness is None or manifest.readiness.status != "ready"):
        return 3
    return 0


def base_inputs(base: Path, manifest: Manifest) -> dict[str, Path]:
    """Проверяет переносимые снимки входов; старые манифесты ссылаются на оригиналы."""
    inputs = {}
    for key, ref in manifest.source_inputs.items():
        if manifest.input_snapshots:
            if key not in manifest.input_snapshots:
                raise ValueError(f"В базовом прогоне нет снимка {key}.")
            path = participant_path(base / manifest.input_snapshots[key])
            if not path.is_relative_to(base / "inputs" / "original"):
                raise ValueError(f"Снимок {key} находится вне папки исходных входов.")
        else:
            path = participant_path(Path(ref.file))
        if source_ref(path).sha256 != ref.sha256:
            raise ValueError(f"Файл входа {key} изменился после базового прогона. "
                             "Восстановите файл или выполните новый run.")
        inputs[key] = path
    return inputs


def rerunnable(base: Path) -> Manifest:
    """Манифест базового прогона, от которого можно пересчитывать.

    Если код изменился после базового прогона, rerun всё равно разрешён: входы берутся из снимков
    базового прогона, а результаты агентов не переиспользуются (см. runner: кэш только при том же code_sha256).
    """
    previous = read_manifest(base)
    if previous.status in {"failed", "invalid", "running"} or previous.documents_from:
        raise ValueError("Для повторного расчёта нужен завершённый базовый прогон")
    return previous


def base_editor(base: Path, previous: Manifest) -> tuple[KitEditor, dict[str, Path]]:
    """Редактор комплекта в состоянии базового прогона: исходные входы и уже применённые в нём изменения."""
    source_paths = base_inputs(base, previous)
    originals = source_paths.copy()
    if previous.telemetry_snapshot:
        snapshot = participant_path(base / previous.telemetry_snapshot)
        if not snapshot.is_relative_to(base / "inputs" / "telemetry"):
            raise ValueError("Снимок телеметрии находится вне папки входов базового прогона.")
        if source_ref(snapshot).sha256 != previous.input_hashes.get(TELEMETRY):
            raise ValueError("Снимок телеметрии базового прогона изменился.")
        originals[TELEMETRY] = snapshot
    editor = KitEditor(originals)
    for change in previous.changes:
        if change.table != TELEMETRY or not previous.telemetry_snapshot:
            editor.apply(change)
    return editor, source_paths


def rerun_result(args: argparse.Namespace, extra: list[Change] | None = None) -> tuple[int, dict | list]:
    """Пересчёт базового прогона с изменёнными условиями: код завершения и JSON-ответ команды.

    extra — изменения, подготовленные программой (приёмщик документов), в добавление к флагам команды.
    """
    timing = RunTiming()
    base = participant_path(args.base)
    allowed = args.allow_control_kit or read_manifest(base).control_kit_allowed
    allow_control_kit(allowed)
    previous = rerunnable(base)
    editor, source_paths = base_editor(base, previous)
    changes: list[Change] = list(extra or [])
    for path in args.change:
        changes.extend(read_changes(path, editor))
    changes += [parse_set(value) for value in args.set] + [parse_drop(value) for value in args.drop]
    if args.as_of:
        changes.append(Change(table=ORDER, key=ORDER, field="as_of", value=parse_as_of(args.as_of).isoformat()))
    if args.telemetry:
        # Путь сохраняется абсолютным: повторный rerun от этого прогона можно запускать из любого каталога.
        changes.append(Change(table=TELEMETRY, key="A08", field="file", value=str(participant_path(args.telemetry))))
    if not changes:
        raise ValueError("Укажите --change, --set, --drop, --as-of или --telemetry")
    applied = [item for change in changes if (item := editor.apply(change)) is not None]
    if not applied:
        raise ValueError("Изменения совпадают с базовым прогоном: пересчитывать нечего")

    all_changes = previous.changes + applied
    as_of_changed = any(item.table == ORDER and item.field == "as_of" for item in all_changes)
    override = previous.as_of if previous.as_of_source == "cli" and not as_of_changed else None
    if args.dry_run:
        with tempfile.TemporaryDirectory() as folder:
            build_kit(previous.kit, previous.common, editor.materialize(Path(folder)), override)
        return 0, [item.model_dump(mode="json") | {"text": describe(item)} for item in applied]

    run_dir = new_run_dir(args.output or base.parent)
    try:
        with timing.stage("load_kit"):
            kit = build_kit(previous.kit, previous.common, editor.materialize(run_dir / "inputs"), override)
    except Exception:
        shutil.rmtree(run_dir)
        raise
    env = read_llm_environment()
    path, manifest = execute(
        kit, kit.order.as_of, run_dir.parent, plugins=previous.plugins, reports={}, changes=all_changes,
        base=base, run_dir=run_dir, source_inputs=previous.source_inputs, source_paths=source_paths,
        as_of_source="cli" if override else "order", control_kit_allowed=allowed,
        llm=llm_settings(args, env, previous.llm),
        api_key=env["ANTHROPIC_API_KEY"], qwen_api_key=env["QWEN_API_KEY"],
        timing=timing,
        refresh_forecast_explanation=args.refresh_forecast_explanation,
        sketch=args.sketch,
    )
    with timing.stage("diff"):
        diff = diff_runs(base, path)
        diff_json, diff_md = write_diff(diff, path)
    save(path / "timing.json", timing.snapshot())
    report(chain_summary(path, manifest) + ["", "Сравнение с базовым прогоном:"] + summary_lines(diff))
    report_sketch(manifest.sketch_result)
    return run_exit_code(manifest, args.require_ready), {
        "run_dir": str(path), "status": manifest.status, "diff": str(diff_json), "diff_md": str(diff_md),
        "readiness": manifest.readiness.model_dump() if manifest.readiness is not None else None,
        "llm_status": manifest.llm_status,
        **({"sketch": manifest.sketch_result} if manifest.sketch_result else {}),
    }


def rerun(args: argparse.Namespace) -> int:
    """Команда rerun: пересчёт и печать ответа."""
    code, result = rerun_result(args)
    output(result)
    return code


def intake(args: argparse.Namespace) -> int:
    """Команда intake: документ в свободной форме → проверенные изменения условий → обычный пересчёт.

    Коды: 0 — изменения применены и пересчитаны; 3 — применять нечего (всё отклонено или не разобрано),
    либо пересчитанный комплект не прошёл --require-ready.
    """
    from datetime import datetime, timezone

    from .intake import notice
    from .intake.agent import changes as accepted_changes, digest
    from .intake.reader import checked_text, read_document

    base = participant_path(args.base)
    allowed = args.allow_control_kit or read_manifest(base).control_kit_allowed
    allow_control_kit(allowed)
    previous = rerunnable(base)
    if args.doc:
        path = participant_path(args.doc)
        if path.suffix.lower() in {".csv", ".json"}:
            # Таблица или готовый патч — уже структурированное изменение: его читает rerun --change
            return rerun(rerun_args(args, ["--change", str(path)]))
        document, name = read_document(path), path.name
    else:
        document, name = checked_text(args.text, "текст"), "текст из запроса"
    override = previous.as_of if previous.as_of_source == "cli" else None
    found = digest(
        document, name, base.name, lambda: base_editor(base, previous)[0],
        lambda paths: build_kit(previous.kit, previous.common, paths, override), args.llm,
    )
    changes = accepted_changes(found)
    summary = {
        "accepted": [notice.proposed(item) for item in found.accepted],
        "rejected": [{"proposal": notice.proposed(item), "reason": item.reason} for item in found.rejected],
        "unparsed": found.unparsed, "llm": found.llm.model_dump(),
    }
    runs_root = args.output or base.parent
    if not changes or args.dry_run:
        folder = runs_root / "intake" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        files = notice.write(found, folder, document, [])
        if not changes:
            lines = ["Документ прочитан, но применять нечего: расчёт не запускался."]
            lines += [f"  отклонено: {item['proposal']} — {item['reason']}" for item in summary["rejected"]]
            lines += [f"  нужен технолог: {line}" for line in found.unparsed]
            report(lines)
        output({"run_dir": None, "status": "dry_run" if changes else "nothing_to_apply", "intake": summary, "notice": files})
        return 0 if changes else 3
    code, result = rerun_result(rerun_args(args, []), changes)
    run_dir = Path(result["run_dir"])
    found = found.model_copy(update={"run_dir": str(run_dir)})
    files = notice.write(found, run_dir / "intake", document, summary_lines(diff_runs(base, run_dir)))
    report([f"Извещение об изменении: {files['md']}"])
    output(result | {"intake": summary, "notice": files})
    return code


def rerun_args(args: argparse.Namespace, extra: list[str]) -> argparse.Namespace:
    """Аргументы rerun для пересчёта, который запускает приёмщик."""
    values = ["rerun", "--base", str(args.base), *extra]
    if args.output:
        values += ["--output", str(args.output)]
    if args.llm:
        values += ["--llm", args.llm]
    if args.require_ready:
        values.append("--require-ready")
    if args.allow_control_kit:
        values.append("--allow-control-kit")
    return parser().parse_args(values)


def llm_settings(args: argparse.Namespace, env: dict[str, str], previous: LLMSettings | None = None) -> LLMSettings:
    """Выбирает настройки провайдеров и сохраняет модель базового прогона при rerun."""
    defaults = LLMSettings()
    provider = args.llm or (previous.provider if previous else env["CNCPLAN_LLM_PROVIDER"] or defaults.provider)
    inherited = previous if previous and provider == previous.provider else None
    # auto: Claude, если есть его ключ; Qwen — только явно или без ключа Claude (как effective_provider)
    qwen = provider == "qwen" or (provider == "auto" and bool(env["QWEN_API_KEY"]) and not env["ANTHROPIC_API_KEY"])
    forecast_provider = args.forecast_provider or (inherited.forecast_provider if inherited else None)
    forecast_qwen = forecast_provider == "qwen" or (forecast_provider is None and qwen)
    qwen_model = env["QWEN_MODEL"] or QWEN_MODEL
    norms = qwen_model if qwen else env["CNCPLAN_NORMS_MODEL"] or defaults.norms_model
    route = qwen_model if qwen else env["CNCPLAN_ROUTE_MODEL"] or defaults.route_model
    forecast = qwen_model if forecast_qwen else env["A6_LLM_MODEL"] or defaults.forecast_model
    if inherited and (provider != "auto" or inherited.auto_uses_qwen == qwen):
        norms, route = inherited.norms_model, inherited.route_model
        if not args.forecast_provider or args.forecast_provider == inherited.forecast_provider:
            forecast = inherited.forecast_model
    return LLMSettings(
        provider=provider, norms_model=getattr(args, "norms_model", None) or norms,
        route_model=getattr(args, "route_model", None) or route, forecast_model=args.forecast_model or forecast,
        forecast_provider=forecast_provider,
        qwen_base_url=(inherited.qwen_base_url if inherited else env["QWEN_BASE_URL"] or QWEN_BASE_URL),
        auto_uses_qwen=provider == "auto" and qwen,
        forecast_enabled=(args.llm not in {"none", "stub"} if args.llm or not inherited else
                          inherited.forecast_enabled or bool(args.forecast_provider)),
    )


def run(args: argparse.Namespace) -> int:
    """Полный прогон комплекта всеми агентами (встроенные адаптеры, переопределяемые флагами)."""
    timing = RunTiming()
    as_of = parse_as_of(args.as_of)
    with timing.stage("load_kit"):
        kit = load_kit(args.kit, args.common, args.telemetry, as_of)
    reports = {agent: path for agent, path in {"A2": args.geometry, "A6": args.forecast}.items() if path}
    chosen = DEFAULT_PLUGINS | parse_plugins(args.agent)
    for agent in ("A2", "A6"):
        if chosen[agent] == "none" and agent not in reports:
            raise ValueError(f"{agent} нельзя отключить: укажите его готовый JSON (--geometry/--forecast)")
    plugins = {agent: spec for agent, spec in chosen.items() if spec != "none" and agent not in reports}
    if "A4" not in plugins:
        plugins.pop("A5", None)
    env = read_llm_environment()
    path, manifest = execute(
        kit, kit.order.as_of, args.output, plugins=plugins, reports=reports,
        as_of_source="cli" if as_of else "order", control_kit_allowed=args.allow_control_kit,
        llm=llm_settings(args, env),
        api_key=env["ANTHROPIC_API_KEY"], qwen_api_key=env["QWEN_API_KEY"],
        timing=timing,
        sketch=args.sketch,
    )
    report(chain_summary(path, manifest))
    report_sketch(manifest.sketch_result)
    output({
        "run_dir": str(path), "status": manifest.status,
        "readiness": manifest.readiness.model_dump() if manifest.readiness is not None else None,
        "llm_status": manifest.llm_status,
        **({"sketch": manifest.sketch_result} if manifest.sketch_result else {}),
    })
    return run_exit_code(manifest, args.require_ready)


def sketch(args: argparse.Namespace) -> int:
    """Выпускает отдельный комплект документов, используя сохранённые результаты агентов."""
    base = participant_path(args.base)
    allowed = args.allow_control_kit or read_manifest(base).control_kit_allowed
    allow_control_kit(allowed)
    path, manifest = release_documents(
        base, args.output or base.parent / "sketches", args.op, control_kit_allowed=allowed,
    )
    result = manifest.sketch_result
    report_sketch(result)
    output({"run_dir": str(path), "status": manifest.status, "sketch": result})
    return 0 if result and result["status"] == "written" else 2


def main(argv: list[str] | None = None) -> int:
    """Коды CLI: 0 — успех, 1 — invalid, 2 — ошибка входа, 3 — комплект не прошёл --require-ready."""
    args = parser().parse_args(argv)
    allow_control_kit(getattr(args, "allow_control_kit", False))
    try:
        if args.command == "diff":
            diff = diff_runs(participant_path(args.before), participant_path(args.after))
            if args.out:
                write_diff(diff, args.out)
            report(summary_lines(diff))
            output(diff)
            return 0
        if args.command == "rerun":
            return rerun(args)
        if args.command == "intake":
            return intake(args)
        if args.command == "run":
            return run(args)
        if args.command == "sketch":
            return sketch(args)
        kit = load_kit(args.kit, args.common, None, parse_as_of(args.as_of))
        issues = check_kit(kit)
        output({
            "status": "issues" if issues else "ok", "part": kit.order.part_id,
            "as_of": kit.order.as_of.isoformat(), "inputs": list(kit.files),
            "files": {key: ref.file for key, ref in kit.files.items()}, "issues": issues,
        })
        return 0
    except (OSError, ValueError, ImportError, AttributeError, KeyError, BadZipFile) as error:
        print(f"cncplan: {error}", file=sys.stderr)
        return 2
    finally:
        allow_control_kit(False)


if __name__ == "__main__":
    raise SystemExit(main())
