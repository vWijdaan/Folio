"""Render the offline archive from one library, without reading or writing files."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from html import escape
import json
from typing import Final, Self, assert_never, final

from .boards import Board, dump_board
from .documents import Diagnostic, Item
from .library import Folder, Library
from .notes import Note, render_markdown

_HOME: Final = "index.html"
_BOARDS: Final = "views/boards/index.html"
_RECENT: Final = "views/recent/index.html"


def _root(path: str) -> str:
    return "../" * path.count("/") or "./"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _date(timestamp: str) -> str:
    try:
        return datetime.fromisoformat(timestamp).strftime("%b %d, %Y")
    except ValueError:
        return timestamp[:10]


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class _View:
    """One listing, in display order."""

    path: str
    """Allocated archive URL relative to the root."""
    title: str
    """Unescaped page heading."""
    subtitle: str
    """Unescaped summary for this selection."""
    items: tuple[Item, ...]
    """Members, including descendants for a folder."""


def _views(library: Library) -> tuple[_View, ...]:
    items = library.items
    boards = tuple(item for item in items if item.kind == "board")
    summary = _count(len(items) - len(boards), "note")
    if boards:
        summary += " · " + _count(len(boards), "board")
    summary += " across " + _count(len(library.folders), "folder")
    recent = sorted(items, key=lambda item: item.updated, reverse=True)[:20]
    return (
        _View(_HOME, "All Notes", summary, items),
        _View(_BOARDS, "Boards", _count(len(boards), "spatial board"), boards),
        _View(_RECENT, "Recent", "Most recently edited items", tuple(recent)),
        _View(
            "views/untriaged/index.html",
            "Untriaged",
            "Items in inbox or unassigned items without tags",
            tuple(item for item in items if item.is_untriaged),
        ),
    )


def _card(item: Item, href: str) -> str:
    meta = '<span class="pin-dot">★ Pinned</span>' if item.pinned else ""
    if item.folder:
        meta += f'<span class="meta-pill">{escape(item.folder)}</span>'
    for tag in item.tags[:5]:
        meta += f'<span class="meta-pill">#{escape(tag)}</span>'
    if meta:
        meta = f'<div class="note-card-meta">{meta}</div>'
    excerpt = escape(item.excerpt)
    if excerpt:
        excerpt = f'<p class="note-card-excerpt">{excerpt}</p>'
    badge = '<span class="kind-pill">Board</span>' if item.kind == "board" else ""
    return (
        f'<a class="note-card" href="{escape(href)}">'
        '<div class="note-card-top">'
        f'<span class="note-card-title">{escape(item.title)}{badge}</span>'
        f'<span class="note-card-date">{escape(_date(item.updated))}</span>'
        f"</div>{excerpt}{meta}</a>"
    )


@final
class _Archive:
    """Share the same destinations across navigation, content and offline search."""

    __library: Library
    """The snapshot that supplies every link and listing."""
    __views: tuple[_View, ...]
    """The four fixed listings in sidebar order."""
    __folders: dict[str, str]
    """Folder URLs by source path, not by the allocated path's parent (11)."""
    __tags: dict[str, str]
    """Tag URLs by normalized spelling, including nested and colliding tags."""

    __slots__ = ("__library", "__views", "__folders", "__tags", "__weakref__")

    def __new__(cls, library: Library) -> Self:
        self = object.__new__(cls)
        self.__library = library
        self.__views = _views(library)
        self.__folders = {
            f.path: f"folders/{f.url_slug}/index.html" for f in library.folders
        }
        self.__tags = {t.tag: f"tags/{t.url_slug}/index.html" for t in library.tags}
        return self

    def _url(self, item: Item) -> str:
        return f"notes/{self.__library.slug(item)}/index.html"

    def _search(self) -> str:
        entries: list[dict[str, object]] = []
        for item in self.__library.items:
            text = ""
            headings: tuple[str, ...] = ()
            match item.content:
                case Note() as note:
                    headings = tuple(heading.text for heading in note.headings)
                case Board() as board:
                    text = board.search_text
                    headings = tuple(card.title for card in board.nodes)
                case Diagnostic():
                    pass
                case _:
                    assert_never(item.content)
            entries.append(
                {
                    "id": item.id,
                    "kind": item.kind,
                    "title": item.title,
                    "folder": item.folder,
                    "tags": item.tags,
                    "pinned": item.pinned,
                    "updated": item.updated,
                    "excerpt": item.excerpt,
                    "searchText": text,
                    "headings": headings,
                    "relUrl": self._url(item),
                }
            )
        payload = {
            "notes": entries,
            "folders": [
                {
                    "path": f.path,
                    "name": f.name,
                    "count": f.count,
                    "relUrl": self.__folders[f.path],
                }
                for f in self.__library.folders
            ],
            "tags": [
                {"tag": t.tag, "count": t.count, "relUrl": self.__tags[t.tag]}
                for t in self.__library.tags
            ],
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def _sidebar(self, root: str, active: str) -> str:
        def nav(path: str, label: str, count: int, depth: int) -> str:
            css = "nav-link is-active" if path == active else "nav-link"
            pad = f' style="padding-left:{10 + depth * 14}px"' if depth else ""
            return (
                f'<li><a class="{css}" href="{root}{path}"{pad}>'
                f'<span class="nav-label">{escape(label)}</span>'
                f'<span class="nav-count">{count}</span></a></li>'
            )

        views = "".join(nav(v.path, v.title, len(v.items), 0) for v in self.__views)
        folders = "".join(
            nav(self.__folders[f.path], f.name, f.count, f.depth)
            for f in self.__library.folders
        )
        if folders:
            folders = (
                '<div class="nav-section"><div class="nav-heading">Folders</div>'
                f'<ul class="nav-list">{folders}</ul></div>'
            )
        tags = "".join(
            f'<a class="tag-chip{" is-active" if active == self.__tags[t.tag] else ""}" '
            f'href="{root}{self.__tags[t.tag]}">#{escape(t.tag)}<span>{t.count}</span></a>'
            for t in self.__library.tags
        )
        if tags:
            tags = (
                '<div class="nav-section"><div class="nav-heading">Tags</div>'
                f'<div class="tag-cloud">{tags}</div></div>'
            )
        return (
            '<aside class="sidebar" aria-label="Archive navigation">'
            '<div class="brand-row">'
            f'<a class="brand-link" href="{root}index.html">'
            '<svg class="brand-glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M5 4.5C5 3.67 5.67 3 6.5 3H18a1 1 0 0 1 1 1v15.5a1.5 1.5 0 0 1-1.5 1.5H6.5A1.5 1.5 0 0 1 5 19.5V4.5Z"/>'
            '<path d="M9 3v18"/><path d="M12.5 8.5h3.5M12.5 12h2.5"/></svg>'
            "<span>Folio</span></a></div>"
            '<button type="button" class="search-trigger" id="searchTrigger">'
            '<span>Search…</span><span class="kbd">⌘K</span></button>'
            '<div class="nav-section"><div class="nav-heading">Library</div>'
            f'<ul class="nav-list">{views}</ul></div>{folders}{tags}'
            '<div class="sidebar-footer"><span>Offline Archive</span>'
            f'<span>{_count(len(self.__library.items), "note")}</span></div></aside>'
        )

    def _breadcrumbs(self, root: str, title: str, parent: str) -> str:
        crumbs: list[str] = []
        if root != "./":
            crumbs.append(f'<a href="{root}index.html">All Notes</a>')
        path = ""
        if parent:
            for name in parent.split("/"):
                path = f"{path}/{name}" if path else name
                crumbs.append(
                    f'<a href="{root}{self.__folders[path]}">{escape(name)}</a>'
                )
        crumbs.append(f'<span class="current">{escape(title)}</span>')
        return '<span class="sep">/</span>'.join(crumbs)

    def _shell(
        self, root: str, active: str, title: str, parent: str, body: str, script: str
    ) -> str:
        css = "content-container"
        head = ""
        if script:
            css += " is-board-page"
            head = f'\n  <link rel="stylesheet" href="{root}assets/board.css" />'
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{escape(title)} — Folio</title>
  <link rel="icon" type="image/svg+xml" href="{root}assets/favicon.svg" />
  <link rel="stylesheet" href="{root}assets/vendor/katex/katex.min.css" />
  <link rel="stylesheet" href="{root}assets/tokens.css" />
  <link rel="stylesheet" href="{root}assets/style.css" />{head}
</head>
<body>
  <div class="ambient-backdrop" aria-hidden="true">
    <div class="ambient-orb orb-a"></div>
    <div class="ambient-orb orb-b"></div>
    <div class="ambient-orb orb-c"></div>
  </div>
  <div class="archive-shell">
    {self._sidebar(root, active)}
    <div class="main-area">
      <header class="topbar">
        <div class="topbar-left">
          <button type="button" class="icon-btn" id="sidebarToggle" title="Toggle sidebar" aria-label="Toggle sidebar">
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
              <rect x="3" y="4" width="14" height="12" rx="2.5"/><path d="M7.5 4v12"/>
            </svg>
          </button>
          <nav class="breadcrumbs" aria-label="Breadcrumb">{self._breadcrumbs(root, title, parent)}</nav>
        </div>
        <div class="topbar-right">
          <button type="button" class="icon-btn" id="themeToggle" title="Toggle appearance" aria-label="Toggle theme">
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="10" cy="10" r="6.2"/><path d="M10 3.8a6.2 6.2 0 0 0 0 12.4V3.8Z" fill="currentColor" stroke="none"/>
            </svg>
          </button>
        </div>
      </header>
      <main class="{css}">
        {body}
      </main>
    </div>
  </div>

  <div class="cmd-backdrop" id="cmdBackdrop" role="dialog" aria-modal="true" aria-label="Quick search">
    <div class="cmd-dialog">
      <div class="cmd-input-wrap">
        <input class="cmd-input" id="cmdInput" type="search" placeholder="Search notes, #tags, or in:folder…" autocomplete="off" />
        <span class="kbd">ESC</span>
      </div>
      <div class="cmd-results" id="cmdResults"></div>
    </div>
  </div>

  <script>window.__FOLIO_ROOT__ = {json.dumps(root)};</script>
  <script src="{root}assets/search-index.js"></script>
  <script src="{root}assets/vendor/katex/katex.min.js"></script>
  <script src="{root}assets/vendor/hljs/highlight.min.js"></script>
  <script src="{root}assets/app.js"></script>
  {script}
</body>
</html>
"""

    def _index(
        self, view: _View, eyebrow: str, parent: str, children: tuple[Folder, ...]
    ) -> str:
        root = _root(view.path)
        parts = [
            '<div class="index-header">'
            f'<div class="index-eyebrow">{eyebrow}</div>'
            f'<h1 class="index-title">{escape(view.title)}</h1>'
            f'<p class="index-subtitle">{escape(view.subtitle)}</p></div>'
        ]
        if children:
            pills = "".join(
                f'<a class="subfolder-pill" href="{root}{self.__folders[f.path]}">'
                f'<span>{escape(f.name)}</span><span class="nav-count">{f.count}</span></a>'
                for f in children
            )
            parts.append(f'<div class="subfolder-strip">{pills}</div>')

        def cards(items: tuple[Item, ...]) -> str:
            content = "".join(_card(item, root + self._url(item)) for item in items)
            return f'<div class="note-cards">{content}</div>'

        if not view.items:
            label = (
                "No boards yet."
                if view.path == _BOARDS
                else "No notes in this view yet."
            )
            parts.append(f'<div class="empty-state">{label}</div>')
        else:
            split = (
                0 if view.path == _RECENT else sum(item.pinned for item in view.items)
            )
            if split:
                parts.append(
                    '<div class="section-label">Pinned</div>'
                    + cards(view.items[:split])
                )
                if split < len(view.items):
                    parts.append('<div class="section-label">Notes</div>')
            if split < len(view.items):
                parts.append(cards(view.items[split:]))
        return self._shell(root, view.path, view.title, parent, "\n".join(parts), "")

    def _backlinks(self, root: str, item: Item) -> str:
        sources = self.__library.backlinks(item)
        if not sources:
            return ""
        cards = "".join(
            f'<a class="backlink-card" href="{root}{self._url(source)}">'
            f'<div class="backlink-card-title">{escape(source.title)}</div>'
            f'<div class="backlink-card-excerpt">{escape(source.excerpt or source.folder)}</div></a>'
            for source in sources
        )
        return (
            '<section class="backlinks-section" aria-label="Backlinks">'
            f'<h2 class="backlinks-title">Referenced By · {len(sources)}</h2>'
            f'<div class="backlinks-grid">{cards}</div></section>'
        )

    def _board_script(self, root: str, board: Board) -> str:
        links = {
            target: root + self._url(dest)
            for target, _ in board.wiki_links
            if (dest := self.__library.resolve(target)) is not None
        }
        # Keep literal '<' out of inline scripts, and exact target keys in a Map (24).
        data = dump_board(board).rstrip().replace("<", r"\u003c")
        pairs = json.dumps(tuple(links.items()), ensure_ascii=False).replace(
            "<", r"\u003c"
        )
        return (
            f'<script src="{root}assets/board.js"></script>\n'
            "  <script>(function(){"
            f"var data={data};var wmap=new Map({pairs});"
            'var host=document.getElementById("archiveBoardHost");'
            "if(host&&window.FolioBoard){"
            "var b=new window.FolioBoard(host,{readOnly:true,showTitleChip:true,"
            f'assetPrefix:"{root}assets/media/",'
            "resolveWikiHref:function(t){return wmap.get(t.trim())||null;}});"
            "b.load(data);}})();</script>"
        )

    def _prose(self, root: str, note: Note) -> str:
        def resolve(target: str) -> tuple[str | None, str, bool]:
            dest = self.__library.resolve(target)
            if dest is None:
                return None, target, False
            return root + self._url(dest), dest.title, True

        def tag_url(tag: str) -> str | None:
            return root + self.__tags[tag] if tag in self.__tags else None

        return render_markdown(
            note.body,
            asset_prefix=root + "assets/media/",
            tag_url_fn=tag_url,
            wiki_resolver=resolve,
            strip_first_h1=True,
        )

    def _document(self, root: str, item: Item) -> str:
        active = _BOARDS if item.kind == "board" else _HOME
        if item.folder:
            active = self.__folders[item.folder]
        backlinks = self._backlinks(root, item)
        match item.content:
            case Board() as board:
                body = '<div id="archiveBoardHost"></div>'
                if backlinks:
                    body += f'<div class="board-backlinks-strip">{backlinks}</div>'
                return self._shell(
                    root,
                    active,
                    item.title,
                    item.folder,
                    body,
                    self._board_script(root, board),
                )
            case Note() as note:
                words = note.word_count
                meta = (
                    f"<span>Updated {escape(_date(item.updated))}</span>"
                    f"<span>·</span><span>{words} words · {max(1, round(words / 220))} min read</span>"
                )
                if item.pinned:
                    meta += '<span class="pin-dot">· ★ Pinned</span>'
                for tag in item.tags:
                    meta += f'<a class="tag-chip" href="{root}{self.__tags[tag]}">#{escape(tag)}</a>'
                prose = self._prose(root, note)
            case Diagnostic(reason=reason):
                # A linkable error, never an empty article or board (16).
                meta = "Unable to read file"
                prose = f'<p role="alert">{escape(reason)}</p>'
            case _:
                assert_never(item.content)
        body = (
            '<article><header class="note-header">'
            f'<h1 class="note-title">{escape(item.title)}</h1>'
            f'<div class="note-meta-bar">{meta}</div></header>'
            f'<div class="prose">{prose}</div>{backlinks}</article>'
        )
        return self._shell(root, active, item.title, item.folder, body, "")

    def render(self) -> Iterator[tuple[str, str]]:
        index = self._search()
        yield "assets/search-index.json", index
        yield "assets/search-index.js", f"window.__FOLIO_INDEX__ = {index};\n"
        for view in self.__views:
            eyebrow = "Library" if view.path == _HOME else "Smart View"
            yield view.path, self._index(view, eyebrow, "", ())

        by_folder: defaultdict[str, list[Item]] = defaultdict(list)
        by_tag: defaultdict[str, list[Item]] = defaultdict(list)
        for item in self.__library.items:
            parent = item.folder
            while parent:
                by_folder[parent].append(item)
                parent = parent.rpartition("/")[0]
            for name in item.tags:
                by_tag[name].append(item)
            path = self._url(item)
            yield path, self._document(_root(path), item)

        for folder in self.__library.folders:
            children = tuple(
                f for f in self.__library.folders if f.parent == folder.path
            )
            view = _View(
                self.__folders[folder.path],
                folder.name,
                f"{_count(folder.count, 'note')} in {folder.path}",
                tuple(by_folder[folder.path]),
            )
            yield view.path, self._index(view, "Folder", folder.parent, children)
        for tag in self.__library.tags:
            view = _View(
                self.__tags[tag.tag],
                "#" + tag.tag,
                f"{_count(tag.count, 'note')} tagged #{tag.tag}",
                tuple(by_tag[tag.tag]),
            )
            yield view.path, self._index(view, "Tag", "", ())


def pages(library: Library) -> Iterator[tuple[str, str]]:
    """Yield each HTML page and both search bundles as root-relative path and text."""
    return _Archive(library).render()
