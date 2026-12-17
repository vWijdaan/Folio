"""File and rendered outcomes for the shared Markdown dialect."""

from collections.abc import Mapping, MutableMapping
from dataclasses import FrozenInstanceError
from typing import assert_type
import unittest


from folio.notes import (
    Heading,
    MetaValue,
    Note,
    dump_frontmatter,
    extract_inline_tags,
    extract_wiki_links,
    parse_note,
    render_markdown,
    slugify,
    strip_tags,
    write_note,
)


class NoteFiles(unittest.TestCase):
    def test_hash_title_and_deep_quote(self) -> None:
        note = parse_note("# C#\n" + ">" * 1200 + " [[deep]]")
        self.assertEqual(note.title, "C#")
        self.assertEqual(note.wiki_links, (("deep", "deep"),))
        self.assertIn("deep", render_markdown(note.body))

    def test_token_boundaries(self) -> None:
        self.assertEqual(strip_tags("Visit #café", frozenset({"caf"})), "Visit #café")
        raw = "---\ntags: [O'Brien, D'Angelo]\n---\n# Example"
        self.assertEqual(parse_note(raw).tags, ("o'brien", "d'angelo"))
        html = render_markdown("[See $x[0]$](manual.html)")
        self.assertIn('href="manual.html"', html)
        self.assertIn('data-latex="x[0]"', html)

    def test_legacy_metadata_and_edit_round_trip(self) -> None:
        raw = """---
title: Legacy Name
created: 2020-01-01
updated: 2020-12-31
tags:
  - Science
  - math
  - science
pinned: true
authors: ["A, B", 'O''Brien']
draft: false
---

# Earlier

Try $x$ with [[Lab/Old.md|Old label]] and #Math #New.
"""
        note = parse_note(raw, "Filename")
        self.assertEqual(note.title, "Legacy Name")
        self.assertTrue(note.pinned)
        self.assertEqual(note.tags, ("science", "math", "new"))
        self.assertEqual(note.wiki_links, (("Lab/Old.md", "Old label"),))
        self.assertTrue(note.body.startswith("\n# Earlier\n"))
        self.assertEqual(note.meta["authors"], ("A, B", "O'Brien"))
        self.assertEqual(parse_note(dump_frontmatter(note.meta, note.body)), note)
        saved = write_note(
            note.meta, " New Name ", note.body, note.tags, False, frozenset({"new"})
        )
        self.assertEqual(
            saved,
            """---
tags: [science]
authors: ["A, B", "O'Brien"]
draft: false
---

# New Name

Try $x$ with [[Lab/Old.md|Old label]] and #Math .
""",
        )
        reopened = parse_note(saved)
        self.assertEqual(reopened.title, "New Name")
        self.assertFalse(reopened.pinned)
        self.assertEqual(reopened.tags, ("science", "math"))
        self.assertEqual(
            write_note(
                reopened.meta,
                reopened.title,
                reopened.body,
                reopened.tags,
                False,
                frozenset(),
            ),
            saved,
        )

    def test_clean_title_and_minimal_pin(self) -> None:
        new = write_note({}, "  ", "", (), False, frozenset())
        self.assertEqual(new, "# Untitled\n")
        body = "Opening\n# Section\n\nIndented  \n"
        clean = write_note({}, r"Lab \1", body, (), True, frozenset())
        self.assertEqual(clean, "---\npinned: true\n---\n\n# Lab \\1\n\n" + body)
        note = parse_note(clean)
        self.assertEqual(
            write_note(note.meta, "Changed", note.body, (), False, frozenset()),
            "# Changed\n\n" + body,
        )
        self.assertEqual(parse_note("plain", "Filename").title, "Filename")
        self.assertEqual(
            parse_note("plain\n# First ##\n# Second", "File").title, "First"
        )
        self.assertEqual(parse_note("---\ntags: Solo\n---\n# Start").tags, ("solo",))

    def test_trash_metadata_and_quoted_strings(self) -> None:
        meta: dict[str, MetaValue] = {
            "deleted_at": "2026-04-05T12:34:56Z",
            "original_folder": "A/B",
            "pinned": False,
            "extra": ('a "quote"', " true ", "no", "a,b", "left\nright", r"\new"),
            "description": r"\name: #topic",
        }
        raw = dump_frontmatter(meta, "text")
        self.assertTrue(
            raw.startswith(
                '---\noriginal_folder: A/B\ndeleted_at: "2026-04-05T12:34:56Z"\n'
            )
        )
        self.assertNotIn("pinned:", raw)
        del meta["pinned"]
        self.assertEqual(parse_note(raw).meta, meta)
        self.assertEqual(parse_note("---\nnot closed\n").body, "---\nnot closed\n")

    def test_read_only_snapshot(self) -> None:
        meta: dict[str, MetaValue] = {"tags": ("one",)}
        note = Note(meta, "# Title", "Title")
        meta["tags"] = ("two",)
        assert_type(note.meta, Mapping[str, MetaValue])
        assert_type(note.headings, tuple[Heading, ...])
        self.assertEqual(note.tags, ("one",))
        self.assertNotIsInstance(note.meta, MutableMapping)
        with self.assertRaises(FrozenInstanceError):
            setattr(note, "body", "")

    def test_title_outline_excerpt_and_count(self) -> None:
        source = """```
# Ignore
```
# Notes

$$
# Ignore
$$
## Part
- [x] Read **this** [[Target|alias]] and $x$.
## Part
##### Hidden
"""
        note = parse_note(source)
        self.assertEqual(note.title, "Notes")
        self.assertEqual(
            note.headings,
            (
                Heading(1, "Notes", "notes"),
                Heading(2, "Part", "part"),
                Heading(2, "Part", "part-1"),
            ),
        )
        self.assertEqual(note.excerpt, "Part Read this alias and x. Part Hidden")
        self.assertEqual(parse_note("# Δ\n\none-two 3.5 [[Lab|page]]").word_count, 7)
        self.assertEqual(parse_note("x" * 161).excerpt, "x" * 159 + "…")
        self.assertEqual(slugify("  MÉMO_Δ -- text! "), "mémo-δ-text")
        self.assertEqual(slugify("///"), "untitled")


class SharedText(unittest.TestCase):
    def test_chip_edits_only_extracted_spans(self) -> None:
        untouched = (
            "## Heading #topic\r\n"
            "```python\r\nkeep  #topic intact\r\n```\r\n"
            "> ```\r\n> nested #topic\r\n> ```\r\n"
            "literal `#topic` and $x #topic$ and $$ x #topic $$\r\n"
            "$$\r\n#topic\r\n$$\r\n"
            "https://example.org/#topic [see `x #topic`](asset #topic)\r\n"
            "prefix#topic #topic/sub #topics\r\n"
        )
        text = "#Topic/  #Keep\t#topic,  here  \r\n" + untouched + "after #TOPIC!"
        self.assertEqual(
            extract_inline_tags(text), ("topic", "keep", "topic/sub", "topics")
        )
        self.assertEqual(
            strip_tags(text, frozenset({"topic"})),
            "  #Keep\t,  here  \r\n" + untouched + "after !",
        )

    def test_label_and_unclosed_fence(self) -> None:
        text = "[#a label](#a) #b\n  ```md\n#b [[literal]]\n"
        self.assertEqual(extract_inline_tags(text), ("a", "b"))
        self.assertEqual(
            strip_tags(text, frozenset({"a", "b"})),
            "[ label](#a) \n  ```md\n#b [[literal]]\n",
        )
        self.assertEqual(extract_wiki_links(text), ())

    def test_links_follow_the_rendered_prose(self) -> None:
        text = (
            "[[ Path/Name.board.json | Alias ]] [[Plain]] [[Plain]]\n"
            "`[[code]]` $x [[math]]$ \n$$\n[[display]]\n$$\n"
            "```text\n[[fenced]]\n```"
        )
        self.assertEqual(
            extract_wiki_links(text),
            (("Path/Name.board.json", "Alias"), ("Plain", "Plain"), ("Plain", "Plain")),
        )


class RenderedNotes(unittest.TestCase):
    def test_archive_uses_allocated_links_and_escapes_text(self) -> None:
        def resolve(target: str) -> tuple[str | None, str, bool]:
            if target == "A & B":
                return "../a-b-2/index.html", 'A "book"', True
            return None, "", False

        html = render_markdown(
            "# Title\n\nSee [[A & B|<label>]], [[Missing]] #A_B and <em>.\n\n"
            "![A & B](../../assets/photo.png)",
            asset_prefix="../../assets/media/",
            tag_url_fn={"a_b": "../tags/a-b-2/index.html"}.get,
            wiki_resolver=resolve,
            strip_first_h1=True,
        )
        self.assertNotIn("<h1", html)
        self.assertIn(
            'href="../a-b-2/index.html" title="A &quot;book&quot;">&lt;label&gt;</a>',
            html,
        )
        self.assertIn('class="wiki-link wiki-missing"', html)
        self.assertIn('href="../tags/a-b-2/index.html">#a_b</a> and &lt;em&gt;', html)
        self.assertIn(
            'src="../../assets/media/photo.png" alt="A &amp; B" loading="lazy"', html
        )
        self.assertIn("<figcaption>A &amp; B</figcaption>", html)

    def test_table_pipes_do_not_create_columns_or_destroy_aliases(self) -> None:
        source = r"""| Math | Code | Text |
| :--- | :---: | ---: |
| $\int |f(x)|^2 dx$ | `c | d` | a \| b |
| [[A|label]] | [[B\|alias]] |
"""
        html = render_markdown(source, mode="editor")
        self.assertEqual(html.count("<td "), 6)
        self.assertIn('<table class="folio-table">', html)
        self.assertIn(r'data-latex="\int |f(x)|^2 dx"', html)
        self.assertIn('style="text-align:center"><code>c | d</code>', html)
        self.assertIn('style="text-align:right">a | b</td>', html)
        self.assertIn('data-target="A" data-alias="label"', html)
        self.assertIn('data-target="B" data-alias="alias"', html)
        self.assertEqual(extract_wiki_links(source), (("A", "label"), ("B", "alias")))

    def test_editor_keeps_sources_and_controls(self) -> None:
        body = (
            "# Title\n\n![Cap](../assets/pic.png)\n\n"
            "Here ![alt](assets/icon.png) $x < y$.\n\n"
            "$$\na & b\n$$\n```python info\nx = '<'\n```\n"
            "- [x] Done\n- [ ] Open"
        )
        editor = render_markdown(
            body, mode="editor", asset_prefix="/vault-assets/", strip_first_h1=True
        )
        self.assertNotIn("<h1", editor)
        self.assertIn('data-asset="../assets/pic.png"', editor)
        self.assertIn('src="/vault-assets/pic.png"', editor)
        self.assertIn(
            'class="inline-image" src="/vault-assets/icon.png" data-asset="assets/icon.png"',
            editor,
        )
        self.assertIn('data-latex="x &lt; y" contenteditable="false"', editor)
        self.assertIn('class="math-block-render">$$a &amp; b$$', editor)
        self.assertIn('class="code-block-wrap" data-lang="python"', editor)
        self.assertIn('class="task-item" data-checked="true"', editor)
        self.assertIn('class="task-item" data-checked="false"', editor)
        archive = render_markdown(body)
        self.assertIn('class="task-item is-done"', archive)
        self.assertIn('class="language-python">x = &#x27;&lt;&#x27;', archive)
        self.assertNotIn("contenteditable", archive)

    def test_mixed_blocks_and_inline_literals(self) -> None:
        text = (
            "First\nsecond\n# Later\n## Part\n## Part\n---\n"
            "> **Hi `a_b`** *there* ~~then~~\n"
            "- one\n- two\n1. step\n\n"
            "[out](https://example.org/x?a&b) [blocked](javascript:bad)"
        )
        html = render_markdown(text, strip_first_h1=True)
        self.assertIn('<p>First<br />second</p>\n<h1 id="later">Later</h1>', html)
        self.assertIn('<h2 id="part-1">Part</h2>\n<hr />', html)
        self.assertIn(
            "<blockquote><p><strong>Hi <code>a_b</code></strong> <em>there</em> <del>then</del>",
            html,
        )
        self.assertIn("<ul><li>one</li><li>two</li></ul>\n<ol><li>step</li></ol>", html)
        self.assertIn(
            'href="https://example.org/x?a&amp;b" target="_blank" rel="noopener noreferrer"',
            html,
        )
        self.assertIn('<a href="#">blocked</a>', html)

    def test_label_literals_and_adjacent_hashes(self) -> None:
        text = "[read $x < y$ and `a_b`](page) `x`#plain [[A]]#also #real"
        html = render_markdown(text, tag_url_fn=lambda tag: "tags/" + tag)
        self.assertIn(
            'data-latex="x &lt; y">$x &lt; y$</span> and <code>a_b</code></a>', html
        )
        self.assertEqual(extract_inline_tags(text), ("real",))
        self.assertEqual(html.count('class="tag-inline"'), 1)
        self.assertIn('href="tags/real"', html)
