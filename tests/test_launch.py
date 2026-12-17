"""Exercise the replacement launcher against isolated homes and vaults."""

from collections.abc import Iterator
from contextlib import closing, contextmanager, redirect_stdout
from http.client import HTTPConnection, HTTPMessage
from http.server import ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from typing import final
import unittest
from unittest.mock import patch

from folio.launch import main, resolve_vault, save_vault
from folio.session import Session
from folio.web import APP_ROOT, create_server


@contextmanager
def _home() -> Iterator[Path]:
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        with patch.dict(os.environ, HOME=folder, FOLIO_VAULT=""):
            yield Path(folder)


@contextmanager
def _serving(root: Path) -> Iterator[int]:
    with create_server(Session(root, save_vault), port=0) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def exchange(
    port: int, method: str, path: str, data: bytes = b"", /, **headers: str
) -> tuple[int, HTTPMessage, bytes]:
    with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as client:
        client.request(method, path, body=data, headers=headers)
        with client.getresponse() as response:
            return response.status, response.headers, response.read()


@final
class Launch(unittest.TestCase):
    __slots__ = ()

    def test_vault_precedence_and_preferences(self) -> None:
        with _home() as home:
            app = home / "app"
            config = home / ".config/folio/config.json"
            self.assertEqual(resolve_vault(app, None), app / "vault")
            config.parent.mkdir(parents=True)
            for invalid in ("{", "[]", '{"vault_path":42}'):
                config.write_text(invalid)
                self.assertEqual(resolve_vault(app, None), app / "vault")
            config.write_text('{"theme":"dark"}')
            save_vault(home / "saved")
            self.assertEqual(json.loads(config.read_text())["theme"], "dark")
            self.assertEqual(resolve_vault(app, None), home / "saved")
            os.environ["FOLIO_VAULT"] = "~/env"
            self.assertEqual(resolve_vault(app, None), home / "env")
            self.assertEqual(resolve_vault(app, "~/flag"), home / "flag")

    def test_build_and_explicit_reset(self) -> None:
        with _home() as home, redirect_stdout(StringIO()):
            root = home / "fixture"
            built = subprocess.run(
                [sys.executable, "-m", "folio.launch", "build", "--vault", str(root)],
                capture_output=True,
                check=True,
            )
            self.assertIn(b"(2 notes)", built.stdout)
            self.assertTrue((root / "html/index.html").is_file())
            (root / "unrelated").write_bytes(b"keep")
            removed = ("assets/img", ".trash/old.md", "html/old", ".folio-sync.json")
            for name in removed:
                (root / name).write_bytes(b"old")
            self.assertEqual(main(["--vault", str(root), "reset"]), 0)
            self.assertTrue(all(not (root / name).exists() for name in removed))
            self.assertEqual(main(["--vault", str(root), "build"]), 0)
            self.assertEqual(tuple((root / "notes").iterdir()), ())
            self.assertEqual(main(["reset", "--vault", str(root), "--seed"]), 0)
            self.assertTrue((root / "notes/Welcome to Folio.md").is_file())
            self.assertEqual((root / "unrelated").read_bytes(), b"keep")

    def test_browser_uses_actual_bound_port_and_selected_host(self) -> None:
        with (
            _home() as home,
            redirect_stdout(StringIO()) as output,
            patch("folio.launch.webbrowser.open") as browser,
            patch.object(
                ThreadingHTTPServer, "serve_forever", side_effect=KeyboardInterrupt
            ),
        ):
            options = ["--host", "localhost", "--open", "--vault", "~/chosen"]
            self.assertEqual(main([*options, "serve", "--port", "0"]), 0)
            url = output.getvalue().splitlines()[0].split()[-1]
            self.assertRegex(url, r"^http://localhost:[1-9]\d*$")
            browser.assert_called_once_with(url)
            self.assertTrue((home / "chosen/html/index.html").is_file())
            self.assertFalse((home / ".config/folio/config.json").exists())

    def test_files_and_switch_follow_session(self) -> None:
        with _home() as home, _serving(home / "a") as port:
            assets = home / "a/assets"
            (assets / "a b.png").write_bytes(b"first")
            (assets / "nested").mkdir()
            (assets / "nested/index.html").symlink_to(
                home / "a/notes/Welcome to Folio.md"
            )
            for url, path in (
                ("/", APP_ROOT / "static/index.html"),
                ("/static/client.js", APP_ROOT / "static/client.js"),
                ("/vendor/katex/katex.min.js", APP_ROOT / "vendor/katex/katex.min.js"),
                ("/archive/", home / "a/html/index.html"),
                ("/vault-assets/a%20b.png", assets / "a b.png"),
            ):
                status, headers, raw = exchange(port, "GET", url)
                self.assertEqual(status, 200)
                self.assertEqual(raw, path.read_bytes())
                if url.startswith("/vendor/"):
                    self.assertIn("max-age=86400", headers["Cache-Control"])
            status, headers, _ = exchange(port, "GET", "/archive")
            self.assertEqual(
                (status, headers["Location"]), (301, "/archive/index.html")
            )
            for url in (
                "/vault-assets/nested/",
                "/archive/%2e%2e/notes/Welcome%20to%20Folio.md",
            ):
                self.assertEqual(exchange(port, "GET", url)[0], 403)

            _, _, raw = exchange(port, "GET", "/api/bootstrap")
            activation: str = json.loads(raw)["activation"]
            (home / "b/notes").mkdir(parents=True)
            (home / "b/notes/Switched.md").write_text("# Switched")
            status, _, _ = exchange(
                port,
                "PUT",
                "/api/settings/vault?tab=first",
                b'{"activation":"wrong","vault_path":"~/b"}',
                **{
                    "X-Folio-Activation": activation,
                    "Origin": f"http://127.0.0.1:{port}",
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(resolve_vault(home, None), home / "b")
            self.assertEqual(exchange(port, "GET", "/vault-assets/a%20b.png")[0], 404)
            self.assertEqual(
                exchange(port, "GET", "/archive/")[2],
                (home / "b/html/index.html").read_bytes(),
            )

    def test_reject_invalid_requests_and_preserve_conflict_response(self) -> None:
        with _home() as home, _serving(home / "vault") as port:
            _, _, raw = exchange(port, "GET", "/api/status")
            headers: dict[str, str] = {
                "X-Folio-Activation": json.loads(raw)["activation"],
                "X-Folio-Tab": "writing",
            }
            url = "/api/notes"
            for origin in ("null", "https://example.org", "http://localhost:1"):
                status, _, _ = exchange(
                    port, "POST", url, b"{}", Origin=origin, **headers
                )
                self.assertEqual(status, 403)
            for body in (b"[]", b"{", b'{"title":"a","title":"b"}', b'{"n":1e999}'):
                self.assertEqual(exchange(port, "POST", url, body, **headers)[0], 400)
            status, _, _ = exchange(
                port, "POST", url, **headers, **{"Content-Length": "26214401"}
            )
            self.assertEqual(status, 400)
            status, response, raw = exchange(
                port, "POST", url, b'{"title":"Draft"}', **headers
            )
            self.assertEqual(status, 201)
            self.assertEqual(response["Cache-Control"], "no-store")
            revision: str = json.loads(raw)["note"]["revision"]
            query = "/api/notes?id=Draft.md"
            draft = {"edit": 1, "operation": 1, "body": "mine"}
            status, _, _ = exchange(
                port, "PUT", query, json.dumps(draft).encode(), **headers
            )
            self.assertEqual(status, 400)
            original = home / "vault/notes/Draft.md"
            original.write_bytes(b"external")
            data = json.dumps({**draft, "revision": revision}).encode()
            status, _, raw = exchange(port, "PUT", query, data, **headers)
            self.assertEqual((status, json.loads(raw)["conflict"]), (409, "present"))
            self.assertEqual(original.read_bytes(), b"external")
            self.assertEqual(
                exchange(port, "GET", "/api/outcome?operation=1", **headers)[2], raw
            )

    def test_external_refresh_and_watcher_shutdown(self) -> None:
        with _home() as home:
            root = home / "vault"
            with _serving(root) as port:
                (root / "notes/From Sync.md").write_text("# From Sync\n\nupdated")
                deadline = time.monotonic() + 6
                page = root / "html/notes/from-sync/index.html"
                while not page.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertIn(
                    b"updated", exchange(port, "GET", "/archive/notes/from-sync/")[2]
                )
                self.assertIn(
                    b"From Sync.md", exchange(port, "GET", "/api/bootstrap")[2]
                )
                watcher = next(
                    t for t in threading.enumerate() if t.name == "folio-vault-watcher"
                )
            self.assertFalse(watcher.is_alive())
