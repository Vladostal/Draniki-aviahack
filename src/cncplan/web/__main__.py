"""Запуск веб-интерфейса: `python -m cncplan.web [--port 8765] [--runs runs] [--host 127.0.0.1] [--vibro data/vibro]`."""

import argparse
import sys
from pathlib import Path

from .server import DEFAULT_PORT, make_server


def main(argv: list[str] | None = None) -> int:
    """Поднимает HTTP-сервер и обслуживает запросы до Ctrl+C."""
    cli = argparse.ArgumentParser(prog="python -m cncplan.web", description="Веб-интерфейс cncplan")
    cli.add_argument("--port", type=int, default=DEFAULT_PORT, help="Порт (0 — любой свободный)")
    cli.add_argument("--runs", type=Path, default=Path("runs"), help="Папка с прогонами")
    cli.add_argument("--host", default="127.0.0.1", help="Адрес; по умолчанию только локальный")
    cli.add_argument("--vibro", type=Path, default=None, help="Папка с записями вибраций .dat (по умолчанию data/vibro)")
    args = cli.parse_args(argv)
    server = make_server(args.host, args.port, args.runs, vibro_dir=args.vibro)
    host, port = server.server_address[:2]
    print(f"cncplan web: http://{host}:{port}/  (прогоны: {server.runs_root})", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
