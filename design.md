# Folio design

Give each fact one owner. Derive the rest.

## Architecture

| Owner | Responsibility |
| --- | --- |
| `notes.py`, `boards.py`, `documents.py` | Parse a note, board, or read-only diagnostic. |
| `storage.py` | Own source files, revisions, moves, and trash. |
| `library.py` | Derive links, backlinks, search, and paths from one snapshot. |
| `pages.py`, `publish.py` | Render offline pages and install only complete archives. |
| `session.py`, `web.py`, `launch.py` | Manage the active vault, local requests, and CLI. |
| `drafts.js`, `client.js`, `writing.js` | Own draft transitions, navigation, and editing. |
| `viewer.js`, `canvas.js` | Share board navigation. Load editing code only in the live app. |

## Development

Use Python 3.14, the `dev` group in `pyproject.toml`, and Playwright browsers.
Run from `folio/` against disposable vaults only.

```bash
python3 -m unittest discover -s tests
python3 -m mypy folio tests folio-app
python3 -m black --check folio tests folio-app
python3 tests/drafts.py --root .
python3 tests/writing.py --root .
python3 tests/canvas.py --root .
```

Use strict typing and immutable snapshots. Validate external data at entry.
Recheck changing facts at the write boundary. Compare files and browser
behavior with `tests/parity.py`. Test offline with the server stopped.

## Rulings

Numbers are stable code references.

1. Preserve the feature set.
2. Reuse the existing layout, gestures, and assets.
3. Open vaults in place without migration.
4. Preserve workflows and files, not private APIs.
5. Use Python 3.14. Justify new dependencies or build steps.
6. Pause on conflict. Keep the draft until the user chooses copy or reload.
7. Leave unreadable boards untouched and other files usable.
8. Planning only. Superseded by approval of all eight stages.
9. Resolve links by path, title, then basename or slug. Ignore display order.
10. Identify files by full path. Markdown wins a bare same-stem tie.
11. Number archive collisions in sorted order within each namespace.
12. Save `Title (conflict)` beside the original or at the notes root. Number further copies.
13. If the original vanished, offer copy or discard. Never guess where it moved.
14. Serialize writes, check exact bytes, then replace atomically. External writers can still race.
15. Reject malformed boards but accept missing v1 fields.
16. Publish linkable error pages for unreadable files. Retry on refresh.
17. Refuse deletions that would remove unreadable or unrelated files.
18. Remove only recognized tag tokens and metadata. Preserve code and spacing.
19. Save before leaving. Keep drafts in tab memory and warn on close.
20. Share one active vault. Revalidate suspended drafts in their original vault.
21. Keep the last complete archive on failure. Retry publication, not the save.
22. Prefer explicit filenames over stems. Break ties by Unicode code point.
23. A read failure does not prove deletion.
24. Prefer exact path spelling before case-insensitive fallback.
25. Reject duplicate JSON keys and non-finite board numbers.
26. Check lost acknowledgements. Never automatically repeat an uncertain write.
27. Only whitespace-separated hashes close headings. Quote depth stops at 64.
28. Omitted board collections retain their contents. Empty arrays clear them.
