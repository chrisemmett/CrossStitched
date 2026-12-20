// CrossStitched editor: full stitches on an HTML canvas.
// Plain JavaScript, no framework, no build step (see CLAUDE.md).
//
// The pattern is a grid of palette indices, -1 for no stitch. Every edit goes
// through setCell, so a cell can only ever hold a palette index or -1.

(() => {
  "use strict";

  const NO_STITCH = -1;
  const BASE_CELL = 12; // CSS pixels per stitch at 100%
  const MIN_ZOOM = 0.25;
  const MAX_ZOOM = 8;
  const ZOOM_STEP = 1.25;
  const SYMBOL_MIN_CELL = 14; // symbols only when a stitch is at least this many CSS pixels
  const MINOR_GRID_MIN_CELL = 4; // below this, only every tenth line
  const UNDO_LIMIT = 200;
  const OVERLAY_ALPHA = 0.3;
  const STAGE_COLOUR = "#E6E3DB";
  const FADE = 0.78; // how far other threads fade towards white while one is highlighted
  const LONG_PRESS_MS = 550;
  const AUTOSAVE_MS = 2000; // after a change to the stitches or threads
  const VIEW_SAVE_MS = 5000; // after only a zoom or scroll
  const RETRY_MS = 10000; // after a save that failed
  const DRAFT_MS = 400; // how often, at most, the local draft is rewritten while editing

  // Pure helpers, exposed on window.CrossStitchedEditor for testing.

  function hexToRgb(hex) {
    const n = parseInt(hex.slice(1), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  /** Black or white, whichever reads better on a colour (WCAG relative luminance). */
  function inkFor(hex) {
    const lin = (c) => {
      const v = c / 255;
      return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    };
    const [r, g, b] = hexToRgb(hex);
    const luminance = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
    return luminance > 0.179 ? "#000000" : "#FFFFFF";
  }

  /** Cell indices under a square brush of `size` stitches centred on (x, y), clipped to the grid. */
  function brushCells(x, y, size, w, h) {
    const start = Math.floor((size - 1) / 2);
    const out = [];
    for (let dy = 0; dy < size; dy++) {
      for (let dx = 0; dx < size; dx++) {
        const cx = x - start + dx;
        const cy = y - start + dy;
        if (cx >= 0 && cy >= 0 && cx < w && cy < h) out.push(cy * w + cx);
      }
    }
    return out;
  }

  /** Every cell on the straight line between two cells (Bresenham), so fast strokes leave no gaps. */
  function lineCells(x0, y0, x1, y1) {
    const out = [];
    const dx = Math.abs(x1 - x0);
    const dy = -Math.abs(y1 - y0);
    const sx = x0 < x1 ? 1 : -1;
    const sy = y0 < y1 ? 1 : -1;
    let err = dx + dy;
    for (;;) {
      out.push([x0, y0]);
      if (x0 === x1 && y0 === y1) return out;
      const e2 = 2 * err;
      if (e2 >= dy) {
        err += dy;
        x0 += sx;
      }
      if (e2 <= dx) {
        err += dx;
        y0 += sy;
      }
    }
  }

  /** Indices of the 4-connected region of one value that contains `start`. */
  function floodRegion(cells, w, h, start) {
    const from = cells[start];
    const seen = new Uint8Array(cells.length);
    const stack = [start];
    const out = [];
    seen[start] = 1;
    while (stack.length) {
      const i = stack.pop();
      out.push(i);
      const x = i % w;
      const neighbours = [
        x > 0 ? i - 1 : -1,
        x < w - 1 ? i + 1 : -1,
        i >= w ? i - w : -1,
        i < w * (h - 1) ? i + w : -1,
      ];
      for (const j of neighbours) {
        if (j >= 0 && !seen[j] && cells[j] === from) {
          seen[j] = 1;
          stack.push(j);
        }
      }
    }
    return out;
  }

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  // The editor.

  class Editor {
    constructor(root) {
      this.root = root;
      this.url = root.dataset.patternUrl;
      this.canvas = root.querySelector("canvas");
      this.ctx = this.canvas.getContext("2d");
      this.stage = root.querySelector(".editor-stage");
      this.statusEl = root.querySelector("[data-save-status]");
      this.positionEl = root.querySelector("[data-position]");

      this.tool = "paint";
      this.brush = 1;
      this.colour = 0;
      this.mode = "colour"; // colour | both | symbols
      this.showGrid = true;
      this.overlay = false;
      this.comparing = false;

      this.zoom = 1;
      this.ox = 0; // where the grid's top left corner sits on the canvas, CSS pixels
      this.oy = 0;
      this.dpr = window.devicePixelRatio || 1;

      this.undoStack = [];
      this.redoStack = [];
      this.stroke = null;
      this.pointers = new Map();
      this.gesture = null; // {kind: "pan" | "pinch", ...}
      this.spaceDown = false;
      this.hover = null;

      this.edits = 0; // bumped by every change; compared with savedEdits
      this.savedEdits = 0;
      this.viewChanged = false;
      this.saving = false;
      this.saveTimer = null;
      this.draftTimer = null;
      this.draftOk = true; // false once the browser refuses to keep a draft (storage full or off)
      this.draftKey = `crossstitched:draft:${this.url}`;

      this.glyphs = new Map();
      this.renderQueued = false;
      this.countsDirty = true;
      this.highlight = null;
      this.data = JSON.parse(root.querySelector("[data-editor-data]").textContent);
      this.owned = this.data.owned ? new Set(this.data.owned) : null;
    }

    async load() {
      const response = await fetch(this.url, { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`The pattern couldn't be loaded (${response.status}).`);
      const doc = await response.json();
      this.base = doc.modified; // the stored version this page's edits start from
      const draft = this.readDraft(doc);
      if (draft) {
        doc.palette = draft.palette;
        doc.stitches.full = draft.full;
      }
      this.w = doc.grid.width;
      this.h = doc.grid.height;
      this.cells = Int16Array.from(doc.stitches.full);
      // Removed threads stay in this list (hidden) until the page closes, so undo can bring
      // them back with the same index. Saving sends only the threads still in the pattern.
      this.palette = doc.palette.map((t) => this.makeThread(t));
      this.fabric = hexToRgb(doc.fabric?.colour ?? "#F5F1E6");
      this.counts = this.palette.map(() => 0);
      for (const v of this.cells) if (v >= 0) this.counts[v]++;
      this.colour = this.palette.length ? 0 : NO_STITCH;
      this.buildThreadList();

      this.offscreen = document.createElement("canvas");
      this.offscreen.width = this.w;
      this.offscreen.height = this.h;
      this.offCtx = this.offscreen.getContext("2d");
      this.pixels = this.offCtx.createImageData(this.w, this.h);
      for (let i = 0; i < this.cells.length; i++) this.paintPixel(i);
      this.dirtyRect = [0, 0, this.w, this.h];

      const source = doc.source?.image || doc.source?.thumbnail;
      if (source) {
        this.photo = new Image();
        this.photo.onload = () => this.requestRender();
        this.photo.src = source;
      }

      this.bindControls();
      this.resize();
      if (doc.view) {
        this.zoom = clamp(doc.view.zoom, MIN_ZOOM, MAX_ZOOM);
        const [sx, sy] = doc.view.scroll || [0, 0];
        this.ox = -sx * this.cellCss();
        this.oy = -sy * this.cellCss();
        this.setMode(doc.view.symbols ? "both" : "colour");
        if (!this.gridOnScreen()) this.fit();
      } else {
        this.fit();
      }
      this.root.classList.add("is-ready");
      this.ready = true;
      this.viewChanged = false;
      this.updateControls();
      if (draft) {
        // Changes from last time that never reached the server: keep them and save them now.
        this.edits = 1;
        this.updateControls();
        this.setStatus("Restored changes that hadn't been saved");
        this.scheduleSave(0);
      } else {
        this.setStatus("All changes saved");
      }
    }

    // Cells

    paintPixel(i) {
      const v = this.cells[i];
      let rgb = this.fabric;
      if (v >= 0) {
        const t = this.palette[v];
        rgb = this.highlight === null || v === this.highlight ? t.rgb : t.faded;
      }
      const [r, g, b] = rgb;
      const p = i * 4;
      this.pixels.data[p] = r;
      this.pixels.data[p + 1] = g;
      this.pixels.data[p + 2] = b;
      this.pixels.data[p + 3] = 255;
    }

    /** The only way a cell changes. `v` is a palette index or NO_STITCH. */
    setCell(i, v) {
      const old = this.cells[i];
      if (old === v) return;
      if (v !== NO_STITCH && !this.usable(v)) return;
      if (this.stroke && !this.stroke.has(i)) this.stroke.set(i, old);
      if (old >= 0) this.counts[old]--;
      if (v >= 0) this.counts[v]++;
      this.cells[i] = v;
      this.paintPixel(i);
      const x = i % this.w;
      const y = (i - x) / this.w;
      this.growDirty(x, y);
      this.countsDirty = true;
      this.requestRender();
    }

    growDirty(x, y) {
      const d = this.dirtyRect;
      if (!d) this.dirtyRect = [x, y, x + 1, y + 1];
      else {
        d[0] = Math.min(d[0], x);
        d[1] = Math.min(d[1], y);
        d[2] = Math.max(d[2], x + 1);
        d[3] = Math.max(d[3], y + 1);
      }
    }

    beginStroke() {
      this.stroke = new Map();
    }

    /** One stroke (or one fill) is one undo step. */
    endStroke() {
      const changes = this.stroke;
      this.stroke = null;
      if (!changes || !changes.size) return;
      const idx = Int32Array.from(changes.keys());
      const before = Int16Array.from(changes.values());
      const after = Int16Array.from(idx, (i) => this.cells[i]);
      this.pushStep({ kind: "cells", idx, before, after });
    }

    pushStep(step) {
      this.undoStack.push(step);
      if (this.undoStack.length > UNDO_LIMIT) this.undoStack.shift();
      this.redoStack = [];
      this.changed();
    }

    /** Throw away a stroke in progress, as when a second finger turns it into a pinch. */
    cancelStroke() {
      const changes = this.stroke;
      this.stroke = null;
      if (changes) for (const [i, old] of changes) this.setCell(i, old);
    }

    /** Steps are undone strictly in reverse, so a removed thread is back before its stitches. */
    applyStep(step, which) {
      if (step.kind === "thread") {
        this.setRemoved(step.index, step[which]);
        return;
      }
      const values = step[which];
      for (let k = 0; k < step.idx.length; k++) this.setCell(step.idx[k], values[k]);
    }

    undo() {
      if (this.stroke) this.endStroke();
      const step = this.undoStack.pop();
      if (!step) return;
      this.applyStep(step, "before");
      this.redoStack.push(step);
      this.changed();
    }

    redo() {
      const step = this.redoStack.pop();
      if (!step) return;
      this.applyStep(step, "after");
      this.undoStack.push(step);
      this.changed();
    }

    changed() {
      this.edits++;
      this.updateControls();
      this.setStatus("Unsaved changes");
      this.scheduleDraft();
      this.scheduleSave(AUTOSAVE_MS);
    }

    // Threads

    makeThread(t) {
      const rgb = hexToRgb(t.hex);
      return {
        dmc: t.dmc,
        name: t.name,
        hex: t.hex,
        symbol: t.symbol,
        rgb,
        faded: rgb.map((c) => Math.round(c + (255 - c) * FADE)),
        ink: inkFor(t.hex),
        removed: false,
      };
    }

    usable(v) {
      return v >= 0 && v < this.palette.length && !this.palette[v].removed;
    }

    activeThreads() {
      return this.palette.filter((t) => !t.removed).length;
    }

    buildThreadList() {
      this.threadList = this.root.querySelector("[data-thread-list]");
      this.threadTemplate = this.root.querySelector("[data-thread-template]");
      this.palette.forEach((_, i) => this.addRow(i));
    }

    addRow(i) {
      const t = this.palette[i];
      const row = this.threadTemplate.content.firstElementChild.cloneNode(true);
      const pick = row.querySelector(".thread");
      const swatch = row.querySelector(".thread-swatch");
      swatch.style.background = t.hex;
      swatch.style.color = t.ink;
      swatch.textContent = t.symbol;
      row.querySelector("[data-dmc]").textContent = t.dmc;
      row.querySelector("[data-name]").textContent = t.name;
      row.querySelector("[data-flag]").hidden = !this.owned || this.owned.has(t.dmc);
      const menu = row.querySelector(".thread-menu");
      menu.setAttribute("aria-label", `Options for DMC ${t.dmc} ${t.name}`);
      menu.title = "Highlight, replace or remove";
      pick.addEventListener("click", () => {
        if (row.dataset.longPressed) {
          delete row.dataset.longPressed;
          return;
        }
        this.setColour(i);
      });
      menu.addEventListener("click", () => this.openThreadDialog(i));
      row.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        this.openThreadDialog(i);
      });
      // Long press for touch screens that don't send contextmenu (iPad Safari).
      let timer = null;
      pick.addEventListener("pointerdown", (e) => {
        if (e.pointerType !== "touch" && e.pointerType !== "pen") return;
        timer = setTimeout(() => {
          row.dataset.longPressed = "1";
          this.openThreadDialog(i);
        }, LONG_PRESS_MS);
      });
      for (const ev of ["pointerup", "pointercancel", "pointerleave"]) {
        pick.addEventListener(ev, () => clearTimeout(timer));
      }
      t.row = row;
      this.threadList.append(row);
    }

    setRemoved(i, removed) {
      const t = this.palette[i];
      t.removed = removed;
      t.row.hidden = removed;
      if (removed && this.colour === i) {
        const next = this.palette.findIndex((p) => !p.removed);
        this.colour = next;
      }
      if (removed && this.highlight === i) this.setHighlight(null);
      this.countsDirty = true;
      this.updateControls();
      this.requestRender();
    }

    /** Add a thread from her inventory, or bring back one removed earlier. One undo step. */
    addThread(shade) {
      const existing = this.palette.findIndex((t) => t.dmc === shade.dmc);
      if (existing >= 0 && !this.palette[existing].removed) {
        this.setColour(existing);
        return;
      }
      if (this.activeThreads() >= this.data.maxThreads) return;
      let i = existing;
      if (i < 0) {
        // Symbols of removed threads stay taken, so undo can never cause a clash.
        const taken = new Set(this.palette.map((t) => t.symbol));
        const symbol = this.data.symbols.find((s) => !taken.has(s));
        if (!symbol) return;
        this.palette.push(this.makeThread({ ...shade, symbol }));
        this.counts.push(0);
        i = this.palette.length - 1;
        this.palette[i].removed = true;
        this.addRow(i);
      }
      this.setRemoved(i, false);
      this.pushStep({ kind: "thread", index: i, before: true, after: false });
      this.setColour(i);
    }

    removeThread(i) {
      if (this.counts[i] !== 0 || this.palette[i].removed) return;
      this.setRemoved(i, true);
      this.pushStep({ kind: "thread", index: i, before: false, after: true });
    }

    /** Every stitch of one thread becomes another: one undo step. */
    replaceAll(from, to) {
      if (from === to || !this.usable(from) || !this.usable(to)) return;
      this.beginStroke();
      for (let i = 0; i < this.cells.length; i++) if (this.cells[i] === from) this.setCell(i, to);
      this.endStroke();
    }

    setHighlight(i) {
      this.highlight = i;
      for (let k = 0; k < this.cells.length; k++) this.paintPixel(k);
      this.dirtyRect = [0, 0, this.w, this.h];
      this.root.classList.toggle("is-highlighting", i !== null);
      this.palette.forEach((t, k) => t.row.classList.toggle("is-highlighted", k === i));
      this.requestRender();
    }

    openThreadDialog(i) {
      const t = this.palette[i];
      const dialog = this.root.querySelector("[data-dialog=thread]");
      const n = this.counts[i];
      const swatch = dialog.querySelector("[data-thread-swatch]");
      swatch.style.background = t.hex;
      swatch.style.color = t.ink;
      swatch.textContent = t.symbol;
      dialog.querySelector("[data-thread-title]").textContent = `DMC ${t.dmc} ${t.name}`;
      let summary = `${n.toLocaleString("en-GB")} stitch${n === 1 ? "" : "es"}.`;
      if (this.owned && !this.owned.has(t.dmc)) summary += " Not in your inventory.";
      dialog.querySelector("[data-thread-summary]").textContent = summary;

      const highlight = dialog.querySelector("[data-action=highlight]");
      highlight.textContent = this.highlight === i ? "Stop highlighting" : "Highlight its stitches";
      highlight.onclick = () => {
        this.setHighlight(this.highlight === i ? null : i);
        dialog.close();
      };

      const select = dialog.querySelector("[data-replace-target]");
      select.replaceChildren(
        ...this.palette
          .map((p, k) => [p, k])
          .filter(([p, k]) => !p.removed && k !== i)
          .map(([p, k]) => new Option(`${p.dmc} ${p.name}`, String(k))),
      );
      const replace = dialog.querySelector("[data-action=replace]");
      replace.disabled = !select.options.length || n === 0;
      select.disabled = !select.options.length;
      replace.onclick = () => {
        this.replaceAll(i, Number(select.value));
        dialog.close();
      };

      const remove = dialog.querySelector("[data-action=remove]");
      remove.disabled = n > 0;
      dialog.querySelector("[data-remove-hint]").textContent =
        n > 0
          ? "Replace or erase its stitches first; a thread with stitches can't be removed."
          : "It has no stitches, so it can go. Undo brings it back.";
      remove.onclick = () => {
        this.removeThread(i);
        dialog.close();
      };
      dialog.showModal();
    }

    openAddDialog() {
      if (this.activeThreads() >= this.data.maxThreads) return;
      const dialog = this.root.querySelector("[data-dialog=add]");
      const search = dialog.querySelector("[data-add-search]");
      const list = dialog.querySelector("[data-add-list]");
      const empty = dialog.querySelector("[data-add-empty]");
      dialog.querySelector("[data-add-source]").textContent = this.owned
        ? "From your inventory."
        : "Your inventory is empty, so every DMC shade is offered.";
      const inPattern = new Set(this.palette.filter((t) => !t.removed).map((t) => t.dmc));
      const choices = this.data.addable.filter((s) => !inPattern.has(s.dmc));
      const show = () => {
        const q = search.value.trim().toLowerCase().replace(/^dmc\s*/, "");
        const matches = choices.filter(
          (s) => !q || s.dmc.toLowerCase().startsWith(q) || s.name.toLowerCase().includes(q),
        );
        list.replaceChildren(
          ...matches.map((s) => {
            const li = document.createElement("li");
            const b = document.createElement("button");
            b.type = "button";
            b.className = "add-choice";
            const sw = document.createElement("span");
            sw.className = "thread-swatch";
            sw.style.background = s.hex;
            sw.setAttribute("aria-hidden", "true");
            const label = document.createElement("span");
            label.innerHTML = "<strong></strong> <span class=\"muted\"></span>";
            label.querySelector("strong").textContent = s.dmc;
            label.querySelector(".muted").textContent = s.name;
            b.append(sw, label);
            b.addEventListener("click", () => {
              this.addThread(s);
              dialog.close();
            });
            li.append(b);
            return li;
          }),
        );
        empty.hidden = matches.length > 0;
      };
      search.value = "";
      search.oninput = show;
      show();
      dialog.showModal();
      search.focus();
    }

    // Tools

    cellAt(clientX, clientY) {
      const rect = this.canvas.getBoundingClientRect();
      const size = this.cellCss();
      return {
        x: Math.floor((clientX - rect.left - this.ox) / size),
        y: Math.floor((clientY - rect.top - this.oy) / size),
      };
    }

    inGrid(c) {
      return c.x >= 0 && c.y >= 0 && c.x < this.w && c.y < this.h;
    }

    dab(c) {
      const value = this.tool === "erase" ? NO_STITCH : this.colour;
      if (this.tool === "paint" && value === NO_STITCH) return;
      for (const i of brushCells(c.x, c.y, this.brush, this.w, this.h)) this.setCell(i, value);
    }

    startTool(c) {
      if (!this.inGrid(c) && this.tool !== "paint" && this.tool !== "erase") return false;
      const i = c.y * this.w + c.x;
      if (this.tool === "picker") {
        if (this.inGrid(c) && this.cells[i] >= 0) {
          this.setColour(this.cells[i]);
          this.setTool("paint");
        }
        return false;
      }
      if (this.tool === "fill") {
        if (this.colour === NO_STITCH || this.cells[i] === this.colour) return false;
        this.beginStroke();
        for (const j of floodRegion(this.cells, this.w, this.h, i)) this.setCell(j, this.colour);
        this.endStroke();
        return false;
      }
      this.beginStroke();
      this.lastCell = c;
      this.dab(c);
      return true;
    }

    continueStroke(c) {
      const last = this.lastCell;
      if (last.x === c.x && last.y === c.y) return;
      // Follow the line between pointer samples; skip the first point, already painted.
      const points = lineCells(last.x, last.y, c.x, c.y);
      for (let k = 1; k < points.length; k++) this.dab({ x: points[k][0], y: points[k][1] });
      this.lastCell = c;
    }

    setTool(tool) {
      this.tool = tool;
      this.updateControls();
      this.requestRender();
    }

    setColour(index) {
      this.colour = index;
      if (this.tool === "erase" || this.tool === "picker") this.tool = "paint";
      this.updateControls();
    }

    setBrush(size) {
      this.brush = size;
      if (this.tool !== "paint" && this.tool !== "erase") this.tool = "paint";
      this.updateControls();
      this.requestRender();
    }

    // View

    cellCss() {
      return BASE_CELL * this.zoom;
    }

    gridOnScreen() {
      const size = this.cellCss();
      return (
        this.ox < this.cssWidth &&
        this.oy < this.cssHeight &&
        this.ox + this.w * size > 0 &&
        this.oy + this.h * size > 0
      );
    }

    zoomAt(px, py, zoom) {
      const next = clamp(zoom, MIN_ZOOM, MAX_ZOOM);
      const gx = (px - this.ox) / this.cellCss();
      const gy = (py - this.oy) / this.cellCss();
      this.zoom = next;
      this.ox = px - gx * this.cellCss();
      this.oy = py - gy * this.cellCss();
      this.viewMoved();
    }

    zoomBy(factor) {
      this.zoomAt(this.cssWidth / 2, this.cssHeight / 2, this.zoom * factor);
    }

    fit() {
      const pad = 24;
      const zx = (this.cssWidth - 2 * pad) / (this.w * BASE_CELL);
      const zy = (this.cssHeight - 2 * pad) / (this.h * BASE_CELL);
      this.zoom = clamp(Math.min(zx, zy), MIN_ZOOM, MAX_ZOOM);
      this.ox = (this.cssWidth - this.w * this.cellCss()) / 2;
      this.oy = (this.cssHeight - this.h * this.cellCss()) / 2;
      this.viewMoved();
    }

    panBy(dx, dy) {
      this.ox += dx;
      this.oy += dy;
      this.viewMoved();
    }

    viewMoved() {
      this.viewChanged = true;
      this.scheduleViewSave();
      this.updateControls();
      this.requestRender();
    }

    setMode(mode) {
      this.mode = mode;
      const select = this.root.querySelector("[data-control=mode]");
      if (select) select.value = mode;
      this.viewChanged = true;
      this.scheduleViewSave();
      this.requestRender();
    }

    view() {
      const size = this.cellCss();
      return {
        zoom: Math.round(this.zoom * 10000) / 10000,
        symbols: this.mode !== "colour",
        scroll: [-this.ox / size, -this.oy / size].map((v) => Math.round(v * 100) / 100),
      };
    }

    resize() {
      const rect = this.stage.getBoundingClientRect();
      this.dpr = window.devicePixelRatio || 1;
      this.cssWidth = rect.width;
      this.cssHeight = rect.height;
      this.canvas.width = Math.max(1, Math.round(rect.width * this.dpr));
      this.canvas.height = Math.max(1, Math.round(rect.height * this.dpr));
      this.glyphs.clear();
      this.requestRender();
    }

    // Drawing

    requestRender() {
      if (this.renderQueued || !this.cells) return;
      this.renderQueued = true;
      requestAnimationFrame(() => {
        this.renderQueued = false;
        this.render();
      });
    }

    glyph(index, size, symbolsOnly) {
      const key = `${index}|${size}|${symbolsOnly ? 1 : 0}`;
      let g = this.glyphs.get(key);
      if (g) return g;
      g = document.createElement("canvas");
      g.width = g.height = size;
      const c = g.getContext("2d");
      c.fillStyle = symbolsOnly ? "#000000" : this.palette[index].ink;
      c.font = `600 ${Math.round(size * 0.7)}px system-ui, sans-serif`;
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.fillText(this.palette[index].symbol, size / 2, size / 2 + size * 0.04);
      this.glyphs.set(key, g);
      return g;
    }

    render() {
      const ctx = this.ctx;
      const dpr = this.dpr;
      const cw = this.canvas.width;
      const ch = this.canvas.height;
      const cs = this.cellCss() * dpr; // device pixels per stitch
      const ox = this.ox * dpr;
      const oy = this.oy * dpr;

      if (this.dirtyRect) {
        const [x0, y0, x1, y1] = this.dirtyRect;
        this.offCtx.putImageData(this.pixels, 0, 0, x0, y0, x1 - x0, y1 - y0);
        this.dirtyRect = null;
      }
      if (this.countsDirty) this.updateCounts();

      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.fillStyle = STAGE_COLOUR;
      ctx.fillRect(0, 0, cw, ch);

      // Only the stitches on screen.
      const x0 = clamp(Math.floor(-ox / cs), 0, this.w);
      const y0 = clamp(Math.floor(-oy / cs), 0, this.h);
      const x1 = clamp(Math.ceil((cw - ox) / cs), 0, this.w);
      const y1 = clamp(Math.ceil((ch - oy) / cs), 0, this.h);
      const gx = (x) => Math.round(ox + x * cs);
      const gy = (y) => Math.round(oy + y * cs);

      if (x1 > x0 && y1 > y0) {
        const big = cs / dpr >= SYMBOL_MIN_CELL;
        const symbolsOnly = this.mode === "symbols" && big;
        if (this.comparing && this.photo?.complete) {
          ctx.imageSmoothingEnabled = true;
          ctx.drawImage(this.photo, gx(0), gy(0), gx(this.w) - gx(0), gy(this.h) - gy(0));
        } else {
          if (symbolsOnly) {
            ctx.fillStyle = "#FFFFFF";
            ctx.fillRect(gx(x0), gy(y0), gx(x1) - gx(x0), gy(y1) - gy(y0));
          } else {
            ctx.imageSmoothingEnabled = false;
            ctx.drawImage(
              this.offscreen,
              x0, y0, x1 - x0, y1 - y0,
              gx(x0), gy(y0), gx(x1) - gx(x0), gy(y1) - gy(y0),
            );
          }
          if (this.overlay && this.photo?.complete) {
            ctx.globalAlpha = OVERLAY_ALPHA;
            ctx.imageSmoothingEnabled = true;
            ctx.drawImage(this.photo, gx(0), gy(0), gx(this.w) - gx(0), gy(this.h) - gy(0));
            ctx.globalAlpha = 1;
          }
          if (this.mode !== "colour" && big) this.drawSymbols(x0, y0, x1, y1, gx, gy, symbolsOnly);
          if (this.showGrid) this.drawGrid(x0, y0, x1, y1, gx, gy, cs / dpr);
        }
      }

      // Outline of the whole grid.
      ctx.strokeStyle = "rgba(0, 0, 0, 0.55)";
      ctx.lineWidth = Math.max(1, Math.round(dpr));
      ctx.strokeRect(gx(0) - 0.5, gy(0) - 0.5, gx(this.w) - gx(0) + 1, gy(this.h) - gy(0) + 1);

      this.drawBrush(gx, gy);
    }

    drawSymbols(x0, y0, x1, y1, gx, gy, symbolsOnly) {
      const ctx = this.ctx;
      for (let y = y0; y < y1; y++) {
        const top = gy(y);
        const size = gy(y + 1) - top;
        for (let x = x0; x < x1; x++) {
          const v = this.cells[y * this.w + x];
          if (v < 0 || (this.highlight !== null && v !== this.highlight)) continue;
          const left = gx(x);
          ctx.drawImage(this.glyph(v, size, symbolsOnly), left, top);
        }
      }
    }

    drawGrid(x0, y0, x1, y1, gx, gy, cellCss) {
      const ctx = this.ctx;
      const line = Math.max(1, Math.round(this.dpr));
      const top = gy(y0);
      const bottom = gy(y1);
      const left = gx(x0);
      const right = gx(x1);
      const minor = cellCss >= MINOR_GRID_MIN_CELL;
      // Minor lines first, then every tenth line darker, as on a printed chart.
      for (const major of [false, true]) {
        if (!major && !minor) continue;
        ctx.fillStyle = major ? "rgba(0, 0, 0, 0.55)" : "rgba(0, 0, 0, 0.14)";
        for (let x = x0; x <= x1; x++) {
          if ((x % 10 === 0) === major) ctx.fillRect(gx(x), top, line, bottom - top);
        }
        for (let y = y0; y <= y1; y++) {
          if ((y % 10 === 0) === major) ctx.fillRect(left, gy(y), right - left, line);
        }
      }
    }

    drawBrush(gx, gy) {
      const c = this.hover;
      if (!c || this.gesture || this.comparing) return;
      if (this.tool !== "paint" && this.tool !== "erase") return;
      const start = Math.floor((this.brush - 1) / 2);
      const ctx = this.ctx;
      ctx.strokeStyle = this.tool === "erase" ? "#B3261E" : "#0F6B66";
      ctx.lineWidth = Math.max(2, Math.round(2 * this.dpr));
      const x = c.x - start;
      const y = c.y - start;
      ctx.strokeRect(gx(x), gy(y), gx(x + this.brush) - gx(x), gy(y + this.brush) - gy(y));
    }

    // Controls

    bindControls() {
      const root = this.root;
      root.querySelectorAll("[data-tool]").forEach((b) =>
        b.addEventListener("click", () => this.setTool(b.dataset.tool)),
      );
      root.querySelectorAll("[data-brush]").forEach((b) =>
        b.addEventListener("click", () => this.setBrush(Number(b.dataset.brush))),
      );
      const on = (name, event, fn) => {
        const el = root.querySelector(`[data-control=${name}]`);
        if (el) el.addEventListener(event, fn);
        return el;
      };
      on("undo", "click", () => this.undo());
      on("add-thread", "click", () => this.openAddDialog());
      on("redo", "click", () => this.redo());
      on("save", "click", () => this.save());
      on("zoom-in", "click", () => this.zoomBy(ZOOM_STEP));
      on("zoom-out", "click", () => this.zoomBy(1 / ZOOM_STEP));
      on("fit", "click", () => this.fit());
      on("mode", "change", (e) => this.setMode(e.target.value));
      on("grid", "change", (e) => {
        this.showGrid = e.target.checked;
        this.requestRender();
      });
      on("overlay", "change", (e) => {
        this.overlay = e.target.checked;
        this.requestRender();
      });
      const compare = on("compare", "pointerdown", (e) => {
        compare.setPointerCapture(e.pointerId);
        this.setComparing(true);
      });
      if (compare) {
        for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) {
          compare.addEventListener(ev, () => this.setComparing(false));
        }
        compare.addEventListener("keydown", (e) => {
          if (e.key === " " || e.key === "Enter") this.setComparing(true);
        });
        compare.addEventListener("keyup", () => this.setComparing(false));
        compare.addEventListener("blur", () => this.setComparing(false));
      }

      const canvas = this.canvas;
      canvas.addEventListener("pointerdown", (e) => this.onPointerDown(e));
      canvas.addEventListener("pointermove", (e) => this.onPointerMove(e));
      canvas.addEventListener("pointerup", (e) => this.onPointerUp(e));
      canvas.addEventListener("pointercancel", (e) => this.onPointerUp(e));
      canvas.addEventListener("pointerleave", () => {
        this.hover = null;
        this.showPosition(null);
        this.requestRender();
      });
      canvas.addEventListener("wheel", (e) => this.onWheel(e), { passive: false });
      canvas.addEventListener("contextmenu", (e) => e.preventDefault());
      // Safari's own pinch events; pointer events already handle the zoom.
      for (const ev of ["gesturestart", "gesturechange"]) {
        canvas.addEventListener(ev, (e) => e.preventDefault());
      }

      document.addEventListener("keydown", (e) => this.onKeyDown(e));
      document.addEventListener("keyup", (e) => this.onKeyUp(e));
      window.addEventListener("blur", () => {
        this.spaceDown = false;
        this.setComparing(false);
        this.updateCursor();
      });
      // Leaving or hiding the page: keep a draft at once, and try to save. The draft is what
      // makes closing the tab mid-edit safe, so the "leave page?" prompt is only needed when
      // the browser won't keep one.
      const leaving = () => {
        if (this.edits === this.savedEdits && !this.viewChanged) return;
        if (this.edits !== this.savedEdits) this.writeDraft();
        this.save();
      };
      window.addEventListener("pagehide", leaving);
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") leaving();
      });
      window.addEventListener("beforeunload", (e) => {
        if (this.edits === this.savedEdits) return;
        this.writeDraft();
        if (!this.draftOk) e.preventDefault();
      });
      new ResizeObserver(() => this.resize()).observe(this.stage);
    }

    setComparing(on) {
      if (this.comparing === on || (on && !this.photo)) return;
      this.comparing = on;
      this.requestRender();
    }

    updateControls() {
      const root = this.root;
      root.querySelectorAll("[data-tool]").forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.tool === this.tool)),
      );
      root.querySelectorAll("[data-brush]").forEach((b) =>
        b.setAttribute("aria-pressed", String(Number(b.dataset.brush) === this.brush)),
      );
      this.palette.forEach((t, i) =>
        t.row.querySelector(".thread").setAttribute("aria-pressed", String(i === this.colour)),
      );
      const set = (name, prop, value) => {
        const el = root.querySelector(`[data-control=${name}]`);
        if (el) el[prop] = value;
      };
      const full = this.activeThreads() >= this.data.maxThreads;
      set("add-thread", "disabled", full);
      set("add-thread", "title", full ? `A pattern can have at most ${this.data.maxThreads} threads.` : "");
      set("undo", "disabled", !this.undoStack.length);
      set("redo", "disabled", !this.redoStack.length);
      set("save", "disabled", this.saving || this.edits === this.savedEdits);
      set("zoom-out", "disabled", this.zoom <= MIN_ZOOM + 1e-9);
      set("zoom-in", "disabled", this.zoom >= MAX_ZOOM - 1e-9);
      set("zoom-level", "textContent", `${Math.round(this.zoom * 100)}%`);
      const current = this.colour >= 0 ? this.palette[this.colour] : null;
      set("current", "textContent", current ? `${current.dmc} ${current.name}` : "None");
      this.updateCursor();
    }

    updateCounts() {
      this.countsDirty = false;
      let used = 0;
      let total = 0;
      this.palette.forEach((t, i) => {
        if (t.removed) return;
        const n = this.counts[i];
        t.row.querySelector("[data-count]").textContent = n.toLocaleString("en-GB");
        t.row.classList.toggle("is-unused", n === 0);
        if (n) used++;
        total += n;
      });
      const set = (name, text) => {
        const el = this.root.querySelector(`[data-stat=${name}]`);
        if (el) el.textContent = text;
      };
      set("used", `${used} colour${used === 1 ? "" : "s"}`);
      set("total", `${total.toLocaleString("en-GB")} stitch${total === 1 ? "" : "es"}`);
      set("threads", `${this.activeThreads()} of ${this.data.maxThreads}`);
    }

    updateCursor() {
      let cursor = "crosshair";
      if (this.gesture?.kind === "pan") cursor = "grabbing";
      else if (this.spaceDown) cursor = "grab";
      else if (this.tool === "picker" || this.tool === "fill") cursor = "cell";
      this.canvas.style.cursor = cursor;
    }

    showPosition(c) {
      if (!this.positionEl) return;
      this.positionEl.textContent =
        c && this.inGrid(c) ? `Row ${c.y + 1}, column ${c.x + 1}` : "";
    }

    setStatus(text) {
      if (this.statusEl) this.statusEl.textContent = text;
    }

    // Pointer, wheel and keyboard

    localPoint(e) {
      const rect = this.canvas.getBoundingClientRect();
      return { x: e.clientX - rect.left, y: e.clientY - rect.top };
    }

    onPointerDown(e) {
      this.canvas.focus({ preventScroll: true });
      try {
        this.canvas.setPointerCapture(e.pointerId);
      } catch {
        // Not a live pointer (some synthetic events); capture is only a nicety.
      }
      this.pointers.set(e.pointerId, this.localPoint(e));

      if (this.pointers.size === 2) {
        // A second finger: whatever the first started becomes a pinch.
        this.cancelStroke();
        const [a, b] = [...this.pointers.values()];
        this.gesture = {
          kind: "pinch",
          dist: Math.hypot(a.x - b.x, a.y - b.y) || 1,
          mid: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
          zoom: this.zoom,
          ox: this.ox,
          oy: this.oy,
        };
        this.requestRender();
        return;
      }
      if (this.pointers.size > 2 || this.gesture) return;

      const panning = e.button === 1 || (e.button === 0 && this.spaceDown);
      if (panning) {
        this.gesture = { kind: "pan", last: this.localPoint(e) };
        this.updateCursor();
        e.preventDefault();
        return;
      }
      if (e.button !== 0) return;
      if (this.startTool(this.cellAt(e.clientX, e.clientY))) this.drawing = e.pointerId;
    }

    onPointerMove(e) {
      if (this.pointers.has(e.pointerId)) this.pointers.set(e.pointerId, this.localPoint(e));
      const g = this.gesture;
      if (g?.kind === "pinch") {
        const [a, b] = [...this.pointers.values()];
        if (!b) return;
        const dist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
        const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
        const zoom = clamp((g.zoom * dist) / g.dist, MIN_ZOOM, MAX_ZOOM);
        const gx = (g.mid.x - g.ox) / (BASE_CELL * g.zoom);
        const gy = (g.mid.y - g.oy) / (BASE_CELL * g.zoom);
        this.zoom = zoom;
        this.ox = mid.x - gx * this.cellCss();
        this.oy = mid.y - gy * this.cellCss();
        this.viewMoved();
        return;
      }
      if (g?.kind === "pan") {
        const p = this.localPoint(e);
        this.panBy(p.x - g.last.x, p.y - g.last.y);
        g.last = p;
        return;
      }
      const c = this.cellAt(e.clientX, e.clientY);
      if (this.drawing === e.pointerId && this.stroke) {
        const samples = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
        for (const s of samples.length ? samples : [e]) {
          this.continueStroke(this.cellAt(s.clientX, s.clientY));
        }
      }
      if (!this.hover || this.hover.x !== c.x || this.hover.y !== c.y) {
        this.hover = c;
        this.showPosition(c);
        this.requestRender();
      }
    }

    onPointerUp(e) {
      this.pointers.delete(e.pointerId);
      if (this.drawing === e.pointerId) {
        this.drawing = null;
        this.endStroke();
      }
      if (this.gesture && (this.gesture.kind === "pan" || this.pointers.size < 2)) {
        // Lifting one finger of a pinch ends it; the other finger does not start painting.
        if (this.gesture.kind === "pinch" && this.pointers.size) {
          this.gesture = { kind: "done" };
        } else {
          this.gesture = null;
        }
      }
      if (!this.pointers.size) this.gesture = null;
      this.updateCursor();
      this.requestRender();
    }

    onWheel(e) {
      e.preventDefault();
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? this.cssHeight : 1;
      if (e.ctrlKey || e.metaKey) {
        // Ctrl + scroll, and trackpad pinch, which browsers report the same way.
        // A mouse wheel notch is one zoom step; trackpad pinches send many small deltas.
        const p = this.localPoint(e);
        const delta = e.deltaY * unit;
        const factor =
          Math.abs(delta) >= 50 ? ZOOM_STEP ** -Math.sign(delta) : Math.exp(-delta * 0.01);
        this.zoomAt(p.x, p.y, this.zoom * factor);
      } else if (e.shiftKey && !e.deltaX) {
        this.panBy(-e.deltaY * unit, 0);
      } else {
        this.panBy(-e.deltaX * unit, -e.deltaY * unit);
      }
    }

    onKeyDown(e) {
      if (this.root.querySelector("dialog[open]")) return;
      const t = e.target;
      const typing =
        t.isContentEditable ||
        t.tagName === "TEXTAREA" ||
        t.tagName === "SELECT" ||
        (t.tagName === "INPUT" && !["checkbox", "radio", "button"].includes(t.type));
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();

      if (mod && key === "s") {
        e.preventDefault();
        this.save();
        return;
      }
      if (typing) return;
      if (mod && key === "z") {
        e.preventDefault();
        if (e.shiftKey) this.redo();
        else this.undo();
        return;
      }
      if (mod && key === "y") {
        e.preventDefault();
        this.redo();
        return;
      }
      if (mod || e.altKey) return;

      if (e.key === " ") {
        if (t.tagName === "BUTTON" && t.dataset.control === "compare") return;
        e.preventDefault();
        if (!this.spaceDown) {
          this.spaceDown = true;
          this.updateCursor();
        }
        return;
      }
      const tools = { p: "paint", e: "erase", f: "fill", i: "picker" };
      if (tools[key]) this.setTool(tools[key]);
      else if (["1", "2", "3"].includes(key)) this.setBrush(Number(key));
      else if (key === "+" || key === "=") this.zoomBy(ZOOM_STEP);
      else if (key === "-" || key === "_") this.zoomBy(1 / ZOOM_STEP);
      else if (key === "0") this.fit();
      else if (key === "g") {
        const box = this.root.querySelector("[data-control=grid]");
        box.checked = !box.checked;
        box.dispatchEvent(new Event("change"));
      } else if (key === "c" && !e.repeat) this.setComparing(true);
      else return;
      e.preventDefault();
    }

    onKeyUp(e) {
      if (e.key === " ") {
        this.spaceDown = false;
        this.updateCursor();
      } else if (e.key.toLowerCase() === "c") {
        this.setComparing(false);
      }
    }

    // Saving: automatic a moment after each change, with a draft in the browser in between

    scheduleSave(delay) {
      clearTimeout(this.saveTimer);
      this.saveTimer = setTimeout(() => this.autosave(), delay);
    }

    scheduleViewSave() {
      // A zoom or scroll never delays a pending save of real changes.
      if (!this.ready || this.edits !== this.savedEdits) return;
      this.scheduleSave(VIEW_SAVE_MS);
    }

    autosave() {
      this.saveTimer = null;
      // Never cut a stroke short, and never send two saves at once: try again shortly.
      if (this.stroke || this.saving) {
        this.scheduleSave(AUTOSAVE_MS);
        return;
      }
      this.save();
    }

    draftData() {
      return {
        base: this.base,
        palette: this.palette
          .filter((t) => !t.removed)
          .map((t) => ({ dmc: t.dmc, name: t.name, hex: t.hex, symbol: t.symbol })),
        full: this.compactCells(),
      };
    }

    compactCells() {
      const remap = new Int16Array(this.palette.length).fill(NO_STITCH);
      let n = 0;
      this.palette.forEach((t, i) => {
        if (!t.removed) remap[i] = n++;
      });
      return Array.from(this.cells, (v) => (v >= 0 ? remap[v] : NO_STITCH));
    }

    scheduleDraft() {
      if (this.draftTimer) return;
      this.draftTimer = setTimeout(() => {
        this.draftTimer = null;
        if (this.edits !== this.savedEdits) this.writeDraft();
      }, DRAFT_MS);
    }

    writeDraft() {
      clearTimeout(this.draftTimer);
      this.draftTimer = null;
      try {
        localStorage.setItem(this.draftKey, JSON.stringify(this.draftData()));
        this.draftOk = true;
      } catch {
        this.draftOk = false;
      }
    }

    clearDraft() {
      clearTimeout(this.draftTimer);
      this.draftTimer = null;
      try {
        localStorage.removeItem(this.draftKey);
      } catch {
        // Storage is off; there is nothing to clear.
      }
    }

    readDraft(doc) {
      // A draft counts only if it was made from the very version just loaded. Anything else
      // (saved since, from another tab, or a file re-imported) is out of date and is dropped.
      let draft = null;
      try {
        draft = JSON.parse(localStorage.getItem(this.draftKey) || "null");
      } catch {
        draft = null;
      }
      const fits =
        draft &&
        draft.base === doc.modified &&
        Array.isArray(draft.palette) &&
        Array.isArray(draft.full) &&
        draft.full.length === doc.grid.width * doc.grid.height &&
        draft.full.every((v) => Number.isInteger(v) && v >= NO_STITCH && v < draft.palette.length);
      if (!fits) {
        if (draft) this.clearDraft();
        return null;
      }
      return draft;
    }

    async save() {
      if (this.saving || !this.cells) return;
      clearTimeout(this.saveTimer);
      this.saveTimer = null;
      if (this.stroke) this.endStroke();
      const edits = this.edits;
      if (edits === this.savedEdits && !this.viewChanged) return;
      this.saving = true;
      this.updateControls();
      this.setStatus("Saving…");
      const body = { view: this.view() };
      if (edits !== this.savedEdits) {
        // Only the threads still in the pattern, renumbered in order.
        body.palette = this.palette
          .filter((t) => !t.removed)
          .map((t) => ({ dmc: t.dmc, symbol: t.symbol }));
        body.full = this.compactCells();
      }
      try {
        const response = await fetch(this.url, {
          method: "PATCH",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(body),
        });
        if (!response.ok) {
          const detail = (await response.json().catch(() => ({}))).detail;
          throw new Error(detail?.message || `the server said ${response.status}`);
        }
        const saved = await response.json();
        this.base = saved.modified;
        this.savedEdits = edits;
        this.viewChanged = false;
        if (this.edits === edits) {
          this.clearDraft();
          this.setStatus("All changes saved");
        } else {
          // More changes arrived while saving: the draft must point at the new base.
          this.writeDraft();
          this.setStatus("Unsaved changes");
          this.scheduleSave(AUTOSAVE_MS);
        }
      } catch (err) {
        this.setStatus(`Not saved: ${err.message.replace(/\.$/, "")}. Trying again shortly.`);
        this.scheduleSave(RETRY_MS);
      } finally {
        this.saving = false;
        this.updateControls();
      }
    }
  }

  window.CrossStitchedEditor = { brushCells, lineCells, floodRegion, inkFor, Editor };

  const root = document.querySelector("[data-editor]");
  if (root) {
    const editor = new Editor(root);
    window.crossStitchedEditor = editor;
    editor.load().catch((err) => {
      root.querySelector("[data-save-status]").textContent = err.message;
    });
  }
})();
