"""Exercise live and offline boards in a temporary vault.

python3 tests/canvas.py --root .
"""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from playwright.sync_api import Browser, Locator, Page, expect, sync_playwright

from parity import fixture, server, session, tree
from parity_flows import search, switch_source

# The settlement/critique example in test_boards.SpineTests.
_STATUS: Final = """{
  "nodes":[
    {"id":"q","title":"Q","state":"question","status":"receded"},
    {"id":"alt","title":"Alt","state":"decision","status":"resolved"},
    {"id":"c","title":"C","state":"question"},
    {"id":"done","title":"Done","state":"question","status":"resolved"},
    {"id":"mixed","title":"Mixed"},
    {"id":"retired","title":"Retired","status":"receded"},
    {"id":"critic","title":"Critic"},
    {"id":"manual","title":"Manual","status":"receded","spine":true},
    {"id":"d","title":"D","state":"decision","spine":false},
    {"id":"u","title":"U","state":"question","spine":false},
    {"id":"leaf","title":"Leaf"}
  ],
  "edges":[
    {"from":"c","to":"alt","kind":"challenges"},
    {"from":"done","to":"alt","kind":"challenges"},
    {"from":"mixed","to":"alt","kind":"challenges"},
    {"from":"mixed","to":"q","kind":"challenges"},
    {"from":"critic","to":"retired","kind":"challenges"},
    {"from":"leaf","to":"c","kind":"challenges"},
    {"from":"d","to":"q","kind":"settles"},
    {"from":"d","to":"alt","kind":"settles"}
  ]
}"""
_HIDDEN: Final = """{
  "nodes":[{"title":"A","body":"Fallback","status":"resolved"},
           {"title":"B","spine":false}]
}"""
_ROUTES: Final = """{
  "nodes":[
    {"id":"a","title":"Start","x":0,"y":0},
    {"id":"q","title":"Why?","x":0,"y":200,"state":"question"},
    {"id":"d","title":"Choose","x":400,"y":0,"state":"decision"},
    {"id":"e","title":"End","x":800,"y":0},
    {"id":"step","x":400,"y":200,"spine":false},
    {"id":"loop","x":800,"y":200,"spine":false},
    {"id":"alt","x":400,"y":400},
    {"id":"crit","x":0,"y":400},
    {"id":"more","x":800,"y":400,"spine":false}
  ],
  "edges":[
    {"from":"a","to":"q","kind":"raises"},
    {"from":"d","to":"q","kind":"resolves"},
    {"from":"d","to":"step"},
    {"from":"step","to":"loop"},
    {"from":"loop","to":"step"},
    {"from":"loop","to":"e"},
    {"from":"a","to":"step"},
    {"from":"d","to":"alt","kind":"recedes"},
    {"from":"crit","to":"alt","kind":"challenges"},
    {"from":"more","to":"crit","kind":"challenges"}
  ]
}"""
_SVG: Final = '<SVG viewBox="0 0 80 16"><RECT width="50" height="16"/></SVG>'
_BODY: Final = (
    "**Proof** *here* $x^2$ `[[Skip]]` [[Fieldwork|Map]] [[Unwritten]]"
    "\n[Energy $E=mc^2$](https://example.org) [[Fieldwork|$E$]]"
)


def _card(page: Page, key: str) -> Locator:
    return page.locator(f'.board-node[data-id="{key}"]')


def _graphs(page: Page) -> None:
    expect(page.locator(".board-node")).to_have_count(11)
    expect(page.locator('[data-status="resolved"] .node-title')).to_have_text(
        ["Q", "Done"]
    )
    expect(page.locator('[data-status="receded"] .node-title')).to_have_text(
        ["Alt", "C", "Retired", "Manual"]
    )
    page.locator('[data-board-mode="spine"]').click()
    expect(page.locator(".board-node:not(.is-hidden) .node-title")).to_have_text(
        ["Mixed", "Critic", "Manual", "Leaf"]
    )
    search(page, "Hidden")
    expect(page.locator(".board-node")).to_have_count(2)
    page.locator('[data-board-mode="spine"]').click()
    expect(page.locator("[data-spine]")).to_have_count(0)
    expect(page.locator(".mm-node")).to_have_count(2)
    search(page, "Routes")
    expect(page.locator(".board-edge-path")).to_have_count(10)
    page.locator('[data-board-mode="spine"]').click()
    expect(page.locator(".mm-node")).to_have_count(3)
    expect(page.locator(".board-edge-hit")).to_have_count(0)
    # Only A -> D (via the settled question) and D -> E (via a hidden cycle)
    # survive. A -> E is redundant. Measure endpoints in world coordinates.
    shortcuts = page.locator(".is-shortcut")
    expect(shortcuts).to_have_count(2)
    endpoints = shortcuts.evaluate_all("""paths => paths.map(path => [
        path.getPointAtLength(0).x, path.getPointAtLength(path.getTotalLength()).x
    ])""")
    assert endpoints == [[296, 400], [696, 800]], endpoints
    _card(page, "d").locator(".node-title").click()
    expect(page.locator(".is-peeked")).to_have_count(4)
    for key in ("alt", "q", "crit", "more"):
        expect(page.locator(f'.is-peeked.is-lit[data-id="{key}"]')).to_have_count(1)
    expect(shortcuts).to_have_count(1)
    page.keyboard.press("Escape")
    expect(page.locator(".is-peeked")).to_have_count(0)
    expect(shortcuts).to_have_count(2)


def _navigate(page: Page) -> None:
    stage = page.locator(".board-stage")
    world = page.locator(".board-world")
    page.get_by_title("Fit view (0)").click()
    origin = world.get_attribute("style")
    stage.hover(position={"x": 65, "y": 116})
    page.mouse.down()
    page.mouse.move(890, 350, steps=5)
    page.mouse.up()
    assert world.get_attribute("style") != origin
    page.keyboard.press("0")
    assert world.get_attribute("style") == origin
    zoom = page.locator(".board-zoom-readout")
    fitted = zoom.inner_text()
    page.get_by_title("Zoom out").click()
    expect(zoom).not_to_have_text(fitted)
    page.get_by_title("Zoom in").click()
    expect(zoom).to_have_text(fitted)
    page.locator(".board-minimap").click(position={"x": 64, "y": 62})
    assert world.get_attribute("style") != origin
    page.keyboard.press("0")
    stage.dispatch_event("wheel", {"deltaY": -60, "ctrlKey": True})
    expect(zoom).not_to_have_text(fitted)
    page.keyboard.press("0")


def _check_body(page: Page) -> None:
    body = _card(page, "q").locator(".node-body")
    expect(body.locator("strong")).to_have_text("Proof")
    expect(body.locator("em")).to_have_text("here")
    expect(body.locator(":scope > .math-inline .katex")).to_be_visible()
    expect(body.locator("code")).to_have_text("[[Skip]]")
    expect(body.locator(".wiki-link")).to_have_count(3)
    expect(body.locator('a[href="https://example.org"] .katex')).to_be_visible()
    expect(body.locator(".wiki-link .katex")).to_be_visible()


def _drop(card: Locator, name: str) -> None:
    card.evaluate(
        """(node, name) => {
            const dataTransfer = new DataTransfer();
            const image = '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="20"/>';
            dataTransfer.items.add(new File([image], name, {type:"image/svg+xml"}));
            node.dispatchEvent(new DragEvent("drop", {dataTransfer, cancelable:true}));
        }""",
        name,
    )


def _figures(page: Page, q: Locator, d: Locator) -> None:
    # Complete the uploads on the server but defer each response until the
    # next gesture. Arrival order must not decide which illustration wins.
    page.evaluate("""() => {
        const receive = window.fetch;
        window.uploads = [];
        window.fetch = async (...args) => {
            const result = await receive(...args);
            if (args[0] === "/api/assets") {
                await new Promise(release => uploads.push(release));
            }
            return result;
        };
    }""")
    _drop(q, "superseded.svg")
    page.wait_for_function("uploads.length === 1")
    q.click(button="right")
    page.get_by_text("Add Visual…", exact=True).click()
    page.locator("#figureSvgInput").fill(_SVG)
    page.keyboard.press("Control+Enter")
    expect(q.locator(".board-node-figure rect")).to_be_visible()
    _drop(d, "old.svg")
    page.wait_for_function("uploads.length === 2")
    _drop(d, "route.svg")
    page.wait_for_function("uploads.length === 3")
    page.evaluate("uploads.forEach(release => release())")
    expect(d.locator("img")).to_have_attribute("alt", "route")
    expect(q.locator(".board-node-figure rect")).to_be_visible()


def _edit(page: Page, path: Path) -> None:
    q = _card(page, "q")
    d = _card(page, "d")
    stage = page.locator(".board-stage")
    stage.dblclick(position={"x": 230, "y": 158})
    title = page.locator(".node-title-edit")
    expect(title).to_be_focused()
    title.fill("Premise")
    title.press("Enter")
    body = page.locator(".node-body-edit")
    expect(body).to_be_focused()
    body.fill("Not kept")
    body.press("Escape")
    added = page.locator(".board-node").filter(has_text="Premise")
    expect(added.locator(".node-placeholder")).to_be_visible()
    for state in ("question", "decision", "statement"):
        added.locator(".state-dot").click()
        expect(added).to_have_attribute("data-state", state)
    page.keyboard.press("0")
    added.locator(".port-s").drag_to(q)
    expect(page.locator(".board-edge-path.is-selected.kind-leads")).to_have_count(1)
    page.locator('[data-edge-kind="challenges"]').click()
    expect(page.locator(".kind-challenges")).to_have_count(1)
    page.locator('[data-edge-kind="leads"]').click()
    page.keyboard.press("Escape")
    # A straight horizontal SVG path has a zero-height bounding rectangle.
    x, y = page.locator(".board-edge-hit").first.evaluate("""path => {
        const p = path.getPointAtLength(path.getTotalLength() / 2);
        const client = p.matrixTransform(path.getScreenCTM());
        return [client.x, client.y];
    }""")
    page.mouse.click(x, y)
    page.get_by_title("Remove connection").click()
    expect(page.locator(".is-resolves")).to_have_count(0)
    d.locator(".port-w").drag_to(q)
    expect(page.locator(".is-resolves.is-selected")).to_have_count(1)
    d.locator(".port-w").drag_to(q)
    expect(page.locator(".board-edge-path")).to_have_count(2)
    added.click(button="right")
    page.get_by_text("Delete Card", exact=True).click()
    expect(page.locator(".board-edge-path")).to_have_count(1)
    q.locator(".node-body").click()
    body.fill(_BODY)
    body.press("Control+s")
    expect(page.locator("#saveIndicator")).to_have_text("Saved")
    assert json.loads(path.read_bytes())["nodes"][0]["body"] == _BODY
    _check_body(page)
    q.locator(".node-more-btn").click()
    page.get_by_text("Include in Spine", exact=True).click()
    expect(q).to_have_attribute("data-spine", "true")
    _figures(page, q, d)
    page.keyboard.press("0")
    head = d.locator(".node-head")
    rect = head.bounding_box()
    assert rect
    head.hover()
    page.mouse.down()
    page.mouse.move(rect["x"] + rect["width"] / 2 + 26, rect["y"] + 50, steps=5)
    page.mouse.up()
    switch_source(page)
    raw = page.locator("#rawBoardEditor")
    expect(raw).to_be_visible()
    original = path.read_bytes()
    board = json.loads(original)
    assert board["version"] == 1 and board["title"] == "Atlas"
    assert board["edges"] == [{"from": "d", "to": "q", "kind": "settles"}]
    question, decision = board["nodes"]
    assert question["spine"] is True and "status" not in question
    assert question["figure"] == {"svg": _SVG}
    assert decision["x"] > 410 and decision["y"] > 0
    assert decision["figure"]["image"].startswith("assets/")
    valid = raw.input_value()
    invalid = '{"nodes":[{"title":"Do not lose"}],"nodes":[]}'
    raw.fill(invalid)
    switch_source(page)
    expect(page.locator("#toast")).to_contain_text("Duplicate board key")
    expect(raw).to_have_value(invalid)
    assert path.read_bytes() == original
    raw.fill(valid)
    switch_source(page)
    expect(q).to_be_visible()
    expect(d).to_have_css("left", f"{decision['x']}px")
    _check_body(page)
    q.get_by_text("Map", exact=True).click()
    expect(page.locator("#noteTitleInput")).to_have_value("Fieldwork")


def _read_only(page: Page) -> None:
    expect(page.locator(".node-port,.node-more-btn,.board-edge-hit")).to_have_count(0)
    expect(page.locator('[data-board-act="addCard"]')).to_have_count(0)
    page.locator(".board-stage").dblclick(position={"x": 82, "y": 125})
    expect(page.locator(".board-node")).to_have_count(2)
    _card(page, "q").locator(".node-title").click()
    expect(page.locator(".node-title-edit")).to_have_count(0)
    expect(_card(page, "q").locator(".state-dot")).to_be_disabled()
    page.get_by_title("Reset layout").click()


def _exercise(browser: Browser, root: Path, run: Path) -> None:
    vault = run / "vault"
    fixture(vault)
    notes = vault / "notes"
    for name, text in (("Status", _STATUS), ("Hidden", _HIDDEN), ("Routes", _ROUTES)):
        (notes / f"{name}.board.json").write_text(text)
    path = notes / "Atlas.board.json"
    initial = tree(notes)
    with server(root, run, vault) as url, session(browser, disconnected=False) as page:
        page.goto(url)
        expect(page.locator("#noteTitleInput")).to_have_value("Fieldwork")
        search(page, "Status")
        _graphs(page)
        search(page, "Atlas")
        expect(_card(page, "q")).to_have_attribute("data-status", "resolved")
        _navigate(page)
        assert tree(notes) == initial
        _edit(page, path)
        search(page, "Atlas")
        page.locator("#moreActionsBtn").click()
        page.locator("#actTrashNote").click()
        page.locator('[data-view-type="trash"]').click()
        page.locator(".nli-title").click()
        expect(page.locator("#trashedNoteBar")).to_be_visible()
        _read_only(page)
        page.locator("#restoreNoteBtn").click()
        expect(page.locator(".node-port")).to_have_count(8)
        assert path.exists()
    published = tree(vault)
    with session(browser, disconnected=True) as page:
        page.goto((vault / "html/notes/status/index.html").as_uri())
        assert not page.evaluate("navigator.onLine")
        assert page.evaluate("typeof window.FolioCanvas") == "undefined"
        _graphs(page)
        search(page, "Atlas")
        expect(page.locator(".board-title-chip")).to_have_text("Atlas")
        _navigate(page)
        _read_only(page)
        _check_body(page)
        expect(page.locator(".wiki-missing")).to_have_text("Unwritten")
        expect(page.locator(".board-node-figure rect")).to_be_visible()
        page.locator(".board-node-figure img").evaluate("image => image.decode()")
        _card(page, "q").get_by_text("Map", exact=True).click()
        expect(page.locator(".note-title")).to_have_text("Fieldwork")
    assert tree(vault) == published


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--browser", choices=("chromium", "firefox"), action="append")
    args = parser.parse_args()
    os.environ.setdefault(
        "PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache/ms-playwright")
    )
    for name in args.browser or ("chromium", "firefox"):
        with TemporaryDirectory(dir=Path.cwd(), prefix=".canvas-") as folder:
            os.environ.update(HOME=folder, TMPDIR=folder)
            with sync_playwright() as pw:
                engine = pw.firefox if name == "firefox" else pw.chromium
                browser = engine.launch()
                try:
                    print(name, browser.version, flush=True)
                    _exercise(browser, args.root.resolve(), Path(folder))
                finally:
                    browser.close()


if __name__ == "__main__":
    main()
