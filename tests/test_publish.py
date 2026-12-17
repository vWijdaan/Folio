from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from folio.publish import Snapshot, publish
from folio.storage import Store


def _tree(path: Path) -> dict[Path, bytes]:
    return {p.relative_to(path): p.read_bytes() for p in path.rglob("*") if p.is_file()}


class Publishing(unittest.TestCase):
    def test_file_links_cleanup_and_fresh_build_equivalence(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root, False)
            path = store.save_asset("chart.svg", b"<svg/>")
            item = store.create_note("Chart", "sub", f"[Chart](../{path})")
            old = Snapshot(store.scan())
            live = root / "html"
            self.assertEqual(publish(store, old), 14)
            self.assertIn(
                f'href="../../../assets/media/{Path(path).name}"',
                (live / "notes/sub/chart/index.html").read_text(),
            )
            previous = _tree(live)
            store.trash(item)
            with self.assertRaises(OSError):
                publish(store, old)
            self.assertEqual(previous, _tree(live))
            current = Snapshot(store.scan())
            publish(store, current)
            rebuilt = _tree(live)
            self.assertNotIn(Path("notes/sub/chart/index.html"), rebuilt)
            live.rename(root / "comparison")
            publish(store, current)
            self.assertEqual(rebuilt, _tree(live))

    def test_interrupted_promotion_and_recovery(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root, False)
            live = root / "html"
            publish(store, Snapshot(store.scan()))
            old = _tree(live)
            store.create_note("New")
            changed = Snapshot(store.scan())
            rename = Path.rename

            def interrupt(source: Path, target: Path) -> Path:
                if source.parent.name.startswith(".folio-build-"):
                    raise OSError("interrupted")
                return rename(source, target)

            with (
                patch.object(Path, "rename", interrupt),
                self.assertRaisesRegex(OSError, "interrupted"),
            ):
                publish(store, changed)
            self.assertEqual(_tree(live), old)
            with (
                patch.object(shutil, "rmtree", side_effect=PermissionError("locked")),
                self.assertRaises(PermissionError),
            ):
                publish(store, changed)
            self.assertTrue((root / ".folio-previous/.folio-backup").exists())
            publish(store, changed)
            self.assertFalse((root / ".folio-previous").exists())
            self.assertTrue((live / "notes/new/index.html").is_file())

    def test_missing_dependency_keeps_previous_output(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root, False)
            snapshot = Snapshot(store.scan())
            publish(store, snapshot)
            previous = _tree(root / "html")
            copy = shutil.copyfile

            def missing(source: Path, dest: Path) -> Path:
                if source.name == "katex.min.js":
                    raise FileNotFoundError(source)
                return copy(source, dest)

            with (
                patch.object(shutil, "copyfile", missing),
                self.assertRaises(FileNotFoundError),
            ):
                publish(store, snapshot)
            self.assertEqual(previous, _tree(root / "html"))
