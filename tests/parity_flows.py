"""Shared browser steps. Drive controls, not Folio's internal JS or HTTP API."""

import json
from pathlib import Path
from typing import Literal

from playwright.sync_api import Page, expect


def matrix(page: Page, shots: Path, surface: str, widths: tuple[int, ...]) -> None:
    page.mouse.move(0, 0)
    page.evaluate("document.documentElement.removeAttribute('data-theme')")
    for theme in ("light", "dark"):
        page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
        for width in widths:
            page.set_viewport_size({"width": width, "height": 900})
            fonts: list[str] = page.evaluate("""async () => {
                await document.fonts.ready;
                return [...document.fonts].filter(f => f.status === 'loaded')
                    .map(f => `${f.family} ${f.style} ${f.weight}`).sort();
            }""")
            assert any("Latin Modern" in font for font in fonts), fonts
            name = f"{surface}-{theme}-{width}x900"
            page.screenshot(path=shots / f"{name}.png", animations="disabled")
            metadata = dict(
                width=width,
                height=900,
                scale=page.evaluate("devicePixelRatio"),
                fonts=fonts,
                theme=theme,
                surface=surface,
            )
            (shots / f"{name}.json").write_text(json.dumps(metadata, indent=2) + "\n")
    page.set_viewport_size({"width": 1440, "height": 900})
    page.emulate_media(color_scheme="light")


def search(page: Page, title: str) -> None:
    page.keyboard.press("Control+k")
    search_box = page.locator("#cmdInput")
    expect(search_box).to_be_focused()
    search_box.fill(title)
    page.locator("#cmdResults").get_by_text(title, exact=True).first.click()


def switch_source(page: Page) -> None:
    page.locator("#moreActionsBtn").click()
    page.locator("#actRawMd").click()


def board(page: Page, mode: Literal["live", "offline"], shots: Path) -> None:
    question = page.locator('.board-node[data-id="q"]')
    expect(question).to_have_attribute("data-status", "resolved")
    page.get_by_title("Fit view (0)").click()
    matrix(page, shots, mode + "-board", (1440,))
    zoom = page.locator(".board-zoom-readout")
    fitted = zoom.inner_text()
    page.get_by_title("Zoom in").click()
    expect(zoom).not_to_have_text(fitted)
    page.locator(".board-minimap").click()
    page.get_by_role("button", name="Spine", exact=True).click()
    expect(question).to_have_css("opacity", "0")
    page.get_by_text("Go north", exact=True).click()
    expect(question).to_have_css("opacity", "0.92")
    page.get_by_role("button", name="Web", exact=True).click()


def live(page: Page, vault: Path, shots: Path) -> None:
    title = page.locator("#noteTitleInput")
    expect(title).to_have_value("Fieldwork")
    expect(page.locator("#backlinksGrid")).to_contain_text("Atlas")
    expect(page.locator("#wysiwygEditor .katex")).to_be_visible()
    matrix(page, shots, "live", (1440, 719, 720, 721, 959, 960, 961))
    page.locator("#themeToggleBtn").click()
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(title).to_have_value("Fieldwork")
    page.locator("#themeToggleBtn").click()
    keys = page.keyboard
    keys.press("Control+\\")
    expect(page.locator("#sidebar")).to_have_css("opacity", "0")
    keys.press("Control+\\")
    keys.press("Control+Shift+f")
    expect(page.locator("#noteListPane")).to_have_css("opacity", "0")
    keys.press("Control+Shift+f")
    keys.press("Control+k")
    expect(page.locator("#cmdInput")).to_be_focused()
    keys.press("Escape")
    expect(page.locator("#cmdModal")).to_be_hidden()
    page.locator('[data-view-type="boards"]').click()
    page.locator(".nli-title").click()
    board(page, "live", shots)
    decision = page.locator('.board-node[data-id="d"]')
    decision.locator(".node-head").hover()
    page.mouse.down()
    rect = decision.locator(".node-head").bounding_box()
    assert rect is not None
    page.mouse.move(rect["x"] + rect["width"] / 2 + 25, rect["y"] + 50, steps=5)
    page.mouse.up()
    switch_source(page)
    raw_board = page.locator("#rawBoardEditor")
    expect(raw_board).to_be_visible()
    path = vault / "notes/Atlas.board.json"
    saved = path.read_bytes()
    assert json.loads(saved)["nodes"][1]["x"] > 410
    valid = raw_board.input_value()
    raw_board.fill('{"nodes":[')
    keys.press("Control+s")
    expect(page.locator("#toast")).to_contain_text("Invalid JSON")
    expect(raw_board).to_have_value('{"nodes":[')
    assert path.read_bytes() == saved
    raw_board.fill(valid)
    switch_source(page)
    expect(decision).to_be_visible()
    search(page, "Slate")
    expect(title).to_have_value("Slate")
    title.press("Enter")
    editor = page.locator("#wysiwygEditor")
    expect(editor).to_be_focused()
    keys.press("Control+Home")
    for _ in "Draft":
        keys.press("Shift+ArrowRight")
    assert page.evaluate("getSelection().toString()") == "Draft"
    page.locator('[data-cmd="bold"]').click()
    expect(editor.locator("b, strong")).to_have_text("Draft")
    expect(page.locator("#saveIndicator")).to_have_text("Saved")
    note = vault / "notes/Slate.md"
    assert "**Draft** text" in note.read_text()
    switch_source(page)
    raw = page.locator("#rawMdEditor")
    expect(raw).to_be_visible()
    raw.fill(raw.input_value().rstrip() + "\n\nRaw addition")
    keys.press("Control+s")
    expect(page.locator("#saveIndicator")).to_have_text("Saved")
    assert "Raw addition" in note.read_text()
    switch_source(page)
    expect(editor).to_contain_text("Raw addition")
    page.locator("#moreActionsBtn").click()
    with page.expect_popup() as popup:
        page.locator("#actViewHtml").click()
    expect(popup.value.locator("main")).to_contain_text("Raw addition")
    popup.value.close()


def offline(page: Page, vault: Path, shots: Path) -> None:
    page.goto((vault / "html/index.html").as_uri())
    assert not page.evaluate("navigator.onLine")
    page.locator(".note-card-title").filter(has_text="Fieldwork").click()
    expect(page.locator(".note-title")).to_have_text("Fieldwork")
    expect(page.locator(".katex")).to_be_visible()
    expect(page.locator("pre .hljs-keyword").first).to_be_visible()
    page.locator("img").evaluate("image => image.decode()")
    matrix(page, shots, "offline", (1440, 819, 820, 821))
    page.locator("#searchTrigger").click()
    query = page.locator("#cmdInput")
    query.fill("in:lab/field")
    first = page.locator("#cmdResults .is-selected")
    expect(first).to_contain_text("Lab/Field")
    expect(first).to_have_attribute("href", "../../../../folders/lab/field/index.html")
    query.fill("#survey")
    expect(first).to_contain_text("#survey")
    expect(first).to_have_attribute("href", "../../../../tags/survey/index.html")
    query.press("Escape")
    page.locator(".wiki-link").click()
    moved = json.loads((vault / "notes/Atlas.board.json").read_text())["nodes"][1]
    expect(page.locator('.board-node[data-id="d"]')).to_have_css(
        "left", f"{moved['x']}px"
    )
    board(page, "offline", shots)
    expect(page.locator(".node-port")).to_have_count(0)
    page.locator(".board-stage").dblclick(position={"x": 100, "y": 150})
    expect(page.locator(".board-node")).to_have_count(2)
    search(page, "Slate")
    expect(page.locator("main")).to_contain_text("Raw addition")
    expect(page.locator("main strong")).to_have_text("Draft")
