"""Snapshot outcomes, independent of disk enumeration and display order."""

from dataclasses import replace
import unittest

from folio.boards import Board, parse_board
from folio.documents import Diagnostic, Item
from folio.library import Library
from folio.notes import Note, parse_note, slugify


def _item(path: str, content: Note | Board | Diagnostic) -> Item:
    return Item(path, "digest", content, "2025", "2025", False)


def _winner(items: tuple[Item, ...], target: str) -> str | None:
    """Score every file for a single query, with no indexes or cached winners."""
    target = target.strip()
    if not target:
        return None
    folded = target.lower()
    candidates: list[tuple[int, str, bool, str]] = []
    for item in items:
        board = item.id.endswith(".board.json")
        stem = item.id.removesuffix(".board.json" if board else ".md")
        base = stem.split("/")[-1]
        matches = (
            item.id == target,
            item.id.lower() == folded,
            stem == target,
            stem.lower() == folded,
            item.title.lower() == folded,
            base.lower() == folded
            or slugify(target) in (slugify(base), slugify(item.title)),
        )
        if any(matches):
            candidates.append((matches.index(True), stem, board, item.id))
    return min(candidates)[3] if candidates else None


class LibraryTests(unittest.TestCase):
    def test_index_matches_brute_force_in_both_scan_orders(self) -> None:
        items = (
            _item("Pair.md", parse_note("# Shared")),
            _item("Pair.board.json", parse_board("{}", "Shared")),
            _item("Pair.md.md", parse_note("# Another")),
            _item("PAIR.MD.board.json", parse_board("{}", "Suffix in stem")),
            _item("Map.md", parse_note("# Upper")),
            _item("map.md", parse_note("# Lower")),
            _item("A/Name Tag.md", parse_note("# Map")),
            _item("a/Name-Tag.md", parse_note("# Pair")),
            _item("B/Name_Tag.md", parse_note("# Special: Entry")),
            _item("C/Third.md", parse_note("# NAME_TAG")),
            _item("Z/Letter.md", parse_note("# Mixed")),
            _item("ä/Letter.md", parse_note("# mixed")),
            _item("!.md", parse_note("# Punctuation")),
        )
        targets = {"", "   ", "missing", " Name---tag ", "special_entry", "MaP"}
        for item in items:
            base = item.stem.split("/")[-1]
            for text in (item.id, item.stem, base, item.title, slugify(item.title)):
                targets.update((text, text.lower(), text.upper(), f" {text}\t"))
        for order in (items, tuple(reversed(items))):
            library = Library(order, ())
            for target in sorted(targets):
                with self.subTest(target=target):
                    found = library.resolve(target)
                    self.assertEqual(
                        found.id if found else None, _winner(items, target)
                    )
            self.assertIsNone(library.get("Pair"))
            self.assertIsNone(library.get("MAP.MD"))
            for item in items:
                self.assertIs(library.get(item.id), item)

    def test_backlinks_use_the_same_winner_once_per_source(self) -> None:
        first = _item("A B/First.md", parse_note("# Twin\n[[Twin]]"))
        last = _item("A-B/Last.md", parse_note("---\npinned: true\n---\n# Twin"))
        broken = _item("Bad.board.json", Diagnostic("Bad", "unreadable"))
        note = _item(
            "A.md",
            parse_note(
                "# Zulu\n[[Twin|Bad]] [[Twin]] [[A B/First.md]] [[A]] [[Missing]]"
            ),
        )
        board = _item(
            "Z.board.json",
            parse_board(
                '{"nodes":[{"title":"[[Twin]]","body":"[[Bad.board.json]] [[Bad]]"}]}',
                "alpha",
            ),
        )
        library = Library((last, board, note, broken, first), ())
        self.assertIs(library.resolve(" Twin "), first)
        self.assertIsNone(library.resolve("Missing"))
        self.assertEqual(library.backlinks(first), (board, note))
        self.assertEqual(library.backlinks(last), ())
        self.assertEqual(library.backlinks(note), ())
        self.assertEqual(library.backlinks(broken), (board,))
        self.assertEqual(library.slug(broken), "bad")

    def test_pins_dates_and_filename_ties(self) -> None:
        early = _item("Z.md", parse_note("---\npinned: true\n---\n# First"))
        late = replace(early, id="X.md", updated="2026")
        recent = replace(_item("W.md", parse_note("# Newest")), updated="2027")
        one = _item("A.md", parse_note("# Two"))
        two = _item("B.md", parse_note("# One"))
        library = Library((two, recent, early, one, late), ())
        self.assertEqual(library.items, (late, early, recent, one, two))

    def test_nested_counts_empty_directories_and_tags(self) -> None:
        items = (
            _item("b.md", parse_note("# Root\n#tag #tag")),
            _item("Zoo/B.md", parse_note("# Direct\n#tag/child")),
            _item(
                "Zoo/C/D.board.json",
                parse_board('{"tags":["X","Tag"],"nodes":[{"body":"#x"}]}', "D"),
            ),
            _item("Zoo/C/E.md", Diagnostic("E", "encoding")),
            _item("Zoology/A.md", parse_note("# Letter\n#alpha")),
        )
        library = Library(items, ("Zoo", "Zoo/C", "alpha/empty/leaf"))
        self.assertEqual(
            [
                (f.path, f.name, f.parent, f.depth, f.direct_count, f.count)
                for f in library.folders
            ],
            [
                ("alpha", "alpha", "", 0, 0, 0),
                ("alpha/empty", "empty", "alpha", 1, 0, 0),
                ("alpha/empty/leaf", "leaf", "alpha/empty", 2, 0, 0),
                ("Zoo", "Zoo", "", 0, 1, 3),
                ("Zoo/C", "C", "Zoo", 1, 2, 2),
                ("Zoology", "Zoology", "", 0, 1, 1),
            ],
        )
        self.assertEqual(
            [(t.tag, t.count) for t in library.tags],
            [("tag", 2), ("alpha", 1), ("tag/child", 1), ("x", 1)],
        )

    def test_independent_allocations_include_natural_numbered_names(self) -> None:
        items = (
            _item("A-B.md", parse_note("# Last\n#a_b")),
            _item("A B.md", parse_note("# First\n#a-b #a_b #a-b-2 #a_b/child")),
            _item("A B-2.md", parse_note("# Reserved")),
            _item("A-B/Child.md", parse_note("# Second")),
            _item("A B/Child.md", parse_note("# First child")),
            _item("Pair.md", parse_note("# Note")),
            _item("Pair.board.json", parse_board("{}", "Board")),
        )
        for order in (items, tuple(reversed(items))):
            library = Library(order, ("A_B", "A-B-2"))
            self.assertEqual(
                [library.slug(item) for item in items],
                [
                    "a-b-3",
                    "a-b",
                    "a-b-2",
                    "a-b/child-2",
                    "a-b/child",
                    "pair-2",
                    "pair",
                ],
            )
            self.assertEqual(
                {f.path: f.url_slug for f in library.folders},
                {"A B": "a-b", "A-B": "a-b-2", "A-B-2": "a-b-2-2", "A_B": "a-b-3"},
            )
            self.assertEqual(
                {t.tag: t.url_slug for t in library.tags},
                {
                    "a-b": "a-b",
                    "a-b-2": "a-b-2",
                    "a_b": "a-b-3",
                    "a_b/child": "a-b/child",
                },
            )

    def test_rejects_trash_duplicate_identities_and_foreign_items(self) -> None:
        item = _item("Item.md", parse_note("# Entry"))
        other = replace(item)
        with self.assertRaises(ValueError):
            Library((item, other), ())
        with self.assertRaises(ValueError):
            Library((replace(item, in_trash=True),), ())
        library = Library((item,), ())
        with self.assertRaises(ValueError):
            library.backlinks(other)
        with self.assertRaises(ValueError):
            library.slug(other)
