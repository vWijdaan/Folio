"""Physical vault outcomes on disposable directories, including interrupted writes."""

from collections.abc import Mapping, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from fcntl import LOCK_EX, LOCK_NB, flock
from hashlib import sha256
from itertools import product
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import assert_type, override
import unittest
from unittest.mock import patch

from folio.boards import Board
from folio.documents import BOARD_SUFFIX, Diagnostic, Item
from folio.storage import Conflict, Store


def _saved(result: Item | Conflict) -> Item:
    if isinstance(result, Conflict):
        raise AssertionError(f"Unexpected conflict: {result}")
    return result


def _rewrite(path: Path, data: bytes) -> None:
    info = path.stat()
    assert len(data) == info.st_size
    path.write_bytes(data)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))


class Storage(unittest.TestCase):
    @override
    def setUp(self) -> None:
        fixture = TemporaryDirectory(dir=".")
        self.addCleanup(fixture.cleanup)
        self.base = Path(fixture.name).resolve()
        self.root = self.base / "vault"
        self.store = Store(self.root, False)
        self.notes = self.root / "notes"
        self.trash = self.root / ".trash"

    def test_seed_only_when_notes_absent(self) -> None:
        self.assertEqual(Store(self.root, True).scan().items, ())
        self.notes.rmdir()
        seeded = Store(self.root, True).scan()
        self.assertEqual(seeded.folders, ("inbox", "mathematics"))
        welcome, fourier = seeded.items
        self.assertTrue(welcome.pinned)
        self.assertEqual(welcome.created, fourier.updated)
        self.assertIn((fourier.title, fourier.title), welcome.wiki_links)
        self.assertEqual(Store(self.root, True).scan(), seeded)

    def test_manifest_includes_all_sources_and_excludes_archive(self) -> None:
        item = self.store.create_note("A")
        note = self.notes / item.id
        scan = self.store.scan()
        self.assertEqual(scan, self.store.scan())
        (self.root / "html").mkdir()
        (self.root / "html/index.html").write_bytes(b"generated")
        self.assertEqual(scan.revision, self.store.scan().revision)
        for path in (
            self.notes / "empty",
            self.root / "assets/pictures",
            self.trash / "empty",
        ):
            before = self.store.scan().revision
            path.mkdir()
            self.assertNotEqual(before, self.store.scan().revision)
        self.assertEqual(self.store.scan().folders, ("empty",))
        media = self.root / "assets/pictures/p.png"
        for path in (media, self.trash / "deleted.md", self.notes / "other.bin"):
            path.write_bytes(b"old")
            previous = self.store.scan()
            _rewrite(path, b"new")
            self.assertNotEqual(previous.revision, self.store.scan().revision)
        baseline = self.store.scan()
        assert_type(baseline.assets, Mapping[str, bytes])
        self.assertNotIsInstance(baseline.assets, MutableMapping)
        media.rename(media.with_name("photo.png"))
        self.assertEqual(baseline.assets, {"pictures/p.png": b"new"})
        self.assertNotEqual(baseline.revision, self.store.scan().revision)
        os.utime(note, (0, 0))
        current = self.store.scan()
        self.assertEqual(current.items[0].updated, "1970-01-01T00:00:00Z")
        self.assertEqual(current.items[0].revision, item.revision)
        self.assertEqual(_saved(self.store.save(item, body="fresh")).title, "A")

    def test_diagnostics_stay_read_only_until_repaired(self) -> None:
        neighbor = self.store.create_note("Good")
        for path, data in (
            (self.notes / "bad.md", b"\xff"),
            (self.notes / "bad.board.json", b'{"nodes":['),
            (self.trash / "overflow.board.json", b'{"nodes":[{"x":1e999}]}'),
        ):
            path.write_bytes(data)
            scan = self.store.scan()
            self.assertIn(neighbor, scan.items)
            bad = next(item for item in scan.items + scan.trash if item.id == path.name)
            self.assertIsInstance(bad.content, Diagnostic)
            self.assertEqual(bad.title, path.name)
            self.assertEqual(bad.revision, sha256(data).hexdigest())
            with self.assertRaisesRegex(ValueError, path.name):
                if bad.in_trash:
                    self.store.restore(bad)
                else:
                    self.store.save(bad, body="")
            self.assertEqual(path.read_bytes(), data)
        (self.notes / "bad.md").write_bytes(b"# Fixed")
        recovered = self.store.read("bad.md")
        assert recovered is not None
        self.assertEqual(recovered.title, "Fixed")

    def test_io_failure_is_not_a_missing_original(self) -> None:
        item = self.store.create_note("Read")
        with patch("folio.storage._read", side_effect=PermissionError("locked")):
            failed = self.store.scan().items[0]
            self.assertEqual(failed.content, Diagnostic("Read.md", "locked"))
            self.assertEqual(failed.revision, "")
            with self.assertRaises(PermissionError):
                self.store.save(item, body="draft")
            with self.assertRaises(PermissionError):
                self.store.revision(item.id)
            with self.assertRaises(PermissionError):
                self.store.copy(item, None)
        self.assertEqual(self.store.scan().items, (item,))

    def test_edit_and_move_legacy_file_preserve_metadata_and_only_strip_tokens(
        self,
    ) -> None:
        path = self.notes / "Legacy.md"
        source = (
            b"---\ntitle: Old\ncreated: yesterday\nupdated: today\n"
            b"author: Sue\ntags: [first]\npinned: true\n---\n\n"
            b"# Heading\n\n#topic  and `#topic`  #keep\n"
        )
        path.write_bytes(source)
        item = self.store.scan().items[0]
        self.assertEqual((item.created, item.updated), ("yesterday", "today"))
        self.assertEqual(path.read_bytes(), source)
        result = _saved(
            self.store.save(
                item,
                title="TCP/IP",
                folder="Lab/Sub",
                tags=("keep", "lab"),
                pinned=False,
            )
        )
        self.assertFalse(path.exists())
        self.assertEqual(result.id, "Lab/Sub/TCP-IP.md")
        self.assertEqual(result.tags, ("lab", "keep"))
        self.assertFalse(result.pinned)
        self.assertEqual(
            (self.notes / result.id).read_bytes(),
            b"---\ntags: [lab]\nauthor: Sue\n---\n\n# TCP/IP\n\n  and `#topic`  #keep\n",
        )
        self.assertEqual(Store(self.root, False).read(result.id), result)

    def test_raw_board_never_round_trips_through_a_lossy_object(self) -> None:
        started = self.store.create_board()
        assert isinstance(started.content, Board)
        self.assertEqual(len(started.content.nodes), 1)
        board = self.store.create_board("Empty", body="{}")
        assert isinstance(board.content, Board)
        self.assertFalse(board.content.nodes)
        before = self.store.scan()
        invalid = '{"nodes":[{}],"nodes":[]}'
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.store.save(board, title="Changed", body=invalid)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.store.create_board("Bad", "new", invalid)
        self.assertEqual(self.store.scan(), before)
        saved = _saved(
            self.store.save(
                board,
                body='{"nodes":[{"title":"A #tag","body":"B #tag"}]}',
                pinned=True,
            )
        )
        self.assertEqual(saved.tags, ("tag",))
        result = _saved(self.store.save(saved, tags=("fresh",)))
        assert isinstance(result.content, Board)
        self.assertEqual(result.tags, ("fresh",))
        self.assertEqual(result.content.search_text, "A B")
        self.assertTrue(result.pinned)

    def test_partial_board_keeps_omitted_data_but_honors_explicit_empty_arrays(
        self,
    ) -> None:
        original = self.store.create_board("Before", tags=("lab",), pinned=True)
        updated = _saved(self.store.save(original, body='{"title":"After"}'))
        self.assertEqual(updated.id, "After.board.json")
        assert isinstance(original.content, Board) and isinstance(
            updated.content, Board
        )
        self.assertEqual(updated.content, replace(original.content, title="After"))
        emptied = _saved(
            self.store.save(
                updated, title="Control", body='{"title":"Other","nodes":[]}'
            )
        )
        self.assertEqual(emptied.id, "Control.board.json")
        assert isinstance(emptied.content, Board)
        self.assertFalse(emptied.content.nodes)
        explicit = _saved(self.store.save(emptied, body='{"tags":[],"pinned":false}'))
        self.assertFalse(explicit.pinned or explicit.tags)

    def test_same_size_same_time_and_disappearance_have_distinct_outcomes(self) -> None:
        item = self.store.create_note("Draft", "Lab")
        path = self.notes / item.id
        previous = self.store.scan()
        _rewrite(path, b"# Other\n")
        self.assertNotEqual(previous.revision, self.store.scan().revision)
        current = self.store.read(item.id)
        assert current is not None
        self.assertNotEqual(current.revision, item.revision)
        self.assertEqual(self.store.save(item, folder="new"), Conflict(current))
        self.assertFalse((self.notes / "new").exists())
        self.assertEqual(path.read_bytes(), b"# Other\n")
        path.unlink()
        path.parent.rmdir()
        self.assertEqual(self.store.save(item), Conflict(None))
        self.assertEqual(self.store.copy(item, current.revision), Conflict(None))
        self.assertIsNone(self.store.revision(item.id))
        self.store.create_board("Draft (conflict)")
        self.store.create_note("Draft (conflict) 2")
        copy = _saved(self.store.copy(item, None, body="# Draft\n\nLocal draft"))
        self.assertEqual(copy.id, "Draft (conflict) 3.md")
        self.assertEqual(
            (self.notes / copy.id).read_text(), "# Draft (conflict) 3\n\nLocal draft\n"
        )
        self.assertFalse(path.parent.exists())

    def test_changed_to_diagnostic_can_copy_but_not_overwrite(self) -> None:
        item = self.store.create_board("Draft", "Lab")
        path = self.notes / item.id
        path.write_bytes(b"{")
        conflict = self.store.save(item, body="{}")
        assert isinstance(conflict, Conflict) and conflict.current is not None
        self.assertIsInstance(conflict.current.content, Diagnostic)
        observed = conflict.current.revision
        with self.assertRaises(ValueError):
            self.store.copy(item, observed, body='{"title":"a","title":"b"}')
        copy = _saved(self.store.copy(item, observed, title="A/B", body='{"nodes":[]}'))
        self.assertEqual(copy.id, "Lab/A-B (conflict).board.json")
        self.assertEqual(copy.title, "A/B (conflict)")
        assert isinstance(copy.content, Board)
        self.assertEqual(copy.content.nodes, ())
        self.assertEqual(path.read_bytes(), b"{")

    def test_create_chooses_first_unoccupied_stem_across_both_suffixes(self) -> None:
        stems = ("A", "A 2", "A 3")
        for index, occupied in enumerate(product(("", ".md", BOARD_SUFFIX), repeat=3)):
            name = str(index)
            folder = self.notes / self.store.create_folder(name)
            for stem, suffix in zip(stems, occupied, strict=True):
                if suffix:
                    (folder / (stem + suffix)).write_bytes(b"{}")
            free = next(
                (stem for stem, suffix in zip(stems, occupied) if not suffix), "A 4"
            )
            item = self.store.create_note("A", name)
            self.assertEqual(item.id, f"{name}/{free}.md")
            self.assertEqual(item.title, "A")

    def test_exact_identity_and_trash_numbers_then_restore_into_occupied_folder(
        self,
    ) -> None:
        parent = self.notes / self.store.create_folder("Exact")
        for filename, data in (
            ("Map.md", b"# Map"),
            ("map.md", b"# map"),
            ("Map.board.json", b"{}"),
        ):
            (parent / filename).write_bytes(data)
        board = self.store.read("Exact/Map.board.json")
        assert board is not None
        board = _saved(self.store.save(board, pinned=True))
        note = self.store.read("Exact/Map.md")
        assert note is not None
        self.assertFalse(note.pinned)
        deleted = _saved(self.store.trash(note))
        other = _saved(self.store.trash(board))
        self.assertEqual((deleted.id, other.id), ("Map.md", "Map-2.board.json"))
        self.assertEqual(other.original_folder, "Exact")
        self.assertTrue(other.deleted_at)
        self.assertFalse(other.pinned)
        self.assertEqual((parent / "map.md").read_bytes(), b"# map")
        self.store.create_note("Map", "Exact")
        restored = _saved(self.store.restore(other))
        self.assertEqual(restored.id, "Exact/Map 2.board.json")
        self.assertFalse(restored.pinned or restored.deleted_at)
        self.assertEqual(_saved(self.store.restore(deleted)).id, "Exact/Map 3.md")
        self.assertEqual(self.store.scan().trash, ())

    def test_folder_rename_delete_and_recreate_on_restore(self) -> None:
        self.store.create_note("A", "Old")
        self.store.create_board("B", "Old/deep")
        self.store.create_folder("Old/empty")
        self.store.create_folder("Taken")
        for target, error in (
            ("Old/nested/new", ValueError),
            ("Taken", FileExistsError),
        ):
            with self.assertRaises(error):
                self.store.rename_folder("Old", target)
        self.assertFalse((self.notes / "Old/nested").exists())
        self.assertEqual(self.store.rename_folder("Old", "New/Name?"), "New/Name")
        self.assertEqual(self.store.delete_folder("New/Name"), 2)
        self.assertFalse((self.notes / "New/Name").exists())
        trashed = self.store.scan().trash
        self.assertEqual(
            {item.original_folder for item in trashed}, {"New/Name", "New/Name/deep"}
        )
        restored = _saved(self.store.restore(trashed[0]))
        self.assertEqual(restored.folder, trashed[0].original_folder)
        self.assertEqual(self.store.empty_trash(), 1)
        self.assertFalse(self.store.scan().trash)

    def test_preflight_refuses_entire_affected_set_before_mutating_any_file(
        self,
    ) -> None:
        self.store.create_note("First", "Group")
        _saved(self.store.trash(self.store.create_board("First")))
        for directory in (self.notes / "Group", self.trash):
            for name in ("zz.txt", "zz.board.json", ".hidden"):
                path = directory / name
                path.write_bytes(b"{")
                before = self.store.scan()
                with self.assertRaisesRegex(ValueError, name):
                    if directory == self.trash:
                        self.store.empty_trash()
                    else:
                        self.store.delete_folder("Group")
                self.assertEqual(before, self.store.scan())
                path.unlink()

    def test_late_arrival_is_not_recursively_removed(self) -> None:
        self.store.create_note("First", "Group")
        late = self.notes / "Group/Last.md"
        link = os.link

        def arrive(source: Path, destination: Path) -> None:
            link(source, destination)
            late.write_bytes(b"Not reviewed")

        with patch("folio.storage.os.link", arrive), self.assertRaises(OSError):
            self.store.delete_folder("Group")
        self.assertEqual(late.read_bytes(), b"Not reviewed")
        self.assertEqual(self.store.scan().trash[0].id, "First.md")

    def test_no_clobber_or_source_loss_on_install_failure(self) -> None:
        item = self.store.create_note("Old")
        with patch("folio.storage.os.replace", side_effect=OSError("full")):
            with self.assertRaisesRegex(OSError, "full"):
                self.store.save(item, body="new")
        self.assertEqual(self.store.read(item.id), item)
        link = os.link

        def occupy(source: Path, destination: Path) -> None:
            destination.write_bytes(b"Owned elsewhere")
            link(source, destination)

        with patch("folio.storage.os.link", occupy), self.assertRaises(FileExistsError):
            self.store.save(item, title="New")
        self.assertEqual((self.notes / "New.md").read_bytes(), b"Owned elsewhere")
        self.assertEqual(self.store.read(item.id), item)
        self.assertEqual(
            sorted(p.name for p in self.notes.iterdir()), ["New.md", "Old.md"]
        )

    def test_recheck_after_staging_and_before_retiring_source(self) -> None:
        item = self.store.create_note("Original")
        source = self.notes / item.id

        def change_before_install(path: Path) -> tuple[bytes, os.stat_result]:
            data, info = path.read_bytes(), path.stat()
            source.write_bytes(b"External")
            return data, info

        with patch("folio.storage._read", change_before_install):
            self.assertIsInstance(self.store.save(item, body="draft"), Conflict)
        self.assertEqual(source.read_bytes(), b"External")
        latest = self.store.read(item.id)
        assert latest is not None
        link = os.link

        def change_after_install(staged: Path, target: Path) -> None:
            link(staged, target)
            source.write_bytes(b"Another change")

        with (
            patch("folio.storage.os.link", change_after_install),
            self.assertRaises(OSError),
        ):
            self.store.save(latest, title="Moved")
        self.assertEqual(source.read_bytes(), b"Another change")
        self.assertEqual(
            (self.notes / "Moved.md").read_bytes(), b"# Moved\n\nExternal\n"
        )

    def test_file_operations_are_serialized(self) -> None:
        item = self.store.create_note("One")
        other = Store(self.root, False)
        install = os.replace

        def check_lock(source: Path, target: Path) -> None:
            fd = os.open(self.root, os.O_DIRECTORY)
            try:
                with self.assertRaises(BlockingIOError):
                    flock(fd, LOCK_EX | LOCK_NB)
            finally:
                os.close(fd)
            install(source, target)

        def save(store: Store, text: str) -> Item | Conflict:
            return store.save(item, body=text)

        with (
            patch("folio.storage.os.replace", check_lock),
            ThreadPoolExecutor(2) as pool,
        ):
            results = tuple(pool.map(save, (self.store, other), ("first", "second")))
        winner = self.store.read(item.id)
        self.assertCountEqual(results, (winner, Conflict(winner)))

    def test_invalid_paths_and_symlinks_never_redirect_operations(self) -> None:
        item = self.store.create_note("Safe")
        for name in (
            "../escape",
            "bad/../path",
            "/root",
            "a//b",
            "a/.",
            ".hidden",
            "x\\y",
        ):
            with self.assertRaises(ValueError):
                self.store.create_folder(name)
            with self.assertRaises(ValueError):
                self.store.save(item, folder=name)
        with self.assertRaises(ValueError):
            self.store.read("Safe")
        with self.assertRaises(ValueError):
            self.store.save(replace(item, revision=""))
        external = self.base / "external"
        external.mkdir()
        (external / "Other.md").write_bytes(b"Private")
        (self.notes / "link").symlink_to(external, target_is_directory=True)
        (self.notes / "Other.md").symlink_to(external / "Other.md")
        with self.assertRaises(ValueError):
            self.store.read("Other.md")
        with self.assertRaises(ValueError):
            self.store.save(item, folder="link")
        with self.assertRaises(ValueError):
            self.store.delete_folder("link")
        self.assertNotIn("link", self.store.scan().folders)
        self.assertEqual(tuple(external.iterdir()), (external / "Other.md",))
        self.assertEqual((external / "Other.md").read_bytes(), b"Private")
        self.assertEqual(self.store.read(item.id), item)
        (self.trash / "Bad.md").write_text(
            "---\noriginal_folder: ../../external\n---\n"
        )
        bad = self.store.scan().trash[0]
        with self.assertRaises(ValueError):
            self.store.restore(bad)
        self.assertEqual(self.store.read(bad.id, True), bad)

    def test_assets_use_digest_and_never_overwrite_other_data(self) -> None:
        name = self.store.save_asset("Diagram Here.JPEG", b"abc")
        self.assertEqual(name, "assets/diagram-here-ba7816bf8f.jpeg")
        self.assertEqual(self.store.save_asset("Diagram Here.jpeg", b"abc"), name)
        (self.root / name).write_bytes(b"other")
        with self.assertRaises(FileExistsError):
            self.store.save_asset("Diagram Here.jpeg", b"abc")
        self.assertEqual((self.root / name).read_bytes(), b"other")
        self.assertTrue(self.store.save_asset("photo.txt", b"def").endswith(".png"))
