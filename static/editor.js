"use strict";
/* Visual PDF editor. The page is an SVG whose viewBox is the page size in PDF
   points, so every coordinate stored here is exactly what the server draws. */
(() => {
  const NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs = {}) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) if (v != null) n.setAttribute(k, v);
    return n;
  };
  const TOOLS = [
    ["select", "Select", "Move or change items you added"],
    ["edit", "Edit text", "Click a line of text to rewrite it"],
    ["text", "Add text", "Click where the text should start"],
    ["draw", "Draw", "Drag to draw or sign"],
    ["highlight", "Highlight", "Drag over what to highlight"],
    ["box", "Box", "Drag to draw a rectangle"],
    ["erase", "Erase", "Drag over content to remove it permanently"],
    ["image", "Image", "Add a picture or signature"],
  ];
  const CSS_FONT = { sans: "Helvetica, Arial, sans-serif", serif: "'Times New Roman', serif", mono: "'Courier New', monospace" };
  let S = null, keyHandler = null;

  window.closeEditor = () => {
    if (keyHandler) document.removeEventListener("keydown", keyHandler);
    keyHandler = null;
    window.editorDirty = false;
    S = null;
  };

  window.openEditorPage = tool => {
    document.title = "Edit PDF | PaperShift";
    const status = el("p", { "aria-live": "polite" });
    async function open(files) {
      const file = files[0];
      if (!file) return;
      if (extOf(file.name) !== ".pdf") return toast("Choose a PDF file.");
      if (file.size > MAX_MB * 1048576) return toast(`The file is over ${MAX_MB} MB.`);
      const data = new FormData();
      data.append("files", file);
      status.textContent = "Opening your PDF…";
      try {
        const info = await send("/api/editor", data, null, "json");
        if (location.hash === "#/edit-pdf") start(info);
      } catch (err) { status.textContent = ""; toast(err.message); }
    }
    $main.replaceChildren(el("div", { class: "tool g-edit-pdf" },
      el("a", { class: "back", href: "#/" }, "← All tools"),
      el("h1", {}, tool.name), el("p", { class: "lead" }, tool.summary),
      dropZone({ accept: [".pdf"], multiple: false, title: "Drop the PDF you want to edit", hint: `Up to ${MAX_MB} MB`, onFiles: open }),
      status));
    if (pendingFiles.length) { const f = pendingFiles; pendingFiles = []; open(f); }
  };

  /* ---------- state and history ---------- */
  const snapshot = () => JSON.stringify({ objects: S.objects, order: S.order });
  function commit(before) {
    if (before === snapshot()) return;
    S.undo.push(before);
    S.redo = [];
    window.editorDirty = true;
    render();
  }
  function change(fn) { const before = snapshot(); fn(); commit(before); }
  function travel(from, to) {
    if (!from.length) return;
    to.push(snapshot());
    Object.assign(S, JSON.parse(from.pop()));
    if (!S.order.includes(S.page)) S.page = S.order[0];
    S.selected = null;
    window.editorDirty = true;
    render();
  }
  const selected = () => S.objects.find(o => o.id === S.selected);
  const removeSelected = () => change(() => {
    S.objects = S.objects.filter(o => o.id !== S.selected);
    S.selected = null;
  });
  const addObject = o => { o.id = ++S.counter; o.page = S.page; S.objects.push(o); return o; };

  /* ---------- layout ---------- */
  function start(info) {
    S = { id: info.id, name: info.name, pages: info.pages, order: info.pages.map((_, i) => i), page: 0,
      objects: [], tool: "select", selected: null, undo: [], redo: [], counter: 0, zoom: 1,
      style: { color: "#d62246", size: 16, width: 2, font: "sans" } };
    const d = S.dom = {};
    d.image = el("input", { type: "file", accept: "image/png,image/jpeg", hidden: true, onchange: insertImage });
    d.tools = el("div", { class: "toolbar", role: "toolbar", "aria-label": "Editing tools" },
      TOOLS.map(([id, label, help]) => el("button", { class: "tbtn", "data-tool": id, title: help,
        onclick: () => (id === "image" ? d.image.click() : setTool(id)) }, label)), d.image);
    d.undo = el("button", { class: "tbtn", onclick: () => travel(S.undo, S.redo) }, "↶ Undo");
    d.redo = el("button", { class: "tbtn", onclick: () => travel(S.redo, S.undo) }, "↷ Redo");
    d.save = el("button", { class: "btn primary", onclick: save }, "Save PDF");
    d.props = el("div", { class: "props" });
    d.thumbs = el("ol", { class: "thumbs", "aria-label": "Pages" });
    d.stage = el("div", { class: "stage" });
    $main.replaceChildren(el("div", { class: "editor" },
      el("div", { class: "ed-top" }, el("h1", {}, info.name + ".pdf"), d.undo, d.redo,
        el("button", { class: "tbtn", "aria-label": "Zoom out", onclick: () => zoom(-0.25) }, "−"),
        el("button", { class: "tbtn", "aria-label": "Zoom in", onclick: () => zoom(0.25) }, "+"), d.save),
      d.tools, d.props, el("div", { class: "ed-body" }, d.thumbs, d.stage)));
    keyHandler = e => {
      const typing = /INPUT|TEXTAREA|SELECT/.test(e.target.tagName);
      const key = e.key.toLowerCase();
      if (typing) return;
      if ((e.ctrlKey || e.metaKey) && key === "z") { e.preventDefault(); e.shiftKey ? travel(S.redo, S.undo) : travel(S.undo, S.redo); }
      else if ((e.ctrlKey || e.metaKey) && key === "y") { e.preventDefault(); travel(S.redo, S.undo); }
      else if ((key === "delete" || key === "backspace") && selected()) { e.preventDefault(); removeSelected(); }
    };
    document.addEventListener("keydown", keyHandler);
    render();
  }

  function zoom(by) { S.zoom = Math.min(3, Math.max(0.5, S.zoom + by)); renderStage(); }
  function setTool(id) { S.tool = id; S.selected = null; render(); }

  function render() {
    for (const b of S.dom.tools.querySelectorAll(".tbtn"))
      b.setAttribute("aria-pressed", String(b.dataset.tool === S.tool));
    S.dom.undo.disabled = !S.undo.length;
    S.dom.redo.disabled = !S.redo.length;
    renderThumbs();
    renderStage();
    renderProps();
  }

  function renderThumbs() {
    const swap = (i, by) => change(() => ([S.order[i], S.order[i + by]] = [S.order[i + by], S.order[i]]));
    S.dom.thumbs.replaceChildren(...S.order.map((src, i) => el("li", { class: src === S.page ? "current" : "" },
      el("button", { class: "thumb", "aria-label": `Show page ${i + 1}`, onclick: () => { S.page = src; S.selected = null; render(); } },
        el("img", { src: `/api/editor/${S.id}/page/${src}.png?w=160`, alt: "", loading: "lazy" })),
      el("span", {}, String(i + 1)),
      el("button", { class: "icon", disabled: i === 0, "aria-label": `Move page ${i + 1} earlier`, onclick: () => swap(i, -1) }, "↑"),
      el("button", { class: "icon", disabled: i === S.order.length - 1, "aria-label": `Move page ${i + 1} later`, onclick: () => swap(i, 1) }, "↓"),
      el("button", { class: "icon", disabled: S.order.length === 1, "aria-label": `Delete page ${i + 1}`, onclick: () => change(() => {
        S.order.splice(i, 1);
        if (S.page === src) S.page = S.order[Math.min(i, S.order.length - 1)];
        S.selected = null;
      }) }, "✕"))));
  }

  /* ---------- drawing the page ---------- */
  function textNode(o, x, y) {
    const t = svgEl("text", { x, y, fill: o.color, "font-size": o.size, "font-family": CSS_FONT[o.font],
      "font-weight": o.bold ? "bold" : null, "font-style": o.italic ? "italic" : null });
    t.style.whiteSpace = "pre";
    o.text.split("\n").forEach((line, i) => {
      const span = svgEl("tspan", { x, y: y + i * o.size * 1.2 });
      span.textContent = line || " ";
      t.append(span);
    });
    return t;
  }

  function objectNode(o) {
    const g = svgEl("g", { "data-id": o.id, class: "obj" });
    const box = { x: o.x, y: o.y, width: o.w, height: o.h };
    if (o.type === "text") g.append(textNode(o, o.x, o.y));
    else if (o.type === "replace") {
      const [x0, y0, x1, y1] = o.bbox;
      // preview only: the saved PDF removes the old text and keeps the background
      g.append(svgEl("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: "#fff" }), textNode(o, ...o.origin));
    } else if (o.type === "highlight") g.append(svgEl("rect", { ...box, fill: o.color, "fill-opacity": 0.35 }));
    else if (o.type === "box") g.append(svgEl("rect", { ...box, fill: "transparent", stroke: o.color, "stroke-width": o.width }));
    else if (o.type === "erase") g.append(svgEl("rect", { ...box, fill: "#fff", class: "erase" }));
    else if (o.type === "image") g.append(svgEl("image", { ...box, href: o.data, preserveAspectRatio: "none" }));
    else if (o.type === "ink") g.append(svgEl("polyline", { points: o.points.join(" "), fill: "none", stroke: o.color,
      "stroke-width": o.width, "stroke-linecap": "round", "stroke-linejoin": "round" }));
    return g;
  }

  function renderStage() {
    const page = S.pages[S.page];
    const svg = svgEl("svg", { viewBox: `0 0 ${page.width} ${page.height}`, class: "page tool-" + S.tool,
      role: "img", "aria-label": "Page being edited" });
    svg.style.width = S.zoom * 100 + "%";
    svg.append(svgEl("image", { href: `/api/editor/${S.id}/page/${S.page}.png?w=1600`, width: page.width, height: page.height }));
    if (S.tool === "edit") page.lines.forEach((line, i) => {
      const [x0, y0, x1, y1] = line.bbox;
      svg.append(svgEl("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, class: "line", "data-line": i }));
    });
    for (const o of S.objects.filter(o => o.page === S.page)) svg.append(objectNode(o));
    svg.addEventListener("pointerdown", pointerDown);
    S.dom.stage.replaceChildren(svg);
    S.dom.svg = svg;
    outline();
  }

  function outline() {
    S.dom.svg.querySelectorAll(".outline, .handle").forEach(n => n.remove());
    const o = selected();
    const node = o && S.dom.svg.querySelector(`[data-id="${o.id}"]`);
    if (!node) return;
    const b = node.getBBox();
    S.dom.svg.append(svgEl("rect", { x: b.x - 2, y: b.y - 2, width: b.width + 4, height: b.height + 4, class: "outline" }));
    if (o.w != null) S.dom.svg.append(svgEl("circle", { cx: o.x + o.w, cy: o.y + o.h, r: 6, class: "handle" }));
  }

  /* ---------- pointer interaction ---------- */
  function point(e) {
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(S.dom.svg.getScreenCTM().inverse());
    return [Math.round(p.x * 100) / 100, Math.round(p.y * 100) / 100];
  }

  function drag(onMove, onEnd) {
    const move = e => S && onMove(point(e));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      if (S) onEnd();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  }

  function replaceNode(o) {
    S.dom.svg.querySelector(`[data-id="${o.id}"]`)?.replaceWith(objectNode(o));
    outline();
  }

  function pointerDown(e) {
    if (e.button) return;
    const [x, y] = point(e);
    const before = snapshot();
    if (S.tool === "select") {
      const hit = e.target.closest(".obj");
      const resizing = e.target.classList.contains("handle");
      if (!resizing) S.selected = hit ? Number(hit.dataset.id) : null;
      const o = selected();
      renderProps();
      outline();
      if (!o || o.type === "replace") return;
      e.preventDefault();
      const orig = structuredClone(o);
      drag(([nx, ny]) => {
        const dx = nx - x, dy = ny - y;
        if (resizing) {
          o.w = Math.max(5, orig.w + dx);
          o.h = o.type === "image" ? o.w * orig.h / orig.w : Math.max(5, orig.h + dy);
        } else if (o.type === "ink") o.points = orig.points.map(([a, b]) => [a + dx, b + dy]);
        else { o.x = orig.x + dx; o.y = orig.y + dy; }
        replaceNode(o);
      }, () => commit(before));
    } else if (S.tool === "edit") {
      const hit = e.target.closest(".obj");
      let o = hit && S.objects.find(i => i.id === Number(hit.dataset.id) && i.type === "replace");
      const index = e.target.dataset.line;
      if (!o && index != null) {
        o = S.objects.find(i => i.type === "replace" && i.page === S.page && i.line === Number(index));
        if (!o) o = addObject({ type: "replace", line: Number(index), ...structuredClone(S.pages[S.page].lines[index]) });
      }
      if (!o) return;
      e.preventDefault();
      S.selected = o.id;
      commit(before);
      renderProps();
      outline();
      S.dom.props.querySelector("textarea")?.focus();
    } else if (S.tool === "text") {
      e.preventDefault();
      const o = addObject({ type: "text", x, y, text: "Your text", size: S.style.size, color: S.style.color, font: S.style.font });
      S.tool = "select";
      S.selected = o.id;
      commit(before);
      S.dom.props.querySelector("textarea")?.select();
    } else if (S.tool === "draw") {
      e.preventDefault();
      const o = addObject({ type: "ink", points: [[x, y]], color: S.style.color, width: S.style.width });
      const node = objectNode(o);
      S.dom.svg.append(node);
      drag(p => { o.points.push(p); node.firstChild.setAttribute("points", o.points.join(" ")); }, () => {
        if (o.points.length < 2) S.objects.pop();
        commit(before);
      });
    } else {
      e.preventDefault();
      const color = S.tool === "highlight" ? "#ffd400" : S.style.color;
      const o = addObject({ type: S.tool, x, y, w: 0, h: 0, color, width: S.style.width });
      S.dom.svg.append(objectNode(o));
      drag(([nx, ny]) => {
        Object.assign(o, { x: Math.min(x, nx), y: Math.min(y, ny), w: Math.abs(nx - x), h: Math.abs(ny - y) });
        replaceNode(o);
      }, () => {
        if (o.w < 3 || o.h < 3) { S.objects.pop(); renderStage(); }
        else commit(before);
      });
    }
  }

  async function insertImage(e) {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 8 * 1048576) return toast("Pictures must be under 8 MB.");
    const data = await new Promise(done => {
      const reader = new FileReader();
      reader.onload = () => done(reader.result);
      reader.readAsDataURL(file);
    });
    const img = new Image();
    img.onload = () => {
      const page = S.pages[S.page];
      const w = Math.min(page.width * 0.35, img.width);
      const h = w * img.height / img.width;
      change(() => {
        S.tool = "select";
        S.selected = addObject({ type: "image", data, x: (page.width - w) / 2, y: (page.height - h) / 2, w, h }).id;
      });
    };
    img.onerror = () => toast("That picture could not be read.");
    img.src = data;
  }

  /* ---------- properties bar ---------- */
  function renderProps() {
    const o = selected();
    const target = o || S.style;
    const isText = o ? ["text", "replace"].includes(o.type) : S.tool === "text";
    const hasColor = o ? !["image", "erase"].includes(o.type) : ["text", "draw", "box"].includes(S.tool);
    const hasWidth = o ? ["ink", "box"].includes(o.type) : ["draw", "box"].includes(S.tool);
    const parts = [el("span", { class: "help" }, TOOLS.find(t => t[0] === S.tool)[2])];

    function control(label, key, input, parse = v => v) {
      let before;
      input.addEventListener("input", () => {
        before ??= snapshot();
        const value = parse(input.value);
        if (value === null) return;
        target[key] = value;
        if (o) { replaceNode(o); window.editorDirty = true; }
      });
      input.addEventListener("change", () => { if (o && before) commit(before); before = null; });
      parts.push(el("label", {}, label, input));
    }
    const number = (min, max) => v => (Number(v) >= min && Number(v) <= max ? Number(v) : null);

    if (o && isText) {
      const area = el("textarea", { rows: 2 });
      area.value = o.text;
      control("Text", "text", area);
    }
    if (isText) {
      control("Size", "size", el("input", { type: "number", min: 4, max: 300, value: target.size }), number(4, 300));
      const font = el("select", {}, ["sans", "serif", "mono"].map(f => el("option", { value: f }, f)));
      font.value = target.font;
      control("Font", "font", font);
    }
    if (hasColor) control("Colour", "color", el("input", { type: "color", value: target.color }));
    if (hasWidth) control("Line", "width", el("input", { type: "number", min: 1, max: 40, value: target.width }), number(1, 40));
    if (o) parts.push(el("button", { class: "tbtn danger", onclick: removeSelected },
      o.type === "replace" ? "Restore original" : "Delete item"));
    S.dom.props.replaceChildren(...parts);
  }

  /* ---------- save ---------- */
  async function save() {
    const button = S.dom.save;
    button.disabled = true;
    button.textContent = "Saving…";
    try {
      const body = JSON.stringify({ name: S.name, order: S.order, objects: S.objects });
      const { blob, name } = await send(`/api/editor/${S.id}/save`, body);
      saveBlob(blob, name);
      window.editorDirty = false;
      toast("Saved. Your edited PDF is downloading.");
    } catch (err) { toast(err.message); }
    button.disabled = false;
    button.textContent = "Save PDF";
  }

  window.addEventListener("beforeunload", e => { if (window.editorDirty) e.preventDefault(); });
})();
