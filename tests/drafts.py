"""Exercise concurrent edits and draft recovery in a temporary vault.

python3 tests/drafts.py --root .
"""

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import (
    APIResponse,
    Browser,
    Page,
    Route,
    expect,
    sync_playwright,
)

from parity import fixture, server, session
from parity_flows import switch_source


def _open(page: Page, identity: str) -> None:
    page.locator(f'[data-note-id="{identity}"]').click()


def _save(page: Page) -> None:
    page.keyboard.press("Control+s")


def _saved(page: Page) -> None:
    expect(page.locator("#saveIndicator")).to_have_text("Saved")


def _warns(page: Page) -> bool:
    return (
        page.evaluate(
            """() => !dispatchEvent(new Event('beforeunload', { cancelable: true }))"""
        )
        is True
    )


def _lose_reply(page: Page) -> None:
    """Drop a successful PUT reply without replaying it via another HTTP client."""
    page.evaluate("""() => {
        const receive = window.fetch;
        window.fetch = async (url, init) => {
            if (init?.method !== 'PUT' || url !== '/api/notes') return receive(url, init);
            window.fetch = receive;
            const reply = await receive(url, init);
            if (!reply.ok) return reply;
            await reply.arrayBuffer();
            throw new TypeError('Connection lost after persistence');
        };
    }""")


@contextmanager
def _hold(page: Page, pattern: str) -> Iterator[None]:
    """Hold one response after the real server has completed the request."""
    held: list[tuple[Route, APIResponse]] = []
    page.evaluate("window.responseHeld = false")

    def delay(route: Route) -> None:
        held.append((route, route.fetch()))
        page.evaluate("window.responseHeld = true")

    page.route(pattern, delay, times=1)
    try:
        yield
    finally:
        ((route, response),) = held
        route.fulfill(response=response)


def _late_edits(page: Page, notes: Path) -> None:
    title = page.locator("#noteTitleInput")
    board = page.locator("#boardTitleInput")
    with _hold(page, "**/api/notes?*"):
        _open(page, "Slate.md")
        page.wait_for_function("window.responseHeld")
        _open(page, "Atlas.board.json")
        expect(board).to_have_value("Atlas")
    expect(board).to_be_visible()
    _open(page, "Slate.md")
    expect(title).to_have_value("Slate")
    switch_source(page)
    raw = page.locator("#rawMdEditor")
    expect(raw).to_be_visible()
    with _hold(page, "**/api/notes"):
        title.fill("Renamed")
        _save(page)
        page.wait_for_function("window.responseHeld")
        assert (notes / "Renamed.md").exists()
        raw.fill("Typing after rename")
        raw.press("ArrowLeft")
        position = raw.evaluate("el => el.selectionStart")
        assert _warns(page)
        _open(page, "Atlas.board.json")
        expect(raw).to_have_value("Typing after rename")
        assert raw.evaluate("el => el.selectionStart") == position
    expect(board).to_be_visible()
    assert not _warns(page)
    renamed = notes / "Renamed.md"
    assert not (notes / "Slate.md").exists()
    assert "Typing after rename" in renamed.read_text()
    _open(page, "Renamed.md")
    expect(title).to_have_value("Renamed")
    _lose_reply(page)
    title.fill("Acknowledged")
    with page.expect_request("**/api/outcome?*"):
        _save(page)
    _saved(page)
    assert not renamed.exists()
    title.fill("Slate")
    _save(page)
    _saved(page)
    assert "Typing after rename" in (notes / "Slate.md").read_text()
    assert not (notes / "Acknowledged.md").exists()


def _invalid_board(page: Page, notes: Path) -> None:
    _open(page, "Atlas.board.json")
    expect(page.locator("#boardTitleInput")).to_be_visible()
    switch_source(page)
    raw = page.locator("#rawBoardEditor")
    path = notes / "Atlas.board.json"
    before = path.read_bytes()
    good = raw.input_value()
    duplicate = '{"nodes":[{"title":"Keep me"}],"nodes":[]}'
    raw.fill(duplicate)
    switch_source(page)
    expect(page.locator("#toast")).to_contain_text("Duplicate board key")
    expect(raw).to_have_value(duplicate)
    assert _warns(page)
    for selector in ('[data-note-id="Slate.md"]', "#newNoteBtn"):
        with page.expect_response("**/api/notes") as reply:
            page.locator(selector).click()
        assert reply.value.status == 400
        expect(raw).to_be_visible()
        expect(raw).to_have_value(duplicate)
    assert before == path.read_bytes()
    assert not (notes / "Untitled.md").exists()
    raw.fill(good)
    switch_source(page)
    expect(page.locator(".board-node").first).to_be_visible()


def _conflict(page: Page, notes: Path) -> None:
    _open(page, "Slate.md")
    title = page.locator("#noteTitleInput")
    expect(title).to_have_value("Slate")
    switch_source(page)
    raw = page.locator("#rawMdEditor")
    raw.fill("Keep my text")
    source = notes / "Slate.md"
    source.write_text("# Changed outside Folio\n")
    _save(page)
    other = page.locator("#dialogAlternateBtn")
    confirm = page.locator("#dialogConfirmBtn")
    expect(other).to_have_text("Reload")
    page.keyboard.press("Escape")
    assert _warns(page)
    _save(page)
    expect(other).to_be_visible()
    page.locator("#dialogCancelBtn").click()
    # The original title fits NAME_MAX, but not the longer conflict stem.
    title.fill("a" * 240)
    _save(page)
    confirm.click()
    expect(page.locator("#toast")).to_contain_text("Copy failed")
    expect(raw).to_have_value("Keep my text")
    page.keyboard.press("Escape")
    title.fill("Slate")
    raw.fill("Newer draft")
    expect(page.locator("#dialogModal")).to_be_hidden()
    (notes / "Slate (conflict).board.json").write_text("{}")
    _save(page)
    expect(other).to_be_visible()
    _lose_reply(page)
    page.route(
        "**/api/outcome?*",
        lambda route: route.fulfill(status=404, json={"error": "Outcome unavailable"}),
        times=1,
    )
    with page.expect_request("**/api/outcome?*"):
        confirm.click()
    expect(page.locator("#saveIndicator")).to_contain_text("uncertain")
    expect(page.locator('[data-note-id="Slate (conflict) 2.md"]')).to_be_visible()
    assert _warns(page)
    raw.fill("Typed after losing the copy acknowledgement")
    _save(page)
    expect(title).to_have_value("Slate (conflict) 2")
    _saved(page)
    expect(raw).to_have_value("Typed after losing the copy acknowledgement")
    assert not _warns(page)
    assert source.read_text() == "# Changed outside Folio\n"
    copies = tuple(notes.glob("Slate (conflict)*.md"))
    (copy,) = copies
    assert copy.read_text().strip() == (
        "# Slate (conflict) 2\n\nTyped after losing the copy acknowledgement"
    )
    raw.fill("Unsaved after copy")
    copy.unlink()
    _save(page)
    expect(other).to_contain_text("Discard")
    copy.write_text("# Returned\n")
    other.click()
    expect(other).to_have_text("Reload")
    expect(raw).to_have_value("Unsaved after copy")
    copy.unlink()
    other.click()
    expect(other).to_contain_text("Discard")
    other.click()
    expect(page.locator("#editorEmpty")).to_be_visible()
    assert not copy.exists()
    assert not _warns(page)


def _diagnostic(page: Page, notes: Path) -> None:
    _open(page, "Atlas.board.json")
    title = page.locator("#boardTitleInput")
    title.fill("Do not overwrite")
    board = notes / "Atlas.board.json"
    board.write_text('{"nodes":[')
    _save(page)
    page.locator("#dialogAlternateBtn").click()
    expect(page.locator(".empty-caption")).to_contain_text("Read only")
    expect(page.locator("#boardWorkspace")).to_be_hidden()
    expect(page.locator("#moreActionsBtn")).to_be_hidden()
    _save(page)
    assert board.read_text() == '{"nodes":['
    board.write_text('{"title":"Repaired","nodes":[]}')
    expect(title).to_have_value("Repaired", timeout=9000)
    board.unlink()
    expect(page.locator("#editorEmpty")).to_be_visible(timeout=9000)


def _uncertain(page: Page, notes: Path) -> None:
    _open(page, "Slate.md")
    expect(page.locator("#noteTitleInput")).to_have_value("Changed outside Folio")
    _lose_reply(page)
    page.route(
        "**/api/outcome?*",
        lambda route: route.fulfill(status=404, json={"error": "Outcome unavailable"}),
        times=1,
    )
    title = page.locator("#noteTitleInput")
    title.fill("Unknown")
    _save(page)
    expect(page.locator("#saveIndicator")).to_contain_text("uncertain")
    expect(page.locator('[data-note-id="Unknown.md"]')).to_be_visible()
    assert (notes / "Unknown.md").exists()
    assert _warns(page)
    _open(page, "Lab/Field/Fieldwork.md")
    expect(title).to_have_value("Unknown")
    with page.expect_request("**/api/outcome?*"):
        _save(page)
    _saved(page)
    assert not _warns(page)


def _refresh(page: Page, notes: Path) -> None:
    source = notes / "Unknown.md"
    editor = page.locator("#wysiwygEditor")
    editor.locator("p").first.click()
    with page.expect_response("**/api/build"):
        _save(page)
    expect(page.locator("#toast")).to_have_text("Archive rebuilt")
    expect(editor).to_be_focused()
    source.write_text("# External change\n\nBefore explicit save")
    with page.expect_response("**/api/build"):
        _save(page)
    expect(page.locator("#noteTitleInput")).to_have_value("External change")
    assert source.read_text() == "# External change\n\nBefore explicit save"
    page.locator("#insertMenuTrigger").click()
    page.locator("#slashMenu").get_by_text("Display Equation").click()
    expect(page.locator("#mathModal")).to_be_visible()
    with page.expect_response("**/api/bootstrap"):
        source.write_text("# Another change\n\nWhile a sheet was open")
    page.keyboard.press("Escape")
    expect(page.locator("#noteTitleInput")).to_have_value(
        "Another change", timeout=9000
    )


def _switch(page: Page, vault: Path) -> None:
    page.locator("#settingsBtn").click()
    page.locator("#vaultPathInput").fill(str(vault))
    page.locator("#saveVaultPathBtn").click()


def _two_tabs(page: Page, peer: Page, vault: Path) -> None:
    original = vault / "notes/Unknown.md"
    remote = vault.parent / "other"
    (remote / "notes").mkdir(parents=True)
    unrelated = remote / "notes/Unknown.md"
    unrelated.write_text("# Other vault\n")
    peer.goto(page.url)
    expect(peer.locator("#noteTitleInput")).to_have_value("Fieldwork")
    title = page.locator("#noteTitleInput")
    title.fill("Pending")
    original.write_text("# Back on disk\n")
    _save(page)
    expect(page.locator("#dialogAlternateBtn")).to_be_visible()
    page.keyboard.press("Escape")
    _switch(peer, remote)
    expect(peer.locator("#noteTitleInput")).to_have_value("Other vault")
    page.bring_to_front()
    expect(page.locator("#dialogTitle")).to_have_text("Vault changed", timeout=9000)
    expect(title).to_have_value("Pending")
    page.locator("#dialogConfirmBtn").click()
    expect(page.locator("#dialogAlternateBtn")).to_have_text("Reload")
    assert _warns(page)
    page.locator("#dialogAlternateBtn").click()
    expect(title).to_have_value("Back on disk")
    assert not _warns(page)
    assert original.read_text() == "# Back on disk\n"
    assert unrelated.read_text() == "# Other vault\n"
    assert not (remote / "notes/Pending.md").exists()


def _run(root: Path, browser: Browser) -> None:
    with TemporaryDirectory(dir=".") as folder:
        run = Path(folder).resolve()
        vault = run / "vault"
        notes = vault / "notes"
        fixture(vault)
        with (
            server(root, run, vault) as url,
            session(browser, disconnected=False) as page,
        ):
            page.goto(url)
            expect(page.locator("#noteTitleInput")).to_have_value("Fieldwork")
            _late_edits(page, notes)
            _invalid_board(page, notes)
            _conflict(page, notes)
            _diagnostic(page, notes)
            _uncertain(page, notes)
            _refresh(page, notes)
            _two_tabs(page, page.context.new_page(), vault)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--browser", choices=("chromium", "firefox"), action="append")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        for name in args.browser or ("chromium", "firefox"):
            engine = playwright.chromium if name == "chromium" else playwright.firefox
            browser = engine.launch()
            try:
                _run(args.root.resolve(), browser)
                print(f"Draft checks passed: {name} {browser.version}")
            finally:
                browser.close()


if __name__ == "__main__":
    main()
