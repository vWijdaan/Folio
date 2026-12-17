/* The archive and the studio both navigate the same normalized v1 board. */
(() => {
  "use strict";

  function link(index, from, to) {
    if (!index.has(from)) index.set(from, new Set());
    index.get(from).add(to);
  }

  // Set iteration also visits newly discovered vertices, once, including on cycles.
  function reach(index, start, stop = new Set()) {
    const seen = new Set([start]);
    for (const id of seen) {
      if (id !== start && stop.has(id)) continue;
      for (const next of index.get(id) || []) seen.add(next);
    }
    return seen;
  }

  function progression(cards, edges) {
    const next = new Map();
    for (const { from, to, kind } of edges) {
      if (kind === "leads") link(next, from, to);
      if (kind === "settles" && cards.get(to).state === "question") link(next, to, from);
    }
    return next;
  }

  function shortcuts(cards, edges, visible, spine, direct) {
    const adjacent = new Map();
    for (const { from, to } of direct) {
      link(adjacent, from, to);
      link(adjacent, to, from);
    }
    const forward = progression(cards, edges);
    const routes = progression(cards, direct);
    const candidates = [];
    for (const from of spine) {
      // Stop at the first visible card along each branch. A visible relation
      // in either direction already draws a curve between those two cards.
      for (const to of reach(forward, from, visible)) {
        if (to === from || !visible.has(to) || adjacent.get(from)?.has(to)) continue;
        link(routes, from, to);
        candidates.push({ from, to, kind: "leads", shortcut: true });
      }
    }
    // Reduce only synthetic paths. Test each against the routes still drawn.
    return candidates.filter(({ from, to }) => {
      routes.get(from).delete(to);
      if (reach(routes, from).has(to)) return false;
      link(routes, from, to);
      return true;
    });
  }

  function project(cards, edges, mode, decision) {
    const settled = new Map();
    const challenges = new Map();
    const critics = new Map();
    for (const { from, to, kind } of edges) {
      if (kind === "settles") {
        settled.set(to, cards.get(to).state === "question" ? "resolved" : "receded");
      } else if (kind === "challenges") {
        link(challenges, from, to);
        link(critics, to, from);
      }
    }
    const status = new Map();
    const spine = new Set();
    for (const [id, card] of cards) {
      let effective = settled.get(id) || card.status;
      if (!effective && card.spine !== true && challenges.has(id) &&
          [...challenges.get(id)].every(target => settled.get(target) === "receded")) {
        effective = "receded";
      }
      if (effective) status.set(id, effective);
      if (card.spine ?? !effective) spine.add(id);
    }

    const peeked = new Set();
    const visible = new Set(mode === "spine" && spine.size ? spine : cards.keys());
    if (mode === "spine" && decision) {
      for (const edge of edges) {
        if (edge.from === decision && edge.kind === "settles" && !spine.has(edge.to)) peeked.add(edge.to);
      }
      for (const id of peeked) {
        visible.add(id);
        for (const other of critics.get(id) || []) if (!spine.has(other)) peeked.add(other);
      }
    }
    const drawn = edges.filter(edge => visible.has(edge.from) && visible.has(edge.to));
    if (mode === "spine" && visible.size < cards.size) {
      drawn.push(...shortcuts(cards, edges, visible, spine, drawn));
    }
    const upstream = new Map(), downstream = new Map();
    for (const edge of drawn) {
      const { from, to } = edge;
      const [a, b] = edge.kind === "settles" ? [to, from] : [from, to];
      link(downstream, a, b);
      link(upstream, b, a);
    }
    return { visible, spine, status, peeked, drawn, upstream, downstream };
  }

  const svgNS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs) {
    const node = document.createElementNS(svgNS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  }

  function unsafe(url) {
    return /^(?:javascript:|vbscript:|data:text\/html)/i.test(url.replace(/[\s\x00-\x1f]/g, ""));
  }

  // A pasted figure may be displayed before its first trip through the board reader.
  // Rebuild static SVG elements only, never interpret the paste as HTML.
  const shapes = new Map(`svg g defs symbol use switch a view title desc path rect circle ellipse line polyline
    polygon text tspan textPath image marker pattern mask clipPath linearGradient radialGradient stop filter
    feBlend feColorMatrix feComponentTransfer feComposite feConvolveMatrix feDiffuseLighting feDisplacementMap
    feDistantLight feDropShadow feFlood feFuncA feFuncB feFuncG feFuncR feGaussianBlur feImage feMerge feMergeNode
    feMorphology feOffset fePointLight feSpecularLighting feSpotLight feTile feTurbulence`
    .split(/\s+/).map(name => [name.toLowerCase(), name]));

  function illustration(source) {
    if (source.includes("<!DOCTYPE")) return null;
    const root = new DOMParser().parseFromString(source, "image/svg+xml").documentElement;
    if (root.tagName.toLowerCase() !== "svg") return null;
    function copy(element, tag) {
      const out = svg(tag, {});
      for (const attr of element.attributes) {
        const name = attr.localName.toLowerCase();
        if (name.startsWith("on") || (name === "href" && unsafe(attr.value))) continue;
        out.setAttributeNS(attr.namespaceURI, attr.name, attr.value);
      }
      for (const child of element.childNodes) {
        if (child.nodeType === Node.TEXT_NODE || child.nodeType === Node.CDATA_SECTION_NODE) out.append(child.data);
        else if (child.nodeType === Node.ELEMENT_NODE) {
          const name = shapes.get(child.tagName.toLowerCase());
          if (name) out.append(copy(child, name));
        }
      }
      return out;
    }
    return copy(root, "svg");
  }

  function visual(card, prefix) {
    const { image, caption, svg: source } = card.figure;
    const box = document.createElement("figure");
    box.className = "board-node-figure";
    if (source) {
      const drawing = illustration(source);
      if (drawing) box.append(drawing);
      box.classList.add("is-svg");
    } else if (image && !unsafe(image)) {
      const img = new Image();
      img.alt = caption || card.title;
      img.loading = "lazy";
      img.src = image.replace(/^(?:\.\.\/)*assets\//, prefix);
      box.classList.add("is-image");
      box.append(img);
    }
    return box;
  }

  const literal = /`([^`\n]+)`|(?<!\\)\$(?!\s)((?:\\\$|[^$\n])+?)(?<!\s)\$(?!\d)/g;
  const links = /\[\[([^\]|]+?)(?:\|([^\]]+?))?\]\]|\[((?:[^[\]]|\[[^[\]]*\])+)\]\(([^)]+)\)/;
  const inline = new RegExp(`${literal.source}|${links.source}`, "g");

  function verbatim(code, math) {
    if (code) {
      const node = document.createElement("code");
      node.textContent = code;
      return node;
    }
    const node = document.createElement("span");
    node.className = "math-inline";
    node.dataset.latex = math;
    try {
      if (window.katex) window.katex.render(math, node, { throwOnError: false });
      else node.textContent = `$${math}$`;
    } catch {
      node.textContent = `$${math}$`;
    }
    return node;
  }

  function linkLabel(node, label) {
    let start = 0;
    for (const match of label.matchAll(literal)) {
      node.append(label.slice(start, match.index), verbatim(match[1], match[2]));
      start = match.index + match[0].length;
    }
    node.append(label.slice(start));
  }

  function prose(container, text, options) {
    const parts = [];
    const plain = text.replaceAll("\0", "�").replace(inline, (_, code, math, target, alias, label, url) => {
      let node;
      if (code || math) {
        node = verbatim(code, math);
      } else if (target) {
        const key = target.trim();
        const href = options.resolveWikiHref ? options.resolveWikiHref(key) : "#";
        node = document.createElement(href ? "a" : "span");
        node.className = href ? "wiki-link" : "wiki-link wiki-missing";
        if (href) node.href = href;
        if (options.onFollowWikiLink) node.dataset.wikiTarget = key;
        linkLabel(node, (alias || target).trim());
      } else if (unsafe(url)) {
        node = document.createTextNode(label);
      } else {
        node = document.createElement("a");
        node.href = url.trim();
        if (/^https?:\/\//i.test(url.trim())) {
          node.target = "_blank";
          node.rel = "noopener noreferrer";
        }
        linkLabel(node, label);
      }
      parts.push(node);
      return "\0";
    });
    // Only escaped plain text reaches the emphasis pass; the nodes are opaque.
    container.innerHTML = plain.replaceAll("&", "&amp;").replaceAll("<", "&lt;")
      .replace(/\*\*([^\s*](?:.*?[^\s*])?)\*\*/g, "<strong>$1</strong>")
      .replace(/(?<!\*)\*([^\s*](?:[^*]*?[^\s*])?)\*(?!\*)/g, "<em>$1</em>")
      .replaceAll("\n", "<br>").replaceAll("\0", "<slot></slot>");
    container.querySelectorAll("slot").forEach((slot, i) => slot.replaceWith(parts[i]));
  }

  function ports({ x, y, w, h }) {
    return {
      N: { x: x + w / 2, y, nx: 0, ny: -1 },
      E: { x: x + w, y: y + h / 2, nx: 1, ny: 0 },
      S: { x: x + w / 2, y: y + h, nx: 0, ny: 1 },
      W: { x, y: y + h / 2, nx: -1, ny: 0 },
    };
  }

  function curve(left, right) {
    const starts = Object.values(ports(left)), ends = Object.values(ports(right));
    let best;
    for (const a of starts) {
      for (const b of ends) {
        const dx = b.x - a.x, dy = b.y - a.y;
        const distance = Math.hypot(dx, dy);
        let score = distance;
        // Prefer short curves that leave both cards facing outwards.
        if (distance > 1 && dx * a.nx + dy * a.ny < -0.15 * distance) score += 45;
        if (distance > 1 && dx * b.nx + dy * b.ny > 0.15 * distance) score += 45;
        if (!best || score < best.score) best = { a, b, score, distance };
      }
    }
    const { a, b, distance } = best;
    const handle = Math.max(34, Math.min(132, distance * 0.38));
    const control = p => ({ x: p.x + p.nx * handle, y: p.y + p.ny * handle });
    const c = control(a), d = control(b);
    const point = p => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`;
    return {
      path: `M ${point(a)} C ${point(c)}, ${point(d)}, ${point(b)}`,
      x: (a.x + 3 * c.x + 3 * d.x + b.x) / 8,
      y: (a.y + 3 * c.y + 3 * d.y + b.y) / 8,
    };
  }

  function bounds(boxes) {
    if (!boxes.size) return { x: 0, y: 0, w: 640, h: 420 };
    let x = Infinity, y = Infinity, right = -Infinity, bottom = -Infinity;
    for (const box of boxes.values()) {
      x = Math.min(x, box.x);
      y = Math.min(y, box.y);
      right = Math.max(right, box.x + box.w);
      bottom = Math.max(bottom, box.y + box.h);
    }
    return { x, y, w: right - x, h: bottom - y };
  }

  function arrows() {
    const defs = svg("defs", {});
    for (const [name, color, width] of [
      ["muted", "currentColor", 1.5], ["ink", "var(--ink)", 1.6],
      ["accent", "var(--accent)", 1.6], ["warn", "var(--board-warn)", 1.5],
    ]) {
      const marker = svg("marker", {
        id: "fb-arrow-" + name, viewBox: "0 0 10 10", refX: 8.4, refY: 5,
        markerWidth: 6.2, markerHeight: 6.2, orient: "auto",
      });
      marker.append(svg("path", {
        d: "M 1 1.6 L 8.4 5 L 1 8.4", fill: "none", stroke: color, "stroke-width": width,
        "stroke-linecap": "round", "stroke-linejoin": "round",
      }));
      defs.append(marker);
    }
    return defs;
  }

  class Viewer {
    mode = "web";
    camera = { x: 0, y: 0, scale: 1 };
    positions = new Map();
    elements = new Map();
    lifetime = new AbortController();
    observer = new ResizeObserver(() => this.layout());

    constructor(host, options = {}) {
      this.options = options;
      host.classList.add("folio-board-host");
      host.innerHTML = `
        <div class="board-stage">
          <div class="board-controls" role="toolbar" aria-label="Board controls">
            <div class="board-glass-pill" role="group" aria-label="View mode">
              <button type="button" class="board-seg" data-board-mode="web">Web</button>
              <button type="button" class="board-seg" data-board-mode="spine">Spine</button>
            </div>
            <div class="board-glass-pill" role="group" aria-label="Viewport">
              <button type="button" class="board-ctrl icon" data-board-act="zoomOut" title="Zoom out">−</button>
              <span class="board-zoom-readout" data-role="zoomReadout">100%</span>
              <button type="button" class="board-ctrl icon" data-board-act="zoomIn" title="Zoom in">+</button>
              <span class="board-pill-sep"></span>
              <button type="button" class="board-ctrl" data-board-act="fit" title="Fit view (0)">Fit</button>
              <span class="board-pill-sep"></span>
              <button type="button" class="board-ctrl" data-board-act="reset" title="Reset layout">Reset</button>
            </div>
          </div>
          <div class="board-world" data-role="world">
            <svg class="board-edges" data-role="edgesSvg" width="1" height="1" aria-hidden="true">
              <g data-role="edgeLayer"></g>
            </svg>
            <div class="board-nodes" data-role="nodeLayer"></div>
          </div>
          <div class="board-minimap" data-role="minimap" aria-label="Board minimap">
            <svg data-role="minimapSvg" viewBox="0 0 184 118"></svg>
          </div>
        </div>`;
      this.stage = host.firstElementChild;
      this.world = host.querySelector(".board-world");
      this.layer = host.querySelector(".board-nodes");
      this.lines = host.querySelector('[data-role="edgeLayer"]');
      this.lines.before(arrows());
      this.map = host.querySelector(".board-minimap");
      this.readout = host.querySelector(".board-zoom-readout");
      if (options.showTitleChip) {
        this.chip = document.createElement("div");
        this.chip.className = "board-title-chip";
        this.chip.dataset.role = "titleChip";
        this.stage.prepend(this.chip);
      }
      this.bindNavigation();
    }

    dispose() {
      this.lifetime.abort();
      this.observer.disconnect();
    }

    showBody(body, card) {
      prose(body, card.body, this.options);
    }

    load(data, { preserveView = false } = {}) {
      this.observer.disconnect();
      this.title = data.title;
      if (this.chip) this.chip.textContent = this.title;
      this.cards = new Map(data.nodes.map(card => [card.id, card]));
      this.edges = data.edges;
      this.positions.clear();
      this.elements.clear();
      this.layer.replaceChildren();
      this.hover = null;
      if (!preserveView) this.mode = "web";
      if (!preserveView || !this.cards.has(this.lock)) this.lock = null;
      if (!preserveView || this.cards.get(this.peek)?.state !== "decision") this.peek = null;
      for (const card of this.cards.values()) this.showCard(card);
      this.render();
      if (!preserveView) this.fitView();
    }

    showCard(card) {
      const el = document.createElement("article");
      el.className = "board-node";
      el.dataset.id = card.id;
      el.dataset.state = card.state;
      el.innerHTML = `<header class="node-head"><button type="button" class="state-dot" disabled></button>
        <h2 class="node-title"></h2></header><div class="node-body"></div>`;
      el.querySelector(".state-dot").title = card.state;
      el.querySelector(".node-title").textContent = card.title;
      const body = el.querySelector(".node-body");
      if (card.figure) body.before(visual(card, this.options.assetPrefix || "/vault-assets/"));
      this.showBody(body, card);
      const previous = this.elements.get(card.id);
      if (previous) {
        this.observer.unobserve(previous);
        previous.replaceWith(el);
      } else this.layer.append(el);
      this.elements.set(card.id, el);
      this.place(card.id, this.positions.get(card.id) || card);
      this.observer.observe(el);
      el.onmouseenter = () => { this.hover = card.id; this.highlight(); };
      el.onmouseleave = () => {
        if (this.hover === card.id) { this.hover = null; this.highlight(); }
      };
      return el;
    }

    place(id, { x, y }) {
      const el = this.elements.get(id);
      el.style.left = x + "px";
      el.style.top = y + "px";
    }

    box(id) {
      const { x, y } = this.positions.get(id) || this.cards.get(id);
      const el = this.elements.get(id);
      return { x, y, w: el.offsetWidth || 296, h: el.offsetHeight || 140 };
    }

    ports(id) { return ports(this.box(id)); }

    render() {
      this.stage.dataset.mode = this.mode;
      for (const button of this.stage.querySelectorAll("[data-board-mode]")) {
        const active = button.dataset.boardMode === this.mode;
        button.classList.toggle("is-active", active);
        button.setAttribute("aria-pressed", active);
      }
      this.scene = project(this.cards, this.edges, this.mode, this.peek);
      const { status, spine, visible, peeked } = this.scene;
      for (const [id, el] of this.elements) {
        if (status.has(id)) el.dataset.status = status.get(id);
        else delete el.dataset.status;
        if (spine.has(id)) el.dataset.spine = "true";
        else delete el.dataset.spine;
        el.classList.toggle("is-hidden", !visible.has(id));
        el.inert = !visible.has(id);
        el.classList.toggle("is-peeked", peeked.has(id));
        el.classList.toggle("is-focused", this.lock === id || this.peek === id);
      }
      this.layout();
    }

    layout() {
      const { visible, drawn } = this.scene;
      const boxes = new Map();
      for (const id of visible) boxes.set(id, this.box(id));
      this.bounds = bounds(boxes);
      this.lines.replaceChildren();
      this.paths = new Map();
      for (const edge of drawn) {
        this.draw(edge, curve(boxes.get(edge.from), boxes.get(edge.to)));
      }
      this.highlight();
      this.minimap(boxes);
    }

    draw(edge, geometry) {
      const path = svg("path", { d: geometry.path, class: "board-edge-path kind-" + edge.kind });
      if (edge.shortcut) path.classList.add("is-shortcut");
      if (edge.kind === "settles") {
        path.classList.add(this.cards.get(edge.to).state === "question" ? "is-resolves" : "is-recedes");
      }
      this.lines.append(path);
      this.paths.set(edge, path);
      return path;
    }

    highlight() {
      const { visible, upstream, downstream } = this.scene;
      const focus = this.hover || this.lock;
      const family = visible.has(focus)
        ? new Set([...reach(upstream, focus), ...reach(downstream, focus)]) : null;
      function light(el, lit) {
        el.classList.toggle("is-lit", !!lit);
        el.classList.toggle("is-dim", !!family && !lit);
      }
      for (const id of visible) light(this.elements.get(id), family?.has(id));
      for (const [edge, path] of this.paths) {
        const lit = family?.has(edge.from) && family.has(edge.to);
        light(path, lit);
        const accent = edge.shortcut || path.classList.contains("is-resolves");
        const marker = accent ? "accent" : edge.kind === "challenges" ? "warn" : lit ? "ink" : "muted";
        path.setAttribute("marker-end", `url(#fb-arrow-${marker})`);
      }
    }

    minimap(boxes) {
      const { x, y, w, h } = this.bounds;
      const width = Math.max(240, w), height = Math.max(160, h);
      const scale = Math.min(156 / width, 90 / height);
      const ox = (184 - width * scale) / 2 - x * scale;
      const oy = (118 - height * scale) / 2 - y * scale;
      this.mini = { x: ox, y: oy, scale };
      const content = document.createDocumentFragment();
      for (const [edge, path] of this.paths) {
        const a = boxes.get(edge.from), b = boxes.get(edge.to);
        const accent = edge.shortcut || path.classList.contains("is-resolves");
        content.append(svg("line", {
          class: accent ? "mm-edge-accent" : "mm-edge",
          x1: ((a.x + a.w / 2) * scale + ox).toFixed(1), y1: ((a.y + a.h / 2) * scale + oy).toFixed(1),
          x2: ((b.x + b.w / 2) * scale + ox).toFixed(1), y2: ((b.y + b.h / 2) * scale + oy).toFixed(1),
        }));
      }
      for (const [id, box] of boxes) {
        const state = this.cards.get(id).state;
        content.append(svg("rect", {
          class: `mm-node state-${state}` + (this.scene.status.has(id) ? " is-soft" : ""),
          x: (box.x * scale + ox).toFixed(1), y: (box.y * scale + oy).toFixed(1), rx: 2,
          width: Math.max(6, box.w * scale).toFixed(1), height: Math.max(4, box.h * scale).toFixed(1),
        }));
      }
      this.viewport = svg("rect", { class: "mm-viewport", "data-role": "mmViewport", rx: 3 });
      this.map.firstElementChild.replaceChildren(content, this.viewport);
      this.showViewport();
    }

    showViewport() {
      const { x, y, scale } = this.camera;
      const ratio = this.mini.scale / scale;
      this.viewport.setAttribute("x", (this.mini.x - x * ratio).toFixed(1));
      this.viewport.setAttribute("y", (this.mini.y - y * ratio).toFixed(1));
      this.viewport.setAttribute("width", Math.max(10, this.stage.clientWidth * ratio).toFixed(1));
      this.viewport.setAttribute("height", Math.max(8, this.stage.clientHeight * ratio).toFixed(1));
    }

    move(x, y, scale = this.camera.scale) {
      this.camera = { x, y, scale };
      this.world.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
      this.stage.style.backgroundSize = `${24 * scale}px ${24 * scale}px`;
      this.stage.style.backgroundPosition = `${x}px ${y}px`;
      this.readout.textContent = Math.round(scale * 100) + "%";
      this.showViewport();
    }

    fitView() {
      const { x, y, w, h } = this.bounds;
      const width = Math.max(120, w), height = Math.max(100, h);
      const roomX = Math.max(200, this.stage.clientWidth - 144);
      const roomY = Math.max(200, this.stage.clientHeight - 144);
      const scale = Math.max(0.4, Math.min(1.06, roomX / width, roomY / height));
      this.move(72 + (roomX - width * scale) / 2 - x * scale,
        76 + (roomY - height * scale) / 2 - y * scale, scale);
    }

    point(event, element = this.stage) {
      const rect = element.getBoundingClientRect();
      return { x: event.clientX - rect.left, y: event.clientY - rect.top };
    }

    center() { return { x: this.stage.clientWidth / 2, y: this.stage.clientHeight / 2 }; }

    unproject({ x, y }, view = this.camera) {
      return { x: (x - view.x) / view.scale, y: (y - view.y) / view.scale };
    }

    zoom(factor, point) {
      const anchor = this.unproject(point);
      const scale = Math.max(0.35, Math.min(2.2, this.camera.scale * factor));
      this.move(point.x - anchor.x * scale, point.y - anchor.y * scale, scale);
    }

    navigate(mode) {
      this.mode = mode;
      this.hover = this.lock = this.peek = null;
      this.render();
      this.fitView();
    }

    activate(card) {
      if (this.mode === "spine" && card.state === "decision") {
        this.peek = this.peek === card.id ? null : card.id;
        this.lock = null;
      } else {
        this.lock = this.lock === card.id ? null : card.id;
      }
      this.render();
    }

    clear() {
      this.lock = this.peek = null;
      this.render();
    }

    track(event, update, finish) {
      const element = event.target;
      element.setPointerCapture(event.pointerId);
      const drag = new AbortController();
      const end = e => {
        if (e.pointerId !== event.pointerId) return;
        drag.abort();
        finish?.(e);
      };
      element.addEventListener("pointermove", e => {
        if (e.pointerId === event.pointerId) update(e);
      }, { signal: drag.signal });
      for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
        element.addEventListener(name, end, { signal: drag.signal });
      }
    }

    dragCard(event, el) {
      const id = el.dataset.id;
      const start = this.box(id);
      el.classList.add("is-dragging");
      this.track(event, e => {
        const dx = e.clientX - event.clientX, dy = e.clientY - event.clientY;
        if (!this.moved && Math.hypot(dx, dy) <= 3) return;
        this.moved = true;
        const position = {
          x: Math.round(start.x + dx / this.camera.scale),
          y: Math.round(start.y + dy / this.camera.scale),
        };
        this.positions.set(id, position);
        this.place(id, position);
        this.layout();
      }, () => {
        el.classList.remove("is-dragging");
        if (this.moved && this.elements.get(id) === el) this.repositioned?.(id);
      });
    }

    bindNavigation() {
      const stage = this.stage;
      stage.addEventListener("pointerdown", event => {
        this.moved = false;
        if (event.button !== 0) return;
        const target = event.target;
        if (target.closest(".node-head") && !target.closest("button,input")) {
          this.dragCard(event, target.closest(".board-node"));
        } else if (target === stage || target === this.world || target === this.layer) {
          const { x, y } = this.camera;
          stage.classList.add("is-panning");
          this.track(event, e => {
            const dx = e.clientX - event.clientX, dy = e.clientY - event.clientY;
            if (Math.hypot(dx, dy) > 3) this.moved = true;
            this.move(x + dx, y + dy);
          }, () => stage.classList.remove("is-panning"));
        }
      });
      this.map.addEventListener("pointerdown", event => {
        if (event.button !== 0) return;
        const center = this.center();
        const jump = e => {
          const p = this.unproject(this.point(e, this.map), this.mini);
          this.move(center.x - p.x * this.camera.scale, center.y - p.y * this.camera.scale);
        };
        jump(event);
        this.track(event, jump);
      });
      stage.addEventListener("wheel", event => {
        event.preventDefault();
        if (event.ctrlKey || event.metaKey) this.zoom(Math.exp(-event.deltaY * 0.0025), this.point(event));
        else this.move(this.camera.x - event.deltaX, this.camera.y - event.deltaY);
      }, { passive: false });
      stage.addEventListener("click", event => {
        const target = event.target;
        const mode = target.closest("[data-board-mode]")?.dataset.boardMode;
        if (mode && mode !== this.mode) this.navigate(mode);
        const action = target.closest("[data-board-act]")?.dataset.boardAct;
        if (action === "fit") this.fitView();
        if (action === "zoomIn") this.zoom(1.18, this.center());
        if (action === "zoomOut") this.zoom(1 / 1.18, this.center());
        if (action === "reset") {
          this.positions.clear();
          for (const card of this.cards.values()) this.place(card.id, card);
          this.navigate("web");
        }
        if (this.moved && event.detail) return;
        const link = target.closest("a");
        if (link) {
          if (link.dataset.wikiTarget) {
            event.preventDefault();
            this.options.onFollowWikiLink(link.dataset.wikiTarget);
          }
          return;
        }
        const node = target.closest(".board-node");
        if (node) this.activate(this.cards.get(node.dataset.id), target);
        else if (target === stage || target === this.world || target === this.layer) this.clear();
      });
      const { signal } = this.lifetime;
      window.addEventListener("resize", () => {
        if (stage.offsetParent && this.scene) this.showViewport();
      }, { signal });
      window.addEventListener("keydown", event => {
        if (event.defaultPrevented || !stage.offsetParent || !this.scene ||
            event.target.closest?.("input,textarea,[contenteditable=true]")) return;
        if (event.key === "0") {
          event.preventDefault();
          this.fitView();
        } else if (event.key === "Escape") this.clear();
      }, { signal });
    }
  }

  window.FolioBoard = Viewer;
})();
