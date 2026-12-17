"""Reproduce the known deviations against a pristine reference checkout only."""

import os
import sys
import tempfile
from pathlib import Path


def main(root: Path) -> None:
    sys.path.insert(0, str(root))
    from importlib import import_module

    with tempfile.TemporaryDirectory() as folder:
        vault = import_module("folio.vault").Vault(Path(folder), seed_if_empty=False)
        notes = Path(folder, "notes")
        for name, text in {
            "A B/First.md": "# Twin\n\n#a-b",
            "A-B/Last.md": "---\npinned: true\n---\n# Twin\n\n#a_b",
            "Source.md": "# Source\n\n[[Twin]]",
            "Pair.md": "# Markdown",
            "Pair.board.json": '{"title":"Board"}',
            "Broken.board.json": '{"nodes":[',
            "Duplicate.board.json": '{"nodes":[{"title":"Card"}],"nodes":[]}',
            "Tags.md": "# Tags\n\n#topic\n```\nkeep  #topic intact\n```",
        }.items():
            path = notes / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        items = vault.list_notes()
        assert [n.id for n in items if n.backlinks] == ["A B/First"]
        assert sum(n.id == "Pair" for n in items) == 2
        assert vault._resolve_item_path("Pair", notes) == notes / "Pair.md"
        for name in ("Broken", "Duplicate"):
            assert not vault.get_note(name).board_data["nodes"]
        import_module("folio.builder").ArchiveBuilder(vault, root / "vendor").build()
        html = Path(folder, "html")
        assert "notes/a-b/last/" in (html / "notes/source/index.html").read_text()
        for area in ("folders", "tags"):
            assert list((html / area).glob("a-b*/index.html")) == [
                html / area / "a-b/index.html"
            ]
        assert "keep intact" in vault.update_note("Tags", tags=[]).body
        source = notes / "Source.md"
        before = vault.fingerprint()
        stat = source.stat()
        source.write_bytes(source.read_bytes().replace(b"Twin", b"Test"))
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert vault.fingerprint() == before
        (notes / "Overflow.board.json").write_text('{"nodes":[{"x":1e999}]}')
        try:
            vault.list_notes()
        except OverflowError:
            return
        raise AssertionError("Expected legacy coordinate overflow")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
