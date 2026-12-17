"""Serialize the active vault, its published view and each tab's last save."""

from base64 import b64decode
from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
from secrets import token_hex
from threading import Lock
from typing import Literal, Self, assert_never, final

from .documents import Item
from .payloads import _Data, _Reply, _bootstrap, _detail, _reply, _summary
from .publish import Snapshot, publish
from .storage import Conflict, Store


@final
class StateError(RuntimeError):
    """A request belongs to a previous activation, operation or question."""


def _text(data: _Data, key: str) -> str:
    value = data.get(key)
    if type(value) is not str:
        raise ValueError(f"Expected text for {key}")
    return value


def _required(data: _Data, key: str) -> str:
    value = _text(data, key)
    if not value.strip():
        raise ValueError(f"Missing {key}")
    return value


def _number(data: _Data, key: str) -> int:
    value = data.get(key)
    if type(value) is not int or value < 0:
        raise ValueError(f"Expected a non-negative integer for {key}")
    return value


def _tags(data: _Data) -> tuple[str, ...] | None:
    if "tags" not in data:
        return None
    values = data["tags"]
    if type(values) is not list or not all(type(tag) is str for tag in values):
        raise ValueError("Expected a list of tags")
    return tuple(values)


def _pin(data: _Data) -> bool | None:
    if "pinned" not in data:
        return None
    pin = data["pinned"]
    if type(pin) is not bool:
        raise ValueError("Expected a boolean for pinned")
    return pin


def _moved(result: Item | Conflict) -> Item:
    match result:
        case Item():
            return result
        case Conflict():
            raise StateError("Item changed during move")
        case _:
            assert_never(result)


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class _Present:
    action: Literal["copy", "reload"]
    """The only answers to a changed source."""
    observed: str
    """The revision offered for reload."""


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class _Missing:
    action: Literal["copy", "discard"]
    """The only answers to a confirmed absence."""

    @property
    def observed(self) -> None:
        return None


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class _Draft:
    """Request-local controls for save and copy. Never retained by the session."""

    original: Item
    """The editable file as loaded by this tab."""
    edit: int
    """The browser's sequence within this draft."""
    body: str
    """Markdown or intact board JSON."""
    title: str | None
    """Explicit title control, or the document's title."""
    tags: tuple[str, ...] | None
    """Selected chips, or no change."""
    pinned: bool | None
    """Pin control, or no change."""
    folder: str | None
    """Proposed destination only for an ordinary save."""

    @classmethod
    def _read(cls, original: Item, data: _Data) -> Self:
        if data.get("kind", original.kind) != original.kind:
            raise ValueError("Wrong file kind")
        return cls(
            original,
            _number(data, "edit"),
            _text(data, "body"),
            _text(data, "title") if "title" in data else None,
            _tags(data),
            _pin(data),
            _text(data, "folder") if "folder" in data else None,
        )

    @property
    def digest(self) -> bytes:
        fields = (self.title, self.folder, self.body, self.tags, self.pinned)
        return sha256(json.dumps(fields).encode()).digest()

    def _apply(
        self, store: Store, answer: _Present | _Missing | None
    ) -> Item | Conflict | None:
        match answer:
            case None:
                return store.save(
                    self.original,
                    title=self.title,
                    body=self.body,
                    tags=self.tags,
                    pinned=self.pinned,
                    folder=self.folder,
                )
            case _Present() | _Missing():
                match answer.action:
                    case "copy":
                        return store.copy(
                            self.original,
                            answer.observed,
                            title=self.title,
                            body=self.body,
                            tags=self.tags,
                            pinned=self.pinned,
                        )
                    case "reload" | "discard":
                        current = store.read(self.original.id)
                        revision = None if current is None else current.revision
                        return (
                            current
                            if revision == answer.observed
                            else Conflict(current)
                        )
                    case _:
                        assert_never(answer.action)
            case _:
                assert_never(answer)


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class _Question:
    original: Item
    """The loaded revision, never the external replacement."""
    edit: int
    """The local edit that encountered this conflict."""
    digest: bytes
    """Bind the answer to the submitted fields without retaining draft text."""
    observed: str | None
    """A changed revision, or confirmed absence."""

    def _answer(self, data: _Data, draft: _Draft) -> _Present | _Missing:
        if (
            draft.original is not self.original
            or draft.edit != self.edit
            or draft.digest != self.digest
        ):
            raise StateError("This draft no longer has that conflict")
        action = _text(data, "action")
        match action:
            case "copy" | "discard" if self.observed is None:
                return _Missing(action)
            case "copy" | "reload" if self.observed is not None:
                return _Present(action, self.observed)
            case _:
                pass
        raise ValueError("That choice is not available for this conflict")


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class _Outcome:
    operation: int
    """The latest accepted submission number for this tab and activation."""
    reply: _Reply
    """Exact status and serialized response, including successful renames."""
    question: _Question | None
    """Present only while this result offers a choice."""


@final
class Session:
    """One server-wide activation. No lock or operation spans user input."""

    __lock: Lock
    """Serializes requests, watcher refreshes and vault switches (ruling 14)."""
    __persist: Callable[[Path], None]
    """Save a user-selected vault before exposing its activation."""
    __store: Store
    """Only the active vault may receive writes."""
    __activation: str
    """Fresh on every switch, even back to the same root (ruling 20)."""
    __snapshot: Snapshot
    """Most recent complete observation of the active store."""
    __published: str | None
    """Source revision of the last successful publish in this activation."""
    __pages: int
    """HTML pages installed by that publication, zero before the first."""
    __error: str
    """The last refresh failure, cleared on successful publication."""
    __loaded: dict[str, tuple[Path, Item]]
    """One original per editing tab, bound to its root across a switch."""
    __openings: dict[str, int]
    """Latest navigation issued by each tab, independent of arrival order."""
    __outcomes: dict[str, _Outcome]
    """Only the last submitted save per tab, cleared on every switch."""
    __slots__ = (
        "__lock",
        "__persist",
        "__store",
        "__activation",
        "__snapshot",
        "__published",
        "__pages",
        "__error",
        "__loaded",
        "__openings",
        "__outcomes",
        "__weakref__",
    )

    def __new__(cls, root: Path, persist: Callable[[Path], None]) -> Self:
        self = object.__new__(cls)
        self.__lock = Lock()
        self.__persist = persist
        self.__loaded = {}
        self.__activate(root, False)
        return self

    @property
    def root(self) -> Path:
        """Resolved path for the active vault's local file routes."""
        with self.__lock:
            return self.__store.root

    def __activate(self, root: Path, remember: bool) -> None:
        store = Store(root, True)
        snapshot = Snapshot(store.scan())
        if remember:
            self.__persist(store.root)
        self.__store = store
        self.__snapshot = snapshot
        self.__activation = token_hex()
        self.__outcomes = {}
        self.__openings = {}
        self.__published = None
        self.__pages = 0
        self.__error = ""
        self.__build()

    def __build(self) -> None:
        """Retry a moving source, but let the watcher take over under churn."""
        for _ in range(3):
            revision = self.__snapshot.scan.revision
            try:
                self.__pages = publish(self.__store, self.__snapshot)
                self.__published = revision
                self.__error = ""
            except (OSError, ValueError, RuntimeError) as error:
                self.__error = str(error) or "Archive build failed"
            try:
                scan = self.__store.scan()
            except (OSError, ValueError) as error:
                self.__error = f"Could not refresh vault: {error}"
                return
            if scan.revision == revision:
                return
            self.__snapshot = Snapshot(scan)
        self.__error = "Vault changed during publication; retrying on refresh"

    def __refresh(self, force: bool) -> None:
        try:
            scan = self.__store.scan()
        except (OSError, ValueError) as error:
            self.__error = f"Could not refresh vault: {error}"
            return
        if scan.revision != self.__snapshot.scan.revision:
            self.__snapshot = Snapshot(scan)
        if force or self.__error or self.__published != scan.revision:
            self.__build()

    def refresh(self) -> None:
        """Observe external edits and retry failed publication, never a save."""
        with self.__lock:
            if self.__error or self.__store.changed_since(self.__snapshot.scan):
                self.__refresh(False)

    def __status(self) -> _Data:
        library = self.__snapshot.library
        html = self.__store.root / "html"
        return {
            "activation": self.__activation,
            "fingerprint": self.__snapshot.scan.revision,
            "vault_path": str(self.__store.root),
            "html_dir": str(html),
            "archive_error": self.__error,
            "build_stats": {
                "note_count": len(library.items),
                "folder_count": len(library.folders),
                "tag_count": len(library.tags),
                "pages_total": self.__pages,
                "pages_written": self.__pages,
                "html_dir": str(html),
                "index_file": str(html / "index.html"),
                "warnings": self.__snapshot.warnings,
            },
        }

    def __result(self, status: int, fields: _Data) -> _Reply:
        info = self.__status()
        return _reply(
            status,
            {
                **fields,
                "bootstrap": _bootstrap(self.__snapshot, info),
                "build_stats": info["build_stats"],
                "archive_error": self.__error,
            },
        )

    def __open(self, tab: str, item: Item) -> _Data:
        if not item.in_trash:
            self.__loaded[tab] = self.__store.root, item
        return _detail(item, self.__snapshot.library, self.__activation)

    def __get(self, endpoint: str, data: _Data) -> _Reply:
        library = self.__snapshot.library
        if endpoint == "/api/status":
            return _reply(200, self.__status())
        if endpoint == "/api/bootstrap":
            return _reply(200, _bootstrap(self.__snapshot, self.__status()))
        if endpoint == "/api/resolve":
            found = library.resolve(_text(data, "target"))
            return _reply(200, {"id": found.id if found is not None else None})
        if endpoint == "/api/outcome":
            last = self.__outcomes.get(_required(data, "tab"))
            if (
                last is not None
                and str(last.operation) == str(data.get("operation"))
                and data.get("activation", self.__activation) == self.__activation
            ):
                return last.reply
            return _reply(404, {"error": "Save outcome unavailable"})
        if endpoint == "/api/notes":
            if data.get("activation", self.__activation) != self.__activation:
                return _reply(409, {"error": "Vault changed; refresh before opening"})
            identity = _required(data, "id")
            if data.get("trash") in ("1", "true", "yes", True):
                item = next(
                    (i for i in self.__snapshot.scan.trash if i.id == identity), None
                )
            else:
                item = library.get(identity)
            if item is None:
                return _reply(404, {"error": "Note not found"})
            tab = _required(data, "tab")
            if "opening" in data:
                sequence = int(_text(data, "opening"))
                if sequence <= self.__openings.get(tab, -1):
                    return _reply(409, {"error": "Superseded navigation"})
                self.__openings[tab] = sequence
            return _reply(200, self.__open(tab, item))
        return _reply(404, {"error": "Unknown endpoint"})

    def __original(self, tab: str, data: _Data) -> Item:
        identity = _required(data, "id")
        revision = _required(data, "revision")
        loaded = self.__loaded.get(tab)
        item: Item | None
        if loaded is not None:
            root, item = loaded
            if root != self.__store.root:
                raise StateError("Return to the draft's vault before saving")
        else:
            item = self.__snapshot.library.get(identity)
        if item is None or item.id != identity or item.revision != revision:
            raise StateError("Original revision unavailable; keep your draft")
        return item

    def __save(self, tab: str, data: _Data) -> _Reply:
        last = self.__outcomes.get(tab)
        operation = _number(data, "operation")
        if last is not None and operation <= last.operation:
            raise StateError("Save already submitted")
        answering = "action" in data or "question" in data
        question = last.question if last is not None else None
        if answering and (
            last is None
            or question is None
            or _number(data, "question") != last.operation
        ):
            raise StateError("This conflict is no longer current")
        original = self.__original(tab, data)
        draft = _Draft._read(original, data)
        answer = (
            question._answer(data, draft)
            if answering and question is not None
            else None
        )
        failure = ""
        try:
            try:
                result = draft._apply(self.__store, answer)
            except OSError as error:
                if answer is None or answer.action != "copy":
                    raise
                failure = f"Copy failed: {error}"
                result = Conflict(self.__store.read(original.id))
        except (OSError, ValueError) as error:
            self.__refresh(False)
            match error:
                case ValueError():
                    reply = _reply(400, {"error": str(error)})
                case OSError():
                    reply = _reply(500, {"error": str(error)})
                case _:
                    assert_never(error)
            self.__outcomes[tab] = _Outcome(operation, reply, None)
            return reply

        self.__refresh(False)
        pending = None
        match result:
            case Conflict(current):
                observed = None if current is None else current.revision
                pending = _Question(original, draft.edit, draft.digest, observed)
                self.__loaded[tab] = self.__store.root, original
                reply = _reply(
                    409,
                    {
                        "error": failure or "The original changed or disappeared",
                        "conflict": "missing" if current is None else "present",
                        "operation": operation,
                    },
                )
            case Item():
                latest = self.__snapshot.library.get(result.id)
                reply = self.__result(
                    200,
                    {
                        "note": self.__open(tab, result),
                        "changed_since_save": latest is None
                        or latest.revision != result.revision,
                    },
                )
            case None:
                self.__loaded.pop(tab, None)
                reply = self.__result(200, {"note": None})
            case _:
                assert_never(result)
        self.__outcomes[tab] = _Outcome(operation, reply, pending)
        return reply

    def __create(self, data: _Data) -> Item:
        title = _text(data, "title") if "title" in data else ""
        folder = _text(data, "folder") if "folder" in data else ""
        tags = _tags(data)
        pinned = _pin(data) or False
        kind = data.get("kind", "note")
        if kind != "board" and kind != "note":
            raise ValueError("Unknown file kind")
        body = _text(data, "body") if "body" in data else None
        if kind == "board":
            return self.__store.create_board(title, folder, body, tags, pinned)
        return self.__store.create_note(title, folder, body or "", tags or (), pinned)

    def __reviewed(self, data: _Data, trash: bool) -> Item:
        identity = _required(data, "id")
        revision = _required(data, "revision")
        item = self.__store.read(identity, trash)
        if item is None or item.revision != revision:
            raise StateError("Item changed; refresh before continuing")
        return item

    def __write(self, method: str, endpoint: str, data: _Data) -> _Reply:
        store = self.__store
        tab = _required(data, "tab")
        fields: _Data
        status = 200
        match method, endpoint:
            case "PUT", "/api/notes":
                return self.__save(tab, data)
            case "PUT", "/api/settings/vault":
                self.__activate(Path(_required(data, "vault_path").strip()), True)
                return self.__result(200, {})
            case "POST", "/api/build":
                self.__refresh(True)
                return self.__result(200, {})
            case "POST", "/api/assets":
                filename = _text(data, "filename") if "filename" in data else ""
                raw = b64decode(
                    _text(data, "data_url").partition(",")[2], validate=True
                )
                if not raw:
                    raise ValueError("Invalid image payload")
                path = store.save_asset(filename or "pasted-image.png", raw)
                self.__refresh(False)
                return _reply(
                    201,
                    {
                        "asset": path,
                        "url": "/vault-assets/" + path.removeprefix("assets/"),
                        "archive_error": self.__error,
                    },
                )
            case "POST", "/api/notes":
                item = self.__create(data)
                self.__refresh(False)
                return self.__result(201, {"note": self.__open(tab, item)})
            case "POST", "/api/notes/trash":
                trashed = _moved(store.trash(self.__reviewed(data, False)))
                fields = {"trashed": _summary(trashed, self.__snapshot.library)}
            case "POST", "/api/notes/restore":
                restored = _moved(store.restore(self.__reviewed(data, True)))
                self.__refresh(False)
                return self.__result(200, {"note": self.__open(tab, restored)})
            case "DELETE", "/api/trash":
                item = self.__reviewed(data, True)
                if store.delete_permanently(item) is not None:
                    raise StateError("Item changed during deletion")
                fields = {"deleted": item.id}
            case "POST", "/api/folders":
                fields = {"path": store.create_folder(_required(data, "path"))}
                status = 201
            case ("PUT" | "DELETE", "/api/folders") | ("POST", "/api/trash/empty"):
                with store.exclusive():
                    if _required(data, "fingerprint") != store.scan().revision:
                        raise StateError("Vault changed; review its contents again")
                    if method == "POST":
                        fields = {"removed": store.empty_trash()}
                    elif method == "PUT":
                        old = _required(data, "old_path")
                        new = store.rename_folder(old, _required(data, "new_path"))
                        loaded = self.__loaded.get(tab)
                        if loaded is not None:
                            root, item = loaded
                            if root == store.root and item.id.startswith(old + "/"):
                                self.__loaded[tab] = root, replace(
                                    item, id=new + item.id[len(old) :]
                                )
                        fields = {"path": new}
                    else:
                        fields = {
                            "trashed_notes": store.delete_folder(
                                _required(data, "path")
                            )
                        }
            case _:  # audit: ignore[T1] HTTP paths are open input.
                return _reply(404, {"error": "Unknown endpoint"})
        self.__refresh(False)
        return self.__result(status, fields)

    def request(self, method: str, endpoint: str, data: _Data) -> _Reply:
        """Dispatch decoded HTTP fields; leave input and I/O errors to the adapter."""
        with self.__lock:
            if method == "GET":
                return self.__get(endpoint, data)
            try:
                if _required(data, "activation") != self.__activation:
                    raise StateError(
                        "Vault changed; check your draft before continuing"
                    )
                return self.__write(method, endpoint, data)
            except StateError as error:
                return _reply(409, {"error": str(error)})
            except OSError:
                self.__refresh(False)
                raise
