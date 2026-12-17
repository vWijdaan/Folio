"""Capture once per checkout; use a new output directory for each replay.

    .venv/bin/python tests/parity.py --root ../reference/folio --output ../baseline
    .venv/bin/python tests/parity.py --root . --output ../replay --compare ../baseline

Run with the development Playwright browsers, not as part of unittest discovery.
Pass --browser chrome for installed Google Chrome; Playwright Firefox is patched.
"""

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page


def fixture(vault: Path) -> None:
    files = {
        "notes/Lab/Field/Fieldwork.md": """\
---
pinned: true
tags: [survey]
---

# Fieldwork

The route is in [[Atlas]]. Measure $x^2 + y^2$.

![Marker](assets/marker.svg)

```python
def area(x):
    return x ** 2
```

| Site | Count |
| --- | --- |
| North | 12 |

- [x] Map the trail
- [ ] Take samples
""",
        "assets/marker.svg": """\
<svg xmlns="http://www.w3.org/2000/svg" width="80" height="32">
<circle cx="40" cy="16" r="12" fill="#4686bb"/></svg>
""",
        "notes/Slate.md": "# Slate\n\nDraft text\n",
        "notes/Atlas.board.json": """\
{
  "version": 1, "title": "Atlas",
  "nodes": [
    {"id":"q","title":"Which path?","state":"question","x":0,"y":0,"body":"Compare routes."},
    {"id":"d","title":"Go north","state":"decision","x":410,"y":0,"body":"See [[Fieldwork]]."}
  ],
  "edges": [{"from":"d","to":"q","kind":"settles"}]
}
""",
    }
    for index, (name, content) in enumerate(files.items()):
        path = vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        timestamp = 1704067200 + index * 86400
        os.utime(path, (timestamp, timestamp))


def tree(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def save(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


@contextmanager
def server(root: Path, run: Path, vault: Path) -> Iterator[str]:
    host = "127.0.0.1"
    with socket.socket() as sock:
        sock.bind((host, 0))
        port = sock.getsockname()[1]
    home = run / "home"
    config = home / ".config/folio/config.json"
    config.parent.mkdir(parents=True)
    save(config, {"vault_path": str(home / "configured")})
    command = [
        sys.executable,
        "-E",
        "-B",
        "folio-app",
        "serve",
        "--host",
        host,
        "--port",
        str(port),
        "--vault",
        str(vault),
    ]
    env = dict(
        os.environ,
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        FOLIO_VAULT=str(home / "environment"),
        TZ="UTC",
        LC_ALL="C.UTF-8",
    )
    with (
        (run / "server.log").open("w") as log,
        subprocess.Popen(
            command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT
        ) as process,
    ):
        try:
            deadline = time.monotonic() + 15
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    with socket.create_connection((host, port), timeout=0.5):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                raise RuntimeError(f"Server did not start; see {log.name}")
            yield f"http://{host}:{port}"
            if process.poll() is not None:
                raise RuntimeError(f"Server stopped unexpectedly; see {log.name}")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


@contextmanager
def session(browser: Browser, *, disconnected: bool) -> Iterator[Page]:
    context = browser.new_context(
        viewport={"width": 1440, "height": 900},
        device_scale_factor=1,
        locale="en-US",
        timezone_id="UTC",
        color_scheme="light",
        offline=disconnected,
        service_workers="block",
    )
    errors: list[str] = []
    context.on("weberror", lambda event: errors.append(str(event.error)))
    if disconnected:
        context.on(
            "request",
            lambda req: (
                errors.append(req.url)
                if req.url.startswith(("http:", "https:"))
                else None
            ),
        )
    try:
        context.set_default_timeout(7000)
        page = context.new_page()
        page.clock.set_fixed_time("2025-01-01T12:00:00Z")
        yield page
        assert not errors, errors
    finally:
        context.close()


def capture(root: Path, run: Path, browser: Browser) -> None:
    from parity_flows import live, offline

    vault = run / "vault"
    fixture(vault)
    inputs = tree(vault)
    revision = sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    shots = run / "screenshots"
    shots.mkdir()
    with server(root, run, vault) as url, session(browser, disconnected=False) as page:
        page.goto(url)
        pristine = tree(vault)
        assert inputs == {
            k: v for k, v in pristine.items() if not k.startswith("html/")
        }
        save(run / "initial.json", pristine)
        live(page, vault, shots)

    published = tree(vault)
    save(run / "published.json", published)
    with session(browser, disconnected=True) as reader:
        offline(reader, vault, shots)
    assert tree(vault) == published, "Offline reader modified the vault"
    # Generated dates reflect actual save times. Keep exact hashes for review;
    # compare the pristine build, final source bytes and published paths instead.
    save(
        run / "comparison.json",
        {
            "browser": run.name,
            "version": browser.version,
            "platform": platform.system(),
            "playwright": version("playwright"),
            "fixture": revision,
            "screenshots": tree(shots),
            "initial": pristine,
            "published": sorted(published),
            "sources": {
                k: v for k, v in published.items() if not k.startswith("html/")
            },
        },
    )


def differences(run: Path, reference: Path) -> list[str]:
    def load(directory: Path) -> dict[str, object]:
        result: dict[str, object] = json.loads(
            (directory / "comparison.json").read_text()
        )
        return result

    old, new = load(reference), load(run)
    changed: list[str] = []
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        if isinstance(a, dict) and isinstance(b, dict):
            changed.extend(
                f"{key}/{name}"
                for name in sorted(a.keys() | b.keys())
                if a.get(name) != b.get(name)
            )
        elif a != b:
            changed.append(key)
    return changed


def main() -> None:
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    parser.add_argument(
        "--browser", choices=("chromium", "firefox", "chrome"), action="append"
    )
    args = parser.parse_args()
    root = args.root.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True)
    changes: dict[str, list[str]] = {}
    with sync_playwright() as playwright:
        for name in args.browser or ("chromium", "firefox"):
            print(f"Capturing {name} in {output / name}", flush=True)
            engine = playwright.firefox if name == "firefox" else playwright.chromium
            browser = engine.launch(channel="chrome" if name == "chrome" else None)
            try:
                capture(root, output / name, browser)
            finally:
                browser.close()
            if args.compare:
                changes[name] = differences(output / name, args.compare / name)
    if changes:
        save(output / "differences.json", changes)
        if any(changes.values()):
            sys.exit(f"Review differences in {output / 'differences.json'}")


if __name__ == "__main__":
    main()
