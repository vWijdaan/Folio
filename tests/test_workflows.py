"""End-to-end outcomes independent of the retired vault and builder APIs."""

from html.parser import HTMLParser
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from typing import final, override
import unittest
from urllib.parse import unquote, urlsplit

from test_launch import _home, _serving, exchange


@final
class Links(HTMLParser):
    @override
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.urls.extend(
            value for key, value in attrs if value and key in ("src", "href")
        )


def _read(raw: bytes) -> dict[str, object]:
    value: object = json.loads(raw)
    assert type(value) is dict
    return value


class Workflows(unittest.TestCase):
    def test_launch_page_references_only_available_scripts(self) -> None:
        with _home() as home, _serving(home / "vault") as port:
            parser = Links()
            parser.feed(exchange(port, "GET", "/")[2].decode())
            scripts = [path for path in parser.urls if path.endswith(".js")]
            self.assertTrue(scripts)
            for path in scripts:
                status, _, script = exchange(port, "GET", path)
                self.assertEqual(status, 200, path)
                self.assertTrue(script)

    def test_launcher_keeps_source_bytes_and_all_published_links_resolve(self) -> None:
        with TemporaryDirectory() as temp:
            home = Path(temp)
            vault = home / "vault"
            originals = {
                "notes/A B/Twin.md": b"# Twin\n\n[[Pair.board.json]] #a-b\n",
                "notes/A-B/Twin.md": b"# Twin\n\n[[Pair.md]] #a_b\n",
                "notes/Pair.md": b"# Pair\n\n[[Twin]]\n\n![Test](assets/diagram.svg)\n",
                "notes/Pair.board.json": b'{"nodes":[{"body":"[[Twin]]","figure":{"image":"assets/diagram.svg"}}]}',
                "notes/Unreadable.board.json": b'{"nodes":[',
                "assets/diagram.svg": b'<svg xmlns="http://www.w3.org/2000/svg"/>',
                ".trash/Past.md": b"---\noriginal_folder: old\ndeleted_at: yesterday\n---\n# Past\n",
                ".trash/Old.board.json": b'{"_trash":{"original_folder":"old","deleted_at":"yesterday"}}',
            }
            for name, data in originals.items():
                path = vault / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(data)
            result = subprocess.run(
                [str(Path("folio-app").resolve()), "build", "--vault", str(vault)],
                cwd=home,
                env=dict(os.environ, HOME=temp),
                capture_output=True,
                check=True,
            )
            self.assertIn(b"Unreadable.board.json", result.stderr)
            self.assertEqual(
                {name: (vault / name).read_bytes() for name in originals}, originals
            )
            archive = vault / "html"
            self.assertTrue((archive / "assets/media/diagram.svg").is_file())
            self.assertTrue((archive / "notes/pair-2/index.html").is_file())
            for page in archive.rglob("*.html"):
                parser = Links()
                parser.feed(page.read_text())
                for address in parser.urls:
                    url = urlsplit(address)
                    self.assertFalse(url.scheme or url.netloc, address)
                    if url.path:
                        destination = (page.parent / unquote(url.path)).resolve()
                        self.assertTrue(
                            destination.is_relative_to(archive)
                            and destination.is_file(),
                            (page, address),
                        )

    def test_browser_mutations_are_immediately_available_in_preview(self) -> None:
        with _home() as home, _serving(home / "vault") as port:
            token = _read(exchange(port, "GET", "/api/bootstrap")[2])["activation"]
            headers = {"X-Folio-Tab": "workflow", "X-Folio-Activation": str(token)}
            for kind, title, text in (
                ("note", "Euler", "$e^{i\\pi}+1=0$"),
                ("board", "Fork", '{"nodes":[{"title":"Choice"}]}'),
            ):
                status, _, body = exchange(
                    port,
                    "POST",
                    "/api/notes",
                    json.dumps(
                        {"title": title, "kind": kind, "folder": "Lab"}
                    ).encode(),
                    **headers,
                )
                self.assertEqual(status, 201, body[:120])
                item = _read(body)["note"]
                assert type(item) is dict
                update = {
                    "id": item["id"],
                    "revision": item["revision"],
                    "body": text,
                    "edit": 1,
                    "operation": 1 if kind == "note" else 2,
                }
                status, _, body = exchange(
                    port, "PUT", "/api/notes", json.dumps(update).encode(), **headers
                )
                self.assertEqual(status, 200, body[:120])
                status, _, preview = exchange(
                    port, "GET", f"/archive/notes/{item['url_slug']}/index.html"
                )
                self.assertEqual(status, 200)
                self.assertIn(b"Choice" if kind == "board" else text.encode(), preview)
