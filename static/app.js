"use strict";
const $main = document.getElementById("main");
let TOOLS = [], MAX_MB = 50, pendingFiles = [];

/* ---------- small helpers ---------- */
function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v === true) node.setAttribute(k, "");
    else if (v !== false && v != null) node.setAttribute(k, v);
  }
  node.append(...kids.flat().filter(k => k != null && k !== false));
  return node;
}
const extOf = name => (name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
const sizeText = n => n < 1048576 ? Math.max(1, Math.round(n / 1024)) + " KB" : (n / 1048576).toFixed(1) + " MB";
const slug = s => s.toLowerCase().replace(/\s+/g, "-");

function toast(message) {
  const t = document.getElementById("toast");
  t.textContent = message;
  t.hidden = false;
  clearTimeout(t.timer);
  t.timer = setTimeout(() => (t.hidden = true), 6000);
}

/* One request helper so every tool reports upload progress and errors the same way. */
function send(url, body, onProgress, type = "blob") {
  const xhr = new XMLHttpRequest();
  const promise = new Promise((resolve, reject) => {
    xhr.open("POST", url);
    xhr.responseType = "blob";
    if (typeof body === "string") xhr.setRequestHeader("Content-Type", "application/json");
    xhr.upload.onprogress = e => e.lengthComputable && onProgress && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new Error("Could not reach the server. Check that it is running."));
    xhr.onabort = () => reject(new DOMException("cancelled", "AbortError"));
    xhr.onload = async () => {
      const blob = xhr.response;
      if (xhr.status >= 400) {
        let msg = "The request failed (" + xhr.status + ").";
        try { msg = JSON.parse(await blob.text()).error || msg; } catch { /* not JSON */ }
        return reject(new Error(msg));
      }
      if (type === "json") return resolve(JSON.parse(await blob.text()));
      const header = xhr.getResponseHeader("Content-Disposition") || "";
      const star = header.match(/filename\*=UTF-8''([^;]+)/i);
      const plain = header.match(/filename="?([^";]+)"?/i);
      resolve({ blob, name: star ? decodeURIComponent(star[1]) : plain ? plain[1] : "download" });
    };
    xhr.send(body);
  });
  promise.cancel = () => xhr.abort();
  return promise;
}

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = el("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

/* A drop target that is also a normal, keyboard-friendly file button. */
function dropZone({ accept, multiple, title, hint, onFiles }) {
  const input = el("input", {
    type: "file", accept: accept.join(","), multiple, class: "sr",
    onchange: () => { onFiles([...input.files]); input.value = ""; },
  });
  const zone = el("label", { class: "drop" }, input,
    el("strong", {}, title), el("span", { class: "btn" }, multiple ? "Choose files" : "Choose file"),
    el("small", {}, hint));
  for (const type of ["dragenter", "dragover"])
    zone.addEventListener(type, e => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", e => {
    e.preventDefault();
    zone.classList.remove("over");
    onFiles([...e.dataTransfer.files]);
  });
  return zone;
}

/* ---------- home ---------- */
function card(t) {
  return el("a", { class: "card g-" + slug(t.group), href: "#/" + t.id },
    el("span", { class: "route", "aria-hidden": "true" }, el("b", {}, t.from), el("i", {}, "→"), el("b", {}, t.to)),
    el("h3", {}, t.name), el("p", {}, t.summary));
}

function home() {
  document.title = "PaperShift: convert and edit files";
  const suggestions = el("div", { class: "suggest", "aria-live": "polite" });
  const grid = el("div");
  const search = el("input", { type: "search", placeholder: "Search tools, e.g. excel", "aria-label": "Search tools" });

  function draw() {
    const q = search.value.trim().toLowerCase();
    grid.replaceChildren();
    for (const group of [...new Set(TOOLS.map(t => t.group))]) {
      const list = TOOLS.filter(t => t.group === group &&
        (t.name + " " + t.summary + " " + t.accept.join(" ")).toLowerCase().includes(q));
      if (list.length)
        grid.append(el("section", {}, el("h2", {}, group), el("div", { class: "grid" }, list.map(card))));
    }
    if (!grid.children.length) grid.append(el("p", {}, "No tool matches that search."));
  }
  search.addEventListener("input", draw);

  const all = [...new Set(TOOLS.flatMap(t => t.accept))];
  const zone = dropZone({
    accept: all, multiple: true, title: "Drop a file here and we’ll show what you can do with it",
    hint: `PDF, Word, Excel, PowerPoint, JPG or PNG, up to ${MAX_MB} MB`,
    onFiles: files => {
      const matches = TOOLS.filter(t => files.every(f => t.accept.includes(extOf(f.name))) &&
        (t.multiple || files.length === 1));
      suggestions.replaceChildren();
      if (!matches.length) return toast("No tool handles that mix of files. Try one file type at a time.");
      suggestions.append(
        el("p", {}, files.length === 1 ? `What should we do with ${files[0].name}?` : `What should we do with these ${files.length} files?`),
        el("div", { class: "chips" }, matches.map(t => el("button", {
          class: "chip", onclick: () => { pendingFiles = files; location.hash = "#/" + t.id; },
        }, t.name))));
    },
  });

  $main.replaceChildren(
    el("div", { class: "hero" }, el("h1", {}, "Shift any file into the shape you need"),
      el("p", {}, "Convert between PDF, Office and image formats, or edit a PDF right in your browser.")),
    zone, suggestions, el("div", { class: "search" }, search), grid);
  draw();
}

/* ---------- a conversion tool page ---------- */
function toolPage(tool) {
  document.title = tool.name + " | PaperShift";
  let files = [], job = null;
  const list = el("ol", { class: "files" });
  const panel = el("form", { class: "panel", novalidate: true });
  const status = el("div", { class: "status", "aria-live": "polite" });
  const go = el("button", { class: "btn primary", type: "submit", disabled: true },
    tool.id === "merge-pdf" ? "Merge files" : tool.group === "Edit PDF" ? tool.name : "Convert to " + tool.to);

  function add(more) {
    for (const f of more) {
      if (!tool.accept.includes(extOf(f.name))) toast(`${f.name} is not a ${tool.accept.join(" / ")} file.`);
      else if (f.size > MAX_MB * 1048576) toast(`${f.name} is over ${MAX_MB} MB.`);
      else if (tool.multiple) files.push(f);
      else files = [f];
    }
    draw();
  }
  function move(i, by) {
    [files[i], files[i + by]] = [files[i + by], files[i]];
    draw();
  }
  function draw() {
    status.replaceChildren();
    list.replaceChildren(...files.map((f, i) => el("li", {},
      el("span", { class: "ext" }, extOf(f.name).slice(1)),
      el("span", { class: "name" }, f.name, el("small", {}, sizeText(f.size))),
      tool.multiple && el("button", { type: "button", class: "icon", disabled: i === 0, "aria-label": `Move ${f.name} up`, onclick: () => move(i, -1) }, "↑"),
      tool.multiple && el("button", { type: "button", class: "icon", disabled: i === files.length - 1, "aria-label": `Move ${f.name} down`, onclick: () => move(i, 1) }, "↓"),
      el("button", { type: "button", class: "icon", "aria-label": `Remove ${f.name}`, onclick: () => { files.splice(i, 1); draw(); } }, "✕"))));
    go.disabled = files.length < tool.min;
    zone.classList.toggle("small", files.length > 0);
  }

  const fields = tool.options.map(o => {
    let input;
    if (o.type === "select")
      input = el("select", { name: o.name }, o.values.map(([v, label]) => el("option", { value: v }, label)));
    else if (o.type === "checkbox")
      input = el("input", { type: "checkbox", name: o.name, checked: o.default });
    else
      input = el("input", { type: o.type, name: o.name, value: o.default, min: o.min, max: o.max, placeholder: o.placeholder });
    const readout = o.type === "range" && el("output", {}, String(o.default));
    if (readout) input.addEventListener("input", () => (readout.textContent = input.value));
    return el("label", { class: "field " + o.type }, el("span", {}, o.label, " ", readout), input);
  });

  const zone = dropZone({
    accept: tool.accept, multiple: tool.multiple,
    title: tool.multiple ? "Drop your files here" : "Drop your file here",
    hint: `${tool.accept.join(", ")} up to ${MAX_MB} MB` + (tool.min > 1 ? `, at least ${tool.min} files` : ""),
    onFiles: add,
  });

  panel.append(list, fields.length ? el("div", { class: "options" }, fields) : "", go, status);
  panel.addEventListener("submit", async e => {
    e.preventDefault();
    if (job || files.length < tool.min) return;
    const data = new FormData();
    files.forEach(f => data.append("files", f));
    for (const o of tool.options) {
      const input = panel.elements[o.name];
      if (o.type !== "checkbox") data.append(o.name, input.value);
      else if (input.checked) data.append(o.name, "1");
    }
    const bar = el("progress", { max: 1, value: 0 });
    const label = el("span", {}, "Uploading…");
    status.replaceChildren(label, bar, el("button", { type: "button", class: "btn", onclick: () => job.cancel() }, "Cancel"));
    go.disabled = true;
    job = send("/api/convert/" + tool.id, data, p => {
      if (p < 1) bar.value = p;
      else { bar.removeAttribute("value"); label.textContent = "Processing your file…"; }
    });
    try {
      const { blob, name } = await job;
      status.replaceChildren(el("div", { class: "done" },
        el("strong", {}, "Your file is ready"), el("span", {}, `${name} (${sizeText(blob.size)})`),
        el("button", { type: "button", class: "btn primary", onclick: () => saveBlob(blob, name) }, "Download"),
        el("button", { type: "button", class: "btn", onclick: () => { files = []; draw(); } }, "Start again")));
      saveBlob(blob, name);
    } catch (err) {
      status.replaceChildren();
      if (err.name !== "AbortError") status.append(el("p", { class: "error" }, err.message));
    } finally {
      job = null;
      go.disabled = files.length < tool.min;
    }
  });

  $main.replaceChildren(el("div", { class: "tool g-" + slug(tool.group) },
    el("a", { class: "back", href: "#/" }, "← All tools"),
    el("h1", {}, tool.name), el("p", { class: "lead" }, tool.summary), zone, panel));
  if (pendingFiles.length) { add(pendingFiles); pendingFiles = []; }
}

/* ---------- routing ---------- */
let lastHash = "#/";
function route() {
  if (window.editorDirty && !confirm("Leave the editor? Unsaved changes will be lost.")) {
    history.replaceState(null, "", lastHash);
    return;
  }
  window.closeEditor?.();
  lastHash = location.hash || "#/";
  const tool = TOOLS.find(t => "#/" + t.id === location.hash);
  if (!tool) home();
  else if (tool.id === "edit-pdf") window.openEditorPage(tool);
  else toolPage(tool);
  window.scrollTo(0, 0);
}

// a file dropped beside the drop zone must not replace the app
for (const type of ["dragover", "drop"]) window.addEventListener(type, e => e.preventDefault());

fetch("/api/tools").then(r => r.json()).then(data => {
  TOOLS = data.tools;
  MAX_MB = data.max_mb;
  window.addEventListener("hashchange", () => location.hash !== "#main" && route());
  route();
}).catch(() => ($main.textContent = "The server is not responding. Start it with: python app.py"));
