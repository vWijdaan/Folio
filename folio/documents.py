"""Values shared by file operations and a single library snapshot."""

from dataclasses import dataclass
from typing import Final, Literal, final

from .boards import Board
from .notes import Note

BOARD_SUFFIX: Final = ".board.json"


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Diagnostic:
    title: str
    """Filename only; never a guess at the unreadable content."""
    reason: str
    """Failure to show in place of the document."""


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Item:
    id: str
    """Exact relative POSIX filename, including its suffix (ruling 10)."""
    revision: str
    """Digest of the source bytes, empty only if they could not be read."""
    content: Note | Board | Diagnostic
    """The result of reading this revision."""
    created: str
    """Creation time for display, including legacy metadata."""
    updated: str
    """Modification time for display, never a write precondition."""
    in_trash: bool
    """Whether the identity is relative to trash rather than notes."""

    @property
    def kind(self) -> Literal["note", "board"]:
        return "board" if self.id.endswith(BOARD_SUFFIX) else "note"

    @property
    def stem(self) -> str:
        return self.id.removesuffix(BOARD_SUFFIX if self.kind == "board" else ".md")

    @property
    def folder(self) -> str:
        return self.id.rpartition("/")[0]

    @property
    def title(self) -> str:
        return self.content.title

    @property
    def error(self) -> str:
        return self.content.reason if isinstance(self.content, Diagnostic) else ""

    @property
    def pinned(self) -> bool:
        return (
            not self.in_trash
            and not isinstance(self.content, Diagnostic)
            and self.content.pinned
        )

    @property
    def tags(self) -> tuple[str, ...]:
        return () if isinstance(self.content, Diagnostic) else self.content.tags

    @property
    def excerpt(self) -> str:
        if isinstance(self.content, Diagnostic):
            return self.content.reason
        return self.content.excerpt

    @property
    def word_count(self) -> int:
        return 0 if isinstance(self.content, Diagnostic) else self.content.word_count

    @property
    def wiki_links(self) -> tuple[tuple[str, str], ...]:
        return () if isinstance(self.content, Diagnostic) else self.content.wiki_links

    @property
    def is_untriaged(self) -> bool:
        return not self.in_trash and (
            self.folder.partition("/")[0].lower() == "inbox"
            or not (self.folder or self.tags)
        )

    @property
    def original_folder(self) -> str:
        match self.content:
            case Board(original_folder=folder):
                return folder
            case Note(meta=meta):
                return str(meta.get("original_folder", ""))
            case Diagnostic():
                return ""

    @property
    def deleted_at(self) -> str:
        match self.content:
            case Board(deleted_at=timestamp):
                return timestamp
            case Note(meta=meta):
                return str(meta.get("deleted_at", ""))
            case Diagnostic():
                return ""
