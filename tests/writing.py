"""Exercise rich Markdown editing with disposable vaults and browser profiles.

Run python3 tests/writing.py --root . from the project directory.
"""

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from playwright.sync_api import Page, expect, sync_playwright

from parity import fixture, server, session
from parity_flows import search, switch_source

_SOURCE: Final = r"""# Slate

## Details

Text  with **bold**, *italic*, ~~strike~~ and [[Atlas|map]].
Next line [link](https://example.org).

> One
>
> **Two**

* apple
* pear

1. first
2. next

- [x] done
- [ ] pending

```python
keep  #topic intact
print("[[not a link]] $x$")
```

$$
|x|^2
$$

![Marker](assets/marker.svg)

| Math | Code | Literal |
| :--- | :---: | ---: |
| $|x|$ | `a|b` | left\|right |

Draft
"""


def _round_trip(page: Page, note: Path) -> None:
    editor = page.locator("#wysiwygEditor")
    expect(editor.locator("h2")).to_have_text("Details")
    expect(editor.locator(".math-block .katex")).to_be_visible()
    expect(editor.locator(".wiki-link")).to_have_text("map")
    expect(editor.locator("td")).to_have_count(3)
    expect(editor.locator("td .katex")).to_be_visible()
    assert note.read_text() == _SOURCE
    editor.locator(".task-checkbox").first.click()
    editor.locator("td").last.click()
    page.keyboard.press("End")
    page.keyboard.type("!")
    page.keyboard.press("Control+s")
    expect(page.locator("#saveIndicator")).to_have_text("Saved")
    changed = _SOURCE.replace("[x]", "[ ]").replace("right |", "right! |")
    assert note.read_text() == changed, note.read_text()
    switch_source(page)
    expect(page.locator("#rawMdEditor")).to_be_visible()
    expect(page.locator("#rawMdEditor")).to_have_value(changed)
    switch_source(page)
    expect(editor).to_be_visible()
    expect(editor.locator(".task-checkbox").first).not_to_be_checked()
    expect(editor.locator("td").last).to_have_text("left|right!")


def _keyboard(page: Page, note: Path) -> None:
    editor = page.locator("#wysiwygEditor")
    keys = page.keyboard
    page.locator("#noteTitleInput").press("Enter")
    expect(editor).to_be_focused()
    keys.press("Control+End")
    keys.press("Enter")
    keys.type("## Field")
    expect(editor.locator("h2").last).to_have_text("Field")
    keys.press("Enter")
    keys.type("[] first")
    keys.press("Enter")
    keys.type("second")
    keys.press("Enter")
    keys.press("Enter")
    keys.type("```js")
    keys.press("Enter")
    keys.type("one")
    keys.press("Enter")
    keys.press("Tab")
    keys.type("$x$ [[No]]")
    expect(page.locator("#wikiPopover")).to_be_hidden()
    keys.press("Control+Enter")
    keys.type("Value $y$[[Field")
    expect(page.locator("#wikiPopover")).to_be_visible()
    keys.press("Enter")
    expect(editor.locator(".wiki-link").last).to_have_text("Fieldwork")
    keys.type("after")
    keys.press("Enter")
    keys.type("$$")
    keys.press("Enter")
    equation = page.locator("#mathInput")
    expect(equation).to_be_focused()
    equation.fill(r"\sqrt{x}")
    keys.press("Control+Enter")
    expect(editor.locator(".math-block").last).to_have_attribute(
        "data-latex", r"\sqrt{x}"
    )
    keys.type("---")
    keys.press("Enter")
    keys.type("/tab")
    expect(page.locator("#slashMenu")).to_be_visible()
    keys.press("Enter")
    table = editor.locator("table").last
    expect(table.locator("td")).to_have_count(6)
    keys.press("Tab")
    keys.press("Shift+Tab")
    assert page.evaluate("getSelection().anchorNode.textContent") == "Header 1"
    table.locator("td").last.click()
    keys.press("Tab")
    keys.type("extra")
    expect(table.locator("td").nth(6)).to_have_text("extra")
    page.locator('[data-tbl="addCol"]').click()
    expect(table.locator("th")).to_have_count(4)
    table.locator("th").nth(1).click()
    page.locator('[data-tbl="delCol"]').click()
    expect(table.locator("th")).to_have_count(3)
    keys.press("Control+s")
    expect(page.locator("#saveIndicator")).to_have_text("Saved")
    text = note.read_text()
    assert "## Field\n\n- [ ] first\n- [ ] second" in text, text
    assert "```js\none\n  $x$ [[No]]\n```" in text, text
    assert "Value $y$ [[Fieldwork]] after" in text, text
    assert "$$\n\\sqrt{x}\n$$\n\n---\n\n| Header 1" in text, text
    assert "| extra |" in text
    assert "/tab" not in text


def _clipboard(page: Page, note: Path) -> None:
    editor = page.locator("#wysiwygEditor")
    editor.locator("p").last.click()
    editor.evaluate("""node => {
        const clipboardData = new DataTransfer();
        clipboardData.setData("text/plain", "Only plain");
        clipboardData.setData("text/html", "<b>Other text</b>");
        const paste = new Event("paste", {cancelable:true});
        Object.defineProperty(paste, "clipboardData", {value:clipboardData});
        node.dispatchEvent(paste);
    }""")
    expect(editor).to_contain_text("Only plain")
    expect(editor).not_to_contain_text("Other text")
    editor.evaluate("""node => {
        const dataTransfer = new DataTransfer();
        const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="20"/>';
        dataTransfer.items.add(new File([svg], "sample.svg", {type:"image/svg+xml"}));
        node.dispatchEvent(new DragEvent("drop", {dataTransfer, cancelable:true}));
    }""")
    expect(editor.locator("figcaption").last).to_have_text("sample")
    editor.locator("figcaption").last.fill("My caption")
    page.keyboard.press("Control+s")
    expect(page.locator("#saveIndicator")).to_have_text("Saved")
    text = note.read_text()
    assert "Only plain\n\n![My caption](assets/" in text, text
    assert "/vault-assets/" not in text
    switch_source(page)
    expect(page.locator("#rawMdEditor")).to_be_visible()
    switch_source(page)
    expect(editor).to_be_visible()
    expect(editor.locator("figcaption").last).to_have_text("My caption")
    expect(editor.locator("pre").last).to_have_text("one\n  $x$ [[No]]")
    expect(editor.locator("table").last.locator("td")).to_have_count(9)


def _selection(page: Page, note: Path) -> None:
    editor = page.locator("#wysiwygEditor")
    keys = page.keyboard
    editor.locator("p").filter(has_text="Draft").click()
    keys.press("Home")
    for _ in "Draft":
        keys.press("Shift+ArrowRight")
    page.locator('[data-cmd="inlineMath"]').click()
    equation = page.locator("#mathInput")
    expect(equation).to_be_focused()
    expect(equation).to_have_value("Draft")
    equation.fill("c^2")
    page.locator("#mathApplyBtn").click()
    expect(editor).to_be_focused()
    keys.type("suffix")
    editor.locator('[data-latex="c^2"]').click()
    expect(equation).to_be_focused()
    equation.fill("c^3")
    keys.press("Control+Enter")
    keys.press("Control+s")
    expect(page.locator("#saveIndicator")).to_have_text("Saved")
    text = note.read_text()
    assert "$c^3$ suffix" in text and "Draft" not in text, text
    editor.locator("p").last.click()
    keys.type("/check")
    expect(page.locator("#slashMenu")).to_be_visible()
    keys.press("Escape")
    expect(page.locator("#slashMenu")).to_be_hidden()
    expect(editor).to_be_focused()
    editor.locator(".wiki-link").first.click()
    expect(page.locator("#boardTitleInput")).to_have_value("Atlas")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--browser", choices=("chromium", "firefox"), action="append")
    args = parser.parse_args()
    os.environ.setdefault(
        "PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache/ms-playwright")
    )
    for name in args.browser or ("chromium", "firefox"):
        with TemporaryDirectory(dir=Path.cwd(), prefix=".writing-") as folder:
            run = Path(folder)
            vault = run / "vault"
            fixture(vault)
            note = vault / "notes/Slate.md"
            note.write_text(_SOURCE)
            os.environ.update(HOME=folder, TMPDIR=folder)
            with (
                server(args.root.resolve(), run, vault) as url,
                sync_playwright() as pw,
            ):
                engine = pw.chromium if name == "chromium" else pw.firefox
                browser = engine.launch()
                print(name, browser.version, flush=True)
                with session(browser, disconnected=False) as page:
                    page.goto(url)
                    expect(page.locator("#noteTitleInput")).to_have_value("Fieldwork")
                    search(page, "Slate")
                    _round_trip(page, note)
                    _keyboard(page, note)
                    _clipboard(page, note)
                    _selection(page, note)
                browser.close()


if __name__ == "__main__":
    main()
