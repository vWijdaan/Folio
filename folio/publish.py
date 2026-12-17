"""Build a complete offline tree and install it without editing the source files."""

from dataclasses import dataclass, field
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from typing import Final, final

from .library import Library
from .pages import pages
from .storage import Scan, Store

_ROOT: Final = Path(__file__).resolve().parent.parent


@final
@dataclass(frozen=True, slots=True, weakref_slot=True)
class Snapshot:
    scan: Scan
    """Source bytes and metadata for this particular observation."""
    library: Library = field(init=False)
    """The only index used to render and serve this revision."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "library", Library(self.scan.items, self.scan.folders))

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(
            f"{item.id}: {item.error}" for item in self.scan.items if item.error
        )


def _render(snapshot: Snapshot, output: Path) -> int:
    assets = output / "assets"
    static = _ROOT / "static"
    vendor = assets / "vendor"
    for name in (
        "katex/katex.min.css",
        "katex/katex.min.js",
        "katex/auto-render.min.js",
        "hljs/highlight.min.js",
    ):
        target = vendor / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_ROOT / "vendor" / name, target)
    shutil.copytree(_ROOT / "vendor/fonts", vendor / "fonts")
    shutil.copytree(_ROOT / "vendor/katex/fonts", vendor / "katex/fonts")
    for name in ("board.css", "favicon.svg"):
        shutil.copyfile(static / name, assets / name)
    shutil.copyfile(static / "viewer.js", assets / "board.js")
    shutil.copyfile(static / "archive.js", assets / "app.js")
    tokens = (static / "tokens.css").read_text(encoding="utf-8")
    for base, css in (
        (assets, tokens),
        (
            vendor / "katex",
            (vendor / "katex/katex.min.css").read_text(encoding="utf-8"),
        ),
    ):
        for font in re.findall(r"""url\(["']?/?([^"')]+\.woff2)""", css):
            if not (base / font).is_file():
                raise FileNotFoundError(font)
    (assets / "tokens.css").write_text(
        tokens.replace('url("/vendor/', 'url("vendor/'), encoding="utf-8"
    )
    shutil.copyfile(static / "archive.css", assets / "style.css")
    for path, data in snapshot.scan.assets.items():
        media = assets / "media" / path
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(data)
    # The reference badge counts emitted shell and search files, not copied media.
    count = sum(path.is_file() for path in assets.iterdir())
    for path, text in pages(snapshot.library):
        page = output / path
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(text, encoding="utf-8")
        count += 1
    return count


def _recover(root: Path) -> None:
    live, previous = root / "html", root / ".folio-previous"
    for path in (live, previous):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise OSError(f"Expected a local archive directory: {path}")
    if previous.exists():
        backup = previous / "html"
        marker = previous / ".folio-backup"
        if backup.is_symlink() or not marker.is_file():
            raise OSError(f"Unrecognized backup: {previous}")
        if backup.exists():
            if not live.exists():
                backup.rename(live)
            else:
                shutil.rmtree(backup)
        marker.unlink()
        previous.rmdir()


def publish(store: Store, snapshot: Snapshot) -> int:
    """Return the archive badge count only after promotion (ruling 21)."""
    root = store.root
    live, previous = root / "html", root / ".folio-previous"
    with store.exclusive():
        _recover(root)
    with TemporaryDirectory(prefix=".folio-build-", dir=root) as folder:
        staged = Path(folder) / "html"
        count = _render(snapshot, staged)
        with store.exclusive():
            _recover(root)
            if store.scan().revision != snapshot.scan.revision:
                raise OSError("Vault changed while publishing; rebuild required")
            if live.exists():
                previous.mkdir()
                (previous / ".folio-backup").touch(exist_ok=False)
                live.rename(previous / "html")
            try:
                staged.rename(live)
            finally:
                _recover(root)
    return count


def build(root: Path) -> int:
    """One-shot publishing for the command line."""
    store = Store(root, True)
    snapshot = Snapshot(store.scan())
    count = publish(store, snapshot)
    for warning in snapshot.warnings:
        sys.stderr.write(f"Warning: {warning}\n")
    sys.stdout.write(
        f"Folio built {count} HTML pages ({len(snapshot.scan.items)} notes) -> {store.root / 'html/index.html'}\n"
    )
    return 0
