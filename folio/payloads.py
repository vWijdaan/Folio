"""JSON views of a single live snapshot. Never reopen a file for display."""

from collections.abc import Mapping
from dataclasses import asdict
import json
from typing import assert_never

from .boards import Board
from .documents import Diagnostic, Item
from .library import Library
from .notes import Note, render_markdown
from .publish import Snapshot

type _Data = Mapping[str, object]
type _Reply = tuple[int, bytes]


def _reply(status: int, data: _Data) -> _Reply:
    return status, json.dumps(data, allow_nan=False, separators=(",", ":")).encode()


def _link(item: Item, library: Library) -> _Data:
    # A just-saved file may already have moved again during publication.
    member = None if item.in_trash else library.get(item.id)
    return {
        "id": item.id,
        "kind": item.kind,
        "title": item.title,
        "folder": item.folder,
        "excerpt": item.excerpt,
        "url_slug": library.slug(member) if member is not None else "",
    }


def _backlinks(item: Item, library: Library) -> tuple[Item, ...]:
    member = None if item.in_trash else library.get(item.id)
    return library.backlinks(member) if member is not None else ()


def _summary(item: Item, library: Library) -> _Data:
    match item.content:
        case Board() as board:
            node_count, search = len(board.nodes), board.search_text
        case Note() | Diagnostic():
            node_count, search = 0, ""
        case _:
            assert_never(item.content)
    return {
        **_link(item, library),
        "revision": item.revision,
        "error": item.error,
        "tags": item.tags,
        "pinned": item.pinned,
        "created": item.created,
        "updated": item.updated,
        "word_count": item.word_count,
        "node_count": node_count,
        "search_text": search,
        "in_trash": item.in_trash,
        "original_folder": item.original_folder,
        "deleted_at": item.deleted_at,
        "is_untriaged": item.is_untriaged,
        "backlink_count": len(_backlinks(item, library)),
    }


def _detail(item: Item, library: Library, activation: str) -> _Data:
    data = {
        **_summary(item, library),
        "activation": activation,
        "backlinks": tuple(_link(src, library) for src in _backlinks(item, library)),
    }
    match item.content:
        case Note() as note:
            return {
                **data,
                "body": note.body,
                "editor_html": render_markdown(
                    note.body,
                    mode="editor",
                    asset_prefix="/vault-assets/",
                    strip_first_h1=True,
                ),
                "headings": tuple(asdict(h) for h in note.headings),
            }
        case Board() as board:
            return {
                **data,
                "board": board._wire(),
                "headings": tuple(
                    {"level": 2, "text": card.title, "id": card.id}
                    for card in board.nodes
                ),
            }
        case Diagnostic():
            return data
        case _:
            assert_never(item.content)


def _bootstrap(snapshot: Snapshot, status: _Data) -> _Data:
    library = snapshot.library
    trash = sorted(
        snapshot.scan.trash,
        key=lambda item: item.deleted_at or item.updated,
        reverse=True,
    )
    return {
        **status,
        "notes": tuple(_summary(item, library) for item in library.items),
        "trash": tuple(_summary(item, library) for item in trash),
        "folders": tuple(
            {**asdict(f), "name": f.name, "parent": f.parent, "depth": f.depth}
            for f in library.folders
        ),
        "tags": tuple(asdict(t) for t in library.tags),
    }
