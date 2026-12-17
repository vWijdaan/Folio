"""Independent v1 board fixtures for the format boundary and graph summaries."""

import json
import unittest

from folio.boards import Edge, Image, Svg, dump_board, parse_board, starter_board


class BoardFormatTests(unittest.TestCase):
    def test_pinning_preserves_static_drawing_with_external_doctype(self) -> None:
        declaration = '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
        drawing = '<svg><rect width="7"/></svg>'
        raw = json.dumps({"nodes": [{"figure": {"svg": declaration + drawing}}]})
        pinned = parse_board(raw, "Diagram").edit("Diagram", (), True, frozenset())
        reopened = parse_board(dump_board(pinned), "Diagram")
        self.assertEqual(reopened.nodes[0].figure, Svg(drawing))

    def test_partial_edit_resolves_edges_against_existing_cards(self) -> None:
        board = parse_board('{"nodes":[{"id":"a"},{"id":"b"}]}', "Chart")
        linked = board.with_changes('{"edges":[{"from":"a","to":"b"}]}')
        self.assertEqual(linked.edges, (Edge("a", "b", "leads"),))
        self.assertEqual(linked.with_changes('{"nodes":[]}').edges, ())

    def test_static_svg_switch(self) -> None:
        svg = "<svg><switch><text>Hello</text></switch></svg>"
        raw = json.dumps({"nodes": [{"figure": {"svg": svg}}]})
        self.assertEqual(parse_board(raw, "Drawing").nodes[0].figure, Svg(svg))

    def test_empty_file_structure_is_not_a_starter(self) -> None:
        empty = parse_board("{}", "Météo")
        self.assertEqual(empty, parse_board('{"nodes":[],"edges":[]}', "Météo"))
        self.assertEqual(empty.excerpt, "0 cards — Empty spatial board")
        self.assertEqual(
            dump_board(empty),
            '{\n  "version": 1,\n  "title": "Météo",\n  "nodes": [],\n  "edges": []\n}\n',
        )
        starter = starter_board("  Météo ")
        (card,) = starter.nodes
        self.assertEqual((card.id, card.x, card.y), ("premise", 160, 180))
        self.assertEqual(starter.excerpt, "1 card — Core Observation")
        self.assertEqual(parse_board(dump_board(starter), "Other"), starter)

    def test_reject_structural_errors_before_dropping_records(self) -> None:
        for raw in (
            "",
            '{"nodes":[',
            "[]",
            "false",
            "null",
            '{"version":true}',
            '{"version":"1"}',
            '{"version":2}',
            '{"version":null}',
            '{"nodes":null}',
            '{"edges":{}}',
            '{"nodes":[{},false]}',
            '{"edges":[[]]}',
            '{"nodes":[{"title":"First"}],"nodes":[]}',
            r'{"nodes":[{"figure":{"svg":"a","\u0073vg":"b"}}]}',
            '{"ignored":[{"x":0,"x":1}]}',
            r'{"title":"\ud800"}',
            r'{"tags":["\udfff"]}',
            '{"nested":' + "[" * 2000 + "]" * 2000 + "}",
        ):
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                parse_board(raw, "Damaged")

    def test_nonfinite_values_including_coordinate_conversion(self) -> None:
        for raw in (
            '{"nodes":[{"x":1e999}]}',
            '{"other":[{"n":-1e999}]}',
            '{"nodes":[{"x":"1e999"}]}',
            '{"nodes":[{"y":"nan"}]}',
            '{"nodes":[{"x":' + "9" * 400 + "}]}",
            '{"nodes":[{"figure":{"width":Infinity}}]}',
            '{"edges":[{"kind":NaN}]}',
            '{"_trash":{"deleted_at":-Infinity}}',
        ):
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                parse_board(raw, "Broken")

    def test_slug_collisions_aliases_and_first_directed_pair(self) -> None:
        board = parse_board(
            """{
              "version": 1, "title": "  Map  ",
              "nodes": [
                {"id":"A_B","state":" Statement ","x":"12.5","y":-2.6},
                {"id":"a-b-2","state":" Question ","status":"Resolved","spine":false},
                {"id":"A B","state":"mystery","status":"stale","spine":1},
                {"id":"A_B","x":"bad","y":null},
                {}
              ],
              "edges": [
                {"from":"A_B","to":"A B","kind":"Raises"},
                {"from":"A_B","to":"A B","kind":"challenges"},
                {"from":"A B","to":"A_B","kind":"recedes"},
                {"from":"a-b-2","to":"n5","kind":"causes"},
                {"from":"N5","to":"A_B","kind":"resolves"},
                {"from":"A_B","to":"a-b-2","kind":"unrecognized"},
                {"from":"A B","to":"A B"},
                {"from":"A_B","to":"missing"},
                {"from":"missing","to":"n5"}, {}
              ]
            }""",
            "Other",
        )
        self.assertEqual(board.title, "Map")
        self.assertEqual(
            tuple(card.id for card in board.nodes),
            ("a-b", "a-b-2", "a-b-3", "a-b-4", "n5"),
        )
        first, second, third, fourth, last = board.nodes
        self.assertEqual((first.x, first.y), (12, -3))
        self.assertEqual((fourth.x, fourth.y), (1100, 120))
        self.assertEqual((last.title, last.x), ("Untitled Card", 1440))
        self.assertEqual(
            (second.state, second.status, second.spine), ("question", "resolved", False)
        )
        self.assertEqual(
            (third.state, third.status, third.spine), ("statement", None, None)
        )
        self.assertEqual(
            board.edges,
            (
                Edge("a-b", "a-b-3", "leads"),
                Edge("a-b-3", "a-b", "settles"),
                Edge("a-b-2", "n5", "leads"),
                Edge("n5", "a-b", "settles"),
                Edge("a-b", "a-b-2", "leads"),
            ),
        )
        wire = dump_board(board)
        self.assertIn('"from": "a-b"', wire)
        self.assertIn('"to": "a-b-3"', wire)
        self.assertEqual(wire.count('"kind": "settles"'), 2)
        self.assertEqual(wire.count('"kind": "leads"'), 3)
        self.assertEqual(parse_board(wire, "Other"), board)

    def test_static_svg_and_captioned_asset_round_trip(self) -> None:
        svg = (
            '<svg viewBox="0 0 80 40" onload="bad()">'
            "<script>bad()</script><foreignObject>bad</foreignObject>"
            '<circle r="4" onclick="bad()"/><a href="javascript:bad()"/>'
            '<use href="#dot"/></svg>'
        )
        figures = (
            {"svg": svg, "image": "other.png"},
            {"svg": "not SVG", "image": " assets/café.png ", "caption": " Plot "},
            {"image": "assets/b.png"},
            {"image": " JavaScript:bad()"},
            {"image": "data:text/html,not-an-image"},
        )
        raw = json.dumps({"nodes": [{"figure": fig} for fig in figures]})
        board = parse_board(raw, "Maps")
        self.assertEqual(
            tuple(card.figure for card in board.nodes),
            (
                Svg(
                    '<svg viewBox="0 0 80 40"><circle r="4"/><a/><use href="#dot"/></svg>'
                ),
                Image("assets/café.png", "Plot"),
                Image("assets/b.png", ""),
                None,
                None,
            ),
        )
        wire = dump_board(board)
        self.assertEqual(wire.count('"caption"'), 1)
        self.assertEqual(parse_board(wire, "Other"), board)

    def test_card_prose_search_links_and_precise_tag_removal(self) -> None:
        board = parse_board(
            r"""{
              "tags":["#Known","known","Gone"],
              "nodes":[
                {"title":"A #Gone [[One|Alpha]]",
                 "body":"Body  #Gone and #Here. `#Gone [[Skip]]`\n```\nkeep  #Gone intact\n```"},
                {"title":"#Gone","body":"[[One]] #HERE #other","spine":false}
              ]
            }""",
            "Source",
        )
        self.assertEqual(board.tags, ("known", "gone", "here", "other"))
        self.assertEqual(board.wiki_links, (("One", "Alpha"), ("One", "One")))
        self.assertEqual(
            board.search_text,
            "A #Gone [[One|Alpha]] Body  #Gone and #Here. `#Gone [[Skip]]`\n"
            "```\nkeep  #Gone intact\n``` #Gone [[One]] #HERE #other",
        )
        self.assertEqual(board.word_count, 17)
        edited = board.edit(
            " New ", ("Gone", "#Known", "new"), True, frozenset({"gone"})
        )
        self.assertEqual(edited.tags, ("known", "new", "here", "other"))
        self.assertEqual(edited.title, "New")
        self.assertTrue(edited.pinned)
        first, second = edited.nodes
        self.assertEqual(first.title, "A  [[One|Alpha]]")
        self.assertEqual(second.title, "Untitled Card")
        self.assertEqual(
            first.body,
            "Body   and #Here. `#Gone [[Skip]]`\n```\nkeep  #Gone intact\n```",
        )
        self.assertEqual(parse_board(dump_board(edited), "Other"), edited)
        self.assertEqual(board.title, "Source")
        self.assertFalse(board.pinned)

    def test_trash_metadata_lives_only_inside_trash(self) -> None:
        board = starter_board("Map").edit("Map", ("tag",), True, frozenset())
        trash = board.trashed("Lab/Field", "2026-12-17T12:00:00Z")
        wire = dump_board(trash)
        self.assertNotIn('"pinned"', wire)
        self.assertIn(
            '"_trash": {\n    "original_folder": "Lab/Field",\n'
            '    "deleted_at": "2026-12-17T12:00:00Z"\n  }',
            wire,
        )
        reopened = parse_board(wire, "Other")
        self.assertEqual(reopened, trash)
        restored = reopened.restored()
        self.assertFalse(restored.pinned)
        self.assertNotIn('"_trash"', dump_board(restored))
        self.assertEqual(restored, board.edit("Map", ("tag",), False, frozenset()))


class SpineTests(unittest.TestCase):
    def test_settlement_and_critique_precedence(self) -> None:
        # Q resolves; Alt recedes. C recedes with Alt but is still open, as is U.
        # Neither a resolved question, an explicit status nor C retires a critic.
        board = parse_board(
            """{
              "nodes":[
                {"id":"q","title":"Q","state":"question","status":"receded"},
                {"id":"alt","title":"Alt","state":"decision","status":"resolved"},
                {"id":"c","title":"C","state":"question"},
                {"id":"done","title":"Done","state":"question","status":"resolved"},
                {"id":"mixed","title":"Mixed"},
                {"id":"retired","title":"Retired","status":"receded"},
                {"id":"critic","title":"Critic"},
                {"id":"manual","title":"Manual","status":"receded","spine":true},
                {"id":"d","title":"D","state":"decision","spine":false},
                {"id":"u","title":"U","state":"question","spine":false},
                {"id":"leaf","title":"Leaf"}
              ],
              "edges":[
                {"from":"c","to":"alt","kind":"challenges"},
                {"from":"done","to":"alt","kind":"challenges"},
                {"from":"mixed","to":"alt","kind":"challenges"},
                {"from":"mixed","to":"q","kind":"challenges"},
                {"from":"critic","to":"retired","kind":"challenges"},
                {"from":"leaf","to":"c","kind":"challenges"},
                {"from":"d","to":"q","kind":"settles"},
                {"from":"d","to":"alt","kind":"settles"}
              ]
            }""",
            "Map",
        )
        self.assertEqual(
            board.excerpt,
            "11 cards · 2 decisions · 2 open — Mixed → Critic → Manual → Leaf",
        )
        wire = dump_board(board)
        self.assertEqual(wire.count('"status"'), 5)
        self.assertEqual(wire.count('"spine"'), 3)
        self.assertEqual(parse_board(wire, "Other"), board)

    def test_spine_override_and_truncated_titles(self) -> None:
        board = parse_board(
            """{
              "nodes":[
                {"id":"a","title":"A"},
                {"id":"b","title":"B","spine":true},
                {"id":"c","title":"C","state":"question"},
                {"id":"d","title":"D","state":"decision"},
                {"id":"e","title":"E"},
                {"id":"f","title":"F"}
              ],
              "edges":[
                {"from":"d","to":"a","kind":"settles"},
                {"from":"b","to":"a","kind":"challenges"},
                {"from":"c","to":"a","kind":"leads"}
              ]
            }""",
            "Five members",
        )
        self.assertEqual(
            board.excerpt, "6 cards · 1 decision · 1 open — B → C → D → E …"
        )

    def test_no_members_uses_first_body_not_all_cards(self) -> None:
        hidden = parse_board(
            '{"nodes":[{"title":"A","body":"Fallback","status":"resolved"},'
            '{"title":"B","spine":false}]}',
            "Hidden",
        )
        self.assertEqual(hidden.excerpt, "2 cards — Fallback")
        long_title = json.dumps({"nodes": [{"title": "x" * 200}]})
        self.assertEqual(
            parse_board(long_title, "Long").excerpt, "1 card — " + "x" * 150 + "…"
        )
