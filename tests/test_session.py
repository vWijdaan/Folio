"""Exercise the same decoded requests as the HTTP adapter on fixture vaults."""

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import override
import unittest
from unittest.mock import patch

from folio.publish import Snapshot, publish
from folio.session import Session
from folio.storage import Store

type _Data = Mapping[str, object]


def _object(value: object) -> _Data:
    if type(value) is not dict:
        raise AssertionError(value)
    return value


def _rows(value: object) -> tuple[_Data, ...]:
    if type(value) is not list:
        raise AssertionError(value)
    return tuple(_object(row) for row in value)


class Editing(unittest.TestCase):
    @override
    def setUp(self) -> None:
        fixture = TemporaryDirectory(dir=".")
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve() / "A"
        self.notes = self.root / "notes"
        self.notes.mkdir(parents=True)
        self.path = self.notes / "A.md"
        self.path.write_text("---\nauthor: Jane\n---\n# A\n\nOriginal")
        self.selected: list[Path] = []
        self.session = Session(self.root, self.selected.append)
        opened = self.call("GET", "/api/notes", id="A.md")
        self.draft: dict[str, object] = {
            "activation": opened["activation"],
            "id": opened["id"],
            "revision": opened["revision"],
            "edit": 4,
            "operation": 1,
            "title": "Draft",
            "body": "Typing",
        }

    def call(
        self, method: str, endpoint: str, expected: int = 200, **data: object
    ) -> _Data:
        status, body = self.session.request(method, endpoint, {"tab": "one", **data})
        self.assertEqual(status, expected, body[:200])
        return _object(json.loads(body))

    def save(self, expected: int, **changes: object) -> _Data:
        return self.call("PUT", "/api/notes", expected, **(self.draft | changes))

    def test_idle_poll_skips_media_but_detects_equal_size_replacement(self) -> None:
        media = self.root / "assets/diagram.png"
        media.write_bytes(b"old")
        self.session.refresh()
        with patch("folio.storage._read", side_effect=AssertionError("idle read")):
            self.session.refresh()
        replacement = media.with_name("incoming")
        replacement.write_bytes(b"new")
        stamp = media.stat().st_mtime_ns
        os.utime(replacement, ns=(stamp, stamp))
        replacement.replace(media)
        self.session.refresh()
        self.assertEqual(
            (self.root / "html/assets/media/diagram.png").read_bytes(), b"new"
        )

    def test_live_views_use_the_published_identities(self) -> None:
        (self.notes / "A.board.json").write_text(
            '{"nodes":[{"title":"Idea","body":"[[A]] #tag"}]}'
        )
        bad = self.notes / "Broken.board.json"
        bad.write_text('{"nodes":[')
        self.session.refresh()
        self.assertEqual(self.call("GET", "/api/resolve", target="A"), {"id": "A.md"})
        self.assertEqual(
            self.call("GET", "/api/resolve", target="A.board.json"),
            {"id": "A.board.json"},
        )
        self.assertEqual(
            self.call("GET", "/api/resolve", target="Unknown"), {"id": None}
        )
        boot = self.call("GET", "/api/bootstrap")
        self.assertEqual(boot["archive_error"], "")
        self.assertTrue(_object(boot["build_stats"])["warnings"])
        self.assertEqual(_rows(boot["tags"])[0]["tag"], "tag")
        note = self.call("GET", "/api/notes", id="A.md")
        self.assertNotIn("<h1", str(note["editor_html"]))
        self.assertEqual(_rows(note["backlinks"])[0]["id"], "A.board.json")
        diagnostic = self.call("GET", "/api/notes", id=bad.name)
        self.assertNotIn("board", diagnostic)
        self.assertTrue(diagnostic["error"])
        self.assertEqual(diagnostic["activation"], boot["activation"])
        self.call("GET", "/api/notes", 404, id="A")
        bad.write_text("{}")
        self.session.refresh()
        repaired = self.call("GET", "/api/notes", id=bad.name)
        self.assertEqual(_object(repaired["board"])["nodes"], [])
        self.assertNotEqual(repaired["revision"], diagnostic["revision"])

    def test_required_fields_and_raw_board_validation(self) -> None:
        for key in ("activation", "tab", "id", "revision", "operation", "edit", "body"):
            fields = {"tab": "one", **self.draft}
            del fields[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.session.request("PUT", "/api/notes", fields)
        for key, value in product(("operation", "edit"), (True, -1, 1.5, "1")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.save(200, **{key: value})
        self.assertTrue(self.path.exists())

    def test_reordered_navigation_cannot_replace_the_open_revision(self) -> None:
        (self.notes / "B.md").write_text("# B")
        self.session.refresh()
        self.call("GET", "/api/notes", id="A.md", opening="2")
        self.call("GET", "/api/notes", 409, id="B.md", opening="1")
        self.assertEqual(_object(self.save(200)["note"])["id"], "Draft.md")

    def test_raw_board_preserved_after_duplicate_key_rejection(self) -> None:
        board = _object(
            self.call(
                "POST",
                "/api/notes",
                201,
                activation=self.draft["activation"],
                kind="board",
            )["note"]
        )
        path = self.notes / str(board["id"])
        old = path.read_bytes()
        fields = {"id": board["id"], "revision": board["revision"]}
        self.save(400, **fields, body='{"nodes": [], "nodes": []}')
        self.assertEqual(path.read_bytes(), old)
        self.call("GET", "/api/outcome", 400, operation="1")
        saved = _object(
            self.save(200, **fields, operation=2, body='{"edges":[]}')["note"]
        )
        self.assertEqual(saved["node_count"], 1)

    def test_concurrent_duplicate_rename_and_lost_response(self) -> None:
        def rename() -> tuple[int, bytes]:
            return self.session.request(
                "PUT", "/api/notes", {"tab": "one", **self.draft}
            )

        with ThreadPoolExecutor(2) as pool:
            a, b = pool.submit(rename), pool.submit(rename)
            success, duplicate = sorted((a.result(), b.result()))
        self.assertEqual((success[0], duplicate[0]), (200, 409))
        self.assertEqual(
            self.session.request(
                "GET", "/api/outcome", {"tab": "one", "operation": "1"}
            ),
            success,
        )
        saved = _object(_object(json.loads(success[1]))["note"])
        self.assertEqual(saved["id"], "Draft.md")
        self.assertEqual(
            saved["revision"], Store(self.root, False).revision("Draft.md")
        )
        self.save(
            409, id=saved["id"], revision=saved["revision"], edit=5, body="Replay"
        )
        self.assertNotIn("Replay", (self.notes / "Draft.md").read_text())
        self.assertEqual(list(self.notes.iterdir()), [self.notes / "Draft.md"])
        self.call("GET", "/api/outcome", 404, operation="1", tab="other")
        self.call("GET", "/api/outcome", 404, operation="2")
        restarted = Session(self.root, self.selected.append)
        self.assertEqual(
            restarted.request("GET", "/api/outcome", {"tab": "one", "operation": "1"})[
                0
            ],
            404,
        )

    def test_copy_preserves_loaded_metadata_and_reconciles_once(self) -> None:
        self.path.write_text("---\nauthor: Chris\n---\n# External")
        (self.notes / "Draft (conflict).board.json").write_text("{}")
        self.session.refresh()
        first = self.save(409)
        self.assertEqual(first["conflict"], "present")
        self.assertEqual(first, self.call("GET", "/api/outcome", 409, operation=1))
        answer: dict[str, object] = {"operation": 2, "question": 1, "action": "copy"}
        for key, value in (
            ("question", 0),
            ("edit", 5),
            ("body", "Different"),
            ("tab", "two"),
        ):
            with self.subTest(key=key):
                self.save(409, **(answer | {key: value}))
        with self.assertRaises(ValueError):
            self.save(400, **(answer | {"action": "discard"}))
        saved = self.save(200, **answer)
        self.assertEqual(_object(saved["note"])["id"], "Draft (conflict) 2.md")
        copied = (self.notes / "Draft (conflict) 2.md").read_text()
        self.assertIn("author: Jane", copied)
        self.assertIn("# Draft (conflict) 2", copied)
        self.assertIn("Typing", copied)
        self.assertIn("Chris", self.path.read_text())
        self.save(409, **answer)
        self.save(409, **(answer | {"operation": 3}))
        self.assertEqual(saved, self.call("GET", "/api/outcome", operation="2"))
        self.call("GET", "/api/outcome", 404, operation="1")
        self.assertEqual(len(list(self.notes.iterdir())), 3)

    def test_each_answer_rechecks_presence_and_observed_bytes(self) -> None:
        self.path.unlink()
        self.assertEqual(self.save(409)["conflict"], "missing")
        with self.assertRaises(ValueError):
            self.save(400, operation=2, question=1, action="reload")
        self.path.write_text("# Reappeared")
        self.assertEqual(
            self.save(409, operation=2, question=1, action="discard")["conflict"],
            "present",
        )
        self.path.write_bytes(b"\xff")
        self.assertEqual(
            self.save(409, operation=3, question=2, action="reload")["conflict"],
            "present",
        )
        diagnostic = _object(
            self.save(200, operation=4, question=3, action="reload")["note"]
        )
        self.assertTrue(diagnostic["error"])
        self.assertNotIn("body", diagnostic)
        self.assertEqual(self.path.read_bytes(), b"\xff")

    def test_failed_copy_rechecks_and_discard_never_recreates(self) -> None:
        self.path.write_text("# External")
        self.save(409)
        self.path.unlink()
        with patch.object(Store, "copy", side_effect=PermissionError("locked")):
            failed = self.save(409, operation=2, question=1, action="copy")
        self.assertIn("locked", str(failed["error"]))
        self.assertEqual(failed["conflict"], "missing")
        self.assertIsNone(
            self.save(200, operation=3, question=2, action="discard")["note"]
        )
        self.assertEqual(list(self.notes.iterdir()), [])

    def test_read_failure_cannot_authorize_discard(self) -> None:
        with patch.object(Store, "read", side_effect=PermissionError("locked")):
            self.assertNotIn("conflict", self.save(500))
        self.save(409, operation=2, question=1, action="discard")
        self.assertIn("Original", self.path.read_text())

    def test_switch_fences_old_requests_even_on_return(self) -> None:
        original = self.draft["activation"]
        other = self.root.parent / "B"
        self.path.write_text("# External")
        self.save(409)
        for root in (other, self.root):
            status = self.call("GET", "/api/status")
            result = self.call(
                "PUT",
                "/api/settings/vault",
                tab="two",
                activation=status["activation"],
                vault_path=str(root),
            )
            current = _object(result["bootstrap"])["activation"]
            self.assertNotEqual(current, original)
            self.assertEqual(self.session.root, root)
            self.call("GET", "/api/outcome", 404, operation=1)
            self.call("POST", "/api/folders", 409, activation=original, path="late")
            self.assertFalse((root / "notes/late").exists())
            self.save(409, operation=2, question=1, action="copy")
        self.assertEqual(self.selected, [other, self.root])
        current = self.call("GET", "/api/status")["activation"]
        self.assertEqual(self.save(409, activation=current)["conflict"], "present")
        self.assertEqual(self.path.read_text(), "# External")

    def test_failed_switch_keeps_previous_activation(self) -> None:
        def fail(root: Path) -> None:
            raise OSError("config full")

        self.session = Session(self.root, fail)
        before = self.call("GET", "/api/status")
        with self.assertRaisesRegex(OSError, "config full"):
            self.call(
                "PUT",
                "/api/settings/vault",
                activation=before["activation"],
                vault_path=str(self.root.parent / "B"),
            )
        self.assertEqual(self.call("GET", "/api/status"), before)

    def test_bulk_and_single_item_preconditions(self) -> None:
        status = self.call("GET", "/api/status")
        token = status["activation"]
        folder = self.notes / "extra"
        folder.mkdir()
        self.call(
            "DELETE",
            "/api/folders",
            409,
            path="extra",
            activation=token,
            fingerprint=status["fingerprint"],
        )
        self.assertTrue(folder.exists())
        moved = self.call("POST", "/api/notes/trash", 200, **self.draft)
        trashed = _object(moved["trashed"])
        self.call("DELETE", "/api/trash", 409, **self.draft)
        self.assertTrue((self.root / ".trash/A.md").is_file())
        self.call(
            "POST",
            "/api/notes/restore",
            activation=token,
            id=trashed["id"],
            revision=trashed["revision"],
        )
        self.assertTrue(self.path.is_file())

    def test_folder_rename_retains_loaded_revision_and_metadata(self) -> None:
        folder = self.notes / "Old"
        folder.mkdir()
        self.path.rename(folder / "A.md")
        self.session.refresh()
        self.call("GET", "/api/notes", id="Old/A.md")
        self.call(
            "PUT",
            "/api/folders",
            old_path="Old",
            new_path="New",
            activation=self.draft["activation"],
            fingerprint=self.call("GET", "/api/status")["fingerprint"],
        )
        (self.notes / "New/A.md").unlink()
        self.session.refresh()
        self.assertEqual(self.save(409, id="New/A.md")["conflict"], "missing")
        self.save(200, id="New/A.md", action="copy", question=1, operation=2)
        self.assertIn(
            "author: Jane", (self.notes / "New/Draft (conflict).md").read_text()
        )

    def test_no_archive_until_first_successful_build(self) -> None:
        fresh = self.root.parent / "New"
        with patch("folio.session.publish", side_effect=OSError("no space")):
            self.session = Session(fresh, self.selected.append)
            status = self.call("GET", "/api/status")
            self.assertEqual(status["archive_error"], "no space")
            self.assertEqual(_object(status["build_stats"])["pages_total"], 0)
            self.assertFalse((fresh / "html").exists())
        self.session.refresh()
        self.assertTrue((fresh / "html/index.html").is_file())
        self.assertEqual(self.call("GET", "/api/status")["archive_error"], "")

    def test_acknowledgement_names_saved_bytes_even_if_changed_during_build(
        self,
    ) -> None:
        destination = self.notes / "Draft.md"

        def change(store: Store, snap: Snapshot) -> int:
            count = publish(store, snap)
            if "Typing" in destination.read_text():
                destination.write_text("# External")
            return count

        with patch("folio.session.publish", change):
            reply = self.save(200)
        submitted = _object(reply["note"])
        self.assertTrue(reply["changed_since_save"])
        latest = _rows(_object(reply["bootstrap"])["notes"])[0]
        self.assertNotEqual(submitted["revision"], latest["revision"])
        self.assertEqual(latest["title"], "External")
        self.assertIn("Typing", str(submitted["body"]))
        self.assertEqual(
            self.save(409, id="Draft.md", revision=submitted["revision"], operation=2)[
                "conflict"
            ],
            "present",
        )
        self.assertEqual(destination.read_text(), "# External")

    def test_publish_failure_is_not_a_failed_save(self) -> None:
        old = self.root / "html/notes/a/index.html"
        with patch("folio.session.publish", side_effect=OSError("archive full")):
            saved = self.save(200)
            self.assertEqual(saved["archive_error"], "archive full")
            self.assertEqual(_object(saved["note"])["id"], "Draft.md")
            self.assertTrue(old.exists())
        path = self.notes / "Draft.md"
        modified = path.stat()
        self.session.refresh()
        self.assertFalse(old.exists())
        self.assertEqual(self.call("GET", "/api/status")["archive_error"], "")
        self.assertIn("Typing", (self.root / "html/notes/draft/index.html").read_text())
        self.assertEqual(path.stat(), modified)
        self.assertEqual(self.call("GET", "/api/outcome", operation=1), saved)

    def test_external_change_mid_build_never_labels_old_pages_current(self) -> None:
        media = self.root / "assets/x.png"
        self.path.write_text("# First")
        media.write_bytes(b"first")

        def change(store: Store, snap: Snapshot) -> int:
            if media.read_bytes() == b"first":
                media.write_bytes(b"second")
                self.path.write_text("# Second")
            return publish(store, snap)

        with patch("folio.session.publish", change):
            self.session.refresh()
        boot = self.call("GET", "/api/bootstrap")
        self.assertEqual(_rows(boot["notes"])[0]["title"], "Second")
        self.assertEqual(boot["fingerprint"], Store(self.root, False).scan().revision)
        self.assertEqual(boot["archive_error"], "")
        self.assertEqual(
            (self.root / "html/assets/media/x.png").read_bytes(), b"second"
        )
        self.assertIn("Second", (self.root / "html/notes/a/index.html").read_text())
