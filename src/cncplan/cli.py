"""Команды проверки, запуска, пересчёта и сравнения маршрутов."""

import argparse
import json
import sys
from pathlib import Path
from zipfile import BadZipFile

from pydantic import AwareDatetime, TypeAdapter

from .io.change_applier import apply_changes, parse_set, read_changes
from .io.kit_loader import load_kit, participant_path
from .llm.provider import LLM_PROVIDERS, LLMSettings, read_llm_environment
from .orchestrator.checks import check_kit
from .orchestrator.diff import diff_runs
from .orchestrator.runner import MODELS, code_hash, execute, read_manifest, save


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="cncplan", description="Учебный маршрут изготовления детали")
    commands = cli.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Проверить входной комплект и справочники")
    run = commands.add_parser("run", help="Запустить исходный комплект")
    for command in (run, doctor):
        command.add_argument("--kit", required=True, type=Path)
        command.add_argument("--common", type=Path)
    run.add_argument("--as-of")
    run.add_argument("--geometry", type=Path, help="Готовый JSON-результат A2")
    run.add_argument("--forecast", type=Path, help="Готовый JSON-результат A6")
    run.add_argument("--telemetry", type=Path)
    run.add_argument("--agent", action="append", default=[], metavar="A2=модуль:функция")
    run.add_argument("--llm", choices=LLM_PROVIDERS, help="По умолчанию режим из .env")
    run.add_argument("--norms-model")
    run.add_argument("--route-model")
    run.add_argument("--output", type=Path, default=Path("runs"))

    rerun = commands.add_parser("rerun", help="Повторить расчёт после изменения оборудования")
    rerun.add_argument("--base", type=Path, required=True)
    rerun.add_argument("--change", type=Path, help="JSON-патч или CSV-замена A05_01")
    rerun.add_argument("--set", action="append", default=[], metavar="A05_01.M01.available=no")
    rerun.add_argument("--dry-run", action="store_true")
    rerun.add_argument("--llm", choices=LLM_PROVIDERS, help="По умолчанию режим базового прогона")
    rerun.add_argument("--output", type=Path)

    diff = commands.add_parser("diff", help="Сравнить два сохранённых маршрута")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    return cli


def parse_plugins(values: list[str]) -> dict[str, str]:
    plugins = {}
    for value in values:
        agent, delimiter, spec = value.partition("=")
        if not delimiter or agent not in MODELS or agent in plugins or ":" not in spec:
            raise ValueError("--agent ожидает уникальное назначение A2, A4, A5 или A6 в виде A2=модуль:функция")
        plugins[agent] = spec
    return plugins


def output(value: dict | list) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def rerun(args: argparse.Namespace) -> int:
    base = participant_path(args.base)
    previous = read_manifest(base)
    if previous.status in {"failed", "invalid", "running"}:
        raise ValueError("Для повторного расчёта нужен завершённый базовый прогон")
    if previous.code_sha256 != code_hash():
        raise ValueError("Код изменился. Выполните новый базовый прогон этой версией.")
    kit = load_kit(previous.kit, previous.common, previous.telemetry)
    if {key: value.sha256 for key, value in kit.files.items()} != previous.input_hashes:
        raise ValueError("Исходный комплект изменился. Восстановите его или выполните новый базовый прогон.")
    kit, _ = apply_changes(kit, previous.changes)
    changes = [parse_set(value) for value in args.set]
    if args.change:
        changes = read_changes(args.change, kit) + changes
    if not changes:
        raise ValueError("Укажите --change или --set")
    kit, applied = apply_changes(kit, changes)
    if args.dry_run:
        output([change.model_dump() for change in applied])
        return 0
    path, manifest = execute(
        kit, previous.as_of, args.output or base.parent, plugins=previous.plugins,
        reports={}, changes=previous.changes + applied, base=base,
        llm=previous.llm.model_copy(update={"provider": args.llm or previous.llm.provider}),
    )
    save(path / "diff.json", diff_runs(base, path))
    output({
        "run_dir": str(path), "status": manifest.status, "diff": str(path / "diff.json"),
        "llm_status": manifest.llm_status,
    })
    return int(manifest.status == "invalid")


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "diff":
            output(diff_runs(args.before, args.after))
            return 0
        if args.command == "rerun":
            return rerun(args)
        kit = load_kit(args.kit, args.common, getattr(args, "telemetry", None))
        if args.command == "doctor":
            check_kit(kit)
            output({"status": "ok", "part": kit.order.part_id, "inputs": list(kit.files)})
            return 0
        as_of = TypeAdapter(AwareDatetime).validate_python(args.as_of) if args.as_of else kit.order.as_of
        reports = {agent: path for agent, path in {"A2": args.geometry, "A6": args.forecast}.items() if path}
        env = read_llm_environment()
        defaults = LLMSettings()
        path, manifest = execute(
            kit, as_of, args.output, plugins=parse_plugins(args.agent), reports=reports,
            llm=LLMSettings(
                provider=args.llm or env["CNCPLAN_LLM_PROVIDER"] or defaults.provider,
                norms_model=args.norms_model or env["CNCPLAN_NORMS_MODEL"] or defaults.norms_model,
                route_model=args.route_model or env["CNCPLAN_ROUTE_MODEL"] or defaults.route_model,
            ),
            api_key=env["ANTHROPIC_API_KEY"],
        )
        output({"run_dir": str(path), "status": manifest.status, "llm_status": manifest.llm_status})
        return int(manifest.status == "invalid")
    except (OSError, ValueError, ImportError, AttributeError, KeyError, BadZipFile) as error:
        print(f"cncplan: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
