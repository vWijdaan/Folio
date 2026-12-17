(() => {
  "use strict";

  function element(tag, className = "", ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children);
    return node;
  }

  function blank() {
    return element("p", "", element("br"));
  }

  function removeButton(className, title) {
    const button = element("button", className, "×");
    button.type = "button";
    button.title = title;
    return button;
  }

  function renderMath(node) {
    const displayMode = node.classList.contains("math-block");
    const latex = node.dataset.latex;
    let target = node;
    if (displayMode) {
      target = node.querySelector(".math-block-render");
      if (!target) {
        target = element("div", "math-block-render");
        node.replaceChildren(target);
      }
    }
    const delimiter = displayMode ? "$$" : "$";
    target.textContent = delimiter + latex + delimiter;
    if (window.katex) {
      try {
        window.katex.render(latex, target, { displayMode, throwOnError: false });
      } catch {
        target.textContent = delimiter + latex + delimiter;
      }
    }
  }

  function hydrateMath(container) {
    container?.querySelectorAll(".math-inline[data-latex], .math-block[data-latex]").forEach(renderMath);
  }

  function equation(tag, className, latex) {
    const node = element(tag, className);
    node.contentEditable = "false";
    node.dataset.latex = latex;
    renderMath(node);
    return node;
  }

  // Serialize the editable markup, not rendered KaTeX, toolbars or resolved media URLs.
  const marks = {
    B: "**", STRONG: "**", I: "*", EM: "*", DEL: "~~", S: "~~", STRIKE: "~~",
  };

  function prose(text) {
    return text.replaceAll("\u00a0", " ").replaceAll("\u200b", "");
  }

  function inline(node) {
    if (node.nodeType === Node.TEXT_NODE) return prose(node.data);
    if (node.nodeType !== Node.ELEMENT_NODE) return "";
    if (node.matches(".math-inline")) return `$${node.dataset.latex}$`;
    if (node.matches(".wiki-link")) {
      const alias = node.textContent.trim();
      const target = node.dataset.target || alias;
      return alias && alias !== target ? `[[${target}|${alias}]]` : `[[${target}]]`;
    }
    switch (node.tagName) {
      case "BR": return "\n";
      case "CODE": return "`" + node.textContent.replaceAll("`", "\\`") + "`";
      case "IMG": return `![${node.alt}](${node.dataset.asset || node.getAttribute("src") || ""})`;
      case "A": {
        const href = node.getAttribute("href");
        const text = contents(node);
        return href && href !== "#" ? `[${text || href}](${href})` : text;
      }
    }
    const text = contents(node);
    const mark = marks[node.tagName];
    if (!mark || !text.trim()) return text;
    return text.replace(text.trim(), () => mark + text.trim() + mark);
  }

  function contents(node) {
    return Array.from(node.childNodes, inline).join("");
  }

  function singleLine(node) {
    return contents(node).replace(/\n+/g, " ").trim();
  }

  // Match complete literals first: an unmatched $ or ` cannot hide a later pipe.
  const cellToken = /`[^`\n]+`|(?<!\\)\$(?!\s)(?:\\\$|[^$\n])+?(?<!\s)\$(?!\d)|\[\[[^\]|]+(?:\|[^\]]+)?\]\]|\\.|[|]/g;

  function tableText(table) {
    const head = table.tHead?.rows[0];
    const rows = Array.from(table.rows);
    const width = rows.reduce((max, row) => Math.max(max, row.cells.length), 1);
    const line = (value) => "| " + Array.from({ length: width }, (_, i) => value(i)).join(" | ") + " |";
    const rowText = (row) => line(i => {
      const cell = row?.cells[i];
      if (!cell) return "";
      return singleLine(cell).replace(cellToken, token => token === "|" ? "\\|" : token);
    });
    const alignment = line(i => {
      switch (head?.cells[i]?.style.textAlign) {
        case "right": return "---:";
        case "center": return ":---:";
        default: return ":---";
      }
    });
    return [rowText(head), alignment, ...rows.filter(row => row !== head).map(rowText)].join("\n");
  }

  function codeText(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.data;
    if (node.nodeName === "BR") return node.nextSibling ? "\n" : "";
    let text = "";
    for (const child of node.childNodes) {
      if (child.matches?.("div,p") && child.previousSibling && !text.endsWith("\n")) text += "\n";
      text += codeText(child);
    }
    return text;
  }

  function listText(list) {
    return Array.from(list.children, (item, index) => {
      const task = item.querySelector(".task-text");
      if (task) {
        const checked = item.querySelector(".task-checkbox")?.checked ?? (item.dataset.checked === "true");
        return `- [${checked ? "x" : " "}] ${singleLine(task)}`;
      }
      const marker = list.tagName === "OL" ? `${list.start + index}.` : "-";
      return `${marker} ${singleLine(item)}`;
    }).join("\n");
  }

  function blockText(node) {
    if (node.matches(".math-block")) return `$$\n${node.dataset.latex}\n$$`;
    if (node.matches(".code-block-wrap, pre")) {
      const lang = node.querySelector(".code-lang-input")?.value ?? node.dataset.lang ?? "";
      const code = codeText(node.querySelector("pre") || node);
      return "```" + lang.trim() + "\n" + code + "\n```";
    }
    if (node.matches(".note-image")) {
      const image = node.querySelector("img");
      const asset = node.dataset.asset || image?.dataset.asset || image?.getAttribute("src");
      const caption = node.querySelector("figcaption")?.textContent ?? image?.alt ?? "";
      return asset ? `![${caption.trim()}](${asset})` : "";
    }
    if (node.matches(".table-wrap, table")) {
      const table = node.matches("table") ? node : node.querySelector("table");
      return table ? tableText(table) : "";
    }
    if (/^H[1-6]$/.test(node.tagName)) {
      const text = singleLine(node);
      return text && "#".repeat(Number(node.tagName[1])) + " " + text;
    }
    switch (node.tagName) {
      case "HR": return "---";
      case "UL": case "OL": return listText(node);
      case "BLOCKQUOTE": {
        const body = blocks(node);
        return body && body.split("\n").map(line => line ? "> " + line : ">").join("\n");
      }
      default: return blocks(node);
    }
  }

  // Chromium and Firefox may leave runs of inline nodes directly in the editing host.
  function blocks(parent, originals) {
    let result = "", run = "", previous;
    function append(text, original) {
      const value = original && original.rendered === text ? original.source : text;
      if (!value.trim()) return;
      if (result) result += original?.previous === previous && previous ? original.gap : "\n\n";
      result += value;
      previous = original;
    }
    for (const node of parent.childNodes) {
      if (node.matches?.("div,p,h1,h2,h3,h4,h5,h6,blockquote,pre,ul,ol,hr,table,figure")) {
        append(run.trim());
        run = "";
        append(blockText(node), originals?.get(node));
      } else {
        run += inline(node);
      }
    }
    append(run.trim());
    return result;
  }

  // HTML cannot retain e.g. * vs - bullets, closing hashes or compact table spelling.
  // Pair each top-level node with its source lines once, before hydration. Reuse them
  // only while its Markdown is unchanged and separators only between original neighbors.
  function rememberSource(root, body) {
    if (typeof body !== "string") return;
    const lines = body.replaceAll("\r\n", "\n").split("\n");
    const originals = new WeakMap();
    let cursor = 0, previous;
    const skip = () => {
      while (cursor < lines.length && !lines[cursor].trim()) cursor++;
    };
    skip();
    if (/^#[ \t]+.+/.test(lines[cursor])) cursor++;
    for (const node of root.children) {
      const before = cursor;
      skip();
      if (cursor >= lines.length) return;
      const start = cursor;
      if (node.matches("blockquote")) {
        while (/^\s*>/.test(lines[cursor])) cursor++;
      } else if (node.matches(".math-block,.code-block-wrap")) {
        const first = lines[cursor++].trim();
        if (!(first.startsWith("$$") && first.length > 4 && first.endsWith("$$"))) {
          const closing = first.startsWith("$$") ? /\$\$\s*$/ : /^\s*```/;
          while (cursor < lines.length && !closing.test(lines[cursor++])) {}
        }
      } else if (node.matches("ul,ol")) cursor += node.children.length;
      else if (node.matches(".table-wrap")) cursor += node.querySelectorAll("tr").length + 1;
      else cursor += 1 + node.querySelectorAll("br").length;
      if (cursor <= start || cursor > lines.length) return;
      const source = lines.slice(start, cursor).join("\n");
      const gap = "\n" + lines.slice(before, start).map(line => line + "\n").join("");
      previous = { previous, source, gap, rendered: blockText(node) };
      originals.set(node, previous);
    }
    skip();
    if (cursor === lines.length) return originals;
  }

  function enclosing(node) {
    return node?.nodeType === Node.TEXT_NODE ? node.parentElement : node;
  }

  function inside(node, atEnd = false) {
    const range = document.createRange();
    range.selectNodeContents(node);
    range.collapse(!atEnd);
    return range;
  }

  function newRow(table) {
    const row = element("tr");
    for (const head of table.tHead.rows[0].cells) {
      const cell = row.insertCell();
      cell.style.textAlign = head.style.textAlign;
      cell.append(element("br"));
    }
    return row;
  }

  class FolioEditor {
    #originals;
    #query;

    constructor(el, options = {}) {
      this.el = el;
      this.opts = options;
      this.savedRange = null;
      this.activeTableCell = null;
      el.addEventListener("keydown", event => this.#keydown(event));
      el.addEventListener("keyup", () => this.#selection());
      el.addEventListener("mouseup", () => this.#selection());
      el.addEventListener("click", event => this.#click(event));
      el.addEventListener("input", event => {
        if (event.target.matches(".code-lang-input")) {
          event.target.closest(".code-block-wrap").dataset.lang = event.target.value.trim();
        } else if (!event.isComposing && event.target === el) {
          this.#shortcuts();
        }
        this.#changed();
      });
      el.addEventListener("paste", event => this.#transfer(event, event.clipboardData));
      el.addEventListener("drop", event => this.#transfer(event, event.dataTransfer));
      el.addEventListener("dragover", event => {
        if (event.dataTransfer.types.includes("Files")) event.preventDefault();
      });
    }

    setHtml(html, body) {
      this.#closeQueries();
      this.savedRange = null;
      this.#controls(null);
      this.opts.onSelectionChange?.(null);
      this.el.innerHTML = html || "";
      this.#originals = rememberSource(this.el, body);
      const last = this.el.lastElementChild;
      if (!last || last.matches(".math-block,.note-image,.code-block-wrap,.table-wrap,hr")) {
        this.el.append(blank());
      }
      hydrateMath(this.el);
      if (this.el.contentEditable === "false") this.setReadOnly(true);
      this.#emptyState();
    }

    getMarkdown() {
      const body = blocks(this.el, this.#originals);
      return body ? body + "\n" : "";
    }

    setReadOnly(flag) {
      this.el.contentEditable = String(!flag);
      for (const control of this.el.querySelectorAll("input,button")) control.disabled = flag;
      for (const caption of this.el.querySelectorAll("figcaption")) caption.contentEditable = String(!flag);
      if (flag) {
        this.#closeQueries();
        this.#controls(null);
        this.opts.onSelectionChange?.(null);
      }
    }

    #emptyState() {
      const rich = this.el.querySelector(".math-inline,.math-block,.code-block-wrap,img,table,hr,.checklist");
      this.el.classList.toggle("is-empty", !rich && !prose(this.el.textContent).trim());
    }

    #changed() {
      if (!this.el.isContentEditable) return;
      this.#emptyState();
      this.saveSelection();
      this.opts.onChange?.();
    }

    #range() {
      const selection = window.getSelection();
      if (!selection?.rangeCount) return null;
      const range = selection.getRangeAt(0);
      return this.el.contains(range.commonAncestorContainer) ? range : null;
    }

    saveSelection() {
      const range = this.#range();
      if (range) this.savedRange = range.cloneRange();
    }

    restoreSelection() {
      if (!this.savedRange || !this.el.contains(this.savedRange.commonAncestorContainer)) return false;
      this.#select(this.savedRange);
      return true;
    }

    #select(range) {
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      this.savedRange = range.cloneRange();
    }

    #focus() {
      if (document.activeElement === this.el) this.saveSelection();
      this.el.focus();
      if (!this.restoreSelection() && !this.#range()) this.#select(inside(this.el, true));
    }

    #controls(cell) {
      this.activeTableCell = cell;
      if (this.opts.tableControlsEl) this.opts.tableControlsEl.hidden = !cell;
    }

    #selection() {
      if (!this.el.isContentEditable) return;
      const range = this.#range();
      const anchor = enclosing(range?.startContainer);
      this.saveSelection();
      this.#controls(anchor?.closest("td,th") || null);
      let rect = null;
      if (range && !range.collapsed && !anchor.closest("pre,code,figcaption") && range.toString().trim()) {
        rect = range.getBoundingClientRect();
      }
      this.opts.onSelectionChange?.(rect);
    }

    createMathInline(latex) {
      return equation("span", "math-inline", latex);
    }

    createMathBlock(latex) {
      return equation("div", "math-block", latex);
    }

    createWikiLink(target, alias) {
      const link = element("a", "wiki-link", alias || target);
      link.contentEditable = "false";
      link.dataset.target = target;
      link.dataset.alias = alias || target;
      link.href = "#";
      return link;
    }

    createImageFigure(assetPath, url, alt = "") {
      const image = element("img");
      image.src = url;
      image.alt = alt;
      const caption = element("figcaption", "", alt);
      caption.contentEditable = "true";
      caption.dataset.placeholder = "Add caption…";
      const button = removeButton("image-delete-btn", "Remove image");
      button.setAttribute("aria-label", button.title);
      const figure = element("figure", "note-image", button, image, caption);
      figure.contentEditable = "false";
      figure.dataset.asset = assetPath;
      return figure;
    }

    createCodeBlock(lang = "", code = "") {
      const input = element("input", "code-lang-input");
      input.type = "text";
      input.value = lang;
      input.placeholder = "plain text";
      input.setAttribute("aria-label", "Code language");
      const header = element("div", "code-block-header", input, removeButton("code-delete-btn", "Remove code block"));
      header.contentEditable = "false";
      const pre = element("pre", "code-block", element("code", "", code || element("br")));
      const block = element("div", "code-block-wrap", header, pre);
      block.dataset.lang = lang;
      return block;
    }

    createChecklistItem(text = "", checked = false) {
      const box = element("input", "task-checkbox");
      box.type = "checkbox";
      box.checked = checked;
      box.contentEditable = "false";
      const item = element("li", "task-item", box, element("span", "task-text", text || element("br")));
      item.dataset.checked = String(checked);
      return item;
    }

    createTable(rows = 2, cols = 3) {
      const table = element("table", "folio-table");
      const header = table.createTHead().insertRow();
      for (let i = 1; i <= cols; i++) header.append(element("th", "", `Header ${i}`));
      const body = table.createTBody();
      for (let i = 0; i < rows; i++) body.append(newRow(table));
      return element("div", "table-wrap", table);
    }

    #insertInline(node, space) {
      const range = this.#range();
      range.deleteContents();
      range.insertNode(node);
      if (space) {
        const after = document.createTextNode("\u00a0");
        node.after(after);
        this.#select(inside(after, true));
      } else if (node.nodeType === Node.ELEMENT_NODE) {
        range.setStartAfter(node);
        range.collapse(true);
        this.#select(range);
      } else {
        this.#select(inside(node, true));
      }
      this.#changed();
    }

    #insertBlock(node, selector, replace) {
      const range = this.#range();
      let top = enclosing(range?.startContainer);
      while (top && top !== this.el && top.parentNode !== this.el) top = top.parentNode;
      const tail = blank();
      if (replace) replace.replaceWith(node, tail);
      else if (top && top !== this.el) top.after(node, tail);
      else this.el.append(node, tail);
      this.#select(inside(selector ? node.querySelector(selector) : tail));
      this.#selection();
      this.#changed();
    }

    insertUploadedImage(assetPath, url, alt = "") {
      if (!this.el.isContentEditable) return;
      this.#focus();
      this.#insertBlock(this.createImageFigure(assetPath, url, alt));
    }

    applyMathResult({ mode, node, latex }) {
      if (!this.el.isContentEditable || (node && !this.el.contains(node))) return;
      const value = latex.trim();
      this.#focus();
      if (node) {
        if (value) {
          node.dataset.latex = value;
          renderMath(node);
        } else node.remove();
        this.#changed();
      } else if (value) {
        if (mode === "block") this.#insertBlock(this.createMathBlock(value));
        else this.#insertInline(this.createMathInline(value), true);
      }
    }

    execCommand(cmd, arg) {
      if (!this.el.isContentEditable) return;
      this.#focus();
      const range = this.#range();
      const anchor = enclosing(range.startContainer);
      switch (cmd) {
        case "bold": case "italic": case "strike": case "ul": case "ol": {
          const native = { strike: "strikeThrough", ul: "insertUnorderedList", ol: "insertOrderedList" };
          document.execCommand(native[cmd] || cmd);
          break;
        }
        case "blockStyle": case "quote": {
          const tag = cmd === "quote" ? "blockquote" : arg || "p";
          if (!/^(p|blockquote|h[1-6])$/i.test(tag)) return;
          document.execCommand("formatBlock", false, anchor.closest(tag) ? "<p>" : `<${tag}>`);
          break;
        }
        case "inlineCode": {
          const code = anchor.closest("code");
          if (!code) return this.#insertInline(element("code", "", range.toString() || "code"), true);
          if (code.closest("pre")) return;
          const text = document.createTextNode(code.textContent);
          code.replaceWith(text);
          this.#select(inside(text, true));
          break;
        }
        case "checklist": return this.#insertBlock(element("ul", "checklist", this.createChecklistItem()), ".task-text");
        case "codeBlock": return this.#insertBlock(this.createCodeBlock(), "code");
        case "table": return this.#insertBlock(this.createTable(), "th");
        case "divider": return this.#insertBlock(element("hr"));
        case "inlineMath": return this.opts.onOpenMath?.({ mode: "inline", node: null, latex: range.toString().trim() });
        case "blockMath": return this.opts.onOpenMath?.({ mode: "block", node: null, latex: "" });
        case "image": return this.opts.onRequestImage?.();
        case "wikiLink":
          this.#insertInline(document.createTextNode("[["), false);
          return this.#shortcuts();
        default: return;
      }
      this.#changed();
    }

    #closeQueries() {
      this.#query = null;
      this.opts.onWikiClose?.();
      this.opts.onSlashClose?.();
    }

    #shortcuts() {
      this.#closeQueries();
      const range = this.#range();
      const node = range?.startContainer;
      if (!range?.collapsed || node.nodeType !== Node.TEXT_NODE || node.parentElement.closest("pre,code,figcaption")) return;
      const before = node.data.slice(0, range.startOffset);
      const math = before.match(/(?<![\\$])\$(?!\s)((?:\\\$|[^$\n])+?)(?<!\s)\$$/);
      if (math) {
        range.setStart(node, math.index);
        this.#insertInline(this.createMathInline(math[1]), range.endOffset === node.length);
        return;
      }
      const wiki = before.match(/\[\[([^\[\]\n]*)$/);
      const match = wiki || before.match(/(?<!\S)\/([a-z\d-]{0,20})$/i);
      if (!match) return;
      const query = range.cloneRange();
      query.setStart(node, match.index);
      this.#query = query;
      const commit = (command, arg) => {
        if (this.#query !== query || !this.el.isContentEditable || query.toString() !== match[0]) return;
        this.#closeQueries();
        this.el.focus();
        this.#select(query);
        if (wiki) {
          const [target, ...alias] = command.split("|");
          this.#insertInline(this.createWikiLink(target.trim(), alias.join("|").trim()), query.endOffset === node.length);
        } else {
          query.deleteContents();
          this.#select(query);
          this.#changed();
          this.execCommand(command, arg);
        }
      };
      const open = wiki ? this.opts.onWikiQuery : this.opts.onSlashQuery;
      open?.(match[1], range.getBoundingClientRect(), commit);
    }

    #space(range) {
      const node = range.startContainer;
      if (!range.collapsed || node.nodeType !== Node.TEXT_NODE) return false;
      const block = node.parentElement;
      if (!block.matches("p,div") || block === this.el || block.closest("pre,code,table") || node.previousSibling) return false;
      const marker = prose(node.data.slice(0, range.startOffset));
      let replacement, target;
      if (/^#{1,3}$/.test(marker)) {
        target = replacement = element("h" + marker.length);
      } else if (["-", "*", "1."].includes(marker)) {
        target = element("li");
        replacement = element(marker === "1." ? "ol" : "ul", "", target);
      } else if (["[]", "[ ]", "- [ ]"].includes(marker)) {
        replacement = element("ul", "checklist", this.createChecklistItem());
        target = replacement.querySelector(".task-text");
      } else if (marker === ">") {
        target = element("p");
        replacement = element("blockquote", "", target);
      } else return false;
      node.deleteData(0, range.startOffset);
      target.replaceChildren(...block.childNodes);
      target.normalize();
      if (!target.firstChild) target.append(element("br"));
      block.replaceWith(replacement);
      this.#select(inside(target));
      this.#changed();
      return true;
    }

    #enter(range) {
      if (!range.collapsed) return false;
      const anchor = enclosing(range.startContainer);
      const task = anchor.closest(".task-item");
      if (task) {
        const list = task.parentNode;
        if (singleLine(task.querySelector(".task-text"))) {
          const next = this.createChecklistItem();
          task.after(next);
          this.#select(inside(next.querySelector(".task-text")));
        } else {
          task.remove();
          const paragraph = blank();
          list.after(paragraph);
          if (!list.children.length) list.remove();
          this.#select(inside(paragraph));
        }
        this.#changed();
        return true;
      }
      const line = anchor.closest("p,div");
      if (!line || line === this.el || line.closest("table,pre") || line.querySelector(":not(br)")) return false;
      const marker = line.textContent.trim();
      if (marker === "$$") {
        line.replaceChildren(element("br"));
        this.#select(inside(line));
        this.#changed();
        this.execCommand("blockMath");
      } else if (marker === "---") {
        this.#insertBlock(element("hr"), null, line);
      } else if (/^```[\w+-]*$/.test(marker)) {
        this.#insertBlock(this.createCodeBlock(marker.slice(3)), "code", line);
      } else return false;
      return true;
    }

    #keydown(event) {
      if (event.isComposing || !this.el.isContentEditable || event.target !== this.el) return;
      const key = event.key;
      if (["Escape", "Enter", "ArrowDown", "ArrowUp"].includes(key)) {
        if ((this.opts.isWikiOpen?.() && this.opts.onWikiKeydown?.(event)) ||
            (this.opts.isSlashOpen?.() && this.opts.onSlashKeydown?.(event))) {
          event.stopPropagation();
          if (key === "Escape") this.#closeQueries();
          return;
        }
      }
      const range = this.#range();
      if (!range) return;
      const anchor = enclosing(range.startContainer);
      const cell = anchor.closest("td,th");
      const pre = anchor.closest("pre");
      if (key === "Tab" && cell) {
        event.preventDefault();
        const table = cell.closest("table");
        const cells = Array.from(table.querySelectorAll("th,td"));
        const next = cells[cells.indexOf(cell) + (event.shiftKey ? -1 : 1)];
        if (next) this.#select(inside(next, true));
        else if (!event.shiftKey) {
          const row = newRow(table);
          table.tBodies[0].append(row);
          this.#select(inside(row.cells[0]));
          this.#changed();
        }
        this.#selection();
      } else if (pre && (key === "Enter" || key === "Tab")) {
        event.preventDefault();
        if (key === "Enter" && (event.metaKey || event.ctrlKey)) {
          const paragraph = blank();
          (pre.closest(".code-block-wrap") || pre).after(paragraph);
          this.#select(inside(paragraph));
          this.#changed();
        } else this.#insertInline(document.createTextNode(key === "Tab" ? "  " : "\n"), false);
      } else if ((key === " " && this.#space(range)) ||
                 (key === "Enter" && !event.shiftKey && this.#enter(range))) {
        event.preventDefault();
      }
    }

    handleTableAction(action) {
      const cell = this.activeTableCell;
      if (!this.el.isContentEditable || !cell || !this.el.contains(cell)) return;
      const table = cell.closest("table");
      const row = cell.parentNode;
      const index = cell.cellIndex;
      const body = table.tBodies[0];
      let focus = cell;
      switch (action) {
        case "addRow":
          if (row.parentNode === body) row.after(newRow(table));
          else body.append(newRow(table));
          break;
        case "addCol":
          for (const current of table.rows) {
            const column = current.parentNode === body ? element("td", "", element("br")) : element("th", "", "Column");
            current.cells[index].after(column);
          }
          break;
        case "delRow":
          if (row.parentNode !== body || body.rows.length <= 1) return;
          focus = (row.nextElementSibling || row.previousElementSibling).cells[index];
          row.remove();
          break;
        case "delCol":
          if (row.cells.length <= 1) return;
          focus = cell.nextElementSibling || cell.previousElementSibling;
          for (const current of table.rows) current.deleteCell(index);
          break;
        case "delTable":
          (table.closest(".table-wrap") || table).remove();
          focus = null;
          break;
        default: return;
      }
      if (focus) {
        this.el.focus();
        this.#select(inside(focus, true));
      }
      this.#controls(focus);
      this.#changed();
    }

    #click(event) {
      const target = event.target;
      const link = target.closest("a[href]");
      if (link?.matches(".wiki-link")) {
        event.preventDefault();
        this.opts.onFollowWikiLink?.(link.dataset.target || link.textContent);
      } else if (link && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        if (link.getAttribute("href") !== "#") window.open(link.href, "_blank", "noopener,noreferrer");
      } else if (this.el.isContentEditable) {
        const math = target.closest(".math-inline,.math-block");
        if (math) {
          event.preventDefault();
          const mode = math.matches(".math-inline") ? "inline" : "block";
          this.opts.onOpenMath?.({ mode, node: math, latex: math.dataset.latex });
        } else if (target.matches(".task-checkbox")) {
          target.closest(".task-item").dataset.checked = String(target.checked);
          this.#changed();
        } else if (target.matches(".image-delete-btn,.code-delete-btn")) {
          target.closest(".note-image,.code-block-wrap").remove();
          this.#changed();
        }
      }
    }

    #transfer(event, data) {
      if (!data || event.target.matches("input")) return;
      event.preventDefault();
      if (!this.el.isContentEditable) return;
      const file = Array.from(data.files).find(item => item.type.startsWith("image/"));
      if (file) {
        this.saveSelection();
        this.opts.onUploadImageFile?.(file);
        return;
      }
      const text = data.getData("text/plain");
      if (!text) return;
      const range = this.#range();
      if (range && enclosing(range.startContainer).closest("pre")) {
        this.#insertInline(document.createTextNode(text.replaceAll("\r\n", "\n")), false);
      } else {
        document.execCommand("insertText", false, text);
      }
    }
  }

  window.FolioEditor = FolioEditor;
  window.FolioHydrateMath = hydrateMath;
})();
