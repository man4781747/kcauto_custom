"""Usage: python kcauto/kcauto_web.py [--host HOST] [--port PORT] [--config PATH] [--template PATH] [--token TOKEN] [--users PATH] [--autostart] [--debug-output] [--no-detached] [--remote-view URL | --no-game]
       python kcauto/kcauto_web.py --set-password NAME [--users PATH]
       python kcauto/kcauto_web.py --remove-user NAME [--users PATH]

Run from the kcauto_custom project root, like the CUI: kcauto is started from the current
working directory (``./bin/kcauto_custom/kcauto_custom`` or ``python kcauto``) with
``--cli --cfg <config name>``, and its status snapshot is read from ``data/temp/status/``.

Password login: once the users file (``configs/web_users.json`` by default; not in git, it
holds scrypt hashes only) has a user, the browser must log in. Add a user or change a password
with ``--set-password NAME`` (asks for the password twice, then exits).

Detached kcauto (default on Linux / macOS, ``--no-detached`` to turn off): kcauto runs in its own
session with its output in ``data/temp/web/kcauto.<config>.out``, so restarting this server does
not stop it; the server takes it over again at startup (pid file
``data/temp/web/kcauto.<config>.json``). On Windows kcauto stays a child process.

The game picture and clicks are relayed from poi-plugin-remote-view (address and token from
poi's config.cson; ``--remote-view URL`` and ``KCAUTO_REMOTE_VIEW_TOKEN`` override them,
``--no-game`` turns the relay off).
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
DEFAULT_USERS = "configs/web_users.json"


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
        "--users",
        default=DEFAULT_USERS,
        help=f"users file for password login (default {DEFAULT_USERS})",
    )
    parser.add_argument(
        "--set-password",
        metavar="NAME",
        help="add user NAME or change its password (asks for it), then exit",
    )
    parser.add_argument(
        "--remove-user", metavar="NAME", help="remove user NAME, then exit"
    )
    parser.add_argument(
        "--autostart", action="store_true", help="start kcauto right away"
    )
    parser.add_argument(
        "--debug-output",
        action="store_true",
        help="start kcauto with --debug-output",
    )
    parser.add_argument(
        "--detached",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="run kcauto detached so it outlives this server (default: on where supported)",
    )
    parser.add_argument(
        "--remote-view",
        metavar="URL",
        help="poi-plugin-remote-view address (default: from poi's config, http://127.0.0.1:38600)",
    )
    parser.add_argument(
        "--no-game",
        action="store_true",
        help="do not relay the game picture and clicks",
    )
    args = parser.parse_args(argv)

    if args.set_password or args.remove_user:
        return _manage_users(args)

    try:
        import uvicorn

        from .auth import Auth, UserStore
        from .config_api import ConfigService
        from .launcher import DetachedRunner, supported
        from .remote import RemoteView, default_settings
        from .server import Controller, create_app
    except ImportError as exc:
        print(
            f"Missing dependency: {exc}\nPlease run: pip install fastapi uvicorn psutil",
            file=sys.stderr,
        )
        return 3

    users = UserStore(args.users)
    try:
        auth = Auth(users) if users.has_users() else None
    except (OSError, ValueError) as exc:
        print(f"Cannot read the users file: {exc}", file=sys.stderr)
        return 2

    token = args.token
    if not token and not auth and not _is_loopback(args.host):
        # anyone who reaches this server can control the game account: never open it without a token
        token = secrets.token_urlsafe(16)
    url_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{url_host}:{args.port}/" + (
        f"?token={token}" if token and not auth else ""
    )

    config_name = Path(args.config).stem
    detached = supported() if args.detached is None else args.detached
    if detached and not supported():
        print(
            "--detached needs Linux or macOS; kcauto stays a child process",
            file=sys.stderr,
        )
        detached = False
    runner = (
        DetachedRunner(
            cwd=os.getcwd(), config_name=config_name, debug=args.debug_output
        )
        if detached
        else None
    )
    remote = None
    if not args.no_game:

        def remote_settings():
            settings = default_settings()
            if args.remote_view:
                settings["base"] = args.remote_view.rstrip("/")
            env_token = os.environ.get("KCAUTO_REMOTE_VIEW_TOKEN")
            if env_token:
                settings["token"] = env_token
            return settings

        remote = RemoteView(remote_settings)

    controller = Controller(
        cwd=os.getcwd(),
        config_name=config_name,
        debug=args.debug_output,
        runner=runner,
        config=ConfigService(args.config, args.template),
        remote=remote,
    )
    app = create_app(controller, token=token, auth=auth, autostart=args.autostart)
    print(f"kcauto_custom web UI: {url}", flush=True)
    print(
        "kcauto runs detached (survives a restart of this server)"
        if detached
        else "kcauto runs as a child process (stops with this server)",
        flush=True,
    )
    if auth:
        print(
            f"Password login on ({len(users.names())} user(s) in {args.users})",
            flush=True,
        )
    # ws="wsproto": the websockets package is pinned to 10.x for pyppeteer, which uvicorn's
    # websockets implementations no longer support
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level="warning",
        ws="wsproto",
        # never hang on shutdown (the lifespan exit stops an attached kcauto after this)
        timeout_graceful_shutdown=5,
    )
    return 0


def _manage_users(args) -> int:
    import getpass

    from .auth import UserStore

    users = UserStore(args.users)
    try:
        if args.remove_user:
            if users.remove(args.remove_user):
                print(f"Removed user '{args.remove_user}' from {args.users}")
                return 0
            print(f"No user '{args.remove_user}' in {args.users}", file=sys.stderr)
            return 1
        password = getpass.getpass(f"New password for '{args.set_password}': ")
        if password != getpass.getpass("Again: "):
            print("The passwords do not match; nothing changed.", file=sys.stderr)
            return 1
        users.set_password(args.set_password, password)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(
        f"Saved '{args.set_password}' in {args.users} (a running web UI uses it at once; turning login on needs a restart)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
