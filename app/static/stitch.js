// CrossStitched stitch mode: the chart to stitch from.
// Plain JavaScript, no framework, no build step.
//
// Nothing here changes the design. A tap marks a stitch as done (or not done
// again), one thread can be lit up on its own, and a bookmark remembers where
// the stitcher stopped. Progress is saved as changes since the last save, so
// a save is small however large the pattern.

(() => {
  "use strict";

  const NO_STITCH = -1;
  const BASE_CELL = 16; // CSS pixels per stitch at 100%
  const MIN_ZOOM = 0.12;
  const MAX_ZOOM = 5;
  const ZOOM_STEP = 1.3;
  const SYMBOL_MIN_CELL = 12; // symbols only when a stitch is at least this many CSS pixels
  const MINOR_GRID_MIN_CELL = 5; // below this, only every tenth line
  const NUMBER_MIN_CELL = 3; // row and column numbers when ten stitches have room for them
  const TAP_SLOP = 8; // CSS pixels a finger may wander and still be a tap
  const SAVE_MS = 800; // after a change
  const RETRY_MS = 10000; // after a save that failed
  const MESSAGE_MS = 6000;
  const UNDO_LIMIT = 200;
  const STAGE_COLOUR = "#E8DCCB";
  const ACCENT = "#9A4519";
  const LAYER_KINDS = ["half", "quarter", "threeQuarter", "back", "knot"];
  const KINDS = ["full", ...LAYER_KINDS];
  const KNOT_REACH = 0.35; // how near a tap must be, in squares, to mean a knot
  const BACK_REACH = 0.22; // and a backstitch line

  // Pure helpers, exposed on window.CrossStitchedStitch for testing.

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  function hexToRgb(hex) {
    const n = Number.parseInt(hex.slice(1), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  /** Black or white, whichever reads better on the colour (WCAG relative luminance). */
  function inkFor(rgb) {
    const [r, g, b] = rgb.map((c) => {
      const v = c / 255;
      return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.179 ? "#000000" : "#FFFFFF";
  }

  /** A stitched square: pale grey with a hint of its colour, as in the editor. */
  const paleOf = (rgb) => rgb.map((c) => Math.round(c * 0.3 + 205 * 0.7));

  /** A thread that isn't the one lit up: nearly gone. */
  const fadedOf = (rgb) => rgb.map((c) => Math.round(c + (255 - c) * 0.86));

  /** Stitches in a backstitch line: one per square or part of a square along each segment,
   * as the key counts them. */
  function backStitches(points) {
    let total = 0;
    for (let k = 1; k < points.length; k++) {
      const dx = Math.abs(points[k][0] - points[k - 1][0]);
      const dy = Math.abs(points[k][1] - points[k - 1][1]);
      total += Math.max(1, Math.ceil(Math.max(dx, dy) - 1e-9));
    }
    return total;
  }

  function segmentDistance(px, py, x0, y0, x1, y1) {
    const dx = x1 - x0;
    const dy = y1 - y0;
    const len2 = dx * dx + dy * dy;
    const t = len2 ? clamp(((px - x0) * dx + (py - y0) * dy) / len2, 0, 1) : 0;
    return Math.hypot(px - (x0 + t * dx), py - (y0 + t * dy));
  }

  /** Squares on the straight line between two squares, both ends included. */
  function lineCells(x0, y0, x1, y1) {
    const out = [];
    const dx = Math.abs(x1 - x0);
    const dy = Math.abs(y1 - y0);
    const sx = x0 < x1 ? 1 : -1;
    const sy = y0 < y1 ? 1 : -1;
    let err = dx - dy;
    let x = x0;
    let y = y0;
    for (;;) {
      out.push([x, y]);
      if (x === x1 && y === y1) break;
      const e2 = 2 * err;
      if (e2 > -dy) {
        err -= dy;
        x += sx;
      }
      if (e2 < dx) {
        err += dx;
        y += sy;
      }
    }
    return out;
  }

  /** The stitcher's own date, as 2026-12-22, for the progress log. */
  function localDay(now = new Date()) {
    const pad = (n) => String(n).padStart(2, "0");
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  }

  const number = (n) => n.toLocaleString("en-GB");

  class StitchMode {
    constructor(root) {
      this.root = root;
      this.url = root.dataset.patternUrl;
      this.progressUrl = root.dataset.progressUrl;
      this.canvas = root.querySelector("canvas");
      this.ctx = this.canvas.getContext("2d");
      this.stage = root.querySelector(".stitch-stage");
      this.statusEl = root.querySelector("[data-save-status]");
      this.messageEl = root.querySelector("[data-message]");
      this.viewKey = `crossstitched:stitch-view:${this.url}`;

      this.zoom = 1;
      this.ox = 0; // where the grid's top left corner sits on the canvas, CSS pixels
      this.oy = 0;
      this.dpr = window.devicePixelRatio || 1;
      this.symbols = true;
      this.highlight = null; // palette index of the one thread lit up
      this.dragMark = false; // a drag marks stitches rather than moving the chart
      this.placing = false; // the next tap sets the bookmark
      this.cursor = null; // the keyboard's square: {x, y}

      this.pointers = new Map();
      this.gesture = null;
      this.undoStack = [];
      this.ops = null; // while a tap or drag runs: what it changed
      this.dirty = new Set(); // "kind:i" changed since the last save
      this.saving = false;
      this.saveTimer = null;
      this.glyphs = new Map();
      this.renderQueued = false;
      this.ready = false;
    }

    async load() {
      const response = await fetch(this.url, { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`The pattern couldn't be loaded (${response.status}).`);
      this.setDoc(await response.json());
      if (!this.ready) {
        this.bind();
        this.resize();
        this.restoreView();
        this.ready = true;
        this.root.classList.add("is-ready");
      }
      this.updateCounts();
      this.updateControls();
      this.setStatus("Saved");
      this.requestRender();
    }

    /** Take in the pattern as stored: the stitches, and what is already done. */
    setDoc(doc) {
      this.base = doc.modified;
      this.w = doc.grid.width;
      this.h = doc.grid.height;
      this.cells = Int16Array.from(doc.stitches.full);
      this.fabric = hexToRgb(doc.fabric?.colour ?? "#F5F1E6");
      this.palette = doc.palette.map((t) => {
        const rgb = hexToRgb(t.hex);
        return { ...t, rgb, pale: paleOf(rgb), faded: fadedOf(rgb), ink: inkFor(rgb) };
      });
      this.layers = Object.fromEntries(LAYER_KINDS.map((k) => [k, doc.stitches[k] || []]));
      // state[kind][i] is 1 once that stitch is done; saved is what the server holds.
      this.state = { full: new Uint8Array(this.w * this.h) };
      for (const i of doc.progress?.full || []) if (this.cells[i] >= 0) this.state.full[i] = 1;
      for (const kind of LAYER_KINDS) {
        this.state[kind] = Uint8Array.from(this.layers[kind], (s) => (s.done === true ? 1 : 0));
      }
      this.saved = Object.fromEntries(KINDS.map((k) => [k, Uint8Array.from(this.state[k])]));
      this.parked = doc.progress?.parked ? [...doc.progress.parked] : null;
      this.savedParked = this.parked ? [...this.parked] : null;
      const today = (doc.progress?.log || []).find((e) => e.date === localDay());
      this.today = today ? today.stitches : 0;
      this.dirty.clear();
      this.undoStack = [];

      // Part stitches by square, so a tap on the square finds them.
      this.partialAt = new Map();
      for (const kind of ["half", "quarter", "threeQuarter"]) {
        this.layers[kind].forEach((s, k) => {
          const i = s.y * this.w + s.x;
          if (!this.partialAt.has(i)) this.partialAt.set(i, []);
          this.partialAt.get(i).push([kind, k]);
        });
      }
      this.backWeight = this.layers.back.map((b) => backStitches(b.points));

      this.totals = this.palette.map(() => 0);
      for (const v of this.cells) if (v >= 0) this.totals[v]++;
      for (const kind of LAYER_KINDS) {
        this.layers[kind].forEach((s, k) => {
          if (this.totals[s.t] !== undefined) this.totals[s.t] += this.weight(kind, k);
        });
      }
      this.total = this.totals.reduce((a, b) => a + b, 0);
      if (this.highlight !== null && !this.totals[this.highlight]) this.highlight = null;

      this.offscreen = document.createElement("canvas");
      this.offscreen.width = this.w;
      this.offscreen.height = this.h;
      this.offCtx = this.offscreen.getContext("2d");
      this.pixels = this.offCtx.createImageData(this.w, this.h);
      this.repaintAll();
      this.buildThreadList();
    }

    /** How many stitches one entry stands for: a backstitch line counts one per square. */
    weight(kind, i) {
      return kind === "back" ? this.backWeight[i] : 1;
    }

    threadOf(kind, i) {
      return kind === "full" ? this.cells[i] : this.layers[kind][i].t;
    }

    // Drawing

    repaintAll() {
      for (let i = 0; i < this.cells.length; i++) this.paintPixel(i);
      this.pixelsDirty = true;
    }

    paintPixel(i) {
      const v = this.cells[i];
      let rgb = this.fabric;
      if (v >= 0) {
        const t = this.palette[v];
        if (this.highlight !== null && v !== this.highlight) rgb = t.faded;
        else rgb = this.state.full[i] ? t.pale : t.rgb;
      }
      const p = i * 4;
      this.pixels.data[p] = rgb[0];
      this.pixels.data[p + 1] = rgb[1];
      this.pixels.data[p + 2] = rgb[2];
      this.pixels.data[p + 3] = 255;
      this.pixelsDirty = true;
    }

    cellCss() {
      return BASE_CELL * this.zoom;
    }

    requestRender() {
      if (this.renderQueued) return;
      this.renderQueued = true;
      requestAnimationFrame(() => {
        this.renderQueued = false;
        this.render();
      });
    }

    resize() {
      const box = this.stage.getBoundingClientRect();
      this.dpr = window.devicePixelRatio || 1;
      this.cssW = Math.max(1, Math.round(box.width));
      this.cssH = Math.max(1, Math.round(box.height));
      this.canvas.width = Math.round(this.cssW * this.dpr);
      this.canvas.height = Math.round(this.cssH * this.dpr);
      this.glyphs.clear();
      this.requestRender();
    }

    glyph(key, size, text, colour) {
      const id = `${key}|${size}`;
      let g = this.glyphs.get(id);
      if (g) return g;
      g = document.createElement("canvas");
      g.width = g.height = size;
      const c = g.getContext("2d");
      c.fillStyle = colour;
      c.font = `600 ${Math.round(size * 0.68)}px system-ui, sans-serif`;
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.fillText(text, size / 2, size / 2 + size * 0.04);
      this.glyphs.set(id, g);
      return g;
    }

    render() {
      if (!this.cells) return;
      const ctx = this.ctx;
      const dpr = this.dpr;
      const cw = this.canvas.width;
      const ch = this.canvas.height;
      const cs = this.cellCss() * dpr; // device pixels per stitch
      const ox = this.ox * dpr;
      const oy = this.oy * dpr;
      if (this.pixelsDirty) {
        this.offCtx.putImageData(this.pixels, 0, 0);
        this.pixelsDirty = false;
      }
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
        ctx.imageSmoothingEnabled = false;
        ctx.drawImage(
          this.offscreen,
          x0, y0, x1 - x0, y1 - y0,
          gx(x0), gy(y0), gx(x1) - gx(x0), gy(y1) - gy(y0),
        );
        if (this.symbols && cs / dpr >= SYMBOL_MIN_CELL) this.drawSymbols(x0, y0, x1, y1, gx, gy);
        this.drawGrid(x0, y0, x1, y1, gx, gy, cs / dpr);
        this.drawLayers(x0, y0, x1, y1, cs);
      }
      ctx.strokeStyle = "rgba(0, 0, 0, 0.55)";
      ctx.lineWidth = Math.max(1, Math.round(dpr));
      ctx.strokeRect(gx(0) - 0.5, gy(0) - 0.5, gx(this.w) - gx(0) + 1, gy(this.h) - gy(0) + 1);
      if (cs / dpr >= NUMBER_MIN_CELL) this.drawNumbers(x0, y0, x1, y1, gx, gy);
      this.drawBookmark(gx, gy, cs);
      this.drawCursor(gx, gy);
    }

    drawSymbols(x0, y0, x1, y1, gx, gy) {
      const ctx = this.ctx;
      for (let y = y0; y < y1; y++) {
        const top = gy(y);
        const size = gy(y + 1) - top;
        for (let x = x0; x < x1; x++) {
          const i = y * this.w + x;
          const v = this.cells[i];
          if (v < 0 || (this.highlight !== null && v !== this.highlight)) continue;
          // A done square swaps its symbol for a tick, so what is left stands out.
          const g = this.state.full[i]
            ? this.glyph("done", size, "✓", "rgba(0, 0, 0, 0.38)")
            : this.glyph(v, size, this.palette[v].symbol, this.palette[v].ink);
          ctx.drawImage(g, gx(x), top);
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

    /** Column and row numbers at every tenth line, held at the edge of the view when the
     * chart's own edge has scrolled away. */
    drawNumbers(x0, y0, x1, y1, gx, gy) {
      const ctx = this.ctx;
      const dpr = this.dpr;
      const size = Math.round(11 * dpr);
      ctx.font = `600 ${size}px system-ui, sans-serif`;
      ctx.textBaseline = "middle";
      const pill = (text, cx, cy) => {
        const wide = ctx.measureText(text).width + 8 * dpr;
        ctx.fillStyle = "rgba(255, 250, 243, 0.9)";
        ctx.beginPath();
        ctx.roundRect(cx - wide / 2, cy - size * 0.75, wide, size * 1.5, size * 0.75);
        ctx.fill();
        ctx.fillStyle = "#4a3326";
        ctx.textAlign = "center";
        ctx.fillText(text, cx, cy + dpr * 0.5);
      };
      const top = Math.max(gy(0) - size, size);
      const left = Math.max(gx(0) - size * 1.2, size * 1.2);
      for (let x = Math.ceil(Math.max(x0, 1) / 10) * 10; x <= x1; x += 10) pill(String(x), gx(x), top);
      for (let y = Math.ceil(Math.max(y0, 1) / 10) * 10; y <= y1; y += 10) pill(String(y), left, gy(y));
    }

    /** Part stitches, backstitch and knots: thread colour until done, then pale. */
    drawLayers(x0, y0, x1, y1, cs) {
      const ctx = this.ctx;
      const dpr = this.dpr;
      const px = (x) => this.ox * dpr + x * cs;
      const py = (y) => this.oy * dpr + y * cs;
      const look = (kind, k) => {
        const s = this.layers[kind][k];
        const t = this.palette[s.t];
        if (!t) return ["#000", 0.55];
        if (this.highlight !== null && s.t !== this.highlight) return [`rgb(${t.faded.join(",")})`, 0.1];
        if (this.state[kind][k]) return [`rgb(${t.pale.join(",")})`, 0.25];
        return [t.hex, 0.55];
      };
      const stroke = (width, [colour, edge], path) => {
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        ctx.beginPath();
        path();
        ctx.strokeStyle = `rgba(0, 0, 0, ${edge})`;
        ctx.lineWidth = width + Math.max(1.5, dpr * 1.5);
        ctx.stroke();
        ctx.strokeStyle = colour;
        ctx.lineWidth = width;
        ctx.stroke();
      };
      const corner = { tl: [0, 0], tr: [1, 0], bl: [0, 1], br: [1, 1] };
      const leg = (s) => {
        if (s.dir === "/") {
          ctx.moveTo(px(s.x), py(s.y + 1));
          ctx.lineTo(px(s.x + 1), py(s.y));
        } else {
          ctx.moveTo(px(s.x), py(s.y));
          ctx.lineTo(px(s.x + 1), py(s.y + 1));
        }
      };
      const short = (s) => {
        const [cx, cy] = corner[s.corner];
        ctx.moveTo(px(s.x + cx), py(s.y + cy));
        ctx.lineTo(px(s.x + 0.5), py(s.y + 0.5));
      };
      const inView = (s) => s.x >= x0 - 1 && s.x <= x1 && s.y >= y0 - 1 && s.y <= y1;
      const pw = Math.max(1.5 * dpr, cs * 0.2);
      this.layers.half.forEach((s, k) => inView(s) && stroke(pw, look("half", k), () => leg(s)));
      this.layers.quarter.forEach((s, k) => inView(s) && stroke(pw, look("quarter", k), () => short(s)));
      this.layers.threeQuarter.forEach(
        (s, k) =>
          inView(s) &&
          stroke(pw, look("threeQuarter", k), () => {
            leg(s);
            short(s);
          }),
      );
      const bw = Math.max(2 * dpr, cs * 0.14);
      this.layers.back.forEach((b, k) => {
        stroke(bw, look("back", k), () => {
          b.points.forEach(([x, y], n) => (n ? ctx.lineTo(px(x), py(y)) : ctx.moveTo(px(x), py(y))));
        });
      });
      const r = Math.max(2.5 * dpr, cs * 0.28);
      this.layers.knot.forEach((knot, k) => {
        if (knot.x < x0 - 1 || knot.x > x1 + 1 || knot.y < y0 - 1 || knot.y > y1 + 1) return;
        const [colour, edge] = look("knot", k);
        ctx.beginPath();
        ctx.arc(px(knot.x), py(knot.y), r, 0, Math.PI * 2);
        ctx.fillStyle = colour;
        ctx.fill();
        ctx.strokeStyle = `rgba(0, 0, 0, ${edge + 0.15})`;
        ctx.lineWidth = Math.max(1, dpr);
        ctx.stroke();
      });
    }

    /** The bookmark: a rust ring round its square, with a small flag so it shows zoomed out. */
    drawBookmark(gx, gy, cs) {
      if (!this.parked) return;
      const ctx = this.ctx;
      const dpr = this.dpr;
      const [x, y] = this.parked;
      const left = gx(x);
      const top = gy(y);
      const size = Math.max(gx(x + 1) - left, 6 * dpr);
      const cx = left + (gx(x + 1) - left) / 2;
      const cy = top + (gy(y + 1) - top) / 2;
      const line = Math.max(2 * dpr, cs * 0.12);
      ctx.strokeStyle = "#FFFFFF";
      ctx.lineWidth = line + 2 * dpr;
      ctx.strokeRect(cx - size / 2, cy - size / 2, size, size);
      ctx.strokeStyle = ACCENT;
      ctx.lineWidth = line;
      ctx.strokeRect(cx - size / 2, cy - size / 2, size, size);
      const flag = Math.max(10 * dpr, size * 0.6);
      ctx.beginPath();
      ctx.moveTo(cx, cy - size / 2);
      ctx.lineTo(cx, cy - size / 2 - flag * 1.4);
      ctx.lineTo(cx + flag, cy - size / 2 - flag);
      ctx.lineTo(cx, cy - size / 2 - flag * 0.6);
      ctx.closePath();
      ctx.fillStyle = ACCENT;
      ctx.fill();
      ctx.strokeStyle = "#FFFFFF";
      ctx.lineWidth = dpr;
      ctx.stroke();
    }

    drawCursor(gx, gy) {
      if (!this.cursor || document.activeElement !== this.canvas) return;
      const ctx = this.ctx;
      const { x, y } = this.cursor;
      ctx.strokeStyle = "#000000";
      ctx.lineWidth = Math.max(2, 2 * this.dpr);
      ctx.setLineDash([4 * this.dpr, 3 * this.dpr]);
      ctx.strokeRect(gx(x), gy(y), gx(x + 1) - gx(x), gy(y + 1) - gy(y));
      ctx.setLineDash([]);
    }

    // Moving around

    zoomAt(factor, cx = this.cssW / 2, cy = this.cssH / 2) {
      const zoom = clamp(this.zoom * factor, MIN_ZOOM, MAX_ZOOM);
      const scale = zoom / this.zoom;
      this.ox = cx - (cx - this.ox) * scale;
      this.oy = cy - (cy - this.oy) * scale;
      this.zoom = zoom;
      this.viewChanged();
    }

    fit() {
      const pad = 24;
      const zoom = Math.min((this.cssW - pad * 2) / (this.w * BASE_CELL), (this.cssH - pad * 2) / (this.h * BASE_CELL));
      this.zoom = clamp(zoom, MIN_ZOOM, MAX_ZOOM);
      this.ox = (this.cssW - this.w * this.cellCss()) / 2;
      this.oy = (this.cssH - this.h * this.cellCss()) / 2;
      this.viewChanged();
    }

    /** Bring a square to the middle, zooming in far enough to read its symbol. */
    centreOn(x, y) {
      if (this.cellCss() < SYMBOL_MIN_CELL + 4) this.zoom = clamp((SYMBOL_MIN_CELL + 8) / BASE_CELL, MIN_ZOOM, MAX_ZOOM);
      this.ox = this.cssW / 2 - (x + 0.5) * this.cellCss();
      this.oy = this.cssH / 2 - (y + 0.5) * this.cellCss();
      this.viewChanged();
    }

    viewChanged() {
      // Keep some of the chart on screen, however far it is dragged.
      const keep = 40;
      this.ox = clamp(this.ox, keep - this.w * this.cellCss(), this.cssW - keep);
      this.oy = clamp(this.oy, keep - this.h * this.cellCss(), this.cssH - keep);
      this.requestRender();
      clearTimeout(this.viewTimer);
      this.viewTimer = setTimeout(() => this.storeView(), 400);
    }

    storeView() {
      try {
        const view = { zoom: this.zoom, x: -this.ox / this.cellCss(), y: -this.oy / this.cellCss(), symbols: this.symbols };
        localStorage.setItem(this.viewKey, JSON.stringify(view));
      } catch {
        // Storage is off: the view just isn't remembered.
      }
    }

    /** Back to where the stitcher was looking; failing that, the bookmark; failing that, all of it. */
    restoreView() {
      let view = null;
      try {
        view = JSON.parse(localStorage.getItem(this.viewKey) || "null");
      } catch {
        view = null;
      }
      if (view && Number.isFinite(view.zoom) && Number.isFinite(view.x) && Number.isFinite(view.y)) {
        this.zoom = clamp(view.zoom, MIN_ZOOM, MAX_ZOOM);
        this.ox = -view.x * this.cellCss();
        this.oy = -view.y * this.cellCss();
        this.symbols = view.symbols !== false;
        this.viewChanged();
      } else if (this.parked) {
        this.centreOn(this.parked[0], this.parked[1]);
      } else {
        this.fit();
      }
    }

    /** A place on the canvas (CSS pixels from its top left) in squares, fractions kept. */
    toGrid(cx, cy) {
      return [(cx - this.ox) / this.cellCss(), (cy - this.oy) / this.cellCss()];
    }

    // Marking

    lit(t) {
      return this.highlight === null || t === this.highlight;
    }

    /** What a tap at (fx, fy), in squares, means: a knot or a backstitch line if it is right
     * on one, otherwise whatever is in the square. Threads that aren't lit can't be marked. */
    hit(fx, fy) {
      let best = null;
      let bestD = KNOT_REACH;
      this.layers.knot.forEach((knot, k) => {
        const d = Math.hypot(knot.x - fx, knot.y - fy);
        if (d < bestD && this.lit(knot.t)) {
          bestD = d;
          best = [["knot", k]];
        }
      });
      if (best) return best;
      bestD = BACK_REACH;
      this.layers.back.forEach((line, k) => {
        if (!this.lit(line.t)) return;
        for (let n = 1; n < line.points.length; n++) {
          const [ax, ay] = line.points[n - 1];
          const [bx, by] = line.points[n];
          const d = segmentDistance(fx, fy, ax, ay, bx, by);
          if (d < bestD) {
            bestD = d;
            best = [["back", k]];
          }
        }
      });
      return best || this.inCell(Math.floor(fx), Math.floor(fy));
    }

    /** The full stitch in a square, or its part stitches; null if there is nothing to mark. */
    inCell(x, y) {
      if (x < 0 || y < 0 || x >= this.w || y >= this.h) return null;
      const i = y * this.w + x;
      if (this.cells[i] >= 0) return this.lit(this.cells[i]) ? [["full", i]] : null;
      const parts = (this.partialAt.get(i) || []).filter(([kind, k]) => this.lit(this.layers[kind][k].t));
      return parts.length ? parts : null;
    }

    allDone(items) {
      return items.every(([kind, i]) => this.state[kind][i]);
    }

    set(kind, i, value) {
      if (this.state[kind][i] === value) return;
      if (this.ops) this.ops.push([kind, i, this.state[kind][i]]);
      this.state[kind][i] = value;
      this.today = Math.max(0, this.today + (value ? 1 : -1) * this.weight(kind, i));
      this.dirty.add(`${kind}:${i}`);
      if (kind === "full") this.paintPixel(i);
      this.countsDirty = true;
    }

    begin() {
      this.ops = [];
    }

    end() {
      const ops = this.ops;
      this.ops = null;
      if (!ops || !ops.length) return;
      this.undoStack.push(ops);
      if (this.undoStack.length > UNDO_LIMIT) this.undoStack.shift();
      this.changed();
    }

    undo() {
      const ops = this.undoStack.pop();
      if (!ops) return;
      for (let n = ops.length - 1; n >= 0; n--) {
        const [kind, i, before] = ops[n];
        if (kind === "parked") this.parked = before;
        else this.set(kind, i, before);
      }
      this.changed();
    }

    changed() {
      if (this.countsDirty) this.updateCounts();
      this.updateControls();
      this.setStatus("Saving…");
      this.scheduleSave(SAVE_MS);
      this.requestRender();
    }

    tap(cx, cy) {
      const [fx, fy] = this.toGrid(cx, cy);
      if (this.placing) {
        const x = Math.floor(fx);
        const y = Math.floor(fy);
        if (x < 0 || y < 0 || x >= this.w || y >= this.h) return;
        this.setBookmark([x, y]);
        return;
      }
      const items = this.hit(fx, fy);
      if (!items) return;
      const value = this.allDone(items) ? 0 : 1;
      this.begin();
      for (const [kind, i] of items) this.set(kind, i, value);
      this.end();
    }

    /** One step of a marking drag: every square from the last one to this one takes the
     * drag's value, which the first square with a stitch in it decides. */
    dragTo(cx, cy) {
      const [fx, fy] = this.toGrid(cx, cy);
      const x = clamp(Math.floor(fx), 0, this.w - 1);
      const y = clamp(Math.floor(fy), 0, this.h - 1);
      const g = this.gesture;
      const from = g.last || [x, y];
      for (const [px, py] of lineCells(from[0], from[1], x, y)) {
        const items = this.inCell(px, py);
        if (!items) continue;
        if (g.value === null) g.value = this.allDone(items) ? 0 : 1;
        for (const [kind, i] of items) this.set(kind, i, g.value);
      }
      g.last = [x, y];
      if (this.countsDirty) this.updateCounts();
      this.requestRender();
    }

    setBookmark(parked) {
      this.undoStack.push([["parked", 0, this.parked]]);
      this.parked = parked;
      this.placing = false;
      this.changed();
    }

    // Counts and controls

    updateCounts() {
      this.countsDirty = false;
      const done = this.palette.map(() => 0);
      for (let i = 0; i < this.cells.length; i++) if (this.state.full[i]) done[this.cells[i]]++;
      for (const kind of LAYER_KINDS) {
        this.layers[kind].forEach((s, k) => {
          if (this.state[kind][k] && done[s.t] !== undefined) done[s.t] += this.weight(kind, k);
        });
      }
      const total = done.reduce((a, b) => a + b, 0);
      this.doneTotal = total;
      const bar = this.root.querySelector("[data-progress-bar]");
      bar.max = this.total || 1;
      bar.value = total;
      const percent = this.total ? ((100 * total) / this.total).toFixed(1) : "0.0";
      this.root.querySelector("[data-progress-text]").textContent =
        this.total && total === this.total
          ? `All ${number(this.total)} stitches done`
          : `${number(total)} of ${number(this.total)} stitches (${percent}%)`;
      this.root.querySelector("[data-today]").textContent = this.today ? `· ${number(this.today)} today` : "";
      for (const row of this.root.querySelectorAll("[data-thread]")) {
        const t = Number(row.dataset.thread);
        const left = this.totals[t] - done[t];
        row.querySelector("[data-left]").textContent = left ? `${number(left)} left` : "Done";
        row.classList.toggle("is-done", left === 0);
      }
    }

    buildThreadList() {
      const list = this.root.querySelector("[data-thread-list]");
      list.textContent = "";
      this.palette.forEach((t, i) => {
        if (!this.totals[i]) return;
        const item = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.thread = String(i);
        button.setAttribute("aria-pressed", String(this.highlight === i));
        const swatch = document.createElement("span");
        swatch.className = "stitch-swatch";
        swatch.style.background = t.hex;
        swatch.style.color = t.ink;
        swatch.textContent = t.symbol;
        swatch.setAttribute("aria-hidden", "true");
        const dmc = document.createElement("span");
        dmc.className = "dmc";
        dmc.textContent = t.dmc;
        const name = document.createElement("span");
        name.className = "name";
        name.textContent = t.name;
        const left = document.createElement("span");
        left.className = "left";
        left.dataset.left = "";
        button.append(swatch, dmc, name, left);
        button.addEventListener("click", () => this.setHighlight(this.highlight === i ? null : i));
        item.append(button);
        list.append(item);
      });
    }

    setHighlight(index) {
      this.highlight = index;
      for (const row of this.root.querySelectorAll("[data-thread]")) {
        row.setAttribute("aria-pressed", String(Number(row.dataset.thread) === index));
      }
      this.repaintAll();
      this.updateControls();
      this.requestRender();
    }

    updateControls() {
      const q = (action) => this.root.querySelector(`[data-action="${action}"]`);
      q("undo").disabled = this.undoStack.length === 0;
      q("drag").setAttribute("aria-pressed", String(this.dragMark));
      q("park").setAttribute("aria-pressed", String(this.placing));
      q("park").textContent = this.placing ? "Tap a square…" : this.parked ? "Move bookmark" : "Set bookmark";
      q("goto").hidden = !this.parked;
      q("unpark").hidden = !this.parked;
      q("symbols").setAttribute("aria-pressed", String(this.symbols));
      q("all").hidden = this.highlight === null;
      this.root.classList.toggle("is-placing", this.placing);
      this.root.classList.toggle("is-drag-marking", this.dragMark);
    }

    setStatus(text) {
      this.statusEl.textContent = text;
    }

    say(text) {
      this.messageEl.textContent = text;
      this.messageEl.hidden = false;
      clearTimeout(this.messageTimer);
      this.messageTimer = setTimeout(() => {
        this.messageEl.hidden = true;
      }, MESSAGE_MS);
    }

    // Input

    bind() {
      const canvas = this.canvas;
      const at = (event) => {
        const box = canvas.getBoundingClientRect();
        return [event.clientX - box.left, event.clientY - box.top];
      };

      canvas.addEventListener("pointerdown", (event) => {
        if (event.pointerType === "mouse" && event.button !== 0) return;
        canvas.setPointerCapture(event.pointerId);
        const [x, y] = at(event);
        this.pointers.set(event.pointerId, [x, y]);
        if (this.pointers.size === 2) {
          // A second finger turns whatever was happening into a pinch.
          if (this.gesture?.kind === "mark") this.end();
          const [a, b] = [...this.pointers.values()];
          this.gesture = { kind: "pinch", dist: Math.hypot(a[0] - b[0], a[1] - b[1]), mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] };
        } else if (this.pointers.size === 1) {
          if (this.dragMark && !this.placing) {
            this.gesture = { kind: "mark", last: null, value: null };
            this.begin();
            this.dragTo(x, y);
          } else {
            this.gesture = { kind: "press", sx: x, sy: y, x, y, moved: false };
          }
        }
      });

      canvas.addEventListener("pointermove", (event) => {
        if (!this.pointers.has(event.pointerId)) return;
        const [x, y] = at(event);
        this.pointers.set(event.pointerId, [x, y]);
        const g = this.gesture;
        if (!g) return;
        if (g.kind === "pinch" && this.pointers.size >= 2) {
          const [a, b] = [...this.pointers.values()];
          const dist = Math.hypot(a[0] - b[0], a[1] - b[1]);
          const mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
          this.ox += mid[0] - g.mid[0];
          this.oy += mid[1] - g.mid[1];
          if (g.dist > 0) this.zoomAt(dist / g.dist, mid[0], mid[1]);
          g.dist = dist;
          g.mid = mid;
          this.viewChanged();
        } else if (g.kind === "mark") {
          this.dragTo(x, y);
        } else if (g.kind === "press") {
          if (!g.moved && Math.hypot(x - g.sx, y - g.sy) < TAP_SLOP) return;
          g.moved = true;
          this.ox += x - g.x;
          this.oy += y - g.y;
          g.x = x;
          g.y = y;
          this.viewChanged();
        }
      });

      const release = (event) => {
        if (!this.pointers.has(event.pointerId)) return;
        this.pointers.delete(event.pointerId);
        const g = this.gesture;
        if (!g) return;
        if (g.kind === "mark") this.end();
        else if (g.kind === "press" && !g.moved && event.type === "pointerup") this.tap(g.sx, g.sy);
        // After a pinch the finger still down shouldn't mark or drag anything.
        this.gesture = this.pointers.size ? { kind: "idle" } : null;
      };
      canvas.addEventListener("pointerup", release);
      canvas.addEventListener("pointercancel", release);

      canvas.addEventListener(
        "wheel",
        (event) => {
          event.preventDefault();
          const [x, y] = at(event);
          if (event.ctrlKey || event.metaKey) {
            this.zoomAt(Math.exp(-event.deltaY * 0.01), x, y);
          } else {
            this.ox -= event.deltaX;
            this.oy -= event.deltaY;
            this.viewChanged();
          }
        },
        { passive: false },
      );

      canvas.addEventListener("keydown", (event) => this.key(event));
      canvas.addEventListener("focus", () => this.requestRender());
      canvas.addEventListener("blur", () => this.requestRender());

      const actions = {
        drag: () => {
          this.dragMark = !this.dragMark;
          this.placing = false;
        },
        undo: () => this.undo(),
        park: () => {
          this.placing = !this.placing;
        },
        goto: () => this.parked && this.centreOn(this.parked[0], this.parked[1]),
        unpark: () => this.setBookmark(null),
        symbols: () => {
          this.symbols = !this.symbols;
          this.viewChanged();
        },
        "zoom-in": () => this.zoomAt(ZOOM_STEP),
        "zoom-out": () => this.zoomAt(1 / ZOOM_STEP),
        fit: () => this.fit(),
        all: () => this.setHighlight(null),
      };
      for (const button of this.root.querySelectorAll("[data-action]")) {
        button.addEventListener("click", () => {
          actions[button.dataset.action]();
          this.updateControls();
        });
      }

      new ResizeObserver(() => this.resize()).observe(this.stage);
      // Leaving the page: send what hasn't been saved yet.
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") this.save(true);
      });
      window.addEventListener("pagehide", () => this.save(true));
    }

    key(event) {
      const moves = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
      if (moves[event.key]) {
        event.preventDefault();
        if (!this.cursor) {
          const [fx, fy] = this.toGrid(this.cssW / 2, this.cssH / 2);
          this.cursor = { x: clamp(Math.floor(fx), 0, this.w - 1), y: clamp(Math.floor(fy), 0, this.h - 1) };
        } else {
          const step = event.shiftKey ? 10 : 1;
          this.cursor.x = clamp(this.cursor.x + moves[event.key][0] * step, 0, this.w - 1);
          this.cursor.y = clamp(this.cursor.y + moves[event.key][1] * step, 0, this.h - 1);
        }
        // Keep the square in view.
        const cs = this.cellCss();
        const left = this.ox + this.cursor.x * cs;
        const top = this.oy + this.cursor.y * cs;
        if (left < 0) this.ox -= left;
        if (top < 0) this.oy -= top;
        if (left + cs > this.cssW) this.ox -= left + cs - this.cssW;
        if (top + cs > this.cssH) this.oy -= top + cs - this.cssH;
        this.viewChanged();
      } else if ((event.key === "Enter" || event.key === " ") && this.cursor) {
        event.preventDefault();
        const cs = this.cellCss();
        this.tap(this.ox + (this.cursor.x + 0.5) * cs, this.oy + (this.cursor.y + 0.5) * cs);
        this.updateControls();
      } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        this.undo();
      } else if (event.key === "+" || event.key === "=") {
        this.zoomAt(ZOOM_STEP);
      } else if (event.key === "-") {
        this.zoomAt(1 / ZOOM_STEP);
      } else if (event.key === "0") {
        this.fit();
      }
    }

    // Saving

    scheduleSave(ms) {
      clearTimeout(this.saveTimer);
      this.saveTimer = setTimeout(() => this.save(), ms);
    }

    /** What has changed since the last save, or null if nothing has. */
    pending() {
      const mark = {};
      const unmark = {};
      const sent = [];
      for (const key of this.dirty) {
        const [kind, text] = key.split(":");
        const i = Number(text);
        const value = this.state[kind][i];
        if (value === this.saved[kind][i]) {
          this.dirty.delete(key);
          continue;
        }
        const into = value ? mark : unmark;
        if (!into[kind]) into[kind] = [];
        into[kind].push(i);
        sent.push([key, kind, i, value]);
      }
      const body = { base: this.base, mark, unmark, day: localDay() };
      const parkedChanged = String(this.parked) !== String(this.savedParked);
      if (parkedChanged) body.parked = this.parked;
      if (!sent.length && !parkedChanged) return null;
      return { body, sent, parked: this.parked ? [...this.parked] : null, parkedChanged };
    }

    async save(leaving = false) {
      clearTimeout(this.saveTimer);
      if (this.saving || !this.cells) return;
      if (this.ops) this.end();
      const pending = this.pending();
      if (!pending) {
        if (!leaving) this.setStatus("Saved");
        return;
      }
      this.saving = true;
      try {
        const text = JSON.stringify(pending.body);
        const response = await fetch(this.progressUrl, {
          method: "PUT",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: text,
          keepalive: leaving && text.length < 60000, // browsers cap what may outlive the page
        });
        if (response.status === 409) {
          this.saving = false;
          this.say("This pattern was changed somewhere else, so it has been loaded again.");
          await this.load();
          return;
        }
        if (!response.ok) {
          const detail = (await response.json().catch(() => ({}))).detail;
          throw new Error(typeof detail === "string" ? detail : `the server said ${response.status}`);
        }
        const saved = await response.json();
        this.base = saved.modified;
        this.today = saved.today;
        for (const [key, kind, i, value] of pending.sent) {
          this.saved[kind][i] = value;
          if (this.state[kind][i] === value) this.dirty.delete(key);
        }
        if (pending.parkedChanged) this.savedParked = pending.parked;
        if (this.pending()) {
          this.scheduleSave(SAVE_MS); // more arrived while saving
        } else {
          this.setStatus("Saved");
          this.updateCounts();
        }
      } catch (err) {
        this.setStatus(`Not saved: ${String(err.message).replace(/\.$/, "")}. Trying again shortly.`);
        this.scheduleSave(RETRY_MS);
      } finally {
        this.saving = false;
      }
    }
  }

  window.CrossStitchedStitch = { backStitches, segmentDistance, lineCells, localDay, inkFor, paleOf, StitchMode };

  const root = document.querySelector("[data-stitch]");
  if (root) {
    const mode = new StitchMode(root);
    window.crossStitchedStitch = mode;
    mode.load().catch((err) => {
      root.querySelector("[data-save-status]").textContent = err.message;
    });
  }
})();
