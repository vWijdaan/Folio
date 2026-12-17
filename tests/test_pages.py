"""Archive output checked as a reader following relative links from each page."""

import json
import posixpath
import re
import unittest

from folio.boards import Board, parse_board
from folio.documents import Diagnostic, Item
from folio.library import Library
from folio.notes import Note, parse_note
from folio.pages import pages


def _item(path: str, content: Note | Board | Diagnostic) -> Item:
    return Item(path, "digest", content, "", "2024-03-01T00:00:00Z", False)


def _cards(page: str) -> list[str]:
    return re.findall(r'class="note-card-title">([^<]+)', page)


class PageTests(unittest.TestCase):
    def test_empty_archive_has_only_views_and_search_bundles(self) -> None:
        result = dict(pages(Library((), ())))
        self.assertEqual(
            set(result),
            {
                "index.html",
                "views/boards/index.html",
                "views/recent/index.html",
                "views/untriaged/index.html",
                "assets/search-index.js",
                "assets/search-index.json",
            },
        )
        self.assertIn("0 notes across 0 folders", result["index.html"])
        self.assertIn("No boards yet.", result["views/boards/index.html"])
        self.assertNotIn('nav-heading">Tags', result["index.html"])
        self.assertIn('src="./assets/search-index.js"', result["index.html"])

    def test_views_compare_pin_order_to_recency_and_untriaged_membership(self) -> None:
        items = tuple(
            Item(
                f"Lab/{day}.md",
                "digest",
                parse_note(f"# Day {day}"),
                "",
                f"2025-01-{day:02}",
                False,
            )
            for day in range(1, 22)
        ) + (
            _item("Inbox/Sub/Draft.md", parse_note("# Draft\n#tag")),
            _item("Root.md", parse_note("---\npinned: true\n---\n# Root")),
            _item("Tagged.md", parse_note("# Tagged\n#tag")),
        )
        result = dict(pages(Library(items, ())))
        self.assertEqual(_cards(result["index.html"])[:3], ["Root", "Day 21", "Day 20"])
        self.assertIn('class="section-label">Pinned', result["index.html"])
        self.assertEqual(
            _cards(result["views/recent/index.html"]),
            [f"Day {day}" for day in range(21, 1, -1)],
        )
        self.assertEqual(
            _cards(result["views/untriaged/index.html"]), ["Root", "Draft"]
        )

    def test_collisions_follow_allocations_at_every_depth(self) -> None:
        items = (
            _item("A B/Child/Name.md", parse_note("# First\n#a-b/child")),
            _item(
                "A-B/Child/Name.md",
                parse_note(
                    "# Second\n#a_b/child [[A B/Child/Name.md|Read]]\n"
                    "![Artwork](../../../assets/chart.svg)\n## With #not-a-tag"
                ),
            ),
        )
        library = Library(items, ("A-B/Empty",))
        files = tuple(pages(library))
        result = dict(files)
        self.assertEqual(len(files), len(result))
        self.assertEqual(result, dict(pages(Library(items[::-1], ("A-B/Empty",)))))
        second = result["notes/a-b/child/name-2/index.html"]
        self.assertIn('href="../../../../folders/a-b-2/index.html">A-B</a>', second)
        self.assertIn(
            'href="../../../../folders/a-b/child-2/index.html">Child</a>', second
        )
        self.assertIn(
            'href="../../../../tags/a-b/child-2/index.html">#a_b/child</a>', second
        )
        self.assertIn(
            'href="../../../../notes/a-b/child/name/index.html" title="First">Read',
            second,
        )
        self.assertIn('src="../../../../assets/media/chart.svg"', second)
        self.assertIn("With #not-a-tag", second)
        self.assertEqual(second.count("<h1"), 1)
        parent = result["folders/a-b-2/index.html"]
        self.assertEqual(_cards(parent), ["Second"])
        self.assertIn(
            'class="subfolder-pill" href="../../folders/a-b/child-2/index.html"', parent
        )
        self.assertIn(
            "No notes in this view yet.", result["folders/a-b/empty/index.html"]
        )
        self.assertEqual(_cards(result["tags/a-b/child-2/index.html"]), ["Second"])
        for path, text in files:
            if path.endswith(".html"):
                for href in re.findall(r'href="([^"]+\.html)"', text):
                    target = posixpath.normpath(
                        posixpath.join(posixpath.dirname(path), href)
                    )
                    self.assertIn(target, result, (path, href))

    def test_board_and_note_share_exact_wiki_destinations_and_backlinks(self) -> None:
        board = parse_board(
            '{"nodes":[{"title":"</script>","body":"[[Map.md]] [[map.md]] '
            '[[Pair]] [[Missing]]","x":19,"y":33}]}',
            "Sketch",
        )
        items = (
            _item("Map.md", parse_note("# North")),
            _item("map.md", parse_note("# South")),
            _item("Pair.md", parse_note("# Text\n[[Pair.board.json|Show]] [[map.md]]")),
            _item("Pair.board.json", board),
        )
        result = dict(pages(Library(items, ())))
        note = result["notes/pair-2/index.html"]
        sketch = result["notes/pair/index.html"]
        self.assertIn('href="../../notes/pair/index.html" title="Sketch">Show', note)
        self.assertIn('href="../../notes/map-2/index.html" title="South"', note)
        self.assertIn('src="../../assets/board.js"', sketch)
        self.assertIn(
            'readOnly:true,showTitleChip:true,assetPrefix:"../../assets/media/"', sketch
        )
        self.assertIn('class="board-backlinks-strip"', sketch)
        self.assertIn(
            'class="backlink-card" href="../../notes/pair-2/index.html"', sketch
        )
        self.assertIn("Referenced By · 2", result["notes/map-2/index.html"])
        self.assertIn("Referenced By · 1", result["notes/map/index.html"])
        data = sketch.split("var data=", 1)[1].split(";var wmap=", 1)[0]
        self.assertNotIn("</script>", data)
        self.assertEqual(parse_board(data, ""), board)
        pairs = sketch.split("new Map(", 1)[1].split(");", 1)[0]
        self.assertEqual(
            dict(json.loads(pairs)),
            {
                "Map.md": "../../notes/map/index.html",
                "map.md": "../../notes/map-2/index.html",
                "Pair": "../../notes/pair-2/index.html",
            },
        )
        self.assertNotIn("toLowerCase", sketch)
        self.assertEqual(_cards(result["views/boards/index.html"]), ["Sketch"])
        self.assertIn('"headings":["</script>"]', result["assets/search-index.json"])
        self.assertIn(
            '"searchText":"</script> [[Map.md]] [[map.md]] [[Pair]] [[Missing]]"',
            result["assets/search-index.json"],
        )

    def test_diagnostics_are_searchable_linked_errors_not_empty_editors(self) -> None:
        for name in ("Bad.md", "Bad.board.json"):
            with self.subTest(name=name):
                items = (
                    _item("Lab/" + name, Diagnostic(name, "Unexpected <token>")),
                    _item("From.md", parse_note("# From\n[[Lab/Bad]]\n## Outline")),
                )
                result = dict(pages(Library(items, ())))
                error = result["notes/lab/bad/index.html"]
                self.assertIn(f'<h1 class="note-title">{name}</h1>', error)
                self.assertIn("Unexpected &lt;token&gt;", error)
                self.assertNotIn("FolioBoard", error)
                self.assertNotIn("min read", error)
                self.assertIn(
                    'class="backlink-card" href="../../../notes/from/index.html"', error
                )
                self.assertIn(
                    'class="wiki-link" href="../../notes/lab/bad/index.html"',
                    result["notes/from/index.html"],
                )
                index = result["assets/search-index.json"]
                self.assertEqual(
                    result["assets/search-index.js"],
                    f"window.__FOLIO_INDEX__ = {index};\n",
                )
                self.assertIn('"headings":["From","Outline"]', index)
                self.assertIn(f'"id":"Lab/{name}"', index)
                self.assertIn(f'"title":"{name}"', index)
                self.assertIn('"relUrl":"notes/lab/bad/index.html"', index)
