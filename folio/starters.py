"""First-run Markdown files, with the vault creation time as their only input."""

from typing import Final

WELCOME: Final = """---
title: Welcome to Folio
tags: [folio, guide]
pinned: true
created: {now}
updated: {now}
---

# Welcome to Folio

Folio saves your notes as Markdown files in `notes/`. Open `html/index.html` in your vault to read and search them offline.

## Math

Use `$...$` for inline math like $e^{{i\\pi}} + 1 = 0$. For a display equation, type `$$` and press Enter:

$$
\\int_{{-\\infty}}^{{\\infty}} e^{{-x^2}}\\,dx = \\sqrt{{\\pi}}
$$

Click an equation to edit it.

## Try it

- [x] Link to [[Fourier Transform Reference]]
- [ ] Save a note in `inbox` and add a `#tag`
- [ ] Press `Ctrl+K` to find it

## Shortcuts

| Type | Insert |
| :--- | :--- |
| `/` | A block from the menu |
| `[[` | A link to a note or board |
| `[]` followed by a space | A checklist item |

## Code

```python
def gaussian(x: float, sigma: float = 1.0) -> float:
    from math import exp, pi, sqrt
    return exp(-0.5 * (x / sigma) ** 2) / (sigma * sqrt(2 * pi))
```
"""

FOURIER: Final = """---
title: Fourier Transform Reference
tags: [mathematics, reference]
pinned: false
created: {now}
updated: {now}
---

# Fourier Transform Reference

This note links back to [[Welcome to Folio]].

## Continuous Definition

For an integrable function $f \\in L^1(\\mathbb{{R}})$, the continuous Fourier transform is defined as:

$$
\\hat{{f}}(\\xi) = \\int_{{-\\infty}}^{{\\infty}} f(x)\\, e^{{-2\\pi i x \\xi}}\\, dx
$$

And the inverse transform recovers $f(x)$ cleanly:

$$
f(x) = \\int_{{-\\infty}}^{{\\infty}} \\hat{{f}}(\\xi)\\, e^{{2\\pi i x \\xi}}\\, d\\xi
$$

## Key Properties

| Property | Time Domain | Frequency Domain |
| :--- | :--- | :--- |
| Linearity | $a f(x) + b g(x)$ | $a \\hat{{f}}(\\xi) + b \\hat{{g}}(\\xi)$ |
| Time Shift | $f(x - x_0)$ | $e^{{-2\\pi i x_0 \\xi}} \\hat{{f}}(\\xi)$ |
| Parseval's Identity | $\\int |f(x)|^2 dx$ | $\\int |\\hat{{f}}(\\xi)|^2 d\\xi$ |

#analysis #signal-processing
"""
