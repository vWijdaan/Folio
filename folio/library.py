"""One active snapshot shared by live navigation and the archive."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Self, final

from .documents import Item
from .notes import slugify


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Folder:
    """A non-root directory, including one with no documents."""

    path: str
    """Exact relative directory path."""
    count: int
    """Items in this directory and its descendants."""
    direct_count: int
    """Items in this directory alone."""
    url_slug: str
    """Allocated archive path under folders/."""

    @property
    def name(self) -> str:
        return self.path.rpartition("/")[2]

    @property
    def parent(self) -> str:
        return self.path.rpartition("/")[0]

    @property
    def depth(self) -> int:
        return self.path.count("/")


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Tag:
    """An active tag and its archive destination."""

    tag: str
    """Normalized spelling shared by notes and boards."""
    count: int
    """Items bearing this tag."""
    url_slug: str
    """Allocated archive path under tags/."""


def _allocate(sources: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Allocate one namespace in source order, including natural -2 names (11)."""
    used: set[str] = set()
    result: dict[str, str] = {}
    for key, path in sorted(sources):
        base = "/".join(slugify(part) for part in path.split("/"))
        slug = base
        suffix = 2
        while slug in used:
            slug = f"{base}-{suffix}"
            suffix += 1
        used.add(slug)
        result[key] = slug
    return result


def _folders(items: tuple[Item, ...], paths: tuple[str, ...]) -> tuple[Folder, ...]:
    direct = Counter(item.folder for item in items)
    counts: Counter[str] = Counter()
    for path in set(paths).union(direct):
        count = direct[path]
        while path:
            counts[path] += count
            path = path.rpartition("/")[0]
    slugs = _allocate((path, path) for path in counts)
    return tuple(
        Folder(path, counts[path], direct[path], slugs[path])
        for path in sorted(slugs, key=str.lower)
    )


def _tags(items: tuple[Item, ...]) -> tuple[Tag, ...]:
    counts = Counter(tag for item in items for tag in item.tags)
    slugs = _allocate((tag, tag) for tag in counts)
    return tuple(
        Tag(tag, counts[tag], slugs[tag])
        for tag in sorted(slugs, key=lambda tag: (-counts[tag], tag))
    )


@final
class Library:
    """Immutable active items and the indexes built from that revision."""

    __items: tuple[Item, ...]
    """Pinned first, then newest first, with filename breaking ties."""
    __folders: tuple[Folder, ...]
    """All active directories in case-insensitive path order."""
    __tags: tuple[Tag, ...]
    """Tags by descending item count, then by name."""
    __slugs: dict[str, str]
    """Distinct archive paths under notes/ by exact identity."""
    __by_id: dict[str, Item]
    """Active files keyed by their exact, suffixed paths."""
    __filenames: dict[str, Item]
    """First ranked item per case-insensitive filename."""
    __stems: dict[str, Item]
    """First ranked item per exact relative stem."""
    __folded_stems: dict[str, Item]
    """First ranked item per case-insensitive relative stem."""
    __titles: dict[str, Item]
    """First ranked item per case-insensitive title."""
    __slug_matches: dict[str, Item]
    """First ranked item per slug of a basename or title."""
    __links: dict[str, Item | None]
    """Resolved wiki targets in the snapshot, including misses."""
    __incoming: dict[str, tuple[Item, ...]]
    """Distinct other sources per destination, in title order."""

    __slots__ = (
        "__items",
        "__folders",
        "__tags",
        "__slugs",
        "__by_id",
        "__filenames",
        "__stems",
        "__folded_stems",
        "__titles",
        "__slug_matches",
        "__links",
        "__incoming",
        "__weakref__",
    )

    def __new__(cls, items: tuple[Item, ...], folders: tuple[str, ...]) -> Self:
        """Index unique active files and any additional empty directories."""
        by_id = {item.id: item for item in items}
        if len(by_id) != len(items) or any(item.in_trash for item in items):
            raise ValueError("Library requires distinct active files")
        self = object.__new__(cls)
        self.__by_id = by_id
        self.__folders = _folders(items, folders)
        self.__tags = _tags(items)
        self.__slugs = _allocate((item.id, item.stem) for item in items)
        ordered = sorted(items, key=lambda item: item.id)
        self.__items = tuple(
            sorted(ordered, key=lambda item: (item.pinned, item.updated), reverse=True)
        )

        # Rank once, independently of display order (rulings 9, 10 and 22).
        self.__filenames = {}
        self.__stems = {}
        self.__folded_stems = {}
        self.__titles = {}
        self.__slug_matches = {}
        for item in sorted(items, key=lambda item: (item.stem, item.kind == "board")):
            self.__filenames.setdefault(item.id.lower(), item)
            self.__stems.setdefault(item.stem, item)
            self.__folded_stems.setdefault(item.stem.lower(), item)
            self.__titles.setdefault(item.title.lower(), item)
            self.__slug_matches.setdefault(slugify(item.title), item)
            self.__slug_matches.setdefault(slugify(item.stem.rpartition("/")[2]), item)

        self.__links = {}
        incoming: defaultdict[str, list[Item]] = defaultdict(list)
        for source in sorted(ordered, key=lambda item: item.title.lower()):
            seen: set[str] = set()
            for target, _ in source.wiki_links:
                if target not in self.__links:
                    self.__links[target] = self.resolve(target)
                dest = self.__links[target]
                if dest is not None and dest is not source and dest.id not in seen:
                    incoming[dest.id].append(source)
                    seen.add(dest.id)
        self.__incoming = {key: tuple(sources) for key, sources in incoming.items()}
        return self

    @property
    def items(self) -> tuple[Item, ...]:
        return self.__items

    @property
    def folders(self) -> tuple[Folder, ...]:
        return self.__folders

    @property
    def tags(self) -> tuple[Tag, ...]:
        return self.__tags

    def get(self, id_: str) -> Item | None:
        """Find only an exact file identity, never a wiki-link fallback."""
        return self.__by_id.get(id_)

    def resolve(self, target: str) -> Item | None:
        """Try exact spelling before case-insensitive lookup in each path tier (24)."""
        target = target.strip()
        if not target:
            return None
        if target in self.__links:
            return self.__links[target]
        folded = target.lower()
        # Equal case-insensitive basenames also have equal slugs.
        return (
            self.get(target)
            or self.__filenames.get(folded)
            or self.__stems.get(target)
            or self.__folded_stems.get(folded)
            or self.__titles.get(folded)
            or self.__slug_matches.get(slugify(target))
        )

    def __identity(self, item: Item) -> str:
        if self.get(item.id) is not item:
            raise ValueError("Item does not belong to this library")
        return item.id

    def backlinks(self, item: Item) -> tuple[Item, ...]:
        """Other items in this snapshot linking to the given member."""
        return self.__incoming.get(self.__identity(item), ())

    def slug(self, item: Item) -> str:
        """The given member's allocated archive path under notes/."""
        return self.__slugs[self.__identity(item)]
