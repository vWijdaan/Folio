/* Browser shell. The editors own the caret and canvas; FolioDrafts owns saves. */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const on = (id, event, fn) => $(id).addEventListener(event, fn);
  const click = (id, fn) => on(id, "click", fn);
  const show = (id, visible) => { $(id).hidden = !visible; };
  const label = (id, value) => { $(id).textContent = value; };
  const lower = text => text.trim().toLowerCase();
  const noun = note => note.kind === "board" ? "Board" : "Note";
  const inside = (path, folder) => path === folder || path.startsWith(folder + "/");

  function element(tag, cls, text = "") {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    return el;
  }

  function button(cls, run, text) {
    const el = element("button", cls, text);
    el.type = "button";
    el.addEventListener("click", run);
    return el;
  }

  const geometry = {
    all: '<rect x="4" y="3.5" width="12" height="13" rx="2"/><path d="M7.5 7.5h5M7.5 10.5h5M7.5 13.5h3"/>',
    recent: '<circle cx="10" cy="10" r="6.5"/><path d="M10 6.5V10l2.4 1.6"/>',
    untriaged: '<path d="M3.5 11.5h3.2l1.2 2h4.2l1.2-2h3.2"/><path d="M5 4.5h10l1.5 7v3a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 14.5v-3L5 4.5Z"/>',
    trash: '<path d="M4.5 6h11M8 6V4.5a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1V6"/><path d="M6 6l.7 9.2a1.4 1.4 0 0 0 1.4 1.3h3.8a1.4 1.4 0 0 0 1.4-1.3L14 6"/>',
    folder: '<path d="M3 6.2A1.7 1.7 0 0 1 4.7 4.5h3.2l1.5 1.7h5.9A1.7 1.7 0 0 1 17 7.9v6.4A1.7 1.7 0 0 1 15.3 16H4.7A1.7 1.7 0 0 1 3 14.3V6.2Z"/>',
    pencil: '<path d="M11.3 2.7a1.3 1.3 0 0 1 1.9 1.9l-7.1 7.1-2.6.7.7-2.6 7.1-7.1Z"/>',
    close: '<path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/>',
  };

  function icon(name, mini = false) {
    const small = ["plus", "pencil", "close"].includes(name);
    const source = name === "boards" ? "newBoardBtn" : "newFolderBtn";
    const svg = $(source).firstElementChild.cloneNode(true);
    if (geometry[name]) svg.innerHTML = geometry[name];
    svg.setAttribute("aria-hidden", "true");
    if (!small) {
      svg.setAttribute("class", mini ? "nli-kind-icon" : "nav-svg");
      svg.setAttribute("viewBox", "0 0 20 20");
      svg.setAttribute("stroke-width", mini ? "1.6" : "1.5");
      svg.setAttribute("stroke-linejoin", "round");
    }
    return svg;
  }

  function date(iso, long = false) {
    if (!iso) return "";
    const time = new Date(iso);
    if (!Number.isFinite(+time)) return iso.slice(0, 10);
    if (long) return time.toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" });
    const seconds = (Date.now() - time) / 1000;
    if (seconds < 60) return "Now";
    if (seconds < 3600) return Math.floor(seconds / 60) + "m";
    if (seconds < 86400) return Math.floor(seconds / 3600) + "h";
    if (seconds < 604800) return Math.floor(seconds / 86400) + "d";
    return time.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  let hideToast, fade;
  function toast(message) {
    clearTimeout(hideToast);
    label("toast", message);
    show("toast", true);
    hideToast = setTimeout(() => show("toast", false), 2600);
  }

  function indicator(message) {
    clearTimeout(fade);
    const el = $("saveIndicator");
    el.textContent = message;
    el.classList.toggle("is-visible", !!message);
    el.classList.toggle("is-saving", message.endsWith("…"));
    if (message === "Saved") fade = setTimeout(() => el.classList.remove("is-visible"), 1500);
  }

  const theme = localStorage.getItem("folio-theme");
  if (["dark", "light"].includes(theme)) document.documentElement.dataset.theme = theme;
  function appearance() {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    localStorage.setItem("folio-theme", root.dataset.theme);
  }

  function focusMode() { $("appShell").classList.toggle("focus-mode"); }
  function sidebar() {
    const classes = $("appShell").classList;
    if (classes.contains("focus-mode")) classes.remove("focus-mode", "sidebar-hidden");
    else classes.toggle("sidebar-hidden");
  }

  const popovers = ["slashMenu", "wikiPopover", "actionsMenu", "folderPopover", "boardBacklinksPopover"];
  function closeMenus() {
    for (const id of popovers) show(id, false);
  }

  function popover(trigger, id, prepare, right = false) {
    click(trigger, event => {
      event.stopPropagation();
      const menu = $(id);
      const open = menu.hidden;
      closeMenus();
      if (!open) return;
      prepare?.();
      menu.hidden = false;
      const r = $(trigger).getBoundingClientRect();
      const width = menu.offsetWidth;
      const above = id === "boardBacklinksPopover";
      const x = right ? r.right - width : r.left;
      menu.style.left = Math.max(12, Math.min(x, innerWidth - width - 12)) + "px";
      menu.style.top = (above ? Math.max(60, r.top - menu.offsetHeight - 8) : Math.min(r.bottom + 8, innerHeight - 280)) + "px";
    });
  }
  document.addEventListener("click", event => {
    if (!event.target.closest(".glass-menu")) closeMenus();
  });

  const alternate = button("sheet-btn", () => dismiss("alternate"));
  alternate.id = "dialogAlternateBtn";
  $("dialogCancelBtn").before(alternate);
  let resolveDialog;
  function dismiss(answer = null) {
    show("dialogModal", false);
    resolveDialog?.(answer);
    resolveDialog = null;
  }

  function ask({ title, desc, confirm, input, danger, alternate: other }) {
    dismiss();
    closeMenus();
    show("settingsModal", false);
    show("cmdModal", false);
    label("dialogTitle", title);
    label("dialogDesc", desc);
    label("dialogConfirmBtn", confirm);
    $("dialogConfirmBtn").className = danger ? "sheet-btn danger" : "sheet-btn primary";
    alternate.textContent = other || "";
    alternate.hidden = !other;
    const field = $("dialogInput");
    field.hidden = input === undefined;
    field.value = input || "";
    field.placeholder = "folder-name";
    show("dialogModal", true);
    (field.hidden ? $("dialogConfirmBtn") : field).focus();
    return new Promise(resolve => { resolveDialog = resolve; });
  }

  click("dialogCancelBtn", () => dismiss());
  click("dialogConfirmBtn", () => dismiss($("dialogInput").hidden ? true : $("dialogInput").value.trim()));
  on("dialogInput", "keydown", event => {
    if (event.key === "Enter") $("dialogConfirmBtn").click();
  });

  // The current view selects a list, not a destination for an existing draft.
  const views = { all: "All Notes", boards: "Boards", recent: "Recent", untriaged: "Untriaged", trash: "Trash" };
  let view = { type: "all", value: "" };
  let alphabetical = false;
  const library = () => drafts.library;
  const isBoard = () => drafts.note?.kind === "board";
  const titleControl = () => $(isBoard() ? "boardTitleInput" : "noteTitleInput");

  function choose(type, value = "") {
    view = { type, value };
    renderLists();
  }

  function matches(item, query) {
    return !query || [item.title, item.excerpt, item.search_text, item.folder, ...item.tags.map(tag => "#" + tag)]
      .some(text => text.toLowerCase().includes(query));
  }

  function entries(type, value = "") {
    const { notes, trash } = library();
    switch (type) {
      case "trash": return trash;
      case "boards": return notes.filter(item => item.kind === "board");
      case "untriaged": return notes.filter(item => item.is_untriaged);
      case "folder": return notes.filter(item => inside(item.folder, value));
      case "tag": return notes.filter(item => item.tags.includes(value));
      case "recent": return [...notes].sort((a, b) => b.updated.localeCompare(a.updated)).slice(0, 20);
      default: return notes;
    }
  }

  function filtered() {
    const query = lower($("listFilterInput").value);
    const items = entries(view.type, view.value).filter(item => matches(item, query));
    if (alphabetical && !["trash", "recent"].includes(view.type)) {
      items.sort((a, b) => b.pinned - a.pinned || a.title.localeCompare(b.title));
    }
    return items;
  }

  function navRow(type, name, count, value = "") {
    const active = type === view.type && value === view.value;
    const row = element("li", "nav-row" + (active ? " is-active" : ""));
    const link = button("nav-item-btn", () => choose(type, value));
    const caption = element("span", "nav-item-label");
    caption.append(icon(type), element("span", "", name));
    const folder = type === "folder";
    link.dataset[folder ? "folderPath" : "viewType"] = folder ? value : type;
    link.append(caption, element("span", folder ? "nav-count hide-on-hover" : "nav-count", count || ""));
    row.append(link);
    return row;
  }

  function folderRow({ path, name, count, depth }) {
    const row = navRow("folder", name, count, path);
    row.firstChild.style.paddingLeft = 10 + 14 * depth + "px";
    const actions = element("div", "folder-hover-actions");
    for (const [title, glyph, attr, run] of [
      ["New subfolder", "plus", "subFolder", newFolder],
      ["Rename", "pencil", "renameFolder", renameFolder],
      ["Delete", "close", "delFolder", deleteFolder],
    ]) {
      const action = button("micro-icon-btn" + (glyph === "close" ? " danger" : ""), () => run(path));
      action.title = title;
      action.dataset[attr] = path;
      action.append(icon(glyph));
      actions.append(action);
    }
    row.append(actions);
    return row;
  }

  function renderLists() {
    const { folders, tags } = library();
    $("smartViewsList").replaceChildren(...Object.entries(views).map(([type, title]) =>
      navRow(type, title, entries(type).length)));
    $("foldersList").replaceChildren(...folders.map(folderRow));
    if (!folders.length) {
      const empty = element("li", "", "No folders");
      empty.style.cssText = "padding:4px 10px;font-size:13px;color:var(--ink-tertiary);font-style:italic";
      $("foldersList").append(empty);
    }
    show("tagsNavGroup", tags.length);
    $("tagsList").replaceChildren(...tags.map(({ tag, count }) => {
      const chip = button("tag-pill-btn", () => choose("tag", tag), "#" + tag);
      chip.classList.toggle("is-active", view.type === "tag" && view.value === tag);
      chip.dataset.tagName = tag;
      chip.append(element("span", "tag-cnt", count));
      return chip;
    }));
    renderItems();
  }

  function row(item) {
    const el = button("note-list-item", () => drafts.open(item.id, item.in_trash));
    el.dataset.noteId = item.id;
    el.dataset.inTrash = item.in_trash ? "1" : "0";
    const active = drafts.note;
    el.classList.toggle("is-selected", active?.id === item.id && active.in_trash === item.in_trash);
    const header = element("div", "nli-top");
    const wrap = element("span", "nli-title-wrap");
    if (item.kind === "board") wrap.append(icon("boards", true));
    wrap.append(element("span", "nli-title", item.title));
    header.append(wrap, element("span", "nli-date", date(item.in_trash ? item.deleted_at : item.updated)));
    el.append(header);
    if (item.excerpt) el.append(element("div", "nli-excerpt", item.excerpt));
    const parts = [];
    if (item.folder && view.type !== "folder") parts.push(item.folder);
    else if (item.in_trash && item.original_folder) parts.push("from " + item.original_folder);
    if (item.tags.length) parts.push(item.tags.slice(0, 2).map(tag => "#" + tag).join(" "));
    if (parts.length) el.append(element("div", "nli-sub", parts.join("  ·  ")));
    return el;
  }

  function renderItems() {
    const trash = view.type === "trash";
    label("listTitle", views[view.type] || (view.type === "tag" ? "#" + view.value : view.value.split("/").pop()));
    show("trashBanner", trash && library().trash.length);
    show("newNoteBtn", !trash);
    show("newBoardBtn", !trash);
    const items = filtered();
    const list = $("noteListScroll");
    list.replaceChildren();
    if (!items.length) {
      const empty = trash ? "Trash is empty." : view.type === "boards" ? "No boards yet." : "No notes.";
      list.append(element("div", "list-empty", empty));
      return;
    }
    const split = !trash && view.type !== "recent" && items[0].pinned;
    for (const [index, item] of items.entries()) {
      if (split && (!index || (items[index - 1].pinned && !item.pinned))) {
        list.append(element("div", "list-section-label", index ? "Notes" : "Pinned"));
      }
      list.append(row(item));
    }
  }

  function renderLibrary() {
    renderLists();
    const { archive_error, build_stats } = library();
    const pages = build_stats.pages_total;
    label("indexStatusText", archive_error ? "Archive stale" : pages ? `Archive · ${pages} pages` : "HTML Archive");
    $("openArchiveLink").title = archive_error || build_stats.warnings.join("\n") || "Open compiled offline HTML archive";
    if (!$("settingsModal").hidden) settingsStats();
    if (!$("cmdModal").hidden) commandResults();
  }

  function menuRow(title, hint, run) {
    const el = button("menu-row", () => { closeMenus(); run(); });
    el.append(element("span", "", title), element("span", "menu-shortcut", hint));
    return el;
  }

  function metadata() {
    const note = drafts.note;
    renderItems();
    if (!note || note.error) return;
    const { pinned, tags, folder } = drafts.controls;
    label("folderBreadcrumbLabel", folder || "Library");
    $("pinNoteBtn").classList.toggle("is-active", pinned);
    $("pinNoteBtn").title = pinned ? "Unpin" : "Pin";
    $("actViewHtml").href = `/archive/notes/${note.url_slug}/index.html`;
    const board = isBoard();
    show(board ? "boardTagAddInput" : "tagAddInput", drafts.editable);
    $(board ? "boardTagsEditor" : "noteTagsEditor").replaceChildren(...tags.map(tag => {
      const chip = element("span", "note-tag-chip", "#" + tag);
      if (drafts.editable) {
        const remove = button("", () => modify({ tags: drafts.controls.tags.filter(t => t !== tag) }), "×");
        remove.dataset.removeTag = tag;
        remove.setAttribute("aria-label", "Remove tag");
        chip.append(remove);
      }
      return chip;
    }));
    const count = note.backlinks.length;
    show(board ? "boardBacklinksBtn" : "backlinksPanel", count);
    label(board ? "boardBacklinksBtn" : "backlinksHeading", `Referenced By · ${count}`);
    $(board ? "boardBacklinksList" : "backlinksGrid").replaceChildren(...note.backlinks.map(link => {
      const open = () => drafts.open(link.id);
      const el = board ? menuRow(link.title, noun(link), open) : button("backlink-btn", open);
      el.dataset.openNote = link.id;
      if (!board) el.append(element("div", "backlink-btn-title", link.title),
        element("div", "backlink-btn-excerpt", link.excerpt || link.folder));
      return el;
    }));
    if (!board) {
      const words = note.word_count;
      label("noteUpdatedLabel", note.in_trash ? "Deleted " + date(note.deleted_at, true) : date(note.updated, true));
      label("noteWordCount", `${words} words · ${Math.max(1, Math.round(words / 220))} min read`);
    }
  }

  function render(preserve) {
    closeMenus();
    closeMath();
    closeFigure();
    const { note, raw, editable } = drafts;
    const content = note && !note.error;
    const board = isBoard();
    show("selectionPill", false);
    show("tableControls", false);
    show("editorEmpty", !content);
    $("editorEmpty").querySelector(".empty-caption").textContent = note?.error
      ? `${note.id} · Read only: ${note.error}` : "Quiet space for clear thought.";
    show("editorScroll", content && !board);
    show("boardWorkspace", content && board);
    show("trashedNoteBar", content && note.in_trash);
    for (const id of ["folderBreadcrumbBtn", "pinNoteBtn", "moreActionsBtn"]) show(id, editable);
    show("insertMenuTrigger", editable && !board && !raw);
    editor.setReadOnly(!editable || board || raw);
    metadata();
    if (!content) return;
    const title = titleControl();
    title.value = note.title;
    title.readOnly = !editable;
    $(board ? "boardTagAddInput" : "tagAddInput").value = "";
    label("actRawMdBadge", board ? "JSON" : "MD");
    if (board) {
      label("actRawMdLabel", raw ? "Return to Spatial Canvas" : "Edit JSON Source");
      show("boardRawWrap", raw);
      show("boardCanvasHost", !raw);
      if (raw) $("rawBoardEditor").value = JSON.stringify(note.board, null, 2);
      else canvas.load(note.board, { preserveView: preserve, readOnly: !editable });
    } else {
      label("actRawMdLabel", raw ? "Return to Visual Editor" : "Edit Markdown Source");
      show("rawMdEditor", raw);
      show("wysiwygEditor", !raw);
      if (raw) $("rawMdEditor").value = note.body;
      else editor.setHtml(note.editor_html, note.body);
    }
  }

  function body() {
    if (drafts.raw) return $(isBoard() ? "rawBoardEditor" : "rawMdEditor").value;
    if (!isBoard()) {
      const text = editor.getMarkdown();
      // The rich editor omits the title; protect a second leading H1.
      return /^#[ \t]/.test(text) ? `# ${titleControl().value || "Untitled"}\n\n${text}` : text;
    }
    canvas.setTitle(titleControl().value.trim());
    return JSON.stringify(canvas.getData());
  }

  const drafts = new window.FolioDrafts({
    ask, dismiss, toast, indicator, body, render, meta: metadata, library: renderLibrary,
    title: () => titleControl().value,
    rename: title => { titleControl().value = title; },
    focusTitle: () => queueMicrotask(() => { titleControl().focus(); titleControl().select(); }),
    reset: () => {
      view = { type: "all", value: "" };
      $("listFilterInput").value = "";
    },
    pending: () => !!$("boardCanvasHost").querySelector(".node-title-edit,.node-body-edit") ||
      !$("figureModal").hidden || !$("mathModal").hidden,
    commit: () => { if (isBoard() && !drafts.raw) canvas.commitPendingEdit(); },
    lock: locked => { $("editorPane").inert = locked; },
  });

  async function modify(controls, message) {
    drafts.change(false, controls);
    if (await drafts.save() && message) toast(message);
  }

  for (const id of ["boardTitleInput", "noteTitleInput"]) on(id, "input", () => drafts.change());
  for (const id of ["rawMdEditor", "rawBoardEditor"]) on(id, "input", () => drafts.change(true));
  for (const id of ["boardTagAddInput", "tagAddInput"]) {
    on(id, "keydown", event => {
      if (event.key !== "," && event.key !== "Enter") return;
      event.preventDefault();
      const tag = lower($(id).value).replace(/^#+/, "");
      $(id).value = "";
      const { tags } = drafts.controls;
      if (tag && !tags.includes(tag)) modify({ tags: [...tags, tag] });
    });
  }
  on("noteTitleInput", "keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault();
      $(drafts.raw ? "rawMdEditor" : "wysiwygEditor").focus();
    }
  });
  click("pinNoteBtn", () => {
    const pinned = !drafts.controls.pinned;
    modify({ pinned }, pinned ? "Pinned" : "Unpinned");
  });
  popover("folderBreadcrumbBtn", "folderPopover", () => {
    const paths = ["", ...library().folders.map(folder => folder.path)];
    $("folderPopoverList").replaceChildren(...paths.map(path => {
      const current = path === drafts.controls.folder;
      const el = menuRow(path || "Library (Root)", current ? "✓" : "", () => {
        if (!current) modify({ folder: path }, "Moved to " + (path || "Library"));
      });
      el.classList.toggle("is-selected", current);
      el.dataset.moveFolder = path;
      return el;
    }));
  });
  popover("boardBacklinksBtn", "boardBacklinksPopover");
  popover("moreActionsBtn", "actionsMenu", null, true);
  click("actionsMenu", closeMenus);
  click("actFocusMode", focusMode);
  click("actRawMd", () => drafts.toggleRaw());
  click("toggleSidebarBtn", sidebar);
  click("themeToggleBtn", appearance);
  click("sortToggleBtn", () => {
    alphabetical = !alphabetical;
    renderItems();
    toast("Sorted by " + (alphabetical ? "title" : "modified"));
  });
  on("listFilterInput", "input", renderItems);

  function create(kind, title, folder) {
    const data = {
      kind, title: title || (kind === "board" ? "Untitled Board" : "Untitled"),
      folder: folder ?? (view.type === "folder" ? view.value : view.type === "untriaged" ? "inbox" : ""),
      tags: view.type === "tag" ? [view.value] : [],
    };
    return drafts.command("notes", "POST", data, ({ note }) => {
      if (view.type === "trash") choose(kind === "board" ? "boards" : "all");
      return { note, focus: true };
    });
  }
  for (const id of ["newNoteBtn", "emptyNewNoteBtn"]) click(id, () => create("note"));
  for (const id of ["newBoardBtn", "emptyNewBoardBtn"]) click(id, () => create("board"));

  function newFolder(parent = "") {
    return drafts.command("folders", "POST", path => ({ path }), ({ path }) => {
      choose("folder", path);
      toast(`Created “${path}”`);
    }, {
      title: parent ? "New Subfolder" : "New Folder", input: parent ? parent + "/" : "",
      desc: "Separate nested folders with / (e.g. mathematics/analysis).", confirm: "Create",
    });
  }

  function renameFolder(old) {
    const { fingerprint } = library();
    return drafts.command("folders", "PUT", path =>
      path !== old && { fingerprint, old_path: old, new_path: path }, ({ path }) => {
      if (view.type === "folder" && inside(view.value, old)) choose("folder", path + view.value.slice(old.length));
      const note = drafts.note;
      toast(`Renamed to “${path}”`);
      if (note && !note.in_trash && inside(note.folder, old)) {
        return { id: path + note.id.slice(old.length), raw: drafts.raw, preserve: true };
      }
    }, { title: "Rename Folder", input: old, desc: `Current path: ${old}`, confirm: "Rename" });
  }

  function deleteFolder(path) {
    const { fingerprint } = library();
    return drafts.command("folders", "DELETE", () => ({ fingerprint, path }), () => {
      if (view.type === "folder" && inside(view.value, path)) choose("all");
      const note = drafts.note;
      toast("Folder removed");
      if (note && !note.in_trash && inside(note.folder, path)) return { note: null };
    }, {
      title: `Delete “${path}”?`, desc: "Items inside will be safely moved to Trash.",
      danger: true, confirm: "Delete",
    });
  }
  click("newFolderBtn", () => newFolder());

  const reviewed = ({ id, revision }) => ({ id, revision });
  click("actTrashNote", () => drafts.command("notes/trash", "POST", reviewed, () => {
    toast("Moved to Trash");
    const first = filtered()[0];
    return first && !first.in_trash ? { id: first.id } : { note: null };
  }));
  click("restoreNoteBtn", () => drafts.command("notes/restore", "POST", reviewed, ({ note }) => {
    choose("all");
    toast(noun(note) + " restored");
    return { note };
  }));
  click("permDeleteBtn", () => {
    const note = drafts.note;
    drafts.command("trash", "DELETE", () => reviewed(note), () => {
      toast("Permanently deleted");
      return { note: null };
    }, {
      title: "Delete permanently?", confirm: "Delete", danger: true,
      desc: `This ${noun(note).toLowerCase()} will be permanently removed from disk.`,
    });
  });
  click("emptyTrashBtn", () => {
    const { fingerprint, trash } = library();
    drafts.command("trash/empty", "POST", () => ({ fingerprint }), () => {
      toast("Trash emptied");
      if (drafts.note?.in_trash) return { note: null };
    }, {
      title: "Empty Trash?", confirm: "Empty Trash", danger: true,
      desc: `Permanently delete ${quantity(trash.length, "item")}?`,
    });
  });

  function quantity(n, word) { return `${n} ${word}${n === 1 ? "" : "s"}`; }
  function settingsStats() {
    const { notes, folders, build_stats, html_dir, archive_error } = library();
    const boards = entries("boards").length;
    label("archivePathReadout", html_dir + "/index.html");
    label("settingsStats", [
      quantity(notes.length - boards, "note"), boards && quantity(boards, "board"),
      quantity(folders.length, "folder"), `${build_stats.pages_total} HTML pages`, archive_error,
      ...build_stats.warnings,
    ].filter(Boolean).join(" · "));
  }
  function settings() {
    closeMenus();
    $("vaultPathInput").value = library().vault_path;
    settingsStats();
    show("settingsModal", true);
  }
  click("settingsBtn", settings);
  click("settingsCloseBtn", () => show("settingsModal", false));
  click("copyArchivePathBtn", async () => {
    try {
      await navigator.clipboard.writeText($("archivePathReadout").textContent);
      toast("Path copied");
    } catch {
      toast("Could not access the clipboard. Select and copy the path manually.");
    }
  });
  click("rebuildArchiveBtn", () => drafts.rebuild());
  click("saveVaultPathBtn", async () => {
    const path = $("vaultPathInput").value.trim();
    if (path) await drafts.switchVault(path);
    $("vaultPathInput").value = library().vault_path;
  });

  // All three keyboard pickers use the same selection and commit behavior.
  function picker(menu, list, key, empty, draw) {
    let selected, rows;
    function pick(index) {
      const chosen = rows[index];
      if (!chosen) return;
      show(menu, false);
      chosen.run();
    }
    function keydown(event) {
      const { key } = event;
      if (key === "Escape") show(menu, false);
      else if (!rows.length) return false;
      else if (key === "Enter") pick(selected);
      else if (key === "ArrowDown" || key === "ArrowUp") {
        const buttons = $(list).children;
        buttons[selected].classList.remove("is-selected");
        selected = (selected + rows.length + (key === "ArrowDown" ? 1 : -1)) % rows.length;
        buttons[selected].classList.add("is-selected");
        buttons[selected].scrollIntoView({ block: "nearest" });
      } else return false;
      event.preventDefault();
      return true;
    }
    function display(items, rect) {
      rows = items;
      selected = 0;
      $(list).replaceChildren(...items.map((item, index) => {
        const el = draw(item);
        el.dataset[key + "Idx"] = index;
        el.classList.toggle("is-selected", index === 0);
        el.addEventListener(key === "cmd" ? "click" : "mousedown", event => {
          event.preventDefault();
          pick(index);
        });
        return el;
      }));
      if (!items.length) $(list).append(element("div", "list-empty", empty));
      if (rect) {
        closeMenus();
        const wiki = key === "wiki";
        $(menu).style.left = Math.min(rect.left || 320, innerWidth - (wiki ? 290 : 270)) + "px";
        $(menu).style.top = Math.min((rect.bottom || 200) + 8, innerHeight - (wiki ? 270 : 310)) + "px";
        show(menu, true);
      }
    }
    return { display, keydown };
  }

  const commands = picker("cmdModal", "cmdResults", "cmd", "No matches.", item => {
    const el = element("button", "cmd-item");
    const text = element("div", "");
    text.append(element("div", "cmd-item-title", item.title), element("div", "cmd-item-sub", item.sub));
    el.append(text, element("span", "cmd-item-badge", item.badge));
    return el;
  });
  function commandResults() {
    const query = lower($("cmdInput").value);
    const rows = [];
    const add = (title, sub, badge, run) => rows.push({ title, sub, badge, run });
    for (const item of library().notes) {
      if (!matches(item, query)) continue;
      const tags = item.tags.map(tag => "#" + tag);
      const sub = [item.folder, ...tags].filter(Boolean).join(" · ") || item.excerpt || noun(item);
      add(item.title, sub, noun(item), () => drafts.open(item.id));
    }
    for (const { path, count } of library().folders) {
      if (lower(path).includes(query)) add(path, quantity(count, "note"), "Folder", () => choose("folder", path));
    }
    for (const { tag, count } of library().tags) {
      if (("#" + tag).includes(query)) add("#" + tag, quantity(count, "note"), "Tag", () => choose("tag", tag));
    }
    for (const [title, sub, badge, run] of [
      ["New Note", "Create a Markdown note in the current view", "Action", () => create("note")],
      ["New Spatial Board", "Create a 360° storyboard canvas", "Action", () => create("board")],
      ["New Folder", "Create a folder or nested path", "Action", () => newFolder()],
      ["Focus Mode", "Hide sidebars for pure focus", "View", focusMode],
      ["Toggle Appearance", "Light or Dark mode", "View", appearance],
      ["Open Offline HTML Archive", "Browse compiled static pages", "Archive", () => $("openArchiveLink").click()],
      ["Vault Settings", "Configure vault directory", "Settings", settings],
    ]) {
      if (lower(title + " " + sub).includes(query)) add(title, sub, badge, run);
    }
    commands.display(rows.slice(0, 12));
  }
  function palette() {
    closeMenus();
    if (!$("cmdModal").hidden) return show("cmdModal", false);
    $("cmdInput").value = "";
    commandResults();
    show("cmdModal", true);
    $("cmdInput").focus();
  }
  click("openSearchBtn", palette);
  on("cmdInput", "input", commandResults);
  on("cmdInput", "keydown", commands.keydown);

  const slash = picker("slashMenu", "slashMenuList", "slash", "No matching blocks", item => {
    const el = element("button", "menu-row");
    const text = element("span", "slash-item-meta");
    text.append(element("span", "slash-item-title", item.title), element("span", "slash-item-sub", item.sub));
    el.append(text, element("span", "menu-shortcut", item.shortcut));
    return el;
  });
  function blocks(query, rect, commit) {
    const rows = [
      ["blockMath", "Display Equation", "Centered equation", "$$"],
      ["inlineMath", "Inline Math", "Equation in text", "$x$"],
      ["checklist", "Checklist", "Interactive circular tasks", "[]"],
      ["table", "Table", "Rows and columns", "▦"],
      ["codeBlock", "Code Block", "Syntax-highlighted snippet", "```"],
      ["quote", "Blockquote", "Editorial pull quote", ">"],
      ["image", "Image", "Upload or drop into vault", "img"],
      ["wikiLink", "Link to Note", "Create backlink reference", "[["],
      ["divider", "Section Rule", "Subtle horizontal divider", "---"],
    ];
    slash.display(rows.filter(([cmd, title, sub]) => lower([cmd, title, sub].join(" ")).includes(lower(query)))
      .map(([cmd, title, sub, shortcut]) => ({ title, sub, shortcut, run: () => commit(cmd) })), rect);
  }
  popover("insertMenuTrigger", "slashMenu", () => blocks("", null, cmd => editor.execCommand(cmd)), true);
  const wiki = picker("wikiPopover", "wikiPopoverList", "wiki", "Type a note title…", item => {
    const el = element("button", "wiki-opt");
    el.append(element("div", "wiki-opt-title", item.title));
    if (item.folder) el.append(element("div", "wiki-opt-folder", item.folder));
    return el;
  });
  function suggestions(query, rect, commit) {
    const q = lower(query);
    const items = library().notes.filter(note => lower(note.title).includes(q) || lower(note.folder).includes(q)).slice(0, 8);
    if (q && !items.some(note => lower(note.title) === q)) items.push({ title: query.trim(), folder: "New note" });
    wiki.display(items.map(({ title, folder }) => ({ title, folder, run: () => commit(title) })), rect);
  }

  function selection(rect) {
    const pill = $("selectionPill");
    pill.hidden = !rect || !drafts.editable || isBoard() || drafts.raw;
    if (pill.hidden) return;
    pill.style.left = Math.max(160, Math.min(innerWidth - 160, rect.left + rect.width / 2)) + "px";
    pill.style.top = Math.max(62, rect.top - 10) + "px";
  }
  on("selectionPill", "mousedown", event => {
    const btn = event.target.closest("button");
    if (!btn) return;
    event.preventDefault();
    editor.execCommand(btn.dataset.cmd || "blockStyle", btn.dataset.block);
    selection(null);
  });
  document.addEventListener("selectionchange", () => {
    const sel = getSelection();
    if (!sel || sel.isCollapsed || !$("wysiwygEditor").contains(sel.anchorNode)) selection(null);
  });
  click("tableControls", event => {
    const action = event.target.closest("button")?.dataset.tbl;
    if (action) editor.handleTableAction(action);
  });

  let math;
  function previewMath() {
    const target = $("mathPreviewBox");
    const text = $("mathInput").value.trim();
    if (!text) target.textContent = "Preview";
    else window.katex.render(text, target, { displayMode: math.mode === "block", throwOnError: false });
  }
  function openMath(context) {
    closeMenus();
    math = context;
    label("mathModalTitle", math.mode === "block" ? "Display Equation" : "Inline Mathematics");
    show("mathDeleteBtn", math.node);
    $("mathInput").value = math.latex || "";
    show("mathModal", true);
    previewMath();
    $("mathInput").focus();
    $("mathInput").select();
  }
  function closeMath() {
    show("mathModal", false);
    math = null;
  }
  function applyMath(latex) {
    if (math) editor.applyMathResult({ ...math, latex });
    closeMath();
  }
  on("mathInput", "input", previewMath);
  click("mathSnippets", event => {
    const snippet = event.target.closest("button")?.dataset.snip;
    if (!snippet) return;
    const field = $("mathInput");
    field.setRangeText(snippet, field.selectionStart, field.selectionEnd, "end");
    field.focus();
    previewMath();
  });
  click("mathApplyBtn", () => applyMath($("mathInput").value));
  click("mathCancelBtn", closeMath);
  click("mathDeleteBtn", () => applyMath(""));

  let figure;
  function previewFigure() {
    const box = $("figurePreviewBox");
    const svg = $("figureSvgInput").value.trim();
    const image = new Image();
    image.alt = "Card figure";
    if (/<svg\b/i.test(svg)) image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    else if (figure.image) image.src = figure.image.url;
    else {
      box.textContent = "Paste an inline SVG or upload an image";
      return;
    }
    box.replaceChildren(image);
  }
  function openFigure(node, apply) {
    closeMenus();
    const current = node.figure;
    const asset = current?.image;
    const image = asset && { asset, url: asset.replace(/^assets\//, "/vault-assets/"), caption: current.caption };
    figure = { apply, image };
    $("figureSvgInput").value = current?.svg || "";
    show("figureRemoveBtn", current);
    show("figureModal", true);
    previewFigure();
    $("figureSvgInput").focus();
  }
  function closeFigure() {
    show("figureModal", false);
    figure = null;
  }
  on("figureSvgInput", "input", previewFigure);
  click("figureApplyBtn", () => {
    const svg = $("figureSvgInput").value.trim();
    const { image, apply } = figure;
    apply(/<svg\b/i.test(svg) ? { svg } : image ? { image: image.asset, caption: image.caption || "" } : null);
    closeFigure();
  });
  click("figureCancelBtn", closeFigure);
  click("figureRemoveBtn", () => { figure.apply(null); closeFigure(); });
  click("figureUploadBtn", () => $("boardFigureFileInput").click());
  const stem = file => file.name.replace(/\.[^.]+$/, "");
  function fileInput(id, receive) {
    on(id, "change", event => {
      const file = event.target.files[0];
      event.target.value = "";
      if (file) receive(file);
    });
  }
  fileInput("boardFigureFileInput", async file => {
    const current = figure;
    const result = await drafts.upload(file);
    if (!current || current !== figure || !result) return;
    current.image = { ...result, caption: stem(file) };
    $("figureSvgInput").value = "";
    show("figureRemoveBtn", true);
    previewFigure();
  });
  async function insertImage(file) {
    const uploaded = await drafts.upload(file);
    if (uploaded) editor.insertUploadedImage(uploaded.asset, uploaded.url, stem(file));
  }
  fileInput("imageFileInput", insertImage);

  const hooks = {
    onChange: () => drafts.change(true),
    onFollowWikiLink: target => drafts.follow(target, (title, folder) => create("note", title, folder)),
  };
  const editor = new window.FolioEditor($("wysiwygEditor"), {
    ...hooks, tableControlsEl: $("tableControls"),
    onOpenMath: openMath, onSelectionChange: selection,
    onRequestImage: () => $("imageFileInput").click(), onUploadImageFile: insertImage,
    onWikiQuery: suggestions, onWikiClose: () => show("wikiPopover", false),
    isWikiOpen: () => !$("wikiPopover").hidden, onWikiKeydown: wiki.keydown,
    onSlashQuery: blocks, onSlashClose: () => show("slashMenu", false),
    isSlashOpen: () => !$("slashMenu").hidden, onSlashKeydown: slash.keydown,
  });
  const canvas = new window.FolioCanvas($("boardCanvasHost"), {
    ...hooks, readOnly: false, assetPrefix: "/vault-assets/", showTitleChip: false,
    onUploadImage: async file => (await drafts.upload(file))?.asset,
    onEditFigure: openFigure,
  });
  const modals = {
    dialogModal: () => dismiss(), cmdModal: () => show("cmdModal", false),
    mathModal: closeMath, figureModal: closeFigure, settingsModal: () => show("settingsModal", false),
  };
  for (const [id, close] of Object.entries(modals)) {
    click(id, event => { if (event.target === $(id)) close(); });
  }
  document.addEventListener("keydown", event => {
    if (event.defaultPrevented || !library()) return;
    const key = event.key.toLowerCase();
    const modal = Object.keys(modals).find(id => !$(id).hidden);
    if (key === "escape") {
      if (modal) modals[modal]();
      else { closeMenus(); selection(null); }
      return;
    }
    if (!event.metaKey && !event.ctrlKey) return;
    if (key === "s") {
      event.preventDefault();
      if (!modal) drafts.save(true);
      return;
    }
    if (modal && modal !== "cmdModal") {
      if (key === "enter" && (modal === "figureModal" || modal === "mathModal")) {
        event.preventDefault();
        $(modal === "figureModal" ? "figureApplyBtn" : "mathApplyBtn").click();
      }
      return;
    }
    if (key === "k") palette();
    else if (key === "\\") sidebar();
    else if (key === "f" && event.shiftKey) focusMode();
    else return;
    event.preventDefault();
  });
  $("editorScroll").hidden = true;
  drafts.start().catch(error => toast("Connection failed: " + error.message));
})();
