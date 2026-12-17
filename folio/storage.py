"""The filesystem edge of Folio. Only file operations decide what is still current."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from fcntl import LOCK_EX, flock
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from stat import S_ISDIR, S_ISREG
from tempfile import NamedTemporaryFile
from threading import RLock
from types import MappingProxyType
from typing import Final, Self, assert_never, final

from .boards import Board, dump_board, parse_board, starter_board
from .documents import BOARD_SUFFIX, Diagnostic, Item
from .notes import Note, dump_frontmatter, parse_note, slugify, write_note
from .starters import FOURIER, WELCOME

_SUFFIXES: Final = (".md", BOARD_SUFFIX)
_AREAS: Final = ("notes", ".trash", "assets")
type _Entry = tuple[str, str, int, int]
"""Vault-relative path, digest or error, creation and modification nanoseconds."""


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Scan:
    """One observation, including media so a publisher need not reopen source files."""

    items: tuple[Item, ...]
    """Active files, including diagnostics."""
    trash: tuple[Item, ...]
    """Trashed files, including diagnostics."""
    folders: tuple[str, ...]
    """Visible paths below notes, even if empty."""
    assets: Mapping[str, bytes]
    """Media bytes by path relative to assets."""
    manifest: tuple[_Entry, ...]
    """Source entries in traversal order. Directory names end with a slash."""

    def __post_init__(self) -> None:
        snapshot = MappingProxyType(dict(self.assets))
        object.__setattr__(self, "assets", snapshot)

    @property
    def revision(self) -> str:
        """The whole source revision, never a single-file write precondition."""
        return sha256(json.dumps(self.manifest).encode()).hexdigest()


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Conflict:
    current: Item | None
    """A different revision (possibly a diagnostic), or confirmed absence."""


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _relative(name: str) -> str:
    """Exact POSIX identity: never silently translate one existing file to another."""
    if any(not part or part.startswith(".") for part in name.split("/")) or (
        "\\" in name or "\0" in name
    ):
        raise ValueError(f"Invalid vault path: {name!r}")
    return name


def _segment(text: str) -> str:
    clean = re.sub(r'[<>:"|?*\x00-\x1f]', "", text)
    return re.sub(r"\s+", " ", clean).strip(". ")


def _folder(name: str) -> str:
    parts = _relative(name).split("/")
    return _relative("/".join(map(_segment, parts)))


def _stem(title: str) -> str:
    return _segment(title.strip().replace("/", "-").replace("\\", "-")) or "Untitled"


def _exists(path: Path) -> bool:
    """A broken link also occupies a name. Only ENOENT makes it free."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _checked(path: Path) -> Path:
    """Reject links even inside the vault: identities must not alias other files."""
    if os.path.realpath(path, strict=os.path.ALLOW_MISSING) != str(path):
        raise ValueError(f"Symlink in vault path: {path}")
    return path


def _free(
    parent: Path, title: str, suffix: str, source: Path | None, copying: bool
) -> tuple[Path, str]:
    """Number both kinds together, reserving a vanished original on copy (ruling 12)."""
    separator = "-" if parent.name == ".trash" else " "
    number = 1
    while True:
        extra = f"{separator}{number}" if number > 1 else ""
        stem = _stem(title) + extra
        candidate = parent / (stem + suffix)
        if candidate == source and not copying:
            return candidate, title
        if candidate != source and not any(
            _exists(parent / (stem + extension)) for extension in _SUFFIXES
        ):
            return candidate, title + extra if copying else title
        number += 1


def _read(path: Path) -> tuple[bytes, os.stat_result]:
    """Read bytes and display metadata from the same regular file."""
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        info = os.fstat(stream.fileno())
        if not S_ISREG(info.st_mode):
            raise OSError(f"Not a regular file: {path}")
        return stream.read(), info


def _item(identity: str, trash: bool, data: bytes, info: os.stat_result) -> Item:
    name = Path(identity).name
    created, updated = _iso(info.st_ctime), _iso(info.st_mtime)
    content: Note | Board | Diagnostic
    try:
        raw = data.decode("utf-8")
        if name.endswith(BOARD_SUFFIX):
            content = parse_board(raw, name.removesuffix(BOARD_SUFFIX))
        else:
            content = parse_note(raw, name.removesuffix(".md"))
            created = str(content.meta.get("created") or created)
            updated = str(content.meta.get("updated") or updated)
    except (ValueError, RecursionError) as error:
        content = Diagnostic(name, str(error))
    return Item(identity, sha256(data).hexdigest(), content, created, updated, trash)


def _editable(item: Item, trash: bool) -> Note | Board:
    if item.in_trash != trash:
        raise ValueError(f"Wrong file area: {item.id}")
    if not item.revision:
        raise ValueError(f"Missing file revision: {item.id}")
    match item.content:
        case Diagnostic(reason=reason):
            raise ValueError(f"Cannot change {item.id}: {reason}")
        case Note() if item.kind == "note":
            return item.content
        case Board() if item.kind == "board":
            return item.content
        case Note() | Board():
            raise ValueError(f"Wrong file kind: {item.id}")
        case _:
            assert_never(item.content)


def _suffix(item: Item) -> str:
    return BOARD_SUFFIX if item.kind == "board" else ".md"


def _draft(item: Item, title: str | None, body: str | None) -> Note | Board:
    """Validate the draft before choosing a destination, including a raw board title."""
    original = _editable(item, False)
    match original:
        case Note(meta, text):
            name = original.title if title is None else title.strip() or "Untitled"
            return Note(meta, text if body is None else body, name)
        case Board():
            board = original if body is None else original.with_changes(body)
            name = board.title if title is None else title.strip() or "Untitled Board"
            return replace(board, title=name)
        case _:
            assert_never(original)


def _edited(
    item: Item,
    draft: Note | Board,
    title: str,
    tags: tuple[str, ...] | None,
    pinned: bool | None,
) -> str:
    pin = draft.pinned if pinned is None else pinned
    removed = frozenset[str]()
    if tags is not None:
        removed = frozenset(item.tags).difference(
            tag.strip().lstrip("#").lower() for tag in tags
        )
    match draft:
        case Note(meta, text):
            explicit = Note(meta, "", title).tags if tags is None else tags
            return write_note(meta, title, text, explicit, pin, removed)
        case Board():
            declared = draft.declared_tags if tags is None else tags
            return dump_board(draft.edit(title, declared, pin, removed).restored())
        case _:
            assert_never(draft)


@contextmanager
def _staged(path: Path, data: bytes) -> Iterator[Path]:
    """Stage on the destination filesystem; a failed write never exposes a prefix."""
    _checked(path.parent).mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=path.parent, prefix=".folio-", delete=False)
    staged = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        yield staged
    finally:
        staged.unlink(missing_ok=True)


def _walk(directory: Path) -> Iterator[tuple[Path, int | OSError]]:
    for path in sorted(_checked(directory).iterdir()):
        try:
            mode = path.lstat().st_mode
        except OSError as error:
            yield path, error
            continue
        yield path, mode
        if S_ISDIR(mode):
            yield from _walk(path)


@final
class Store:
    """Own a vault's physical operations. A scan never repairs or migrates files."""

    __root: Path
    """Absolute, resolved vault directory."""
    __lock: RLock
    """Only one thread at a time may enter the reentrant directory lock."""
    __holding: bool
    """True inside the outermost directory lock; nested operations share it."""
    __slots__ = ("__root", "__lock", "__holding", "__weakref__")

    def __new__(cls, root: Path, seed: bool) -> Self:
        self = object.__new__(cls)
        self.__root = root.expanduser().resolve()
        self.__lock = RLock()
        self.__holding = False
        self.__root.mkdir(parents=True, exist_ok=True)
        with self.__guard():
            first_run = not _exists(self.__root / "notes")
            areas = tuple(_checked(self.__root / name) for name in _AREAS)
            for area in areas:
                area.mkdir(exist_ok=True)
            if seed and first_run:
                now = _now()
                self.create_folder("inbox")
                self.__create("Welcome to Folio", "", ".md", WELCOME.format(now=now))
                self.__create(
                    "Fourier Transform Reference",
                    "mathematics",
                    ".md",
                    FOURIER.format(now=now),
                )
        return self

    @contextmanager
    def __guard(self) -> Iterator[None]:
        """Serialize independent Store instances and processes on the vault itself."""
        with self.__lock:
            if self.__holding:
                yield
                return
            fd = os.open(_checked(self.root), os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                flock(fd, LOCK_EX)
                self.__holding = True
                yield
            finally:
                self.__holding = False
                os.close(fd)

    @property
    def root(self) -> Path:
        return self.__root

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """Serialize archive promotion with source changes and other publishers."""
        with self.__guard():
            yield

    def __path(self, identity: str, trash: bool) -> Path:
        if not identity.endswith(_SUFFIXES):
            raise ValueError(f"Expected a complete filename: {identity!r}")
        return _checked(
            self.root / (".trash" if trash else "notes") / _relative(identity)
        )

    def read(self, identity: str, in_trash: bool = False) -> Item | None:
        """Look up an exact target. A read error is never absence (ruling 23)."""
        with self.__guard():
            path = self.__path(identity, in_trash)
            try:
                data, info = _read(path)
            except FileNotFoundError:
                if _exists(path):
                    raise
                return None
            return _item(identity, in_trash, data, info)

    def revision(self, identity: str, in_trash: bool = False) -> str | None:
        """Current byte digest or confirmed absence; inspection errors propagate."""
        item = self.read(identity, in_trash)
        return None if item is None else item.revision

    def changed_since(self, previous: Scan) -> bool:
        """Cheap idle poll only. Writes still check the exact bytes (ruling 14)."""
        expected = iter(previous.manifest)
        with self.__guard():
            for area in _AREAS:
                base = _checked(self.root / area)
                if not _exists(base):
                    continue
                if next(expected, None) != (area + "/", "", 0, 0):
                    return True
                for path, mode in _walk(base):
                    entry = next(expected, None)
                    if entry is None or type(mode) is not int:
                        return True
                    key = path.relative_to(self.root).as_posix()
                    if S_ISDIR(mode):
                        if entry[0] != key + "/":
                            return True
                    else:
                        info = path.lstat()
                        if (
                            key != entry[0]
                            or (info.st_ctime_ns, info.st_mtime_ns) != entry[2:]
                        ):
                            return True
        return next(expected, None) is not None

    def scan(self) -> Scan:
        """Capture every input, isolating document errors from neighbors (ruling 16)."""
        items: list[Item] = []
        trash: list[Item] = []
        folders: list[str] = []
        assets: dict[str, bytes] = {}
        manifest: list[_Entry] = []
        with self.__guard():
            for area in _AREAS:
                base = _checked(self.root / area)
                if not _exists(base):
                    continue
                manifest.append((area + "/", "", 0, 0))
                for path, mode in _walk(base):
                    relative = path.relative_to(base)
                    identity = relative.as_posix()
                    key = area + "/" + identity
                    visible = not any(p.startswith(".") for p in relative.parts)
                    trashed = area == ".trash"
                    records = trash if trashed else items
                    document = (
                        area != "assets" and visible and identity.endswith(_SUFFIXES)
                    )
                    try:
                        match mode:
                            case OSError():
                                raise mode
                            case int() if S_ISDIR(mode):
                                manifest.append((key + "/", "", 0, 0))
                                if area == "notes" and visible:
                                    folders.append(identity)
                                continue
                            case int() if not S_ISREG(mode):
                                raise OSError(f"Not a regular file: {key}")
                            case int():
                                pass
                            case _:
                                assert_never(mode)
                        data, info = _read(path)
                    except OSError as error:
                        if (
                            area == "assets"
                            and visible
                            and (type(mode) is not int or S_ISREG(mode))
                        ):
                            raise
                        manifest.append((key, str(error), 0, 0))
                        if document:
                            diagnostic = Diagnostic(path.name, str(error))
                            records.append(
                                Item(identity, "", diagnostic, "", "", trashed)
                            )
                        continue
                    if document:
                        item = _item(identity, trashed, data, info)
                        records.append(item)
                        digest = item.revision
                    else:
                        digest = sha256(data).hexdigest()
                        if area == "assets" and visible:
                            assets[identity] = data
                    manifest.append((key, digest, info.st_ctime_ns, info.st_mtime_ns))
        return Scan(tuple(items), tuple(trash), tuple(folders), assets, tuple(manifest))

    def __result(self, path: Path, data: bytes) -> Item:
        area, *parts = path.relative_to(self.root).parts
        return _item("/".join(parts), area == ".trash", data, path.lstat())

    def __create(self, title: str, folder: str, suffix: str, text: str) -> Item:
        data = text.encode()
        parent = _checked(self.root / "notes" / (_folder(folder) if folder else ""))
        with self.__guard():
            path, _ = _free(parent, title, suffix, None, False)
            with _staged(path, data) as staged:
                os.link(staged, path)
            return self.__result(path, data)

    def create_note(
        self,
        title: str = "Untitled",
        folder: str = "",
        body: str = "",
        tags: tuple[str, ...] = (),
        pinned: bool = False,
    ) -> Item:
        """Create portable Markdown, preserving an H1 supplied in the initial body."""
        title = title.strip() or "Untitled"
        body = body.strip()
        heading = body.partition("\n")[0][2:] if body.startswith("# ") else title
        return self.__create(
            title,
            folder,
            ".md",
            write_note({}, heading, body, tags, pinned, frozenset()),
        )

    def create_board(
        self,
        title: str = "Untitled Board",
        folder: str = "",
        body: str | None = None,
        tags: tuple[str, ...] | None = None,
        pinned: bool = False,
    ) -> Item:
        """Only an absent body requests a starter card; raw JSON is validated intact."""
        title = title.strip() or "Untitled Board"
        board = starter_board(title) if body is None else parse_board(body, title)
        declared = board.declared_tags if tags is None else tags
        created = board.edit(title, declared, pinned or board.pinned, frozenset())
        return self.__create(
            title, folder, BOARD_SUFFIX, dump_board(created.restored())
        )

    def __conflict(self, item: Item, expected: str | None) -> Conflict | None:
        current = self.read(item.id, item.in_trash)
        revision = None if current is None else current.revision
        return None if revision == expected else Conflict(current)

    def __move(self, item: Item, target: Path, text: str) -> Item | Conflict:
        """Install first, then revalidate both ends before retiring the source."""
        data = text.encode()
        source = self.__path(item.id, item.in_trash)
        if conflict := self.__conflict(item, item.revision):
            return conflict
        with _staged(target, data) as staged:
            if conflict := self.__conflict(item, item.revision):
                return conflict
            if source == target:
                os.replace(staged, target)
            else:
                os.link(staged, target)
        saved = self.__result(target, data)
        if source != target:
            if self.revision(
                saved.id, saved.in_trash
            ) != saved.revision or self.__conflict(item, item.revision):
                raise OSError(f"Move interrupted; check {source} and {target}")
            source.unlink()
        return saved

    def save(
        self,
        item: Item,
        *,
        title: str | None = None,
        body: str | None = None,
        tags: tuple[str, ...] | None = None,
        pinned: bool | None = None,
        folder: str | None = None,
    ) -> Item | Conflict:
        """Edit or move only the loaded active revision. Board bodies are raw JSON."""
        draft = _draft(item, title, body)
        text = _edited(item, draft, draft.title, tags, pinned)
        destination = (
            item.folder
            if folder is None or folder == item.folder
            else _folder(folder) if folder else ""
        )
        with self.__guard():
            source = self.__path(item.id, False)
            parent = _checked(self.root / "notes" / destination)
            target, _ = _free(parent, draft.title, _suffix(item), source, False)
            return self.__move(item, target, text)

    def copy(
        self,
        item: Item,
        observed: str | None,
        *,
        title: str | None = None,
        body: str | None = None,
        tags: tuple[str, ...] | None = None,
        pinned: bool | None = None,
    ) -> Item | Conflict:
        """Copy a draft only while its observed conflict is still current (ruling 12)."""
        draft = _draft(item, title, body)
        with self.__guard():
            source = self.__path(item.id, False)
            parent = source.parent if _exists(source.parent) else self.root / "notes"
            target, name = _free(
                parent, draft.title + " (conflict)", _suffix(item), source, True
            )
            data = _edited(item, draft, name, tags, pinned).encode()
            if conflict := self.__conflict(item, observed):
                return conflict
            with _staged(target, data) as staged:
                if conflict := self.__conflict(item, observed):
                    return conflict
                os.link(staged, target)
            return self.__result(target, data)

    def trash(self, item: Item) -> Item | Conflict:
        """Move a reviewed active revision to a free name in trash."""
        content = _editable(item, False)
        when = _now()
        match content:
            case Board():
                text = dump_board(content.trashed(item.folder, when))
            case Note(meta, body):
                fields = dict(meta)
                fields.update(
                    original_folder=item.folder, deleted_at=when, pinned=False
                )
                text = dump_frontmatter(fields, body)
            case _:
                assert_never(content)
        with self.__guard():
            parent = _checked(self.root / ".trash")
            target, _ = _free(parent, Path(item.stem).name, _suffix(item), None, False)
            return self.__move(item, target, text)

    def restore(self, item: Item) -> Item | Conflict:
        """Restore a reviewed trash revision, validating its untrusted original folder."""
        content = _editable(item, True)
        folder = _relative(item.original_folder) if item.original_folder else ""
        match content:
            case Board():
                title = content.title
                text = dump_board(content.restored())
            case Note(meta, body):
                fields = dict(meta)
                fields.pop("deleted_at", None)
                fields.pop("original_folder", None)
                fields["updated"] = _now()
                title = str(fields.get("title") or Path(item.stem).name)
                text = dump_frontmatter(fields, body)
            case _:
                assert_never(content)
        with self.__guard():
            parent = _checked(self.root / "notes" / folder)
            target, _ = _free(parent, title, _suffix(item), None, False)
            return self.__move(item, target, text)

    def delete_permanently(self, item: Item) -> Conflict | None:
        """Unlink only a readable trash revision."""
        _editable(item, True)
        with self.__guard():
            path = self.__path(item.id, True)
            if conflict := self.__conflict(item, item.revision):
                return conflict
            path.unlink()
            return None

    def create_folder(self, folder: str) -> str:
        name = _folder(folder)
        with self.__guard():
            _checked(self.root / "notes" / name).mkdir(parents=True, exist_ok=True)
        return name

    def rename_folder(self, old: str, new: str) -> str:
        name = _folder(new)
        with self.__guard():
            source = _checked(self.root / "notes" / _relative(old))
            target = _checked(self.root / "notes" / name)
            if not S_ISDIR(source.lstat().st_mode):
                raise NotADirectoryError(source)
            if target.is_relative_to(source):
                raise ValueError(f"Cannot move {old} into itself")
            if _exists(target):
                raise FileExistsError(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
        return name

    def __empty(self, directory: Path, trash: bool) -> int:
        """Preflight everything before acting, then touch only reviewed paths (ruling 17)."""
        base = self.root / (".trash" if trash else "notes")
        documents: list[Item] = []
        directories = [] if trash else [directory]
        for path, mode in _walk(directory):
            identity = _relative(path.relative_to(base).as_posix())
            match mode:
                case OSError():
                    raise mode
                case int() if S_ISDIR(mode):
                    directories.append(path)
                case int() if S_ISREG(mode) and identity.endswith(_SUFFIXES):
                    item = self.read(identity, trash)
                    if item is None:
                        raise FileNotFoundError(path)
                    _editable(item, trash)
                    documents.append(item)
                case int():
                    raise ValueError(f"Unrelated file: {identity}")
                case _:
                    assert_never(mode)
        for item in documents:
            result = self.delete_permanently(item) if trash else self.trash(item)
            match result:
                case Conflict():
                    raise OSError(f"Changed during deletion: {item.id}")
                case None | Item():
                    pass
                case _:
                    assert_never(result)
        for path in reversed(directories):
            _checked(path).rmdir()
        return len(documents)

    def delete_folder(self, folder: str) -> int:
        """Soft-delete the complete folder and remove only empty directories."""
        with self.__guard():
            return self.__empty(self.root / "notes" / _relative(folder), False)

    def empty_trash(self) -> int:
        """Remove readable trash entries, leaving any later arrivals alone."""
        with self.__guard():
            return self.__empty(self.root / ".trash", True)

    def save_asset(self, filename: str, data: bytes) -> str:
        """Return a relative media link; reuse only byte-identical files."""
        extension = Path(filename).suffix.lower()
        if extension not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif"):
            extension = ".png"
        name = f"{slugify(Path(filename).stem)[:40]}-{sha256(data).hexdigest()[:10]}{extension}"
        with self.__guard():
            path = _checked(self.root / "assets" / name)
            if _exists(path):
                if _read(path)[0] != data:
                    raise FileExistsError(path)
            else:
                with _staged(path, data) as staged:
                    os.link(staged, path)
        return "assets/" + name
