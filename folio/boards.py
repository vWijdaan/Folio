"""Folio v1 spatial boards. Only declared card state is persisted."""

import json
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Final, Literal, assert_never, final
from xml.dom import minidom
from xml.parsers.expat import ExpatError

from .notes import extract_inline_tags, extract_wiki_links, slugify, strip_tags

type State = Literal["statement", "question", "decision"]
type Status = Literal["resolved", "receded"]
type Kind = Literal["leads", "challenges", "settles"]

type _Value = str | int | float | bool | None | list[_Value] | dict[str, _Value]
type _Fields = dict[str, _Value]


def _check_text(value: _Value) -> None:
    """JSON escapes can decode to isolated surrogates that cannot be saved."""
    match value:
        case str():
            value.encode("utf-8")
        case list():
            for item in value:
                _check_text(item)
        case _:
            pass


def _unique(pairs: list[tuple[str, _Value]]) -> _Fields:
    """Check every JSON object before a duplicate can hide a value (ruling 25)."""
    fields: _Fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate board key: {key!r}")
        _check_text(key)
        _check_text(value)
        fields[key] = value
    return fields


def _finite(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"Non-finite board number: {text}")
    return number


def _records(fields: _Fields, name: str) -> tuple[_Fields, ...]:
    items = fields.get(name, [])
    if type(items) is not list:
        raise ValueError(f"Board {name} must be an array")
    records: list[_Fields] = []
    for index, item in enumerate(items):
        if type(item) is not dict:
            raise ValueError(f"Board {name}[{index}] must be an object")
        records.append(item)
    return tuple(records)


def _text(value: _Value) -> str:
    return str(value or "").strip()


def _coordinate(value: _Value, default: int) -> int:
    match value:
        case int() | float() | str():
            try:
                number = float(value)
            except ValueError:
                return default
            if not math.isfinite(number):
                raise ValueError("Non-finite board coordinate")
            return round(number)
        case _:
            pass
    return default


def _tags(values: Iterable[str]) -> tuple[str, ...]:
    tags: dict[str, None] = {}
    for value in values:
        tag = value.strip().lstrip("#").lower()
        if tag:
            tags[tag] = None
    return tuple(tags)


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Svg:
    """An inline card illustration."""

    svg: str
    """Sanitized SVG markup."""


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Image:
    """A referenced card illustration."""

    image: str
    """The image URL, including vault-relative asset paths."""
    caption: str
    """Trimmed caption, empty when absent."""


_SVG_ELEMENTS: Final = frozenset(
    """svg g defs symbol use switch a view title desc path rect circle ellipse line polyline
    polygon text tspan textpath image marker pattern mask clippath lineargradient
    radialgradient stop filter feblend fecolormatrix fecomponenttransfer fecomposite
    feconvolvematrix fediffuselighting fedisplacementmap fedistantlight fedropshadow
    feflood fefunca fefuncb fefuncg fefuncr fegaussianblur feimage femerge femergenode
    femorphology feoffset fepointlight fespecularlighting fespotlight fetile
    feturbulence""".split()
)


def _unsafe_url(url: str) -> bool:
    compact = "".join(url.split()).lower()
    return compact.startswith(("javascript:", "vbscript:", "data:text/html"))


def _svg(text: str) -> str:
    """Keep static SVG graphics; parse attributes before checking URLs."""
    if not text:
        return ""
    if "<!DOCTYPE" in text:
        # Drop an external SVG declaration, never load a DTD or expand entities.
        text = re.sub(
            r"<!DOCTYPE\s+svg\s+(?:PUBLIC|SYSTEM)\s+[^<>\[]*>", "", text, count=1
        )
        if "<!DOCTYPE" in text:
            raise ValueError("Unsupported SVG document type")
    try:
        document = minidom.parseString(text)
    except ExpatError:
        return ""
    root = document.documentElement
    if root is None or root.tagName.lower() != "svg":
        return ""
    for element in document.getElementsByTagName("*"):
        parent = element.parentNode
        if parent is not None and element.tagName.lower() not in _SVG_ELEMENTS:
            parent.removeChild(element)
            continue
        for key in tuple(element.attributes.keys()):
            name = key.lower().split(":")[-1]
            if name.startswith("on") or (
                name == "href" and _unsafe_url(element.getAttribute(key))
            ):
                element.removeAttribute(key)
    return root.toxml()


def _figure(value: _Value) -> Svg | Image | None:
    if type(value) is not dict:
        return None
    svg = _svg(_text(value.get("svg")))
    if svg:
        return Svg(svg)
    image = _text(value.get("image"))
    if image and not _unsafe_url(image):
        return Image(image, _text(value.get("caption")))
    return None


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Card:
    """One positioned card, without any graph-derived values."""

    id: str
    """Unique slug within the board."""
    title: str
    """Nonempty card heading."""
    body: str
    """Card prose."""
    state: State
    """Declared role in the graph."""
    x: int
    """Horizontal position in canvas pixels."""
    y: int
    """Vertical position in canvas pixels."""
    status: Status | None
    """Declared status, not the result of settlement."""
    spine: bool | None
    """Manual membership override, or None for automatic membership."""
    figure: Svg | Image | None
    """Optional visual, in one format only."""

    @classmethod
    def _read(cls, fields: _Fields, slug: str, index: int) -> Card:
        """Read a card after allocating its unique slug."""
        state: State = "statement"
        match _text(fields.get("state")).lower():
            case "question":
                state = "question"
            case "decision":
                state = "decision"
            case _:
                pass
        status: Status | None = None
        match _text(fields.get("status")).lower():
            case "resolved":
                status = "resolved"
            case "receded":
                status = "receded"
            case _:
                pass
        spine = fields.get("spine")
        return cls(
            slug,
            _text(fields.get("title")) or "Untitled Card",
            _text(fields.get("body")),
            state,
            _coordinate(fields.get("x"), 80 + index * 340),
            _coordinate(fields.get("y"), 120),
            status,
            spine if type(spine) is bool else None,
            _figure(fields.get("figure")),
        )

    def _wire(self) -> _Fields:
        fields: _Fields = {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "state": self.state,
            "x": self.x,
            "y": self.y,
        }
        if self.status is not None:
            fields["status"] = self.status
        if self.spine is not None:
            fields["spine"] = self.spine
        match self.figure:
            case Svg(svg):
                fields["figure"] = {"svg": svg}
            case Image(image, caption):
                figure: _Fields = {"image": image}
                if caption:
                    figure["caption"] = caption
                fields["figure"] = figure
            case None:
                pass
            case _:
                assert_never(self.figure)
        return fields

    def _without_tags(self, removed: frozenset[str]) -> Card:
        return replace(
            self,
            title=strip_tags(self.title, removed).strip() or "Untitled Card",
            body=strip_tags(self.body, removed).strip(),
        )


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Edge:
    """A directed link between two distinct cards."""

    source: str
    """Canonical source ID."""
    target: str
    """Canonical destination ID."""
    kind: Kind
    """Canonical relation, never a legacy alias."""

    @classmethod
    def _read(cls, source: str, target: str, kind: str) -> Edge:
        """Read a relation after validating both endpoints."""
        match kind.lower():
            case "settles" | "resolves" | "recedes":
                return cls(source, target, "settles")
            case "challenges":
                return cls(source, target, "challenges")
            case _:
                pass
        # Includes the aliases "raises" and "causes", and unknown v1 kinds.
        return cls(source, target, "leads")

    def _wire(self) -> _Fields:
        return {"from": self.source, "to": self.target, "kind": self.kind}


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Board:
    """A normalized v1 document, with library metadata derived from its cards."""

    title: str
    """Display title, using the file fallback if absent."""
    declared_tags: tuple[str, ...]
    """Normalized top-level tags in encounter order."""
    pinned: bool
    """Whether the board is pinned."""
    nodes: tuple[Card, ...]
    """Cards in file order, with unique IDs."""
    edges: tuple[Edge, ...]
    """First relation for each distinct directed pair of existing cards."""
    original_folder: str
    """Folder before trashing, empty for root or an active board."""
    deleted_at: str
    """Recorded deletion time, empty when absent."""

    @classmethod
    def _read(cls, fields: _Fields, fallback_title: str) -> Board:
        """Validate the v1 structure before normalizing individual records."""
        version = fields.get("version", 1)
        if type(version) is not int or version != 1:
            raise ValueError("Unsupported board version; expected 1")
        cards = _records(fields, "nodes")
        relations = _records(fields, "edges")
        nodes: list[Card] = []
        seen: set[str] = set()
        aliases: dict[str, str] = {}
        for index, item in enumerate(cards):
            raw_id = _text(item.get("id"))
            base = slugify(raw_id) if raw_id else f"n{index + 1}"
            slug = base
            suffix = 2
            while slug in seen:
                slug = f"{base}-{suffix}"
                suffix += 1
            seen.add(slug)
            if raw_id:
                aliases.setdefault(raw_id, slug)
            nodes.append(Card._read(item, slug, index))

        def endpoint(value: _Value) -> str:
            name = _text(value)
            return aliases.get(name) or (slugify(name) if name else "")

        edges: list[Edge] = []
        pairs: set[tuple[str, str]] = set()
        for item in relations:
            source = endpoint(item.get("from"))
            target = endpoint(item.get("to"))
            if source == target or source not in seen or target not in seen:
                continue
            if (source, target) not in pairs:
                pairs.add((source, target))
                edges.append(Edge._read(source, target, _text(item.get("kind"))))

        tags = fields.get("tags")
        trash = fields.get("_trash")
        if type(trash) is not dict:
            trash = {}
        return cls(
            _text(fields.get("title")) or fallback_title,
            _tags(str(tag) for tag in tags) if type(tags) is list else (),
            bool(fields.get("pinned")),
            tuple(nodes),
            tuple(edges),
            str(trash.get("original_folder") or ""),
            str(trash.get("deleted_at") or ""),
        )

    def _wire(self) -> _Fields:
        fields: _Fields = {"version": 1, "title": self.title}
        if self.declared_tags:
            fields["tags"] = list(self.declared_tags)
        if self.pinned:
            fields["pinned"] = True
        if self.original_folder or self.deleted_at:
            fields["_trash"] = {
                "original_folder": self.original_folder,
                "deleted_at": self.deleted_at,
            }
        fields["nodes"] = [card._wire() for card in self.nodes]
        fields["edges"] = [edge._wire() for edge in self.edges]
        return fields

    def with_changes(self, raw: str) -> Board:
        """Merge omitted fields before resolving edges, not after (ruling 28)."""
        return _read_board(raw, self.title, self._wire())

    def edit(
        self, title: str, tags: tuple[str, ...], pinned: bool, removed: frozenset[str]
    ) -> Board:
        """Apply the controls, removing only recognized card tags (ruling 18)."""
        return replace(
            self,
            title=title.strip() or "Untitled Board",
            declared_tags=tuple(tag for tag in _tags(tags) if tag not in removed),
            pinned=pinned,
            nodes=(
                tuple(card._without_tags(removed) for card in self.nodes)
                if removed
                else self.nodes
            ),
        )

    def trashed(self, folder: str, deleted_at: str) -> Board:
        """Clear pinning and retain the location for restoration."""
        return replace(
            self, pinned=False, original_folder=folder, deleted_at=deleted_at
        )

    def restored(self) -> Board:
        """Remove trash metadata without reviving a pin."""
        return replace(self, original_folder="", deleted_at="")

    @property
    def _prose(self) -> tuple[str, ...]:
        return tuple(
            text for card in self.nodes for text in (card.title, card.body) if text
        )

    @property
    def tags(self) -> tuple[str, ...]:
        """Declared tags followed by new inline tags in card order."""
        inline = (tag for text in self._prose for tag in extract_inline_tags(text))
        return _tags((*self.declared_tags, *inline))

    @property
    def wiki_links(self) -> tuple[tuple[str, str], ...]:
        """Targets and display labels across all cards."""
        return tuple(link for text in self._prose for link in extract_wiki_links(text))

    @property
    def search_text(self) -> str:
        """All card prose, including cards hidden from the Spine."""
        return " ".join(self._prose)

    @property
    def word_count(self) -> int:
        """Words in the searchable card text."""
        return len(re.findall(r"\b\w+\b", self.search_text))

    def _statuses(self) -> dict[str, Status]:
        """Settle first. Only directly receded targets can retire critiques."""
        settled: set[str] = set()
        challenges: dict[str, set[str]] = {}
        for edge in self.edges:
            match edge.kind:
                case "settles":
                    settled.add(edge.target)
                case "challenges":
                    challenges.setdefault(edge.source, set()).add(edge.target)
                case "leads":
                    pass
                case _:
                    assert_never(edge.kind)
        receded = {
            card.id
            for card in self.nodes
            if card.id in settled and card.state != "question"
        }
        statuses: dict[str, Status] = {}
        for card in self.nodes:
            if card.id in settled:
                statuses[card.id] = "receded" if card.id in receded else "resolved"
            elif card.status is not None:
                statuses[card.id] = card.status
            elif (
                card.spine is not True
                and card.id in challenges
                and challenges[card.id] <= receded
            ):
                statuses[card.id] = "receded"
        return statuses

    @property
    def excerpt(self) -> str:
        """Counts and the first four Spine titles, without the canvas fallback."""
        statuses = self._statuses()
        titles: list[str] = []
        decisions = questions = 0
        for card in self.nodes:
            status = statuses.get(card.id)
            if card.spine is True or (card.spine is None and status is None):
                titles.append(card.title)
            match card.state:
                case "decision":
                    decisions += 1
                case "question":
                    if status != "resolved":
                        questions += 1
                case "statement":
                    pass
                case _:
                    assert_never(card.state)
        if titles:
            lead = " → ".join(titles[:4]) + (" …" if len(titles) > 4 else "")
        elif self.nodes:
            lead = self.nodes[0].body or self.nodes[0].title
        else:
            lead = "Empty spatial board"
        count = len(self.nodes)
        counts = f"{count} {'card' if count == 1 else 'cards'}"
        if decisions:
            counts += f" · {decisions} {'decision' if decisions == 1 else 'decisions'}"
        if questions:
            counts += f" · {questions} open"
        text = f"{counts} — {lead}"
        return text if len(text) <= 160 else text[:159].rstrip(" ,;:-→") + "…"


def parse_board(raw: str, fallback_title: str) -> Board:
    """Read disk or editor JSON, raising ValueError for unreadable input."""
    return _read_board(raw, fallback_title, {})


def _read_board(raw: str, fallback_title: str, base: _Fields) -> Board:
    try:
        data: _Value = json.loads(
            raw, object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite
        )
        if type(data) is not dict:
            raise ValueError("Board must be a JSON object")
        return Board._read(base | data, fallback_title)
    except (RecursionError, OverflowError) as error:
        raise ValueError("Board nesting or number exceeds supported range") from error


def starter_board(title: str) -> Board:
    """Create the initial canvas, distinct from reading an empty document."""
    card = Card(
        "premise",
        "Core Observation",
        "Double-click anywhere on the canvas to add cards, or drag from a card's "
        "side port to connect claims, questions, and decisions.",
        "statement",
        160,
        180,
        None,
        None,
        None,
    )
    return Board(title.strip() or "Untitled Board", (), False, (card,), (), "", "")


def dump_board(board: Board) -> str:
    """Write readable v1 JSON with a final newline."""
    return json.dumps(board._wire(), ensure_ascii=False, indent=2) + "\n"
