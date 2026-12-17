/* All URLs are relative to this page. The index is a local script, not a fetch. */
(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const root = window.__FOLIO_ROOT__;
  const appearance = document.documentElement.dataset;
  const sidebar = document.body.classList;
  const mobile = matchMedia("(max-width: 820px)");

  function preference(key, value) {
    try {
      if (value === undefined) return localStorage.getItem(key);
      localStorage.setItem(key, value);
    } catch {
      // Local files can have no storage origin; the current page still works.
    }
  }

  const saved = preference("folio-theme");
  if (saved === "dark" || saved === "light") appearance.theme = saved;
  byId("themeToggle").onclick = () => {
    const dark = appearance.theme ? appearance.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    appearance.theme = dark ? "light" : "dark";
    preference("folio-theme", appearance.theme);
  };

  const collapsed = "folio-sidebar-collapsed";
  if (!mobile.matches && preference(collapsed) === "1") sidebar.add("sidebar-collapsed");
  byId("sidebarToggle").onclick = () => {
    if (mobile.matches) sidebar.toggle("sidebar-open-mobile");
    else preference(collapsed, sidebar.toggle("sidebar-collapsed") ? "1" : "0");
  };
  function score(query, text) {
    if (!query) return 1;
    const value = text.toLowerCase();
    const index = value.indexOf(query);
    if (index === 0) return value === query ? 100 : 80;
    if (index > 0) return Math.max(20, 60 - index);
    let cursor = 0;
    for (const letter of query) {
      const pos = value.indexOf(letter, cursor);
      if (pos < 0) return 0;
      cursor = pos + letter.length;
    }
    return 20;
  }

  function matches(text) {
    if (!window.__FOLIO_INDEX__) return [];
    const { notes, folders, tags } = window.__FOLIO_INDEX__;
    const query = text.trim().toLowerCase();
    const tagOnly = query.startsWith("#");
    const folderOnly = query.startsWith("in:");
    const found = [];
    if (!tagOnly && !folderOnly) {
      for (const note of notes) {
        const details = [note.excerpt, note.searchText, note.tags.join(" "), note.folder, note.headings.join(" ")];
        const rank = Math.max(2 * score(query, note.title), score(query, details.join(" ")));
        if (!rank) continue;
        const meta = [note.kind === "board" && "Board", note.folder, note.tags.map(t => "#" + t).join(" ")];
        found.push({
          title: note.title, sub: meta.filter(Boolean).join(" · ") || note.excerpt || "Note",
          rank: rank + (note.pinned ? 5 : 0), url: note.relUrl,
        });
      }
    }
    function group(items, name, prefix, label) {
      const filtered = query.startsWith(prefix);
      const term = filtered ? query.slice(prefix.length).trim() : query;
      for (const item of items) {
        const rank = score(term, item[name]);
        if (!rank) continue;
        const count = `${item.count} note${item.count === 1 ? "" : "s"}`;
        found.push({
          title: (name === "tag" ? "#" : "") + item[name],
          sub: filtered ? (name === "tag" ? count : "Folder · " + count) : label,
          rank: rank + (filtered ? 10 : 0), url: item.relUrl,
        });
      }
    }
    if (query && !tagOnly) group(folders, "path", "in:", "Folder");
    if (query && !folderOnly) group(tags, "tag", "#", "Tag");
    return found.sort((a, b) => b.rank - a.rank).slice(0, 14);
  }

  const modal = byId("cmdBackdrop");
  const results = byId("cmdResults");
  const input = byId("cmdInput");
  function line(style, text) {
    const el = document.createElement("div");
    el.className = style;
    el.textContent = text;
    return el;
  }
  function render() {
    const rows = matches(input.value).map(({ title, sub, url }) => {
      const link = document.createElement("a");
      link.className = "cmd-item";
      link.href = root + url;
      const body = document.createElement("div");
      body.append(line("cmd-item-title", title), line("cmd-item-sub", sub));
      link.append(body);
      return link;
    });
    if (rows.length) rows[0].classList.add("is-selected");
    else rows.push(line("cmd-empty", "No matching notes, folders, or tags."));
    results.replaceChildren(...rows);
    results.scrollTop = 0;
  }
  function toggle() {
    if (!modal.classList.toggle("is-open")) return;
    input.value = "";
    render();
    input.focus();
  }
  byId("searchTrigger").onclick = toggle;
  modal.onclick = event => { if (event.target === modal) toggle(); };
  input.oninput = render;
  document.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      toggle();
      return;
    }
    if (!modal.classList.contains("is-open")) return;
    if (event.key === "Escape") return toggle();
    const current = results.querySelector(".is-selected");
    if (!current) return;
    if (event.key === "Enter") return current.click();
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const next = event.key === "ArrowDown"
      ? current.nextElementSibling || results.firstElementChild
      : current.previousElementSibling || results.lastElementChild;
    current.classList.remove("is-selected");
    next.classList.add("is-selected");
    next.scrollIntoView({ block: "nearest" });
  });

  // Navigation is independent of optional rendering enhancements.
  document.querySelectorAll("pre code").forEach(block => window.hljs?.highlightElement(block));
  for (const formula of document.querySelectorAll("[data-latex]")) {
    window.katex?.render(formula.dataset.latex, formula, {
      displayMode: formula.classList.contains("math-block"), throwOnError: false,
    });
  }
})();
