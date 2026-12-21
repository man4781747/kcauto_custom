"""Usage: python kcauto/kcauto_web.py [--host HOST] [--port PORT] [--config PATH] [--template PATH] [--token TOKEN] [--autostart] [--debug-output]

Run from the kcauto_custom project root, like the CUI: kcauto is started from the current
working directory (``./bin/kcauto_custom/kcauto_custom`` or ``python kcauto``) with
``--cli --cfg <config name>``, and its status snapshot is read from ``data/temp/status/``.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import secrets
import sys
from pathlib import Path

DEFAULT_CONFIG = "configs/config_cui.json"
DEFAULT_TEMPLATE = "template/configs/config_cui.json"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    if getattr(sys, "frozen", False):
        os.chdir(Path(sys.executable).resolve().parent)
    parser = argparse.ArgumentParser(
        prog="kcauto_web", description="kcauto_custom web UI server"
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"default {DEFAULT_HOST}")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help=f"default {DEFAULT_PORT}"
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG,
        help=f"config file path (default {DEFAULT_CONFIG}); kcauto gets --cfg <its name>",
    )
    parser.add_argument(
        "--template",
        default=DEFAULT_TEMPLATE,
        help=f"template used for keys missing from the config (default {DEFAULT_TEMPLATE})",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("KCAUTO_WEB_TOKEN"),
        help="access token (or KCAUTO_WEB_TOKEN); generated when the host is not loopback",
    )
    parser.add_argument(
        "--autostart", action="store_true", help="start kcauto right away"
    )
    parser.add_argument(
        "--debug-output",
        action="store_true",
        help="start kcauto with --debug-output",
    )
    args = parser.parse_args(argv)

    try:
        import uvicorn

        from .config_api import ConfigService
        from .server import Controller, create_app
    except ImportError as exc:
        print(
            f"Missing dependency: {exc}\nPlease run: pip install fastapi uvicorn psutil",
            file=sys.stderr,
        )
        return 3

    token = args.token
    if not token and not _is_loopback(args.host):
        # anyone who reaches this server can control the game account: never open it without a token
        token = secrets.token_urlsafe(16)
    url_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{url_host}:{args.port}/" + (f"?token={token}" if token else "")

    controller = Controller(
        cwd=os.getcwd(),
        config_name=Path(args.config).stem,
        debug=args.debug_output,
        config=ConfigService(args.config, args.template),
    )
    app = create_app(controller, token=token, autostart=args.autostart)
    print(f"kcauto_custom web UI: {url}", flush=True)
    # ws="wsproto": the websockets package is pinned to 10.x for pyppeteer, which uvicorn's
    # websockets implementations no longer support
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level="warning",
        ws="wsproto",
        # never hang on shutdown: the lifespan exit stops kcauto after this
        timeout_graceful_shutdown=5,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
