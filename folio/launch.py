"""Folio command line and the user's saved vault choice."""

import argparse
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Thread

from .publish import Snapshot, build, publish
from .session import Session
from .storage import Store
from .web import APP_ROOT, DEFAULT_HOST, DEFAULT_PORT, create_server


def _settings(path: Path) -> dict[str, object]:
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError, ValueError, RecursionError:
        return {}
    return data if type(data) is dict else {}


def _config_file() -> Path:
    return Path.home() / ".config/folio/config.json"


def resolve_vault(app_root: Path, selected: str | None) -> Path:
    """Prefer an explicit flag, then environment, then the saved setting."""
    value = selected or os.environ.get("FOLIO_VAULT")
    if not value:
        saved = _settings(_config_file()).get("vault_path")
        if type(saved) is str:
            value = saved
    return (
        Path(value).expanduser().resolve() if value else (app_root / "vault").resolve()
    )


def save_vault(root: Path) -> None:
    """Commit a successful settings switch, preserving unrelated preferences."""
    path = _config_file()
    settings = _settings(path)
    settings["vault_path"] = str(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False)
    staged = Path(stream.name)
    try:
        with stream:
            stream.write(json.dumps(settings, indent=2) + "\n")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def _serve_window(server: ThreadingHTTPServer, url: str) -> None:
    """Serve until the window closes. Its own profile keeps Chrome attached."""
    window = subprocess.Popen(
        [
            "google-chrome-stable",
            f"--app={url}",
            f"--user-data-dir={Path.home()}/.local/share/folio",
            "--no-first-run",
        ]
    )
    Thread(target=server.serve_forever).start()
    try:
        window.wait()
    finally:
        server.shutdown()


def _reset(root: Path, seed: bool) -> None:
    """An explicit reset clears only the original, named vault areas."""
    for name in ("notes", "assets", ".trash", "html", ".folio-sync.json"):
        path = root / name
        if path.is_dir(follow_symlinks=False):
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    store = Store(root, seed)
    snapshot = Snapshot(store.scan())
    publish(store, snapshot)
    sys.stdout.write(f"Reset vault at {root} ({len(snapshot.scan.items)} notes).\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="folio",
        description="Local notes, boards, and an offline archive.",
    )
    parser.set_defaults(host=DEFAULT_HOST, port=DEFAULT_PORT)
    commands = parser.add_subparsers(dest="command")
    # Subcommand defaults must not overwrite options given before the command.
    serve = commands.add_parser(
        "serve",
        argument_default=argparse.SUPPRESS,
        help="Start the local server (default)",
    )
    compile_pages = commands.add_parser(
        "build",
        argument_default=argparse.SUPPRESS,
        help="Build the offline HTML archive and exit",
    )
    reset = commands.add_parser(
        "reset",
        argument_default=argparse.SUPPRESS,
        help="Delete notes, assets, trash, and the archive from the selected vault",
    )
    for command in (parser, serve, compile_pages, reset):
        command.add_argument("--vault", help="Path to your notes vault")
    for command in (parser, serve):
        command.add_argument("--host", help=f"Bind host (default: {DEFAULT_HOST})")
        command.add_argument(
            "--port", type=int, help=f"Bind port (default: {DEFAULT_PORT})"
        )
        command.add_argument(
            "--open", action="store_true", help="Open Folio in its own window"
        )
    reset.add_argument(
        "--seed",
        action="store_true",
        default=False,
        help="Add starter notes after reset",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Serve by default; one-shot commands do not open a browser or bind a port."""
    args = build_parser().parse_args(argv)
    try:
        root = resolve_vault(APP_ROOT, args.vault)
        if args.command == "build":
            return build(root)
        if args.command == "reset":
            _reset(root, args.seed)
            return 0
        if not 0 <= args.port <= 65535:
            raise ValueError("Port must be between 0 and 65535")
        session = Session(root, save_vault)
        with create_server(session, args.host, args.port) as server:
            url = f"http://{args.host}:{server.server_port}"
            sys.stdout.write(
                f"Folio running at {url}\n"
                f"  Vault:   {session.root}\n"
                f"  Archive: {session.root / 'html/index.html'} (also at {url}/archive/)\n"
            )
            sys.stdout.flush()
            try:
                if args.open:
                    _serve_window(server, url)
                else:
                    server.serve_forever()
            except KeyboardInterrupt:
                sys.stdout.write("\nStopping Folio.\n")
    except (OSError, ValueError, RuntimeError) as error:
        sys.stderr.write(f"Folio: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
