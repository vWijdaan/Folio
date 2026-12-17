/* Authoring controls are installed only for an editable opening in the studio. */
(() => {
  "use strict";

  const states = ["statement", "question", "decision"];
  const kinds = ["leads", "challenges", "settles"];

  function clamp(value, min, max) {
    return Math.max(min, Math.min(value, max));
  }

  class Editor extends window.FolioBoard {
    uploads = new WeakMap();

    constructor(host, options) {
      super(host, options);
      const add = this.stage.querySelector('[data-board-act="reset"]');
      add.dataset.boardAct = "addCard";
      add.title = "Add Card (or double-click canvas)";
      add.classList.add("accent");
      add.textContent = "+ Card";
      add.onclick = () => this.add(this.unproject(this.center()));
      this.stage.insertAdjacentHTML("beforeend", `
        <div class="board-hint" data-role="hint">Double-click to add card · Drag port to link · Scroll to pan</div>
        <div class="glass-menu board-card-menu" data-role="cardMenu" hidden>
          <button type="button" class="menu-row" data-card-act="figure"><span></span></button>
          <button type="button" class="menu-row" data-card-act="toggleSpine"><span></span></button>
          <div class="menu-divider"></div>
          <button type="button" class="menu-row danger" data-card-act="delete"><span>Delete Card</span></button>
        </div>
        <div class="board-edge-popover" data-role="edgePopover" hidden>
          ${kinds.map(kind => `<button type="button" class="edge-kind-btn" data-edge-kind="${kind}">${kind}</button>`).join("")}
          <span class="board-pill-sep"></span>
          <button type="button" class="edge-kind-btn danger" data-edge-del="1" title="Remove connection">×</button>
        </div>`);
      this.hint = this.stage.querySelector(".board-hint");
      this.menu = this.stage.querySelector(".board-card-menu");
      this.popover = this.stage.querySelector(".board-edge-popover");
      this.menu.onclick = event => this.cardAction(event.target.closest("button")?.dataset.cardAct);
      this.popover.onclick = event => {
        const button = event.target.closest("button");
        if (!button || !this.selected) return;
        if (button.dataset.edgeDel) {
          this.edges = this.edges.filter(edge => edge !== this.selected);
          this.selected = null;
        } else this.selected.kind = button.dataset.edgeKind;
        this.changed();
      };
      this.stage.addEventListener("dblclick", event => {
        const target = event.target;
        if (target === this.stage || target === this.world || target === this.layer) {
          this.add(this.unproject(this.point(event)));
        }
      });
      document.addEventListener("pointerdown", event => {
        if (!this.stage.offsetParent || this.menu.contains(event.target) ||
            this.popover.contains(event.target) || event.target.closest(".board-edge-hit")) return;
        this.dismiss();
      }, { signal: this.lifetime.signal });
    }

    load(data, view) {
      this.dismiss();
      super.load(structuredClone(data), view);
    }

    getData() {
      // Positions in the viewer are temporary. Only completed moves enter v1.
      return structuredClone({
        version: 1, title: this.title, nodes: [...this.cards.values()], edges: this.edges,
      });
    }

    setTitle(title) {
      this.title = title || "Untitled Board";
      if (this.chip) this.chip.textContent = this.title;
    }

    changed() {
      this.render();
      this.options.onChange?.(this.getData());
    }

    repositioned(id) {
      Object.assign(this.cards.get(id), this.positions.get(id));
      this.positions.delete(id);
      this.changed();
    }

    dismiss() {
      this.menu.hidden = this.popover.hidden = true;
      this.menuCard = null;
      this.paths?.get(this.selected)?.classList.remove("is-selected");
      this.selected = null;
    }

    clear() {
      this.dismiss();
      super.clear();
    }

    move(...args) {
      this.dismiss();
      super.move(...args);
    }

    render() {
      this.hint.classList.toggle("is-hidden", this.cards.size > 2);
      super.render();
      if (!this.paths.has(this.selected)) {
        this.popover.hidden = true;
        this.selected = null;
      }
    }

    showBody(body, card) {
      body.classList.toggle("is-empty", !card.body);
      if (card.body) super.showBody(body, card);
      else body.innerHTML = '<span class="node-placeholder">Add a crisp thought…</span>';
    }

    showCard(card) {
      const el = super.showCard(card);
      const dot = el.querySelector(".state-dot");
      dot.disabled = false;
      dot.dataset.nodeAct = "cycleState";
      dot.title = "Click to cycle: statement → question → decision";
      el.querySelector(".node-head").insertAdjacentHTML("beforeend", `
        <button type="button" class="node-more-btn" data-node-act="menu" title="Card options" aria-label="Card options">
          <svg viewBox="0 0 16 16" fill="currentColor">
            <circle cx="3.5" cy="8" r="1.2"/><circle cx="8" cy="8" r="1.2"/><circle cx="12.5" cy="8" r="1.2"/>
          </svg>
        </button>`);
      for (const side of ["N", "E", "S", "W"]) {
        const port = document.createElement("span");
        port.className = "node-port port-" + side.toLowerCase();
        port.dataset.port = side;
        port.title = "Drag to connect";
        port.onpointerdown = event => {
          if (event.button === 0) this.connect(event, card, side);
        };
        el.append(port);
      }
      el.oncontextmenu = event => {
        event.preventDefault();
        this.openMenu(card, this.point(event), false);
      };
      el.ondragover = event => {
        if (event.dataTransfer.types.includes("Files")) {
          event.preventDefault();
          el.classList.add("is-drop-target");
        }
      };
      el.ondragleave = () => el.classList.remove("is-drop-target");
      el.ondrop = async event => {
        el.classList.remove("is-drop-target");
        const file = [...event.dataTransfer.files].find(item => item.type.startsWith("image/"));
        if (!file) return;
        event.preventDefault();
        event.stopPropagation();
        const request = Symbol();
        this.uploads.set(card, request);
        const image = await this.options.onUploadImage?.(file);
        if (image && this.uploads.get(card) === request) {
          this.figure(card, { image, caption: file.name.replace(/\.[^.]+$/, "") });
        }
      };
      return el;
    }

    add({ x, y }) {
      this.dismiss();
      let next = this.cards.size + 1;
      while (this.cards.has(`card-${next}`)) next++;
      const card = {
        id: `card-${next}`, title: "New Idea", body: "", state: "statement",
        x: Math.round(x - 148), y: Math.round(y - 48),
      };
      this.cards.set(card.id, card);
      this.showCard(card);
      this.changed();
      this.edit(card, "title");
    }

    activate(card, target) {
      if (target.closest("input,textarea,.node-port")) return;
      const button = target.closest("[data-node-act]");
      if (button?.dataset.nodeAct === "cycleState") {
        card.state = states[(states.indexOf(card.state) + 1) % states.length];
        if (this.peek === card.id) this.peek = null;
        this.showCard(card);
        this.changed();
      } else if (button) {
        const rect = button.getBoundingClientRect();
        this.openMenu(card, this.point({ clientX: rect.right, clientY: rect.bottom + 6 }), true);
      } else if (this.mode === "spine" && card.state === "decision") super.activate(card);
      else if (target.closest(".node-title")) this.edit(card, "title");
      else if (target.closest(".node-body")) this.edit(card, "body");
      else super.activate(card);
    }

    commitPendingEdit() {
      this.stage.querySelector(".node-title-edit,.node-body-edit")?.blur();
    }

    edit(card, field) {
      this.dismiss();
      const title = field === "title";
      const el = this.elements.get(card.id);
      const holder = el.querySelector(".node-" + field);
      const input = document.createElement(title ? "input" : "textarea");
      input.className = `node-${field}-edit`;
      input.placeholder = title ? "Card title" : "1–2 crisp sentences ($math$ and [[Note]] supported)…";
      input.value = card[field];
      holder.classList.remove("is-empty");
      holder.replaceChildren(input);
      if (!title) {
        input.rows = 3;
        input.oninput = () => {
          input.style.height = "auto";
          input.style.height = Math.max(54, input.scrollHeight) + "px";
        };
        input.oninput();
      }
      let cancel = false, advance = false;
      input.onblur = () => {
        const next = input.value.trim() || (title ? "Untitled Card" : "");
        const changed = !cancel && next !== card[field];
        if (changed) card[field] = next;
        if (title) {
          holder.textContent = card.title;
          const img = el.querySelector(".board-node-figure img");
          if (img && !card.figure.caption) img.alt = card.title;
        } else this.showBody(holder, card);
        if (changed) this.changed();
        if (advance) this.edit(card, "body");
      };
      input.onkeydown = event => {
        if (event.isComposing) return;
        if (event.key === "Escape") cancel = true;
        else if (event.key === "Enter" && (title || event.metaKey || event.ctrlKey)) advance = title;
        else return;
        event.preventDefault();
        event.stopPropagation();
        input.blur();
      };
      input.focus();
      if (title) input.select();
      else input.setSelectionRange(input.value.length, input.value.length);
    }

    openMenu(card, point, alignRight) {
      this.dismiss();
      this.menuCard = card;
      const menu = this.menu;
      menu.querySelector('[data-card-act="figure"] span').textContent = card.figure ? "Edit Visual…" : "Add Visual…";
      menu.querySelector('[data-card-act="toggleSpine"] span').textContent =
        this.scene.spine.has(card.id) ? "Hide from Spine" : "Include in Spine";
      menu.hidden = false;
      const x = point.x - (alignRight ? menu.offsetWidth : 0);
      menu.style.left = clamp(x, 12, this.stage.clientWidth - menu.offsetWidth - 12) + "px";
      menu.style.top = clamp(point.y, 12, this.stage.clientHeight - menu.offsetHeight - 12) + "px";
    }

    cardAction(action) {
      const card = this.menuCard;
      if (!card || !action) return;
      this.dismiss();
      const { id } = card;
      if (action === "figure") {
        this.options.onEditFigure?.(structuredClone(card), figure => this.figure(card, figure));
        return;
      }
      if (action === "toggleSpine") card.spine = !this.scene.spine.has(id);
      if (action === "delete") {
        this.cards.delete(id);
        this.edges = this.edges.filter(edge => edge.from !== id && edge.to !== id);
        const el = this.elements.get(id);
        this.observer.unobserve(el);
        el.remove();
        this.elements.delete(id);
        if (this.hover === id) this.hover = null;
        if (this.lock === id) this.lock = null;
        if (this.peek === id) this.peek = null;
      }
      this.changed();
    }

    figure(card, value) {
      if (this.lifetime.signal.aborted || this.cards.get(card.id) !== card) return;
      this.uploads.delete(card);
      this.commitPendingEdit();
      if (value) card.figure = value;
      else delete card.figure;
      this.showCard(card);
      this.changed();
    }

    connect(event, card, side) {
      const a = this.ports(card.id)[side];
      const draft = document.createElementNS(this.lines.namespaceURI, "path");
      draft.setAttribute("class", "edge-draft");
      draft.dataset.role = "draftEdge";
      this.lines.after(draft);
      this.stage.classList.add("is-connecting");
      this.track(event, e => {
        const { x, y } = this.unproject(this.point(e));
        const length = clamp(Math.hypot(x - a.x, y - a.y) * 0.35, 30, 110);
        draft.setAttribute("d", `M ${a.x} ${a.y} Q ${a.x + a.nx * length} ${a.y + a.ny * length}, ${x} ${y}`);
      }, e => {
        draft.remove();
        this.stage.classList.remove("is-connecting");
        if (e.type !== "pointerup" || this.cards.get(card.id) !== card) return;
        const target = document.elementFromPoint(e.clientX, e.clientY)?.closest(".board-node");
        const other = this.cards.get(target?.dataset.id);
        if (other && other !== card) this.join(card, other);
      });
    }

    join(source, target) {
      const from = source.id, to = target.id;
      this.selected = this.edges.find(edge => edge.from === from && edge.to === to);
      if (this.selected) {
        this.render();
        return;
      }
      const answers = source.state === "decision" && target.state === "question" &&
        this.edges.some(edge => edge.kind === "leads" && edge.to === to);
      this.selected = { from, to, kind: answers ? "settles" : "leads" };
      this.edges.push(this.selected);
      this.changed();
    }

    draw(edge, geometry) {
      const path = super.draw(edge, geometry);
      if (edge.shortcut) return;
      const hit = document.createElementNS(path.namespaceURI, "path");
      hit.setAttribute("class", "board-edge-hit");
      hit.setAttribute("d", geometry.path);
      hit.onclick = () => {
        const active = edge === this.selected;
        this.dismiss();
        if (!active) this.selected = edge;
        this.render();
      };
      path.after(hit);
      if (this.selected !== edge) return;
      path.classList.add("is-selected");
      const pill = this.popover;
      for (const button of pill.querySelectorAll("[data-edge-kind]")) {
        button.classList.toggle("is-active", button.dataset.edgeKind === edge.kind);
      }
      pill.hidden = false;
      const x = geometry.x * this.camera.scale + this.camera.x;
      const y = geometry.y * this.camera.scale + this.camera.y;
      pill.style.left = clamp(x - pill.offsetWidth / 2, 14, this.stage.clientWidth - pill.offsetWidth - 14) + "px";
      pill.style.top = clamp(y - 42, 60, this.stage.clientHeight - 54) + "px";
    }
  }

  // Trash uses the unadorned viewer. Dispose global handlers when switching
  // surfaces, but keep the current camera on an external refresh.
  window.FolioCanvas = class {
    constructor(host, options = {}) {
      this.host = host;
      this.options = options;
    }

    load(data, { preserveView = false, readOnly = this.options.readOnly } = {}) {
      const Surface = readOnly ? window.FolioBoard : Editor;
      if (this.surface?.constructor !== Surface) {
        this.surface?.dispose();
        this.surface = new Surface(this.host, this.options);
        preserveView = false;
      }
      this.surface.load(data, { preserveView });
    }

    commitPendingEdit() { this.surface?.commitPendingEdit?.(); }
    setTitle(title) { this.surface.setTitle(title); }
    getData() { return this.surface.getData(); }
  };
})();
