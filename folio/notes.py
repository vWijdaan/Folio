"""Folio's Markdown dialect, note file format and HTML views."""

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from html import escape
from itertools import accumulate
import re
from types import MappingProxyType
from typing import Final, Literal, assert_never, final

type MetaValue = str | bool | tuple[str, ...]
"""One scalar or flat string list in Folio's front matter subset."""
type _WikiResolver = Callable[[str], tuple[str | None, str, bool]]
type _TagUrl = Callable[[str], str | None]
type _Mode = Literal["archive", "editor"]

_FRONT: Final = re.compile(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)", re.M | re.S)
_LIST_ENTRY: Final = re.compile(r"^[ \t]*-[ \t]+(.*)")
_LIST_PART: Final = re.compile(r"""\s*(?:"(?:\\.|[^"\\])*"|'(?:''|[^'])*'|[^,]+)""")
_KEYS: Final = (
    "title",
    "tags",
    "pinned",
    "created",
    "updated",
    "original_folder",
    "deleted_at",
)
_HEADING: Final = re.compile(r"^(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_TAG: Final = r"(?<!\S)#(?P<tag>[A-Za-z][A-Za-z0-9_/-]{0,48})(?![\w/-])"
_CODE: Final = r"`(?P<code>[^`\n]+)`"
_MATH: Final = r"(?<!\\)\$(?!\s)(?P<math>(?:\\\$|[^$\n])+?)(?<!\s)\$(?!\d)"
_WIKI: Final = r"\[\[(?P<target>[^\]|]+?)(?:\|(?P<alias>[^\]]+?))?\]\]"
_LINK: Final = (
    r"(?P<image>!?)\[(?P<label>(?:[^\[\]]|\[[^\[\]]*\])*)\]\((?P<url>[^)]+)\)"
)
_DISPLAY: Final = r"(?P<display>\$\$.*?\$\$)"
_LABEL_TOKEN: Final = re.compile("|".join((_CODE, _MATH)))
_PROSE_TOKEN: Final = re.compile("|".join((_DISPLAY, _CODE, _MATH, _WIKI, _LINK)))
_TAG_TOKEN: Final = re.compile("|".join((_PROSE_TOKEN.pattern, _TAG)))
_FIGURE: Final = re.compile(_LINK)
_TABLE_TOKEN: Final = re.compile("|".join((_CODE, _MATH, _WIKI, r"\\.", r"\|")))
_QUOTE: Final = re.compile(r"^\s*>[ \t]?")
_QUOTE_DEPTH: Final = 64  # Ruling 27.


def slugify(text: str) -> str:
    """A nonempty path segment or anchor, retaining Unicode letters."""
    clean = re.sub(r"[^\w\s-]", "", text.lower())
    return re.sub(r"[-\s_]+", "-", clean).strip("-") or "untitled"


def _unquote(text: str) -> str:
    value = text.strip()
    if len(value) >= 2 and value[0] == value[-1]:
        if value[0] == "'":
            return value[1:-1].replace("''", "'")
        if value[0] == '"':
            escapes = {"n": "\n", "r": "\r", '"': '"', "\\": "\\"}
            return re.sub(r'\\([nr"\\])', lambda m: escapes[m[1]], value[1:-1])
    return value


def _quote(value: str) -> str:
    if (
        value != value.strip()
        or value.lower() in ("", "true", "false", "null", "yes", "no")
        or any(ch in value for ch in ":#[]{},\"'\n\r")
    ):
        text = value.replace("\\", "\\\\").replace('"', '\\"')
        return '"' + text.replace("\n", "\\n").replace("\r", "\\r") + '"'
    return value


def _frontmatter(raw: str) -> tuple[dict[str, MetaValue], str]:
    block = _FRONT.match(raw)
    if not block:
        return {}, raw
    meta: dict[str, MetaValue] = {}
    lines = block[1].splitlines()
    index = 0
    while index < len(lines):
        key, colon, rest = lines[index].partition(":")
        index += 1
        key = key.strip()
        if not colon or not key or key.startswith("#"):
            continue
        value = rest.strip()
        if not value:
            items: list[str] = []
            while index < len(lines) and (item := _LIST_ENTRY.match(lines[index])):
                items.append(_unquote(item[1]))
                index += 1
            meta[key] = tuple(items) if items else ""
        elif value.startswith("[") and value.endswith("]"):
            meta[key] = tuple(
                _unquote(part[0])
                for part in _LIST_PART.finditer(value[1:-1])
                if part[0].strip()
            )
        elif value.lower() in ("true", "false"):
            meta[key] = value.lower() == "true"
        else:
            meta[key] = _unquote(value)
    return meta, raw[block.end() :]


def dump_frontmatter(meta: Mapping[str, MetaValue], body: str) -> str:
    """Serialize a complete file, including any legacy or trash metadata."""
    clean = body.lstrip("\r\n")
    if clean and not clean.endswith("\n"):
        clean += "\n"
    keys = [key for key in _KEYS if key in meta]
    keys.extend(key for key in meta if key not in _KEYS)
    entries: list[str] = []
    for key in keys:
        value = meta[key]
        if not value and key in _KEYS:
            continue
        match value:
            case bool():
                text = "true" if value else "false"
            case str():
                text = _quote(value)
            case tuple():
                text = "[" + ", ".join(map(_quote, value)) + "]"
            case _:
                assert_never(value)
        entries.append(f"{key}: {text}")
    if not entries:
        return clean
    return "\n".join(["---", *entries, "---", "", clean])


def _literal_end(lines: list[str], start: int) -> int:
    """Index after a code/math block, or start if the line is prose."""
    opening = lines[start].strip()
    if opening.startswith("```"):
        for index in range(start + 1, len(lines)):
            if lines[index].strip().startswith("```"):
                return index + 1
        return len(lines)
    if opening.startswith("$$"):
        if len(opening) > 4 and opening.endswith("$$"):
            return start + 1
        for index in range(start + 1, len(lines)):
            if lines[index].rstrip().endswith("$$"):
                return index + 1
        return len(lines)
    return start


def _quote_block(lines: list[str], index: int) -> list[str]:
    quoted: list[str] = []
    while index < len(lines) and (prefix := _QUOTE.match(lines[index])):
        quoted.append(lines[index][prefix.end() :])
        index += 1
    return quoted


def _prose_indexes(lines: list[str], depth: int) -> Iterator[int]:
    index = 0
    while index < len(lines):
        end = _literal_end(lines, index)
        if end > index:
            index = end
        elif depth < _QUOTE_DEPTH and _QUOTE.match(lines[index]):
            quoted = _quote_block(lines, index)
            for relative in _prose_indexes(quoted, depth + 1):
                yield index + relative
            index += len(quoted)
        else:
            yield index
            index += 1


def _prose(body: str) -> Iterator[tuple[int, str]]:
    """Lines outside literal blocks, with absolute offsets in the original body."""
    lines = body.splitlines(keepends=True)
    offsets = list(accumulate(map(len, lines), initial=0))
    for index in _prose_indexes(lines, 0):
        yield offsets[index], lines[index].rstrip("\r\n")


def _normalized(tag: str) -> str:
    return tag.strip().lower().strip("/")


def _tags(tags: Iterable[str]) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for tag in tags:
        if clean := _normalized(tag):
            seen[clean] = None
    return tuple(seen)


def _line_tags(line: str, offset: int) -> Iterator[tuple[int, int, str]]:
    for token in _TAG_TOKEN.finditer(line):
        if token["tag"]:
            yield offset + token.start(), offset + token.end(), _normalized(
                token["tag"]
            )
        elif token["label"]:
            yield from _line_tags(token["label"], offset + token.start("label"))


def _tag_spans(body: str) -> Iterator[tuple[int, int, str]]:
    """Only literal token spans can be edited (ruling 18), never their separators."""
    for offset, line in _prose(body):
        if re.match(r"^[ \t]*#{1,6}[ \t]", line):
            continue
        yield from _line_tags(line, offset)


def extract_inline_tags(body: str) -> tuple[str, ...]:
    """Normalized tags in order of first occurrence in prose."""
    return _tags(tag for _, _, tag in _tag_spans(body))


def strip_tags(body: str, removed: frozenset[str]) -> str:
    """Remove exactly the recognized tokens of the requested tags."""
    if not removed:
        return body
    unwanted = set(_tags(removed))
    parts: list[str] = []
    cursor = 0
    for start, end, tag in _tag_spans(body):
        if tag in unwanted:
            parts.append(body[cursor:start])
            cursor = end
    return "".join(parts) + body[cursor:]


def _wiki_pair(token: re.Match[str]) -> tuple[str, str]:
    target = token["target"]
    if token["alias"]:
        target = target.removesuffix("\\")
    target = target.strip()
    return target, (token["alias"] or target).strip()


def extract_wiki_links(body: str) -> tuple[tuple[str, str], ...]:
    """Targets and their displayed aliases, including repeated references."""
    return tuple(
        _wiki_pair(token)
        for _, line in _prose(body)
        for token in _PROSE_TOKEN.finditer(line)
        if token["target"] and token["target"].strip()
    )


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Heading:
    """One entry in a note's outline."""

    level: int
    """The number of heading markers."""
    text: str
    """Text without leading or trailing heading markers."""
    id: str
    """The anchor allocated in document order."""


def _heading(match: re.Match[str], used: dict[str, int]) -> Heading:
    text = match[2].strip()
    base = slugify(text)
    count = used.get(base, 0)
    used[base] = count + 1
    return Heading(len(match[1]), text, f"{base}-{count}" if count else base)


def _excerpt_line(token: re.Match[str]) -> str:
    if token["display"]:
        return " "
    if token["target"]:
        return _wiki_pair(token)[1]
    return token["code"] or token["math"] or token["label"]


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Note:
    """A parsed note; all reading views derive from the unrendered body."""

    meta: Mapping[str, MetaValue]
    """A snapshot of the file's front matter, not the inferred tags."""
    body: str
    """The original Markdown after any front matter, including its title."""
    title: str
    """The metadata title, first H1 or filename fallback, in that order."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "meta", MappingProxyType(dict(self.meta)))

    @property
    def pinned(self) -> bool:
        return bool(self.meta.get("pinned"))

    @property
    def tags(self) -> tuple[str, ...]:
        explicit = self.meta.get("tags", ())
        tags: tuple[str, ...]
        match explicit:
            case str():
                tags = (explicit,)
            case tuple():
                tags = explicit
            case bool():
                tags = ()
            case _:
                assert_never(explicit)
        return _tags((*tags, *extract_inline_tags(self.body)))

    @property
    def wiki_links(self) -> tuple[tuple[str, str], ...]:
        return extract_wiki_links(self.body)

    @property
    def word_count(self) -> int:
        return len(re.findall(r"\b\w+\b", self.body))

    @property
    def headings(self) -> tuple[Heading, ...]:
        """H1 through H4, with the same numbering as the HTML headings."""
        used: dict[str, int] = {}
        result: list[Heading] = []
        for _, line in _prose(self.body):
            if match := _HEADING.match(line):
                heading = _heading(match, used)
                if heading.level <= 4:
                    result.append(heading)
        return tuple(result)

    @property
    def excerpt(self) -> str:
        """At most 160 characters of text for the note list."""
        lines: list[str] = []
        skipped_title = False
        for _, line in _prose(self.body):
            text = line.strip()
            if not text or re.fullmatch(r"\|?[\s:-]+\|[\s|:-]*", text):
                continue
            if (
                not skipped_title
                and text.startswith("# ")
                and text[2:].strip().lower() == self.title.lower()
            ):
                skipped_title = True
                continue
            text = re.sub(r"^#{1,6}\s+", "", text)
            text = re.sub(r"^>\s*", "", text)
            text = re.sub(r"^(?:[-*+]\s+(?:\[[ xX]\]\s*)?|\d+\.\s+)", "", text)
            text = _PROSE_TOKEN.sub(_excerpt_line, text)
            text = " ".join(re.sub(r"[*_~`]+", "", text).split())
            if text:
                lines.append(text)
            if sum(map(len, lines)) > 160:
                break
        excerpt = " ".join(lines)
        return excerpt[:159].rstrip(" ,;:-") + "…" if len(excerpt) > 160 else excerpt


def parse_note(raw: str, fallback_title: str = "Untitled") -> Note:
    """Read a complete Markdown file without changing the source body."""
    meta, body = _frontmatter(raw)
    title = str(meta.get("title") or "").strip()
    if not title:
        for _, line in _prose(body):
            heading = _HEADING.match(line)
            if heading and heading[1] == "#":
                title = heading[2].strip()
                break
    return Note(meta, body, title or fallback_title)


def write_note(
    meta: Mapping[str, MetaValue],
    title: str,
    body: str,
    tags: tuple[str, ...],
    pinned: bool,
    removed: frozenset[str],
) -> str:
    """Apply an edit to a body, not a complete file; the title control owns its H1."""
    content = strip_tags(body, removed).lstrip("\r\n")
    heading = "# " + (title.strip() or "Untitled")
    if first := re.match(r"^#[ \t]+[^\r\n]+", content):
        content = heading + content[first.end() :]
    else:
        content = heading + ("\n\n" + content if content else "")
    clean = {
        key: value
        for key, value in meta.items()
        if key not in ("title", "created", "updated", "tags", "pinned")
    }
    excluded = set(extract_inline_tags(content)).union(_tags(removed))
    explicit = tuple(tag for tag in _tags(tags) if tag not in excluded)
    if explicit:
        clean["tags"] = explicit
    if pinned:
        clean["pinned"] = True
    return dump_frontmatter(clean, content)


_RULE: Final = re.compile(r"(?:\*{3,}|-{3,}|_{3,})")
_CHECK: Final = re.compile(r"^[ \t]*[-*+][ \t]+\[([ xX])\](?:[ \t]+|$)(.*)")
_BULLET: Final = re.compile(r"^[ \t]*[-*+][ \t]+(.*)")
_ORDERED: Final = re.compile(r"^[ \t]*\d+\.[ \t]+(.*)")


def _cells(line: str) -> tuple[str, ...]:
    """Only unescaped pipes outside inline literals and aliases divide cells."""
    text = line.strip().removeprefix("|")
    cells: list[str] = []
    parts: list[str] = []
    cursor = 0
    for token in _TABLE_TOKEN.finditer(text):
        parts.append(text[cursor : token.start()])
        value = token[0]
        if value == "|":
            cells.append("".join(parts).strip())
            parts.clear()
        elif token["target"] or value == r"\|":
            parts.append(value.replace(r"\|", "|"))
        else:
            parts.append(value)
        cursor = token.end()
    if cursor < len(text) or parts or not cells:
        parts.append(text[cursor:])
        cells.append("".join(parts).strip())
    return tuple(cells)


def _alignments(lines: list[str], index: int) -> tuple[str, ...]:
    if "|" not in lines[index] or index + 1 >= len(lines):
        return ()
    aligns: list[str] = []
    for cell in _cells(lines[index + 1]):
        if not re.fullmatch(r":?-{3,}:?", cell):
            return ()
        if not cell.endswith(":"):
            aligns.append("left")
        else:
            aligns.append("center" if cell.startswith(":") else "right")
    return tuple(aligns)


def _emphasis(text: str) -> str:
    """Apply emphasis only after HTML escaping and protecting inline objects."""
    text = re.sub(
        r"\*\*\*([^\s*](?:.*?[^\s*])?)\*\*\*", r"<strong><em>\1</em></strong>", text
    )
    text = re.sub(r"\*\*([^\s*](?:.*?[^\s*])?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__([^\s_](?:.*?[^\s_])?)__", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^\s*](?:[^*]*?[^\s*])?)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(
        r"(?<![A-Za-z0-9_])_([^\s_](?:[^_]*?[^\s_])?)_(?![A-Za-z0-9_])",
        r"<em>\1</em>",
        text,
    )
    return re.sub(r"~~([^\s~](?:.*?[^\s~])?)~~", r"<del>\1</del>", text)


def _safe_url(url: str) -> str:
    value = url.strip()
    scheme = "".join(value.lower().split())
    if scheme.startswith(("javascript:", "vbscript:", "data:text/html")):
        return "#"
    return value


def _is_figure(line: str) -> re.Match[str] | None:
    return _FIGURE.fullmatch(line) if line.startswith("![") else None


def _paragraph_continues(lines: list[str], index: int) -> bool:
    line = lines[index]
    text = line.strip()
    return bool(text) and not (
        text.startswith(("```", "$$", ">", "#"))
        or _RULE.fullmatch(text)
        or _BULLET.match(line)
        or _ORDERED.match(line)
        or _is_figure(text)
        or _alignments(lines, index)
    )


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class _Renderer:
    """Rendering choices shared by every inline object and nested block."""

    editor: bool
    """True for editable markup; otherwise render the static archive."""
    asset_prefix: str
    """The caller's path to the media directory, including any trailing slash."""
    tag_url: _TagUrl | None
    """Allocated tag URLs, if the caller supplied a tag index."""
    resolve: _WikiResolver | None
    """The snapshot's answer for a wiki target, if available."""

    def _wiki(self, token: re.Match[str]) -> str:
        target, alias = _wiki_pair(token)
        name, label = escape(target), escape(alias)
        if self.editor:
            return (
                f'<a class="wiki-link" data-target="{name}" data-alias="{label}" '
                f'href="#" contenteditable="false">{label}</a>'
            )
        if self.resolve is not None:
            href, title, exists = self.resolve(target)
            if href and exists:
                return f'<a class="wiki-link" href="{escape(href)}" title="{escape(title)}">{label}</a>'
        return f'<span class="wiki-link wiki-missing" title="Unresolved note: {name}">{label}</span>'

    def _url(self, src: str) -> str:
        path = re.sub(r"^(?:\.\./)+", "", src)
        resolved = (
            self.asset_prefix + path.removeprefix("assets/")
            if self.asset_prefix and path.startswith("assets/")
            else src
        )
        return escape(_safe_url(resolved))

    def _image(self, token: re.Match[str], figure: bool) -> str:
        src, alt = token["url"].strip(), escape(token["label"])
        url = self._url(src)
        if self.editor:
            if not figure:
                return f'<img class="inline-image" src="{url}" data-asset="{escape(src)}" alt="{alt}" />'
            return (
                f'<figure class="note-image" data-asset="{escape(src)}" contenteditable="false">'
                '<button type="button" class="image-delete-btn" title="Remove image" aria-label="Remove image">×</button>'
                f'<img src="{url}" alt="{alt}" />'
                f'<figcaption contenteditable="true" data-placeholder="Add caption…">{alt}</figcaption></figure>'
            )
        image = f'<img src="{url}" alt="{alt}" loading="lazy" />'
        if not figure:
            return image
        caption = f"<figcaption>{alt}</figcaption>" if alt else ""
        return f'<figure class="note-image">{image}{caption}</figure>'

    def _literal_span(self, token: re.Match[str]) -> str:
        if token["code"]:
            return f'<code>{escape(token["code"])}</code>'
        latex = escape(token["math"].strip())
        fixed = ' contenteditable="false"' if self.editor else ""
        return f'<span class="math-inline" data-latex="{latex}"{fixed}>${latex}$</span>'

    def _fragment(self, token: re.Match[str]) -> str:
        if token["code"] or token["math"]:
            return self._literal_span(token)
        if token["display"]:
            return escape(token[0])
        if token["target"]:
            return self._wiki(token)
        if token["image"]:
            return self._image(token, False)
        if token.lastgroup == "tag":
            tag = _normalized(token["tag"])
            href = self.tag_url(tag) if self.tag_url is not None else None
            return (
                f'<a class="tag-inline" href="{escape(href)}">#{tag}</a>'
                if href
                else token[0]
            )
        url = (
            escape(_safe_url(token["url"])) if self.editor else self._url(token["url"])
        )
        external = (
            ' target="_blank" rel="noopener noreferrer"'
            if url.startswith(("http://", "https://"))
            else ""
        )
        label = token["label"]
        parts: list[str] = []
        cursor = 0
        for literal in _LABEL_TOKEN.finditer(label):
            parts.append(escape(label[cursor : literal.start()]))
            parts.append(self._literal_span(literal))
            cursor = literal.end()
        parts.append(escape(label[cursor:]))
        return f'<a href="{url}"{external}>{"".join(parts)}</a>'

    def _inline(self, text: str) -> str:
        fragments: list[str] = []

        # A single marker protects an entire fragment from emphasis, even inside **...**.
        text = text.replace("\0", "\ufffd")
        parts: list[str] = []
        cursor = 0
        tokens = _PROSE_TOKEN if self.editor or self.tag_url is None else _TAG_TOKEN
        for token in tokens.finditer(text):
            parts.append(escape(text[cursor : token.start()]))
            parts.append("\0")
            fragments.append(self._fragment(token))
            cursor = token.end()
        parts.append(escape(text[cursor:]))
        protected = iter(fragments)
        return re.sub("\0", lambda _: next(protected), _emphasis("".join(parts)))

    def _code(self, language: str, source: str) -> str:
        lang, code = escape(language), escape(source)
        css = f' class="language-{lang}"' if lang else ""
        if self.editor:
            return (
                f'<div class="code-block-wrap" data-lang="{lang}">'
                '<div class="code-block-header" contenteditable="false">'
                f'<input class="code-lang-input" type="text" value="{lang}" placeholder="plain text" aria-label="Code language" />'
                '<button type="button" class="code-delete-btn" title="Remove code block">×</button></div>'
                f'<pre class="code-block"><code{css}>{code}</code></pre></div>'
            )
        badge = f'<div class="code-lang-badge">{lang}</div>' if lang else ""
        return (
            f'<div class="code-figure">{badge}<pre><code{css}>{code}</code></pre></div>'
        )

    def _literal(self, lines: list[str]) -> str:
        opening = lines[0].strip()
        if opening.startswith("```"):
            info = opening[3:].split()
            content = lines[1:]
            if content and content[-1].strip().startswith("```"):
                content.pop()
            return self._code(info[0] if info else "", "\n".join(content))
        latex = escape("\n".join(lines).strip()[2:].removesuffix("$$").strip())
        if self.editor:
            return (
                f'<div class="math-block" data-latex="{latex}" contenteditable="false">'
                f'<div class="math-block-render">$${latex}$$</div></div>'
            )
        return f'<div class="math-block" data-latex="{latex}">$${latex}$$</div>'

    def _table(self, rows: list[tuple[str, ...]], aligns: tuple[str, ...]) -> str:
        width = max(len(aligns), max(map(len, rows)))
        alignment = aligns + ("left",) * (width - len(aligns))

        def row(cells: tuple[str, ...], cell: str) -> str:
            padded = cells + ("",) * (width - len(cells))
            content = "".join(
                f'<{cell} style="text-align:{align}">{self._inline(text)}</{cell}>'
                for text, align in zip(padded, alignment, strict=True)
            )
            return f"<tr>{content}</tr>"

        header = row(rows[0], "th")
        body = "".join(row(cells, "td") for cells in rows[1:])
        opening = (
            '<div class="table-wrap"><table class="folio-table">'
            if self.editor
            else '<div class="table-scroll"><table>'
        )
        return f"{opening}<thead>{header}</thead><tbody>{body}</tbody></table></div>"

    def _task(self, match: re.Match[str]) -> str:
        checked = match[1].lower() == "x"
        content = self._inline(match[2])
        mark = " checked" if checked else ""
        if self.editor:
            return (
                f'<li class="task-item" data-checked="{str(checked).lower()}">'
                f'<input type="checkbox" class="task-checkbox"{mark} contenteditable="false" />'
                f'<span class="task-text">{content}</span></li>'
            )
        done = " is-done" if checked else ""
        return f'<li class="task-item{done}"><input type="checkbox" disabled{mark} /><span>{content}</span></li>'

    def blocks(self, lines: list[str], strip_first_h1: bool, depth: int = 0) -> str:
        """Render a sequence of sibling blocks."""
        output: list[str] = []
        used: dict[str, int] = {}
        index = 0
        while index < len(lines):
            line = lines[index]
            text = line.strip()
            if not text:
                index += 1
                continue
            end = _literal_end(lines, index)
            if end > index:
                output.append(self._literal(lines[index:end]))
                index = end
            elif match := _HEADING.match(line):
                index += 1
                if strip_first_h1 and not output and match[1] == "#":
                    strip_first_h1 = False
                    continue
                heading = _heading(match, used)
                level = heading.level
                output.append(
                    f'<h{level} id="{heading.id}">{self._inline(heading.text)}</h{level}>'
                )
            elif _RULE.fullmatch(text):
                output.append("<hr />")
                index += 1
            elif figure := _is_figure(text):
                output.append(self._image(figure, True))
                index += 1
            elif aligns := _alignments(lines, index):
                rows = [_cells(line)]
                index += 2
                while index < len(lines) and "|" in lines[index]:
                    rows.append(_cells(lines[index]))
                    index += 1
                output.append(self._table(rows, aligns))
            elif depth < _QUOTE_DEPTH and _QUOTE.match(line):
                quoted = _quote_block(lines, index)
                index += len(quoted)
                output.append(
                    f"<blockquote>{self.blocks(quoted, False, depth + 1)}</blockquote>"
                )
            elif _CHECK.match(line):
                items: list[str] = []
                while index < len(lines) and (task := _CHECK.match(lines[index])):
                    items.append(self._task(task))
                    index += 1
                output.append('<ul class="checklist">' + "".join(items) + "</ul>")
            elif _BULLET.match(line) or _ORDERED.match(line):
                tag, marker = (
                    ("ul", _BULLET) if _BULLET.match(line) else ("ol", _ORDERED)
                )
                items = []
                while (
                    index < len(lines)
                    and (item := marker.match(lines[index]))
                    and not _CHECK.match(lines[index])
                ):
                    items.append(f"<li>{self._inline(item[1])}</li>")
                    index += 1
                output.append(f'<{tag}>{"".join(items)}</{tag}>')
            else:
                paragraph = [self._inline(line)]
                index += 1
                while index < len(lines) and _paragraph_continues(lines, index):
                    paragraph.append(self._inline(lines[index]))
                    index += 1
                output.append("<p>" + "<br />".join(paragraph) + "</p>")
        return "\n".join(output)


def render_markdown(
    body: str,
    *,
    mode: _Mode = "archive",
    asset_prefix: str = "",
    tag_url_fn: _TagUrl | None = None,
    wiki_resolver: _WikiResolver | None = None,
    strip_first_h1: bool = False,
) -> str:
    """Render the raw body; the archive supplies already allocated page URLs."""
    match mode:
        case "archive":
            editor = False
        case "editor":
            editor = True
        case _:
            assert_never(mode)
    renderer = _Renderer(editor, asset_prefix, tag_url_fn, wiki_resolver)
    return renderer.blocks(body.replace("\r\n", "\n").split("\n"), strip_first_h1)
