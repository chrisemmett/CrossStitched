// CrossStitched editor: full stitches on an HTML canvas.
// Plain JavaScript, no framework, no build step.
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
  const ZOOM_GLIDE_MS = 45; // how quickly wheel and trackpad zooming catches up with the hand
  const SYMBOL_MIN_CELL = 14; // symbols only when a stitch is at least this many CSS pixels
  const MINOR_GRID_MIN_CELL = 4; // below this, only every tenth line
  const UNDO_LIMIT = 200;
  const OVERLAY_ALPHA = 0.3;
  const STAGE_COLOUR = "#E8DCCB";
  const ACCENT = "#9A4519"; // the rust thread colour in styles.css
  const FADE = 0.78; // how far other threads fade towards white while one is highlighted
  const LONG_PRESS_MS = 550;
  const MESSAGE_MS = 7000; // how long a message stays over the pattern
  const THREADS_KEY = "crossstitched-threads";
  const AUTOSAVE_MS = 2000; // after a change to the stitches or threads
  const VIEW_SAVE_MS = 5000; // after only a zoom or scroll
  const RETRY_MS = 10000; // after a save that failed
  const DRAFT_MS = 400; // how often, at most, the local draft is rewritten while editing
  const OUTSIDE = -2; // in a clip: a cell that wasn't selected, so pasting leaves it alone
  const CLIPBOARD_KEY = "crossstitched:clipboard";
  const CLICK_PX = 4; // a press that moves less than this is a click, not a drag
  // Ctrl and click is a right-click on a Mac.
  const MAC = /Mac/.test(navigator.platform);
  const TOOL_FACES_KEY = "crossstitched:tool-faces"; // which tool each shared button shows, for the session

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

  /** sRGB hex to CIELAB (D65), as scikit-image does on the server. */
  function hexToLab(hex) {
    const lin = (c) => {
      const v = c / 255;
      return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    };
    const [r, g, b] = hexToRgb(hex).map(lin);
    const x = (0.412453 * r + 0.35758 * g + 0.180423 * b) / 0.95047;
    const y = 0.212671 * r + 0.71516 * g + 0.072169 * b;
    const z = (0.019334 * r + 0.119193 * g + 0.950227 * b) / 1.08883;
    const f = (t) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
    return [116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))];
  }

  /** CIEDE2000 colour difference, the app's one way of judging which thread is nearest. */
  function deltaE2000([L1, a1, b1], [L2, a2, b2]) {
    const rad = Math.PI / 180;
    const C1 = Math.hypot(a1, b1);
    const C2 = Math.hypot(a2, b2);
    const Cbar7 = ((C1 + C2) / 2) ** 7;
    const G = 0.5 * (1 - Math.sqrt(Cbar7 / (Cbar7 + 25 ** 7)));
    const a1p = (1 + G) * a1;
    const a2p = (1 + G) * a2;
    const C1p = Math.hypot(a1p, b1);
    const C2p = Math.hypot(a2p, b2);
    const hue = (b, a) => {
      if (a === 0 && b === 0) return 0;
      const h = Math.atan2(b, a) / rad;
      return h < 0 ? h + 360 : h;
    };
    const h1p = hue(b1, a1p);
    const h2p = hue(b2, a2p);
    const dLp = L2 - L1;
    const dCp = C2p - C1p;
    let dhp = 0;
    if (C1p * C2p !== 0) {
      dhp = h2p - h1p;
      if (dhp > 180) dhp -= 360;
      else if (dhp < -180) dhp += 360;
    }
    const dHp = 2 * Math.sqrt(C1p * C2p) * Math.sin((dhp / 2) * rad);
    const Lbp = (L1 + L2) / 2;
    const Cbp = (C1p + C2p) / 2;
    let hbp = h1p + h2p;
    if (C1p * C2p !== 0) {
      if (Math.abs(h1p - h2p) <= 180) hbp /= 2;
      else hbp = h1p + h2p < 360 ? (hbp + 360) / 2 : (hbp - 360) / 2;
    }
    const T =
      1 -
      0.17 * Math.cos((hbp - 30) * rad) +
      0.24 * Math.cos(2 * hbp * rad) +
      0.32 * Math.cos((3 * hbp + 6) * rad) -
      0.2 * Math.cos((4 * hbp - 63) * rad);
    const dTheta = 30 * Math.exp(-(((hbp - 275) / 25) ** 2));
    const Cbp7 = Cbp ** 7;
    const Rc = 2 * Math.sqrt(Cbp7 / (Cbp7 + 25 ** 7));
    const Sl = 1 + (0.015 * (Lbp - 50) ** 2) / Math.sqrt(20 + (Lbp - 50) ** 2);
    const Sc = 1 + 0.045 * Cbp;
    const Sh = 1 + 0.015 * Cbp * T;
    const Rt = -Math.sin(2 * dTheta * rad) * Rc;
    return Math.sqrt(
      (dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh),
    );
  }

  // Partial stitches share a cell by its four corners: a quarter takes one, a three-quarter
  // three (all but the corner opposite its short leg), a half stitch the whole cell.
  const CORNERS = ["tl", "tr", "bl", "br"];
  const OPPOSITE = { tl: "br", br: "tl", tr: "bl", bl: "tr" };
  const PARTIAL_KINDS = ["half", "quarter", "threeQuarter"];
  const LAYER_KINDS = ["half", "quarter", "threeQuarter", "back", "knot"];

  function cornersOf(kind, s) {
    if (kind === "half") return CORNERS;
    if (kind === "quarter") return [s.corner];
    return CORNERS.filter((c) => c !== OPPOSITE[s.corner]);
  }

  /** Which corner of its cell a point falls in; fx and fy are fractions of the cell. */
  function cornerAt(fx, fy) {
    return (fy < 0.5 ? "t" : "b") + (fx < 0.5 ? "l" : "r");
  }

  /** A three-quarter stitch's long leg is the diagonal that misses its short leg's corner. */
  function longLegFor(corner) {
    return corner === "tl" || corner === "br" ? "/" : "\\";
  }

  /** Grid points sit on intersections, cell centres and edge midpoints: steps of 0.5. */
  function snapHalf(v) {
    return Math.round(v * 2) / 2;
  }

  /** How far the point (px, py) is from the segment (x0, y0)-(x1, y1). */
  function segmentDistance(px, py, x0, y0, x1, y1) {
    const dx = x1 - x0;
    const dy = y1 - y0;
    const len2 = dx * dx + dy * dy;
    const t = len2 ? clamp(((px - x0) * dx + (py - y0) * dy) / len2, 0, 1) : 0;
    return Math.hypot(px - x0 - t * dx, py - y0 - t * dy);
  }

  const samePoint = (a, b) => a[0] === b[0] && a[1] === b[1];

  /** A backstitch line that ends where it starts, as Outline makes. */
  function isLoop(points) {
    return points.length > 3 && samePoint(points[0], points[points.length - 1]);
  }

  /** A line's points with one moved. A loop's first and last point are one point, so they move together. */
  function withPointAt(points, k, p) {
    const last = points.length - 1;
    const both = isLoop(points) && (k === 0 || k === last);
    return points.map((q, i) => (i === k || (both && (i === 0 || i === last)) ? p : q));
  }

  /** A line's points with one taken out. A loop stays closed while it has corners enough. */
  function withoutPoint(points, k) {
    const last = points.length - 1;
    if (!isLoop(points)) return points.filter((_, i) => i !== k);
    const corners = points.slice(0, last).filter((_, i) => i !== k % last);
    return corners.length > 2 ? [...corners, corners[0]] : corners;
  }

  /** Does the segment (x0, y0)-(x1, y1) pass through the rectangle's inside? (Liang-Barsky) */
  function segmentCrossesRect(x0, y0, x1, y1, rx0, ry0, rx1, ry1) {
    let t0 = 0;
    let t1 = 1;
    const dx = x1 - x0;
    const dy = y1 - y0;
    const eps = 1e-9;
    for (const [p, q] of [
      [-dx, x0 - rx0],
      [dx, rx1 - x0],
      [-dy, y0 - ry0],
      [dy, ry1 - y0],
    ]) {
      if (Math.abs(p) < eps) {
        if (q <= eps) return false;
      } else {
        const r = q / p;
        if (p < 0) t0 = Math.max(t0, r);
        else t1 = Math.min(t1, r);
      }
    }
    return t1 - t0 > eps;
  }

  /** A stitch mirrored inside a clip `w` cells wide (`h` high when vertical). */
  function flipStitch(kind, s, horizontal, w, h) {
    const out = { ...s };
    const swapDir = (d) => (d === "/" ? "\\" : "/");
    const swapCorner = (c) =>
      horizontal ? c[0] + (c[1] === "l" ? "r" : "l") : (c[0] === "t" ? "b" : "t") + c[1];
    if (kind === "back") {
      out.points = s.points.map(([x, y]) => (horizontal ? [w - x, y] : [x, h - y]));
      return out;
    }
    if (kind === "knot") {
      if (horizontal) out.x = w - s.x;
      else out.y = h - s.y;
      return out;
    }
    if (horizontal) out.x = w - 1 - s.x;
    else out.y = h - 1 - s.y;
    if (s.dir) out.dir = swapDir(s.dir);
    if (s.corner) out.corner = swapCorner(s.corner);
    return out;
  }

  /** The cells of a clip flipped left to right (`h`) or top to bottom. */
  function flipClip(clip, horizontal) {
    const { w, h } = clip;
    const cells = new Int16Array(w * h);
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const from = horizontal ? y * w + (w - 1 - x) : (h - 1 - y) * w + x;
        cells[y * w + x] = clip.cells[from];
      }
    }
    const flipped = { ...clip, cells };
    for (const kind of LAYER_KINDS) {
      if (clip[kind]) flipped[kind] = clip[kind].map((s) => flipStitch(kind, s, horizontal, w, h));
    }
    return flipped;
  }

  /** A stitch turned a quarter turn inside a clip `w` cells wide and `h` high (clockwise when
   * `cw`). The clip comes out `h` wide and `w` high. */
  function rotateStitch(kind, s, cw, w, h) {
    const out = { ...s };
    const turnCorner = (c) =>
      (cw ? { tl: "tr", tr: "br", br: "bl", bl: "tl" } : { tl: "bl", bl: "br", br: "tr", tr: "tl" })[c];
    const point = ([x, y]) => (cw ? [h - y, x] : [y, w - x]);
    if (kind === "back") {
      out.points = s.points.map(point);
      return out;
    }
    if (kind === "knot") {
      [out.x, out.y] = point([s.x, s.y]);
      return out;
    }
    if (cw) [out.x, out.y] = [h - 1 - s.y, s.x];
    else [out.x, out.y] = [s.y, w - 1 - s.x];
    if (s.dir) out.dir = s.dir === "/" ? "\\" : "/";
    if (s.corner) out.corner = turnCorner(s.corner);
    return out;
  }

  /** A clip turned a quarter turn, clockwise when `cw`, every stitch type with it. */
  function rotateClip(clip, cw) {
    const { w, h } = clip;
    const cells = new Int16Array(w * h);
    // The new clip is h wide: new (x, y) comes from old (y, h - 1 - x) clockwise.
    for (let y = 0; y < w; y++) {
      for (let x = 0; x < h; x++) {
        const from = cw ? (h - 1 - x) * w + y : x * w + (w - 1 - y);
        cells[y * h + x] = clip.cells[from];
      }
    }
    const turned = { ...clip, w: h, h: w, cells };
    for (const kind of LAYER_KINDS) {
      if (clip[kind]) turned[kind] = clip[kind].map((s) => rotateStitch(kind, s, cw, w, h));
    }
    return turned;
  }

  /** The cells of a shape dragged from (x0, y0) to (x1, y1), corners included.
   * `kind` is line, rect or ellipse; `filled` fills rectangles and ellipses. */
  function shapeCells(kind, x0, y0, x1, y1, filled) {
    if (kind === "line") return lineCells(x0, y0, x1, y1);
    const left = Math.min(x0, x1);
    const top = Math.min(y0, y1);
    const right = Math.max(x0, x1);
    const bottom = Math.max(y0, y1);
    const out = [];
    if (kind === "rect") {
      for (let y = top; y <= bottom; y++) {
        for (let x = left; x <= right; x++) {
          if (filled || y === top || y === bottom || x === left || x === right) out.push([x, y]);
        }
      }
      return out;
    }
    // Ellipse: a square is in when its centre is inside the ellipse that fills the box;
    // the outline is the squares in with a neighbour out.
    const cx = (left + right + 1) / 2;
    const cy = (top + bottom + 1) / 2;
    const rx = (right - left + 1) / 2;
    const ry = (bottom - top + 1) / 2;
    const inside = (x, y) => ((x + 0.5 - cx) / rx) ** 2 + ((y + 0.5 - cy) / ry) ** 2 <= 1;
    for (let y = top; y <= bottom; y++) {
      for (let x = left; x <= right; x++) {
        if (!inside(x, y)) continue;
        if (filled || !inside(x - 1, y) || !inside(x + 1, y) || !inside(x, y - 1) || !inside(x, y + 1)) {
          out.push([x, y]);
        }
      }
    }
    return out;
  }

  /** Keep a dragged shape straight or square: lines snap to every 45 degrees, rectangles and
   * ellipses to a square. Returns the adjusted end. */
  function constrainEnd(kind, x0, y0, x1, y1) {
    const dx = x1 - x0;
    const dy = y1 - y0;
    if (kind === "line") {
      const adx = Math.abs(dx);
      const ady = Math.abs(dy);
      if (adx > 2 * ady) return [x1, y0];
      if (ady > 2 * adx) return [x0, y1];
      const n = Math.max(adx, ady);
      return [x0 + Math.sign(dx) * n, y0 + Math.sign(dy) * n];
    }
    const n = Math.max(Math.abs(dx), Math.abs(dy));
    return [x0 + (dx < 0 ? -n : n), y0 + (dy < 0 ? -n : n)];
  }

  /** Which mirror copies to make: [flip left-right, flip top-bottom] pairs, the original first. */
  function mirrorFlips(mode) {
    const flips = [[false, false]];
    if (mode === "x" || mode === "xy") flips.push([true, false]);
    if (mode === "y" || mode === "xy") flips.push([false, true]);
    if (mode === "xy") flips.push([true, true]);
    return flips;
  }

  /** Order DMC numbers as on a shade card: numbers first in numeric order, then text codes. */
  function dmcOrder(a, b) {
    const na = /^\d+$/.test(a);
    const nb = /^\d+$/.test(b);
    if (na && nb) return Number(a) - Number(b);
    if (na !== nb) return na ? -1 : 1;
    return a.toLowerCase().localeCompare(b.toLowerCase());
  }

  /** A sort key for colour order: by hue round the wheel, darkest first within a hue band;
   * greys and near-greys after every colour, light to dark. */
  function colourKey(hex) {
    const [L, a, b] = hexToLab(hex);
    const chroma = Math.hypot(a, b);
    if (chroma < 8) return [1, -L, 0];
    const hue = (Math.atan2(b, a) * 180) / Math.PI;
    return [0, Math.floor(((hue + 360 + 20) % 360) / 15), L];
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

  /** A mask of the squares a closed path goes round, the path's own squares included.
   * `points` are cells, each touching the next (as lineCells gives them); the path is closed
   * from its last point back to its first. */
  function enclosedMask(points, w, h) {
    const [fx, fy] = points[0];
    const [lx, ly] = points[points.length - 1];
    const path = [...points, ...lineCells(lx, ly, fx, fy).slice(1)];
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const [x, y] of path) {
      x0 = Math.min(x0, x);
      y0 = Math.min(y0, y);
      x1 = Math.max(x1, x);
      y1 = Math.max(y1, y);
    }
    // A box one square bigger all round: whatever a flood from its corner can't reach is in.
    const bw = x1 - x0 + 3;
    const bh = y1 - y0 + 3;
    const box = new Uint8Array(bw * bh); // 1: on the path, 2: outside it
    for (const [x, y] of path) box[(y - y0 + 1) * bw + (x - x0 + 1)] = 1;
    const stack = [0];
    box[0] = 2;
    while (stack.length) {
      const i = stack.pop();
      const x = i % bw;
      for (const j of [x > 0 ? i - 1 : -1, x < bw - 1 ? i + 1 : -1, i - bw, i + bw]) {
        if (j >= 0 && j < box.length && !box[j]) {
          box[j] = 2;
          stack.push(j);
        }
      }
    }
    const mask = new Uint8Array(w * h);
    for (let y = Math.max(y0, 0); y <= Math.min(y1, h - 1); y++) {
      for (let x = Math.max(x0, 0); x <= Math.min(x1, w - 1); x++) {
        if (box[(y - y0 + 1) * bw + (x - x0 + 1)] !== 2) mask[y * w + x] = 1;
      }
    }
    return mask;
  }

  /** A mask grown by one square on every side, or with `shrink` cut back by one. The edge
   * of the grid counts as unselected, so a shrink pulls in from it too. */
  function growMask(mask, w, h, shrink) {
    const out = new Uint8Array(mask.length);
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const i = y * w + x;
        const l = x > 0 && mask[i - 1];
        const r = x < w - 1 && mask[i + 1];
        const u = y > 0 && mask[i - w];
        const d = y < h - 1 && mask[i + w];
        out[i] = shrink ? (mask[i] && l && r && u && d ? 1 : 0) : mask[i] || l || r || u || d ? 1 : 0;
      }
    }
    return out;
  }

  /** The edge of a mask as closed backstitch lines: lists of [x, y] grid points one stitch
   * apart, each ending where it began. */
  function outlinePaths(mask, w, h) {
    const on = (x, y) => x >= 0 && y >= 0 && x < w && y < h && mask[y * w + x] === 1;
    const id = (x, y) => y * (w + 1) + x;
    // One directed edge per exposed side, going clockwise round its square.
    const next = new Map();
    const edge = (ax, ay, bx, by) => {
      const from = id(ax, ay);
      const list = next.get(from);
      if (list) list.push(id(bx, by));
      else next.set(from, [id(bx, by)]);
    };
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        if (!mask[y * w + x]) continue;
        if (!on(x, y - 1)) edge(x, y, x + 1, y);
        if (!on(x + 1, y)) edge(x + 1, y, x + 1, y + 1);
        if (!on(x, y + 1)) edge(x + 1, y + 1, x, y + 1);
        if (!on(x - 1, y)) edge(x, y + 1, x, y);
      }
    }
    const point = (p) => [p % (w + 1), Math.floor(p / (w + 1))];
    const paths = [];
    for (const [start, outs] of next) {
      while (outs.length) {
        const path = [point(start)];
        let at = start;
        do {
          at = next.get(at).pop();
          path.push(point(at));
        } while (at !== start);
        paths.push(path);
      }
    }
    return paths;
  }

  /** Ordered-dither thresholds, 4 × 4: a blend built on these makes tidy, repeating steps
   * that are far easier to stitch than a random scatter. */
  const BAYER4 = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5];

  /** Whether the square (x, y) takes the second colour of a blend that runs from
   * (x0, y0), all first colour, to (x1, y1), all second. */
  function blendPicksSecond(x, y, x0, y0, x1, y1) {
    const vx = x1 - x0;
    const vy = y1 - y0;
    const t = clamp(((x - x0) * vx + (y - y0) * vy) / (vx * vx + vy * vy), 0, 1);
    return t > (BAYER4[(y & 3) * 4 + (x & 3)] + 0.5) / 16;
  }

  // Lettering for the Text tool: each letter's rows from the top, "#" for a stitch. Letters
  // are as wide as they need to be; rows past a font's height hang below the line.

  const FONT_MEDIUM = {
    height: 7,
    space: 3,
    glyphs: {
      A: ".###./#...#/#...#/#####/#...#/#...#/#...#",
      B: "####./#...#/#...#/####./#...#/#...#/####.",
      C: ".###./#...#/#..../#..../#..../#...#/.###.",
      D: "####./#...#/#...#/#...#/#...#/#...#/####.",
      E: "#####/#..../#..../####./#..../#..../#####",
      F: "#####/#..../#..../####./#..../#..../#....",
      G: ".###./#...#/#..../#.###/#...#/#...#/.###.",
      H: "#...#/#...#/#...#/#####/#...#/#...#/#...#",
      I: "###/.#./.#./.#./.#./.#./###",
      J: "..###/...#./...#./...#./...#./#..#./.##..",
      K: "#...#/#..#./#.#../##.../#.#../#..#./#...#",
      L: "#..../#..../#..../#..../#..../#..../#####",
      M: "#...#/##.##/#.#.#/#.#.#/#...#/#...#/#...#",
      N: "#...#/##..#/#.#.#/#..##/#...#/#...#/#...#",
      O: ".###./#...#/#...#/#...#/#...#/#...#/.###.",
      P: "####./#...#/#...#/####./#..../#..../#....",
      Q: ".###./#...#/#...#/#...#/#.#.#/#..#./.##.#",
      R: "####./#...#/#...#/####./#.#../#..#./#...#",
      S: ".####/#..../#..../.###./....#/....#/####.",
      T: "#####/..#../..#../..#../..#../..#../..#..",
      U: "#...#/#...#/#...#/#...#/#...#/#...#/.###.",
      V: "#...#/#...#/#...#/#...#/#...#/.#.#./..#..",
      W: "#...#/#...#/#...#/#.#.#/#.#.#/##.##/#...#",
      X: "#...#/#...#/.#.#./..#../.#.#./#...#/#...#",
      Y: "#...#/#...#/.#.#./..#../..#../..#../..#..",
      Z: "#####/....#/...#./..#../.#.../#..../#####",
      a: "...../...../.###./....#/.####/#...#/.####",
      b: "#..../#..../####./#...#/#...#/#...#/####.",
      c: "..../..../.###/#.../#.../#.../.###",
      d: "....#/....#/.####/#...#/#...#/#...#/.####",
      e: "...../...../.###./#...#/#####/#..../.###.",
      f: "..##/.#../###./.#../.#../.#../.#..",
      g: "...../...../.####/#...#/#...#/#...#/.####/....#/.###.",
      h: "#..../#..../####./#...#/#...#/#...#/#...#",
      i: "#/./#/#/#/#/#",
      j: "..#/.../..#/..#/..#/..#/..#/#.#/.#.",
      k: "#.../#.../#..#/#.#./##../#.#./#..#",
      l: "#/#/#/#/#/#/#",
      m: "...../...../##.#./#.#.#/#.#.#/#.#.#/#.#.#",
      n: "...../...../####./#...#/#...#/#...#/#...#",
      o: "...../...../.###./#...#/#...#/#...#/.###.",
      p: "...../...../####./#...#/#...#/#...#/####./#..../#....",
      q: "...../...../.####/#...#/#...#/#...#/.####/....#/....#",
      r: "..../..../#.##/##../#.../#.../#...",
      s: "...../...../.####/#..../.###./....#/####.",
      t: ".#../.#../###./.#../.#../.#../..##",
      u: "...../...../#...#/#...#/#...#/#...#/.####",
      v: "...../...../#...#/#...#/#...#/.#.#./..#..",
      w: "...../...../#...#/#...#/#.#.#/#.#.#/.#.#.",
      x: "...../...../#...#/.#.#./..#../.#.#./#...#",
      y: "...../...../#...#/#...#/#...#/#...#/.####/....#/.###.",
      z: "...../...../#####/...#./..#../.#.../#####",
      0: ".###./#...#/#..##/#.#.#/##..#/#...#/.###.",
      1: ".#./##./.#./.#./.#./.#./###",
      2: ".###./#...#/....#/...#./..#../.#.../#####",
      3: ".###./#...#/....#/..##./....#/#...#/.###.",
      4: "...#./..##./.#.#./#..#./#####/...#./...#.",
      5: "#####/#..../####./....#/....#/#...#/.###.",
      6: "..##./.#.../#..../####./#...#/#...#/.###.",
      7: "#####/....#/...#./..#../.#.../.#.../.#...",
      8: ".###./#...#/#...#/.###./#...#/#...#/.###.",
      9: ".###./#...#/#...#/.####/....#/...#./.##..",
      ".": "././././././#",
      ",": "../../../../../.#/.#/#.",
      "!": "#/#/#/#/#/./#",
      "?": ".###./#...#/....#/...#./..#../...../..#..",
      "'": "#/#/./././././.",
      '"': "#.#/#.#/.../.../.../.../...",
      "-": ".../.../.../###/.../.../...",
      "+": "...../..#../..#../#####/..#../..#../.....",
      ":": "././#/././#/.",
      ";": "../../.#/../../.#/.#/#.",
      "&": ".##../#..#./#..#./.##../#.#.#/#..#./.##.#",
      "(": ".#/#./#./#./#./#./.#",
      ")": "#./.#/.#/.#/.#/.#/#.",
      "/": "..#/..#/.#./.#./.#./#../#..",
      "*": "...../#.#.#/.###./#####/.###./#.#.#/.....",
      "♥": "......./.##.##./#######/#######/.#####./..###../...#...",
    },
  };

  const FONT_SMALL = {
    height: 5,
    space: 2,
    upper: true, // capitals only: small letters use them
    glyphs: {
      A: ".#./#.#/###/#.#/#.#",
      B: "##./#.#/##./#.#/##.",
      C: ".##/#../#../#../.##",
      D: "##./#.#/#.#/#.#/##.",
      E: "###/#../##./#../###",
      F: "###/#../##./#../#..",
      G: ".##/#../#.#/#.#/.##",
      H: "#.#/#.#/###/#.#/#.#",
      I: "###/.#./.#./.#./###",
      J: "..#/..#/..#/#.#/.#.",
      K: "#.#/#.#/##./#.#/#.#",
      L: "#../#../#../#../###",
      M: "#...#/##.##/#.#.#/#...#/#...#",
      N: "#..#/##.#/#.##/#..#/#..#",
      O: ".#./#.#/#.#/#.#/.#.",
      P: "##./#.#/##./#../#..",
      Q: ".##./#..#/#..#/#.#./.#.#",
      R: "##./#.#/##./#.#/#.#",
      S: ".##/#../.#./..#/##.",
      T: "###/.#./.#./.#./.#.",
      U: "#.#/#.#/#.#/#.#/###",
      V: "#.#/#.#/#.#/#.#/.#.",
      W: "#...#/#...#/#.#.#/##.##/#...#",
      X: "#.#/#.#/.#./#.#/#.#",
      Y: "#.#/#.#/.#./.#./.#.",
      Z: "###/..#/.#./#../###",
      0: "###/#.#/#.#/#.#/###",
      1: ".#./##./.#./.#./###",
      2: "##./..#/.#./#../###",
      3: "##./..#/.#./..#/##.",
      4: "#.#/#.#/###/..#/..#",
      5: "###/#../##./..#/##.",
      6: ".##/#../###/#.#/###",
      7: "###/..#/.#./.#./.#.",
      8: "###/#.#/###/#.#/###",
      9: "###/#.#/###/..#/##.",
      ".": "././././#",
      ",": "../../../.#/#.",
      "!": "#/#/#/./#",
      "?": "##./..#/.#./.../.#.",
      "'": "#/#/././.",
      '"': "#.#/#.#/.../.../...",
      "-": ".../.../###/.../...",
      "+": ".../.#./###/.#./...",
      ":": "./#/./#/.",
      ";": "../.#/../.#/#.",
      "&": ".#../#.#./.#../#.#./.#.#",
      "(": ".#/#./#./#./.#",
      ")": "#./.#/.#/.#/#.",
      "/": "..#/..#/.#./#../#..",
      "*": ".../#.#/.#./#.#/...",
      "♥": ".#.#./#####/#####/.###./..#..",
    },
  };

  /** The Text tool's sizes: a font, and how many stitches each of its squares becomes. */
  const TEXT_SIZES = {
    small: { font: FONT_SMALL, scale: 1 },
    medium: { font: FONT_MEDIUM, scale: 1 },
    large: { font: FONT_MEDIUM, scale: 2 },
  };

  /** The rows of one character in a font, or null if the font has no such letter. Accented
   * letters fall back to the plain one. */
  function glyphRows(font, ch) {
    const plain = ch.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    for (let c of [ch, plain, ch === "❤" ? "♥" : ch, ch === "’" || ch === "‘" ? "'" : ch]) {
      if (font.upper) c = c.toUpperCase();
      if (Object.hasOwn(font.glyphs, c)) return font.glyphs[c].split("/");
    }
    return null;
  }

  /** One line of text as squares: {w, h, cells, missing}. `cells` holds 1 where a stitch
   * goes; `missing` lists the characters the font can't draw, which are left out. Null when
   * nothing can be drawn. */
  function textCells(text, size) {
    const { font, scale } = TEXT_SIZES[size] || TEXT_SIZES.medium;
    const letters = [];
    const missing = [];
    let width = 0;
    let rows = font.height;
    let ink = false;
    for (const ch of text.replace(/\ufe0f/g, "")) {
      if (/\s/.test(ch)) {
        width += font.space + 1;
        continue;
      }
      const glyph = glyphRows(font, ch);
      if (!glyph) {
        if (!missing.includes(ch)) missing.push(ch);
        continue;
      }
      letters.push({ glyph, x: width });
      width += glyph[0].length + 1;
      rows = Math.max(rows, glyph.length);
      ink = true;
    }
    if (!ink) return missing.length ? { w: 0, h: 0, cells: null, missing } : null;
    width -= 1; // no gap after the last letter
    const w = width * scale;
    const h = rows * scale;
    const cells = new Uint8Array(w * h);
    for (const { glyph, x } of letters) {
      glyph.forEach((row, gy) => {
        for (let gx = 0; gx < row.length; gx++) {
          if (row[gx] !== "#") continue;
          for (let sy = 0; sy < scale; sy++) {
            for (let sx = 0; sx < scale; sx++) cells[(gy * scale + sy) * w + (x + gx) * scale + sx] = 1;
          }
        }
      });
    }
    return { w, h, cells, missing };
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
      this.selection = null; // Uint8Array, 1 for each selected cell
      this.selBounds = null; // {x0, y0, x1, y1}, x1 and y1 exclusive
      this.selDrag = null; // a rectangle being dragged out: {sx, sy, ex, ey, mode}
      // A clip being placed: {clip, x, y, ax, ay, lifted, standing}. `standing`: lifted by a
      // button or key rather than a drag, so it waits to be placed.
      this.floating = null;
      this.pressAt = null; // while drawing a selection: where it began on screen, {x, y, moved}
      this.strokeEnd = null; // the last square painted or erased: Shift and click draws from it
      this.heldBySelection = false; // the stroke met squares outside the selection
      this.pasteErases = false;
      this.layers = null; // {half, quarter, threeQuarter, back, knot}: never changed in place
      this.partialAt = new Map(); // cell index -> [{kind, s}]
      this.otherCounts = []; // per thread: partial stitches, backstitch segments and knots
      this.halfDir = "/";
      this.wraps = 2;
      this.strandsOverride = 0; // 0: the pattern's default for the stitch type
      this.line = null; // backstitch being drawn: {t, points}
      this.backMode = "draw"; // the Backstitch tool: draw | edit
      this.backSel = null; // the line being edited, one of layers.back
      this.backPoint = null; // which of its points is picked, if any
      this.backDrag = null; // {kind: point | bend | line, k, line, gx, gy, layers}
      this.showCentre = true;
      this.mirror = "off"; // off | x | y | xy
      this.shapeKind = "line";
      this.shapeFill = false;
      this.shapeDrag = null; // a shape being dragged out: {sx, sy, ex, ey, constrain}
      this.wandEverywhere = false;
      this.doneStroke = null; // while a stroke runs: cell index -> its done flag before
      this.doneMarking = null; // the stitched tool: true while marking, false while unmarking
      this.lock = "any"; // what Paint, Erase, Shapes and Stamp may change: any | empty | first
      this.lockKey = null; // with "first": what the stroke's first square held
      this.stamp = null; // the Stamp tool's source: {x, y, dx, dy}; dx and dy set by the first stroke
      this.stampArmed = false; // the next click sets the source
      this.stampFrom = null; // while a stamp stroke runs: the pattern as it was when it began
      this.lassoDrag = null; // a lasso being drawn: {points, mode}
      this.blendDrag = null; // a gradient being dragged out: {sx, sy, ex, ey, constrain}
      this.colourB = NO_STITCH; // the thread used before this one: where a gradient starts
      this.text = "";
      this.textSize = "medium";
      this.messageEl = root.querySelector("[data-message]");
      this.clipAvailable = false; // set once the clipboard is known to hold something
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
        for (const kind of LAYER_KINDS) doc.stitches[kind] = draft.layers[kind];
        doc.strands = draft.strands;
        if (draft.grid) doc.grid = { ...doc.grid, ...draft.grid };
        if (Array.isArray(draft.done)) doc.progress = { full: draft.done };
        if (draft.frame !== undefined) doc.source = { ...doc.source, frame: draft.frame };
      }
      this.w = doc.grid.width;
      this.h = doc.grid.height;
      this.cells = Int16Array.from(doc.stitches.full);
      this.done = new Uint8Array(this.w * this.h);
      for (const i of doc.progress?.full || []) if (this.cells[i] >= 0) this.done[i] = 1;
      // Where the photo sits, in stitches; it moves when the canvas is resized.
      this.frame = doc.source?.frame || [0, 0, this.w, this.h];
      // Removed threads stay in this list (hidden) until the page closes, so undo can bring
      // them back with the same index. Saving sends only the threads still in the pattern.
      this.palette = doc.palette.map((t) => this.makeThread(t));
      this.order = this.palette.map((_, i) => i); // the thread list's order, saved as the palette's
      this.fabric = hexToRgb(doc.fabric?.colour ?? "#F5F1E6");
      this.counts = this.palette.map(() => 0);
      for (const v of this.cells) if (v >= 0) this.counts[v]++;
      this.strands = { full: 2, partial: 2, back: 1, knot: 2, ...(doc.strands || {}) };
      this.setLayers(Object.fromEntries(LAYER_KINDS.map((k) => [k, doc.stitches[k] || []])));
      this.colour = this.palette.length ? 0 : NO_STITCH;
      this.colourB = this.palette.length > 1 ? 1 : NO_STITCH;
      this.buildThreadList();

      this.makeOffscreen();

      const source = doc.source?.image || doc.source?.thumbnail;
      if (source) {
        this.photo = new Image();
        this.photo.onload = () => this.requestRender();
        this.photo.src = source;
      }

      this.clipAvailable = !!this.readClipboard();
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

    /** The full stitches as an image, one pixel each, drawn scaled up on screen. */
    makeOffscreen() {
      this.offscreen = document.createElement("canvas");
      this.offscreen.width = this.w;
      this.offscreen.height = this.h;
      this.offCtx = this.offscreen.getContext("2d");
      this.pixels = this.offCtx.createImageData(this.w, this.h);
      for (let i = 0; i < this.cells.length; i++) this.paintPixel(i);
      this.dirtyRect = [0, 0, this.w, this.h];
    }

    paintPixel(i) {
      const v = this.cells[i];
      let rgb = this.fabric;
      if (v >= 0) {
        const t = this.palette[v];
        rgb = this.highlight === null || v === this.highlight ? t.rgb : t.faded;
        // Stitched squares go pale grey, with a hint of their colour.
        if (this.done[i]) rgb = rgb.map((c) => Math.round(c * 0.3 + 205 * 0.7));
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
      if (v !== NO_STITCH && this.partialAt.has(i)) this.clearPartials(i);
      if (this.stroke && !this.stroke.has(i)) this.stroke.set(i, old);
      if (this.done[i]) this.setDone(i, 0); // a changed square isn't stitched any more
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

    /** Mark a full stitch as stitched (1) or not (0), remembered for undo within a stroke. */
    setDone(i, v) {
      if (this.done[i] === v) return;
      if (v && this.cells[i] < 0) return;
      if (this.doneStroke && !this.doneStroke.has(i)) this.doneStroke.set(i, this.done[i]);
      this.done[i] = v;
      this.paintPixel(i);
      const x = i % this.w;
      this.growDirty(x, (i - x) / this.w);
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
      this.settle();
      this.heldBySelection = false;
      this.stroke = new Map();
      this.doneStroke = new Map();
      this.strokeLayers = this.layers;
    }

    /** One stroke (or one fill, paste or move) is one undo step, every stitch type included.
     * `prefix` steps (threads added for a paste) go first in the same step. */
    endStroke(prefix = [], suffix = []) {
      const changes = this.stroke;
      const doneChanges = this.doneStroke;
      const layersBefore = this.strokeLayers;
      this.stroke = null;
      this.doneStroke = null;
      this.strokeLayers = null;
      const steps = [...prefix];
      // Progress goes before the stitches: undoing a stitch clears its square's progress, and
      // the progress step, undone after it, then puts back what was there.
      if (doneChanges && doneChanges.size) {
        const idx = Int32Array.from(doneChanges.keys());
        const before = Uint8Array.from(doneChanges.values());
        const after = Uint8Array.from(idx, (i) => this.done[i]);
        steps.push({ kind: "done", idx, before, after });
      }
      if (changes && changes.size) {
        const idx = Int32Array.from(changes.keys());
        const before = Int16Array.from(changes.values());
        const after = Int16Array.from(idx, (i) => this.cells[i]);
        steps.push({ kind: "cells", idx, before, after });
      }
      if (layersBefore && layersBefore !== this.layers) {
        steps.push({ kind: "layers", before: layersBefore, after: this.layers });
      }
      if (steps.length > prefix.length) steps.push(...suffix);
      if (steps.length === 1) this.pushStep(steps[0]);
      else if (steps.length) this.pushStep({ kind: "group", steps });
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
      const doneChanges = this.doneStroke;
      const layers = this.strokeLayers;
      this.stroke = null;
      this.doneStroke = null;
      this.strokeLayers = null;
      this.backDrag = null;
      this.shapeDrag = null;
      this.blendDrag = null;
      this.lassoDrag = null;
      this.stampFrom = null;
      if (changes) for (const [i, old] of changes) this.setCell(i, old);
      if (doneChanges) for (const [i, old] of doneChanges) this.setDone(i, old);
      if (layers && layers !== this.layers) this.setLayers(layers);
    }

    /** Steps are undone strictly in reverse, so a removed thread is back before its stitches. */
    applyStep(step, which) {
      if (step.kind === "group") {
        const steps = which === "before" ? [...step.steps].reverse() : step.steps;
        for (const s of steps) this.applyStep(s, which);
        return;
      }
      if (step.kind === "thread") {
        this.setRemoved(step.index, step[which]);
        return;
      }
      if (step.kind === "layers") {
        this.setLayers(step[which]);
        return;
      }
      if (step.kind === "strands") {
        this.strands = { ...step[which] };
        this.showStrands();
        return;
      }
      if (step.kind === "done") {
        const values = step[which];
        for (let k = 0; k < step.idx.length; k++) this.setDone(step.idx[k], values[k]);
        return;
      }
      if (step.kind === "order") {
        this.setOrder(step[which]);
        return;
      }
      if (step.kind === "canvas") {
        this.setCanvas(step[which]);
        return;
      }
      const values = step[which];
      for (let k = 0; k < step.idx.length; k++) this.setCell(step.idx[k], values[k]);
    }

    undo() {
      if (this.floating) {
        // Taking back a move, turn or nudge that isn't down yet is the whole undo.
        const { lifted } = this.floating;
        this.cancelFloating();
        if (lifted) return;
      }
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

    // Partial stitches, backstitch and French knots

    setLayers(layers) {
      this.keepBackSelection(layers.back);
      this.layers = layers;
      this.partialAt = new Map();
      for (const kind of PARTIAL_KINDS) {
        for (const s of layers[kind]) {
          const i = s.y * this.w + s.x;
          const list = this.partialAt.get(i);
          if (list) list.push({ kind, s });
          else this.partialAt.set(i, [{ kind, s }]);
        }
      }
      this.countsDirty = true;
      this.requestRender();
    }

    /** A new layers object with some lists changed. */
    withLayers(changes) {
      return { ...this.layers, ...changes };
    }

    clearPartials(i) {
      const gone = new Set(this.partialAt.get(i).map((p) => p.s));
      const changes = {};
      for (const kind of PARTIAL_KINDS) {
        if (this.layers[kind].some((s) => gone.has(s))) {
          changes[kind] = this.layers[kind].filter((s) => !gone.has(s));
        }
      }
      this.setLayers(this.withLayers(changes));
    }

    strandsField(kind) {
      return this.strandsOverride ? { strands: this.strandsOverride } : {};
    }

    /** Place a partial stitch, clearing whatever shares its corners and the full stitch. */
    placePartial(kind, x, y, stitch) {
      this.addPartial(kind, { x, y, ...stitch, ...this.strandsField(kind) });
    }

    addPartial(kind, s) {
      const { x, y } = s;
      if (x < 0 || y < 0 || x >= this.w || y >= this.h || !this.usable(s.t)) return;
      const i = y * this.w + x;
      const mine = new Set(cornersOf(kind, s));
      const existing = this.partialAt.get(i) || [];
      if (
        existing.some(
          (p) =>
            p.kind === kind &&
            p.s.t === s.t &&
            p.s.dir === s.dir &&
            p.s.corner === s.corner,
        )
      ) {
        return; // already there
      }
      const gone = new Set(
        existing.filter((p) => cornersOf(p.kind, p.s).some((c) => mine.has(c))).map((p) => p.s),
      );
      const changes = {};
      for (const k of PARTIAL_KINDS) {
        const list = gone.size ? this.layers[k].filter((q) => !gone.has(q)) : this.layers[k];
        changes[k] = k === kind ? [...list, s] : list;
      }
      if (this.cells[i] !== NO_STITCH) this.setCell(i, NO_STITCH);
      this.setLayers(this.withLayers(changes));
    }

    /** Everything inside the square (x0, y0)-(x1, y1), in stitches: partials in its cells,
     * knots on or in it, backstitch segments crossing it. Returns true if anything went. */
    eraseLayersIn(x0, y0, x1, y1) {
      const changes = {};
      for (const kind of PARTIAL_KINDS) {
        const kept = this.layers[kind].filter((s) => s.x < x0 || s.x >= x1 || s.y < y0 || s.y >= y1);
        if (kept.length !== this.layers[kind].length) changes[kind] = kept;
      }
      const knots = this.layers.knot.filter((k) => k.x < x0 || k.x > x1 || k.y < y0 || k.y > y1);
      if (knots.length !== this.layers.knot.length) changes.knot = knots;
      let backChanged = false;
      const back = [];
      for (const line of this.layers.back) {
        let run = [line.points[0]];
        let cut = false;
        for (let k = 1; k < line.points.length; k++) {
          const [ax, ay] = line.points[k - 1];
          const [bx, by] = line.points[k];
          if (segmentCrossesRect(ax, ay, bx, by, x0, y0, x1, y1)) {
            cut = true;
            if (run.length > 1) back.push({ ...line, points: run });
            run = [line.points[k]];
          } else {
            run.push(line.points[k]);
          }
        }
        if (!cut) back.push(line);
        else {
          backChanged = true;
          if (run.length > 1) back.push({ ...line, points: run });
        }
      }
      if (backChanged) changes.back = back;
      if (!Object.keys(changes).length) return false;
      this.setLayers(this.withLayers(changes));
      return true;
    }

    /** Add a knot, or take away the one there; with mirroring, at every mirror point too. */
    toggleKnot(p) {
      if (p.x < 0 || p.y < 0 || p.x > this.w || p.y > this.h) return;
      const points = [];
      for (const [fx, fy] of this.flips()) {
        const m = this.mirrored("knot", { x: p.x, y: p.y }, fx, fy);
        if (!points.some((q) => q.x === m.x && q.y === m.y)) points.push(m);
      }
      const at = (k) => points.some((q) => k.x === q.x && k.y === q.y);
      const removing = this.layers.knot.some((k) => k.x === p.x && k.y === p.y);
      this.beginStroke();
      if (removing) {
        this.setLayers(this.withLayers({ knot: this.layers.knot.filter((k) => !at(k)) }));
      } else if (this.usable(this.colour)) {
        const knots = points
          .filter((q) => !this.layers.knot.some((k) => k.x === q.x && k.y === q.y))
          .map((q) => ({ x: q.x, y: q.y, t: this.colour, wraps: this.wraps, ...this.strandsField("knot") }));
        this.setLayers(this.withLayers({ knot: [...this.layers.knot, ...knots] }));
      }
      this.endStroke();
    }

    /** Backstitch: each click adds a point; clicking the last point again, a right-click
     * or Enter ends. Backspace takes the last point back, and Esc drops the line. */
    backstitchClick(p) {
      if (p.x < 0 || p.y < 0 || p.x > this.w || p.y > this.h) return;
      const line = this.line;
      if (!line) {
        if (!this.usable(this.colour)) return;
        this.line = { t: this.colour, points: [[p.x, p.y]] };
        this.say("Click or tap the next point. To finish, right-click, press Enter or choose Finish line. Backspace takes back a point; Esc cancels.");
      } else {
        const [lx, ly] = line.points[line.points.length - 1];
        if (lx === p.x && ly === p.y) this.finishLine();
        else line.points.push([p.x, p.y]);
      }
      this.updateFinishButton();
      this.requestRender();
    }

    /** The Finish line button, for touch screens with no Enter key or reliable double-tap. */
    updateFinishButton() {
      const b = this.root.querySelector("[data-control=finish-line]");
      if (b) b.disabled = !this.line;
    }

    finishLine() {
      const line = this.line;
      this.line = null;
      this.updateFinishButton();
      this.say("");
      if (line && line.points.length > 1) {
        this.beginStroke();
        const back = { t: line.t, points: line.points, ...this.strandsField("back") };
        const lines = this.flips().map(([fx, fy]) => this.mirrored("back", back, fx, fy));
        this.setLayers(this.withLayers({ back: [...this.layers.back, ...lines] }));
        this.endStroke();
      }
      this.requestRender();
    }

    /** Drop the line being drawn, stitching none of it. */
    cancelLine() {
      this.line = null;
      this.updateFinishButton();
      this.say("Line cancelled.");
      this.requestRender();
    }

    /** Take back the last point of the line being drawn; with its only point, the line goes. */
    removeLinePoint() {
      if (this.line.points.length < 2) {
        this.cancelLine();
        return;
      }
      this.line.points.pop();
      this.requestRender();
    }

    // Editing backstitch

    get editingBack() {
      return this.tool === "back" && this.backMode === "edit";
    }

    setBackMode(mode) {
      if (this.line) this.finishLine();
      this.backMode = mode;
      this.selectBack(null);
      this.say(mode === "edit" && !this.layers.back.length ? "There are no backstitches to edit yet." : "");
    }

    selectBack(line, point = null) {
      this.backSel = line;
      this.backPoint = point;
      this.updateControls();
      this.updateCursor();
      this.requestRender();
    }

    /** Lines are replaced, never changed, so follow the selected one to its replacement
     * (an edit, an undo, a thread swapped), or let go of it if it's gone. */
    keepBackSelection(back) {
      if (!this.backSel || back.includes(this.backSel)) return;
      const old = this.layers.back;
      const next = back.length === old.length ? back[old.indexOf(this.backSel)] : null;
      if (next?.points.length !== this.backSel.points.length) this.backPoint = null;
      this.backSel = next || null;
    }

    /** What the Edit mode finds at a place: a point, the handle that bends a segment, or a line. The
     * selected line comes first, then the nearest. `reach` is in stitches. */
    backAt(gx, gy, reach) {
      const nearestPoint = (line) => {
        let best = null;
        let from = reach;
        line.points.forEach(([x, y], k) => {
          const d = Math.hypot(gx - x, gy - y);
          if (d < from) [best, from] = [k, d];
        });
        return best;
      };
      const distance = (line) => {
        let d = Infinity;
        for (let k = 1; k < line.points.length; k++) {
          d = Math.min(d, segmentDistance(gx, gy, ...line.points[k - 1], ...line.points[k]));
        }
        return d;
      };
      const sel = this.backSel;
      if (sel) {
        const k = nearestPoint(sel);
        if (k !== null) return { kind: "point", line: sel, k };
        for (const [x, y, after] of this.bendHandles()) {
          if (Math.hypot(gx - x, gy - y) < reach) return { kind: "bend", line: sel, k: after };
        }
        if (distance(sel) < reach) return { kind: "line", line: sel };
      }
      let line = null;
      let from = reach;
      for (const b of this.layers.back) {
        const d = distance(b);
        // Of two as near, the later one: it is drawn on top.
        if (d <= from) [line, from] = [b, d];
      }
      if (!line) return null;
      const k = nearestPoint(line);
      return k === null ? { kind: "line", line } : { kind: "point", line, k };
    }

    /** The middle of each segment of the selected line, where there's room for a handle: [x, y, segment]. */
    bendHandles() {
      const out = [];
      const { points } = this.backSel;
      for (let k = 1; k < points.length; k++) {
        const [ax, ay] = points[k - 1];
        const [bx, by] = points[k];
        if (Math.hypot(bx - ax, by - ay) * this.cellCss() >= 44) out.push([(ax + bx) / 2, (ay + by) / 2, k]);
      }
      return out;
    }

    /** Where the pointer is, in stitches, not snapped. */
    pointerAt() {
      const p = this.pointerFraction;
      return [p.x + p.fx, p.y + p.fy];
    }

    backReach(touch) {
      return (touch ? 20 : 9) / this.cellCss();
    }

    /** Press on a line: select it, and take hold of the point, segment or line there. */
    startBackEdit(e) {
      const [gx, gy] = this.pointerAt();
      const hit = this.backAt(gx, gy, this.backReach(e?.pointerType === "touch"));
      if (!hit) {
        this.selectBack(null);
        this.say("");
        return false;
      }
      // The first press selects the whole line, so Delete takes the line and not a point of it.
      const known = hit.line === this.backSel;
      this.selectBack(hit.line, known && hit.kind === "point" ? hit.k : null);
      if (!known) this.describeBack();
      this.backDrag = { ...hit, gx, gy, layers: this.layers };
      this.beginStroke();
      this.updateCursor();
      return true;
    }

    describeBack() {
      const n = this.backSel.points.length - 1;
      const t = this.palette[this.backSel.t];
      this.say(`Selected a line in DMC ${t.dmc}, ${n} ${n === 1 ? "segment" : "segments"}.`);
    }

    moveBackEdit() {
      const d = this.backDrag;
      const [gx, gy] = this.pointerAt();
      const { points } = d.line;
      let dx = snapHalf(gx - d.gx);
      let dy = snapHalf(gy - d.gy);
      const put = ([x, y]) => [clamp(snapHalf(x + dx), 0, this.w), clamp(snapHalf(y + dy), 0, this.h)];
      let moved = points;
      if (dx || dy) {
        if (d.kind === "point") moved = withPointAt(points, d.k, put(points[d.k]));
        else if (d.kind === "bend") {
          const [a, b] = [points[d.k - 1], points[d.k]];
          moved = [...points.slice(0, d.k), put([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]), ...points.slice(d.k)];
        } else {
          // The whole line stops at the edge rather than being squashed against it.
          const xs = points.map((p) => p[0]);
          const ys = points.map((p) => p[1]);
          dx = clamp(dx, -Math.min(...xs), this.w - Math.max(...xs));
          dy = clamp(dy, -Math.min(...ys), this.h - Math.max(...ys));
          if (dx || dy) moved = points.map(([x, y]) => [x + dx, y + dy]);
        }
      }
      if (moved.length === points.length && moved.every((p, i) => samePoint(p, points[i]))) {
        // Back where it started: nothing to undo.
        if (this.layers !== d.layers) this.setLayers(d.layers);
        this.backSel = d.line;
        if (d.kind === "bend") this.backPoint = null;
        return;
      }
      const now = this.backSel.points;
      if (now.length === moved.length && now.every((p, i) => samePoint(p, moved[i]))) return;
      this.replaceBack({ ...d.line, points: moved });
      if (d.kind === "bend") this.backPoint = d.k;
    }

    commitBackEdit() {
      this.backDrag = null;
      this.tidyBack();
      this.endStroke();
      this.updateControls();
      this.updateCursor();
      this.requestRender();
    }

    /** A point dropped on the one next to it joins it; a line with no length left goes back as it was. */
    tidyBack() {
      const line = this.backSel;
      if (!line || this.layers === this.strokeLayers) return;
      const points = line.points.filter((p, i) => !i || !samePoint(p, line.points[i - 1]));
      if (points.length === line.points.length) return;
      this.backPoint = null;
      if (points.length > 1) this.replaceBack({ ...line, points });
      else this.setLayers(this.strokeLayers);
    }

    /** Put another line in the selected one's place; null takes it away. */
    replaceBack(line) {
      const old = this.backSel;
      const back = line
        ? this.layers.back.map((b) => (b === old ? line : b))
        : this.layers.back.filter((b) => b !== old);
      this.setLayers(this.withLayers({ back }));
    }

    /** One change to the selected line, as one undo step. */
    changeBack(line) {
      if (!this.backSel || this.backDrag) return;
      this.beginStroke();
      this.replaceBack(line);
      this.tidyBack();
      this.endStroke();
      this.updateCursor();
    }

    deleteBackLine() {
      if (!this.backSel || this.backDrag) return;
      this.changeBack(null);
      this.say("Line deleted.");
    }

    deleteBackPoint() {
      if (!this.backSel || this.backPoint === null || this.backDrag) return;
      const points = withoutPoint(this.backSel.points, this.backPoint);
      if (points.length < 2) {
        this.deleteBackLine();
        return;
      }
      this.changeBack({ ...this.backSel, points });
      this.say("Point deleted.");
    }

    /** The selected line in the thread being painted with. */
    recolourBack() {
      if (!this.backSel || !this.usable(this.colour) || this.backSel.t === this.colour) return;
      this.changeBack({ ...this.backSel, t: this.colour });
      this.say(`Line changed to DMC ${this.palette[this.colour].dmc}.`);
    }

    setBackStrands(n) {
      const { strands: _, ...line } = this.backSel;
      this.changeBack(n ? { ...line, strands: n } : line);
    }

    /** Enter on the pattern: select the line at the cursor, pick up one of its points, or put it down. */
    backEditKey() {
      const p = this.hoverPoint;
      if (this.backSel && this.backPoint !== null) {
        const points = withPointAt(this.backSel.points, this.backPoint, [p.x, p.y]);
        if (!samePoint(this.backSel.points[this.backPoint], [p.x, p.y])) {
          this.changeBack({ ...this.backSel, points });
          this.say("Point moved.");
        } else this.say("Point put down.");
        this.selectBack(this.backSel);
        return;
      }
      const hit = this.backAt(p.x, p.y, 0.4);
      if (!hit) {
        this.selectBack(null);
        this.say("No backstitch here.");
      } else if (hit.line === this.backSel && hit.kind === "point") {
        this.selectBack(hit.line, hit.k);
        this.say("Point picked up. Move and press Enter to put it down, or Delete to remove it.");
      } else {
        this.selectBack(hit.line);
        this.describeBack();
      }
    }

    /** The selected line's handles: its points, and smaller ones between them that bend it. */
    drawBackEdit() {
      const line = this.backSel;
      if (!line || !this.editingBack) return;
      const ctx = this.ctx;
      const cs = this.cellCss() * this.dpr;
      const px = (x) => this.ox * this.dpr + x * cs;
      const py = (y) => this.oy * this.dpr + y * cs;
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.beginPath();
      line.points.forEach(([x, y], k) => (k ? ctx.lineTo(px(x), py(y)) : ctx.moveTo(px(x), py(y))));
      ctx.globalAlpha = 0.35;
      ctx.strokeStyle = ACCENT;
      ctx.lineWidth = Math.max(2, cs * 0.14) + 8 * this.dpr;
      ctx.stroke();
      ctx.globalAlpha = 1;
      const dot = (x, y, r, fill) => {
        ctx.beginPath();
        ctx.arc(px(x), py(y), r * this.dpr, 0, Math.PI * 2);
        ctx.fillStyle = fill;
        ctx.fill();
        ctx.strokeStyle = ACCENT;
        ctx.lineWidth = 2 * this.dpr;
        ctx.stroke();
      };
      if (!this.backDrag) for (const [x, y] of this.bendHandles()) dot(x, y, 3, "#fffaf3");
      line.points.forEach(([x, y]) => dot(x, y, 5, "#fffaf3"));
      if (this.backPoint !== null) dot(...line.points[this.backPoint], 6.5, ACCENT);
      ctx.restore();
    }

    /** Stitch counts for every thread, other stitch types included. */
    countOthers() {
      const counts = new Array(this.palette.length).fill(0);
      for (const kind of PARTIAL_KINDS) for (const s of this.layers[kind]) counts[s.t]++;
      for (const k of this.layers.knot) counts[k.t]++;
      for (const b of this.layers.back) counts[b.t] += b.points.length - 1;
      this.otherCounts = counts;
    }

    layersUsing(t) {
      return LAYER_KINDS.some((kind) => this.layers[kind].some((s) => s.t === t));
    }

    setStrands(kind, n) {
      const before = { ...this.strands };
      this.strands = { ...this.strands, [kind]: n };
      this.pushStep({ kind: "strands", before, after: { ...this.strands } });
    }

    showStrands() {
      for (const kind of ["full", "partial", "back", "knot"]) {
        const el = this.root.querySelector(`[data-strands=${kind}]`);
        if (el) el.value = String(this.strands[kind]);
      }
      const override = this.root.querySelector("[data-control=strands-override]");
      if (override) {
        const kind = { half: "partial", quarter: "partial", three: "partial", back: "back", knot: "knot" }[this.tool];
        if (kind) override.options[0].textContent = `Pattern default (${this.strands[kind]})`;
      }
    }

    /** Partials, backstitch and knots on the canvas, in that order, over the full stitches. */
    drawLayers(x0, y0, x1, y1, gx, gy, L = this.layers, dx = 0, dy = 0, hexOf = null) {
      const cs = this.cellCss() * this.dpr;
      const ctx = this.ctx;
      const colour = (t) => {
        if (hexOf) return hexOf(t);
        const th = this.palette[t];
        if (!th) return "#000";
        if (this.highlight !== null && t !== this.highlight) return `rgb(${th.faded.join(",")})`;
        return th.hex;
      };
      const px = (x) => this.ox * this.dpr + (x + dx) * cs;
      const py = (y) => this.oy * this.dpr + (y + dy) * cs;
      const stroke = (width, t, path) => {
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        ctx.beginPath();
        path();
        ctx.strokeStyle = "rgba(0, 0, 0, 0.55)";
        ctx.lineWidth = width + Math.max(1.5, this.dpr * 1.5);
        ctx.stroke();
        ctx.strokeStyle = colour(t);
        ctx.lineWidth = width;
        ctx.stroke();
      };
      const corner = { tl: [0, 0], tr: [1, 0], bl: [0, 1], br: [1, 1] };
      const pw = Math.max(1.5 * this.dpr, cs * 0.2);
      const inView = (s) =>
        s.x + dx >= x0 - 1 && s.x + dx <= x1 && s.y + dy >= y0 - 1 && s.y + dy <= y1;
      for (const s of L.half) {
        if (!inView(s)) continue;
        stroke(pw, s.t, () => {
          if (s.dir === "/") {
            ctx.moveTo(px(s.x), py(s.y + 1));
            ctx.lineTo(px(s.x + 1), py(s.y));
          } else {
            ctx.moveTo(px(s.x), py(s.y));
            ctx.lineTo(px(s.x + 1), py(s.y + 1));
          }
        });
      }
      for (const s of L.quarter) {
        if (!inView(s)) continue;
        const [cx, cy] = corner[s.corner];
        stroke(pw, s.t, () => {
          ctx.moveTo(px(s.x + cx), py(s.y + cy));
          ctx.lineTo(px(s.x + 0.5), py(s.y + 0.5));
        });
      }
      for (const s of L.threeQuarter) {
        if (!inView(s)) continue;
        const [cx, cy] = corner[s.corner];
        stroke(pw, s.t, () => {
          if (s.dir === "/") {
            ctx.moveTo(px(s.x), py(s.y + 1));
            ctx.lineTo(px(s.x + 1), py(s.y));
          } else {
            ctx.moveTo(px(s.x), py(s.y));
            ctx.lineTo(px(s.x + 1), py(s.y + 1));
          }
          ctx.moveTo(px(s.x + cx), py(s.y + cy));
          ctx.lineTo(px(s.x + 0.5), py(s.y + 0.5));
        });
      }
      const bw = Math.max(2 * this.dpr, cs * 0.14);
      const lines = this.line && !hexOf ? [...L.back, this.line] : L.back;
      for (const b of lines) {
        stroke(bw, b.t, () => {
          b.points.forEach(([x, y], k) => (k ? ctx.lineTo(px(x), py(y)) : ctx.moveTo(px(x), py(y))));
          if (b === this.line && this.hover && this.hoverPoint) {
            ctx.lineTo(px(this.hoverPoint.x), py(this.hoverPoint.y));
          }
        });
      }
      const r = Math.max(2.5 * this.dpr, cs * 0.28);
      for (const k of L.knot) {
        const kx = k.x + dx;
        const ky = k.y + dy;
        if (kx < x0 - 1 || kx > x1 + 1 || ky < y0 - 1 || ky > y1 + 1) continue;
        ctx.beginPath();
        ctx.arc(px(k.x), py(k.y), r, 0, Math.PI * 2);
        ctx.fillStyle = colour(k.t);
        ctx.fill();
        ctx.strokeStyle = "rgba(0, 0, 0, 0.7)";
        ctx.lineWidth = Math.max(1, this.dpr);
        ctx.stroke();
      }
      // Where the next backstitch point or knot would go.
      if (!hexOf && (this.tool === "back" || this.tool === "knot") && !this.editingBack && this.hoverPoint && !this.gesture) {
        ctx.beginPath();
        ctx.arc(px(this.hoverPoint.x), py(this.hoverPoint.y), Math.max(3 * this.dpr, cs * 0.12), 0, Math.PI * 2);
        ctx.strokeStyle = ACCENT;
        ctx.lineWidth = Math.max(2, 2 * this.dpr);
        ctx.stroke();
      }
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
      pick.title = `${t.dmc} ${t.name}`;
      pick.addEventListener("click", () => {
        if (row.dataset.longPressed) {
          delete row.dataset.longPressed;
          return;
        }
        this.setColour(i);
        if (this.threadsSheet()) this.setThreadsOpen(false, false);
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

    /** Add a thread from the inventory, or bring back one removed earlier. One undo step. */
    addThread(shade) {
      const existing = this.palette.findIndex((t) => t.dmc === shade.dmc);
      if (existing >= 0 && !this.palette[existing].removed) {
        this.setColour(existing);
        return;
      }
      const added = this.ensureThread(shade);
      if (!added) return;
      this.pushStep(added.step);
      this.setColour(added.index);
    }

    /** The thread's index, adding it if need be. Returns {index, step} (step null if it was
     * already in), or null when the pattern is at its thread limit. Pushes no undo step. */
    ensureThread(shade) {
      const existing = this.palette.findIndex((t) => t.dmc === shade.dmc);
      if (existing >= 0 && !this.palette[existing].removed) return { index: existing, step: null };
      if (this.activeThreads() >= this.data.maxThreads) return null;
      let i = existing;
      if (i < 0) {
        // Symbols of removed threads stay taken, so undo can never cause a clash.
        const taken = new Set(this.palette.map((t) => t.symbol));
        const symbol = this.data.symbols.find((s) => !taken.has(s));
        if (!symbol) return null;
        this.palette.push(this.makeThread({ ...shade, symbol }));
        this.counts.push(0);
        i = this.palette.length - 1;
        this.order.push(i);
        this.palette[i].removed = true;
        this.addRow(i);
      }
      this.setRemoved(i, false);
      return { index: i, step: { kind: "thread", index: i, before: true, after: false } };
    }

    removeThread(i) {
      if (this.counts[i] !== 0 || this.otherCounts[i] || this.palette[i].removed) return;
      this.setRemoved(i, true);
      this.pushStep({ kind: "thread", index: i, before: false, after: true });
    }

    /** Every stitch of one thread becomes another: one undo step. */
    replaceAll(from, to) {
      if (from === to || !this.usable(from) || !this.usable(to)) return;
      this.beginStroke();
      for (let i = 0; i < this.cells.length; i++) if (this.cells[i] === from) this.setCell(i, to);
      if (this.layersUsing(from)) {
        const swap = (list) => list.map((s) => (s.t === from ? { ...s, t: to } : s));
        this.setLayers(Object.fromEntries(LAYER_KINDS.map((k) => [k, swap(this.layers[k])])));
      }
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
      remove.disabled = n > 0 || this.otherCounts[i] > 0;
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

    /** Remember where the pointer is in grid units: the nearest half-step point (for
     * backstitch and knots) and the position inside its cell (for partials). Returns true if
     * the snapped point moved. */
    trackPoint(clientX, clientY) {
      const rect = this.canvas.getBoundingClientRect();
      const size = this.cellCss();
      const gx = (clientX - rect.left - this.ox) / size;
      const gy = (clientY - rect.top - this.oy) / size;
      const cx = Math.floor(gx);
      const cy = Math.floor(gy);
      this.pointerFraction = { x: cx, y: cy, fx: gx - cx, fy: gy - cy };
      const p = { x: clamp(snapHalf(gx), 0, this.w), y: clamp(snapHalf(gy), 0, this.h) };
      const moved = !this.hoverPoint || this.hoverPoint.x !== p.x || this.hoverPoint.y !== p.y;
      this.hoverPoint = p;
      return moved && (this.tool === "back" || this.tool === "knot");
    }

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

    // Mirror painting

    mirrorApplies(tool = this.tool) {
      if (tool === "back" && this.backMode === "edit") return false; // one line at a time
      return ["paint", "erase", "shape", "half", "quarter", "three", "back", "knot"].includes(tool);
    }

    /** The mirror copies to make right now, the original first. */
    flips() {
      return mirrorFlips(this.mirrorApplies() ? this.mirror : "off");
    }

    /** A stitch (or a square {x, y}) mirrored across the middle of the whole grid. */
    mirrored(kind, s, fx, fy) {
      let out = s;
      if (fx) out = flipStitch(kind, out, true, this.w, this.h);
      if (fy) out = flipStitch(kind, out, false, this.w, this.h);
      return out;
    }

    setMirror(mode) {
      this.mirror = mode;
      this.updateControls();
      this.requestRender();
    }

    dab(c) {
      if (this.tool === "half" || this.tool === "quarter" || this.tool === "three") {
        this.dabPartial(c);
        return;
      }
      if (this.tool === "done") {
        this.dabDone(c);
        return;
      }
      if (this.tool === "stamp") {
        this.dabStamp(c);
        return;
      }
      const value = this.tool === "erase" ? NO_STITCH : this.colour;
      if (this.tool === "paint" && value === NO_STITCH) return;
      const start = Math.floor((this.brush - 1) / 2);
      for (const [fx, fy] of this.flips()) {
        // The brush's top left square, mirrored, is the mirrored brush's bottom right.
        const m = this.mirrored("full", { x: c.x, y: c.y }, fx, fy);
        const x0 = fx ? m.x - (this.brush - 1 - start) : m.x - start;
        const y0 = fy ? m.y - (this.brush - 1 - start) : m.y - start;
        for (const i of brushCells(x0 + start, y0 + start, this.brush, this.w, this.h)) {
          if (this.lockAllows(i)) this.setCell(i, value);
        }
        // Erasing one colour only leaves the other kinds of stitch alone.
        if (this.tool === "erase" && this.lock !== "first") {
          if (this.selection) this.eraseSelectedLayersIn(x0, y0);
          else this.eraseLayersIn(x0, y0, x0 + this.brush, y0 + this.brush);
        }
      }
    }

    /** Erase the other kinds of stitch under the brush, in its selected squares only. */
    eraseSelectedLayersIn(x0, y0) {
      const n = this.brush;
      const open = (x, y) =>
        x >= x0 && y >= y0 && x < x0 + n && y < y0 + n && (!this.inGrid({ x, y }) || this.isSelected({ x, y }));
      for (let y = y0; y < y0 + n; y++) {
        for (let x = x0; x < x0 + n; x++) {
          if (!this.isSelected({ x, y })) continue;
          this.eraseLayersIn(x, y, x + 1, y + 1);
          // With each neighbour too, for backstitch along the side they share.
          if (open(x + 1, y)) this.eraseLayersIn(x, y, x + 2, y + 1);
          if (open(x, y + 1)) this.eraseLayersIn(x, y, x + 1, y + 2);
          if (open(x - 1, y)) this.eraseLayersIn(x - 1, y, x + 1, y + 1);
          if (open(x, y - 1)) this.eraseLayersIn(x, y - 1, x + 1, y + 1);
        }
      }
    }

    // Paint over: what the painting tools may change

    /** Whether the selection and Paint over let a tool change square `i`. "Empty squares"
     * doesn't hold Erase back, which would then do nothing at all. */
    lockAllows(i) {
      if (this.selection && !this.selection[i]) {
        this.heldBySelection = true;
        return false;
      }
      if (this.lock === "any") return true;
      const empty = this.cells[i] === NO_STITCH && !this.partialAt.has(i);
      if (this.lock === "empty") return this.tool === "erase" || empty;
      if (this.lockKey === null) return true;
      return this.lockKey === NO_STITCH ? empty : this.cells[i] === this.lockKey;
    }

    /** Remember what the square a stroke starts on holds, for "Start colour". */
    setLockKey(c) {
      this.lockKey = this.inGrid(c) ? this.cells[c.y * this.w + c.x] : NO_STITCH;
    }

    setLock(mode) {
      this.lock = mode;
      this.updateControls();
    }

    selectionNote() {
      this.say("Nothing changed: that's outside the selection. Press Esc, or click the pattern with Select, to deselect.");
    }

    /** Say why a stroke did nothing, when the selection or Paint over is the likely reason.
     * Returns whether it said so. */
    lockNote() {
      if (this.heldBySelection) {
        this.selectionNote();
        return true;
      }
      if (this.lock === "any" || !["paint", "erase", "shape", "stamp"].includes(this.tool)) return false;
      const names = { empty: "Empty squares", first: "Start colour" };
      this.say(`Nothing changed: Paint over is set to “${names[this.lock]}”.`);
      return true;
    }

    // Stamp: paint a copy of another part of the pattern

    setStampSource(c) {
      if (!this.inGrid(c)) return;
      this.stamp = { x: c.x, y: c.y, dx: null, dy: null };
      this.stampArmed = false;
      this.say("Source set. Now paint where the copy should go.");
      this.updateControls();
      this.requestRender();
    }

    armStamp() {
      this.stampArmed = !this.stampArmed;
      this.say(this.stampArmed ? "Click or tap the square to copy from." : "");
      this.updateControls();
    }

    /** Begin a stamp stroke at `c`; the first one after a new source fixes how far away the
     * copy is taken from, and later strokes keep to it. */
    startStamp(c) {
      if (this.stampArmed || !this.stamp) {
        this.setStampSource(c);
        return false;
      }
      const s = this.stamp;
      if (s.dx === null) {
        s.dx = s.x - c.x;
        s.dy = s.y - c.y;
      }
      // Copy from the pattern as it is now, so a stroke never copies its own copies.
      this.stampFrom = { cells: Int16Array.from(this.cells), partials: this.partialAt, seen: new Set() };
      this.beginStroke();
      this.lastCell = c;
      this.setLockKey(c);
      this.dab(c);
      return true;
    }

    /** Full and part stitches are copied; empty source squares leave the pattern alone. */
    dabStamp(c) {
      const { dx, dy } = this.stamp;
      const from = this.stampFrom;
      for (const i of brushCells(c.x, c.y, this.brush, this.w, this.h)) {
        if (from.seen.has(i)) continue;
        from.seen.add(i);
        const x = i % this.w;
        const y = (i - x) / this.w;
        const sx = x + dx;
        const sy = y + dy;
        if (sx < 0 || sy < 0 || sx >= this.w || sy >= this.h) continue;
        const j = sy * this.w + sx;
        const v = from.cells[j];
        const parts = from.partials.get(j);
        if ((v === NO_STITCH && !parts) || !this.lockAllows(i)) continue;
        if (v !== NO_STITCH) {
          this.setCell(i, v);
        } else {
          if (this.partialAt.has(i)) this.clearPartials(i);
          for (const p of parts) this.addPartial(p.kind, { ...p.s, x, y });
        }
      }
    }

    /** Where the stamp copies from: the source square, or once a stroke has fixed the
     * distance, the squares the brush would copy right now. */
    drawStamp(gx, gy) {
      const s = this.stamp;
      if (this.tool !== "stamp" || !s || this.comparing) return;
      let x = s.x;
      let y = s.y;
      let size = 1;
      if (s.dx !== null && this.hover && !this.gesture) {
        const start = Math.floor((this.brush - 1) / 2);
        x = this.hover.x + s.dx - start;
        y = this.hover.y + s.dy - start;
        size = this.brush;
      }
      const left = gx(x);
      const top = gy(y);
      const right = gx(x + size);
      const bottom = gy(y + size);
      this.dashedPath((ctx) => {
        ctx.rect(left, top, right - left, bottom - top);
        // A cross through the middle marks it as the source, not the brush.
        const mx = (left + right) / 2;
        const my = (top + bottom) / 2;
        const arm = Math.min(right - left, 14 * this.dpr) / 2;
        ctx.moveTo(mx - arm, my);
        ctx.lineTo(mx + arm, my);
        ctx.moveTo(mx, my - arm);
        ctx.lineTo(mx, my + arm);
      });
    }

    // Gradient: a dithered blend between two threads

    blendReady() {
      if (this.usable(this.colour) && this.usable(this.colourB) && this.colour !== this.colourB) return true;
      this.say("A gradient needs two threads: pick the one to start from, then the one to end on.");
      return false;
    }

    swapBlend() {
      if (!this.usable(this.colourB)) return;
      [this.colour, this.colourB] = [this.colourB, this.colour];
      if (this.floating?.text) this.startText();
      this.updateControls();
      this.requestRender();
    }

    blendEnd() {
      const d = this.blendDrag;
      return d.constrain ? constrainEnd("line", d.sx, d.sy, d.ex, d.ey) : [d.ex, d.ey];
    }

    moveBlend(c, constrain) {
      const d = this.blendDrag;
      if (d.ex === c.x && d.ey === c.y && d.constrain === constrain) return;
      d.ex = c.x;
      d.ey = c.y;
      d.constrain = constrain;
      this.requestRender();
    }

    /** Fill the selection, or with none the area of one colour the drag began on, with a
     * blend from the previous thread (at the start of the drag) to the current one (at its
     * end). Squares with part stitches are left alone, as with Fill. */
    commitBlend() {
      const d = this.blendDrag;
      if (!d) return;
      const [ex, ey] = this.blendEnd();
      this.blendDrag = null;
      this.requestRender();
      if (!this.blendReady()) return;
      if (ex === d.sx && ey === d.sy) {
        this.say("Drag from where the first thread should be to where the second takes over.");
        return;
      }
      const start = d.sy * this.w + d.sx;
      let region = [];
      if (this.selection) {
        for (let i = 0; i < this.selection.length; i++) {
          if (this.selection[i] && !this.partialAt.has(i)) region.push(i);
        }
      } else if (!this.partialAt.has(start)) {
        const walls = Int16Array.from(this.cells);
        for (const j of this.partialAt.keys()) walls[j] = -3;
        region = floodRegion(walls, this.w, this.h, start);
      }
      this.beginStroke();
      for (const i of region) {
        const x = i % this.w;
        const y = (i - x) / this.w;
        this.setCell(i, blendPicksSecond(x, y, d.sx, d.sy, ex, ey) ? this.colour : this.colourB);
      }
      this.endStroke();
      const a = this.palette[this.colourB];
      const b = this.palette[this.colour];
      this.say(`Blended DMC ${a.dmc} into DMC ${b.dmc} over ${region.length.toLocaleString("en-GB")} squares.`);
    }

    /** The gradient being dragged out: a line with each end in its thread's colour. */
    drawBlend(gx, gy) {
      const d = this.blendDrag;
      if (!d || !this.usable(this.colour) || !this.usable(this.colourB)) return;
      const [ex, ey] = this.blendEnd();
      const ctx = this.ctx;
      const ax = gx(d.sx + 0.5);
      const ay = gy(d.sy + 0.5);
      const bx = gx(ex + 0.5);
      const by = gy(ey + 0.5);
      this.dashedPath((c) => {
        c.moveTo(ax, ay);
        c.lineTo(bx, by);
      });
      const r = Math.max(5 * this.dpr, Math.min(this.cellCss() * this.dpr * 0.45, 10 * this.dpr));
      for (const [x, y, v] of [[ax, ay, this.colourB], [bx, by, this.colour]]) {
        ctx.beginPath();
        ctx.arc(x, y, r, 0, 2 * Math.PI);
        ctx.fillStyle = this.palette[v].hex;
        ctx.fill();
        ctx.lineWidth = Math.max(2, Math.round(2 * this.dpr));
        ctx.strokeStyle = "#FFFFFF";
        ctx.stroke();
        ctx.lineWidth = Math.max(1, Math.round(this.dpr));
        ctx.strokeStyle = "#111111";
        ctx.stroke();
      }
    }

    // Text: lettering in the current thread, placed like a paste

    /** Carry the typed text as a floating clip, at `at` (a square) or where it already was. */
    startText(at = null) {
      const old = this.floating;
      if (old && !old.text) return;
      const built = textCells(this.text, this.textSize);
      const missing = built?.missing.length
        ? `There are no stitches for ${built.missing.join(" ")}, so ${built.missing.length === 1 ? "it was" : "they were"} left out. `
        : "";
      if (!built?.cells || !this.usable(this.colour)) {
        this.floating = null;
        this.say(built?.cells ? "Choose a thread for the text first." : missing || (at ? "Type the text first." : ""));
        this.updateControls();
        this.requestRender();
        return;
      }
      const { w, h } = built;
      const t = this.palette[this.colour];
      const clip = { w, h, cells: new Int16Array(w * h).fill(OUTSIDE), threads: [{ dmc: t.dmc, name: t.name, hex: t.hex }] };
      for (let i = 0; i < built.cells.length; i++) if (built.cells[i]) clip.cells[i] = 0;
      for (const kind of LAYER_KINDS) clip[kind] = [];
      const ax = Math.floor(w / 2);
      const ay = Math.floor(h / 2);
      let x = old ? old.x : 0;
      let y = old ? old.y : 0;
      if (at) {
        x = at.x - ax;
        y = at.y - ay;
      } else if (!old) {
        // The middle of what's on screen.
        const size = this.cellCss();
        x = Math.floor((this.cssWidth / 2 - this.ox) / size) - ax;
        y = Math.floor((this.cssHeight / 2 - this.oy) / size) - ay;
      }
      this.floating = {
        clip,
        x: clamp(x, 1 - w, this.w - 1),
        y: clamp(y, 1 - h, this.h - 1),
        ax,
        ay,
        lifted: false,
        text: true,
      };
      this.say(`${missing}${w} × ${h}. Click or tap the pattern to place it.`);
      this.updateControls();
      this.requestRender();
    }

    setText(text) {
      this.text = text;
      this.startText();
    }

    setTextSize(size) {
      this.textSize = size;
      this.startText();
    }

    /** The stitched tool: the first square of a stroke decides between marking and unmarking. */
    dabDone(c) {
      for (const i of brushCells(c.x, c.y, this.brush, this.w, this.h)) {
        if (this.cells[i] < 0) continue;
        if (this.doneMarking === null) this.doneMarking = !this.done[i];
        this.setDone(i, this.doneMarking ? 1 : 0);
      }
    }

    // Shapes

    /** Where the shape being dragged ends, kept straight or square when asked. */
    shapeEnd() {
      const d = this.shapeDrag;
      if (!d.constrain) return [d.ex, d.ey];
      return constrainEnd(this.shapeKind, d.sx, d.sy, d.ex, d.ey);
    }

    /** The squares the shape covers, with the brush and mirror copies, inside the grid. */
    shapeIndices() {
      const d = this.shapeDrag;
      const [ex, ey] = this.shapeEnd();
      const out = new Set();
      const filled = this.shapeFill && this.shapeKind !== "line";
      const size = filled ? 1 : this.brush;
      for (const [x, y] of shapeCells(this.shapeKind, d.sx, d.sy, ex, ey, this.shapeFill)) {
        for (const [fx, fy] of this.flips()) {
          const m = this.mirrored("full", { x, y }, fx, fy);
          for (const i of brushCells(m.x, m.y, size, this.w, this.h)) out.add(i);
        }
      }
      return out;
    }

    moveShape(c, constrain) {
      const d = this.shapeDrag;
      if (d.ex === c.x && d.ey === c.y && d.constrain === constrain) return;
      d.ex = c.x;
      d.ey = c.y;
      d.constrain = constrain;
      this.requestRender();
    }

    commitShape() {
      const d = this.shapeDrag;
      if (!d) return;
      if (this.usable(this.colour)) {
        this.beginStroke();
        this.setLockKey({ x: d.sx, y: d.sy });
        for (const i of this.shapeIndices()) if (this.lockAllows(i)) this.setCell(i, this.colour);
        if (!this.stroke.size) this.lockNote();
        this.endStroke();
      }
      this.shapeDrag = null;
      this.requestRender();
    }

    dabPartial(c) {
      if (!this.inGrid(c) || !this.usable(this.colour)) return;
      const t = this.colour;
      // Where in the cell the pointer is picks the corner; between cells, the cell centre.
      const p = this.pointerFraction && this.pointerFraction.x === c.x && this.pointerFraction.y === c.y
        ? this.pointerFraction
        : { fx: 0.25, fy: 0.25 };
      const corner = cornerAt(p.fx, p.fy);
      let kind = "threeQuarter";
      let s = { x: c.x, y: c.y, t, dir: longLegFor(corner), corner };
      if (this.tool === "half") {
        kind = "half";
        s = { x: c.x, y: c.y, t, dir: this.halfDir };
      } else if (this.tool === "quarter") {
        kind = "quarter";
        s = { x: c.x, y: c.y, t, corner };
      }
      for (const [fx, fy] of this.flips()) {
        const { x, y, ...rest } = this.mirrored(kind, s, fx, fy);
        this.placePartial(kind, x, y, rest);
      }
    }

    /** The thread at a square: its full stitch, else its first partial stitch; else
     * NO_STITCH. */
    pickAt(c) {
      if (!this.inGrid(c)) return NO_STITCH;
      const i = c.y * this.w + c.x;
      const partial = this.partialAt.get(i);
      return this.cells[i] >= 0 ? this.cells[i] : partial ? partial[0].s.t : NO_STITCH;
    }

    startTool(c, e = null) {
      if (this.editingBack) return this.startBackEdit(e);
      if (this.tool === "back") {
        this.backstitchClick(this.hoverPoint || { x: c.x, y: c.y });
        return false;
      }
      if (this.tool === "knot") {
        this.toggleKnot(this.hoverPoint || { x: c.x, y: c.y });
        return false;
      }
      if (this.tool === "hand") return false;
      if (this.tool === "text") {
        this.startText(this.clampCell(c));
        return false;
      }
      if (!this.inGrid(c) && this.tool !== "paint" && this.tool !== "erase") return false;
      const i = c.y * this.w + c.x;
      if (this.tool === "stamp") return this.startStamp(c);
      if (this.tool === "blend") {
        if (!this.blendReady()) return false;
        this.blendDrag = { sx: c.x, sy: c.y, ex: c.x, ey: c.y, constrain: !!e?.shiftKey };
        this.requestRender();
        return true;
      }
      if (this.tool === "picker") {
        const partial = this.partialAt.get(i);
        const picked = this.pickAt(c);
        if (picked >= 0) {
          this.setColour(picked);
          this.setTool(partial && this.cells[i] < 0 ? { half: "half", quarter: "quarter", threeQuarter: "three" }[partial[0].kind] : "paint");
        }
        return false;
      }
      if (this.tool === "shape") {
        if (!this.inGrid(c) || !this.usable(this.colour)) return false;
        this.shapeDrag = { sx: c.x, sy: c.y, ex: c.x, ey: c.y, constrain: !!e?.shiftKey };
        this.requestRender();
        return true;
      }
      if (this.tool === "fill") {
        if (this.colour === NO_STITCH || this.cells[i] === this.colour || this.partialAt.has(i)) return false;
        // With a selection, the fill stays inside it; a click outside it fills nothing.
        const sel = this.selection;
        if (sel && !sel[i]) {
          this.selectionNote();
          return false;
        }
        // Cells with partial stitches are walls, so a fill never wipes them out.
        const walls = Int16Array.from(this.cells);
        for (const j of this.partialAt.keys()) walls[j] = -3;
        if (sel) for (let j = 0; j < sel.length; j++) if (!sel[j]) walls[j] = -3;
        this.beginStroke();
        for (const j of floodRegion(walls, this.w, this.h, i)) this.setCell(j, this.colour);
        this.endStroke();
        return false;
      }
      this.beginStroke();
      this.lastCell = c;
      this.doneMarking = null;
      this.setLockKey(c);
      if (e?.shiftKey && this.strokeEnd && (this.tool === "paint" || this.tool === "erase")) {
        // A straight line from where the last stroke ended.
        this.lastCell = this.strokeEnd;
        this.continueStroke(c);
      }
      this.dab(c);
      return true;
    }

    /** The end of a stroke by hand, remembered so Shift and click can draw on from it. */
    finishStroke() {
      if (this.tool === "paint" || this.tool === "erase") this.strokeEnd = this.lastCell;
      this.stampFrom = null;
      this.endStroke();
    }

    continueStroke(c) {
      const last = this.lastCell;
      if (last.x === c.x && last.y === c.y) return;
      // Follow the line between pointer samples; skip the first point, already painted.
      const points = lineCells(last.x, last.y, c.x, c.y);
      for (let k = 1; k < points.length; k++) this.dab({ x: points[k][0], y: points[k][1] });
      this.lastCell = c;
    }

    /** Select, Lasso and Wand all make selections, and all move, copy and turn them. */
    selecting(tool = this.tool) {
      return tool === "select" || tool === "lasso" || tool === "wand";
    }

    setTool(tool) {
      if (tool !== "back" && this.line) this.finishLine();
      if (tool !== "back") {
        if (this.backDrag) this.cancelStroke();
        this.backSel = null;
        this.backPoint = null;
      }
      if (!this.selecting(tool) && this.floating) {
        if (this.floating.standing) this.placeFloating();
        else this.cancelFloating();
      }
      if (!this.selecting(tool)) this.selDrag = null;
      if (tool !== "lasso") this.lassoDrag = null;
      if (tool !== "shape") this.shapeDrag = null;
      if (tool !== "blend") this.blendDrag = null;
      if (tool !== "stamp") this.stampArmed = false;
      this.tool = tool;
      if (tool === "text") this.startText();
      this.updateControls();
      this.showStrands();
      this.requestRender();
    }

    setColour(index) {
      // The thread before this one is kept: it is where a gradient starts.
      if (index !== this.colour && this.usable(this.colour)) this.colourB = this.colour;
      this.colour = index;
      if (this.tool === "erase" || this.tool === "picker") this.tool = "paint";
      if (this.floating?.text) this.startText();
      this.updateControls();
    }

    setBrush(size) {
      this.brush = size;
      if (!["paint", "erase", "shape", "stamp", "done"].includes(this.tool)) this.setTool("paint");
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

    /** Zoom towards a place over the next few frames, so many small steps run together. */
    glideZoom(px, py, factor) {
      const target = clamp((this.glide?.target ?? this.zoom) * factor, MIN_ZOOM, MAX_ZOOM);
      const running = !!this.glide;
      this.glide = { target, px, py, at: this.glide?.at ?? performance.now() };
      if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
        this.glide = null;
        this.zoomAt(px, py, target);
      } else if (!running) requestAnimationFrame((now) => this.stepGlide(now));
    }

    stepGlide(now) {
      const g = this.glide;
      if (!g) return;
      const part = 1 - Math.exp(-Math.max(now - g.at, 8) / ZOOM_GLIDE_MS);
      g.at = now;
      const left = Math.log(g.target / this.zoom);
      if (Math.abs(left) < 0.002) {
        this.glide = null;
        this.zoomAt(g.px, g.py, g.target);
        return;
      }
      this.zoomAt(g.px, g.py, this.zoom * Math.exp(left * part));
      requestAnimationFrame((next) => this.stepGlide(next));
    }

    zoomBy(factor) {
      this.glide = null;
      this.zoomAt(this.cssWidth / 2, this.cssHeight / 2, this.zoom * factor);
    }

    /** The room left by tool options floating over the pattern: a strip along the bottom, or a card on the right. */
    clearArea() {
      const area = { width: this.cssWidth, height: this.cssHeight };
      const el = this.optionsEl;
      if (el.hidden || el.dataset.options !== "open" || getComputedStyle(el).position !== "absolute") return area;
      const stage = this.stage.getBoundingClientRect();
      const box = el.getBoundingClientRect();
      if (matchMedia("(width < 62rem)").matches) area.height = box.top - stage.top;
      else area.width = box.left - stage.left;
      return area;
    }

    fit() {
      this.glide = null;
      const pad = 24;
      const { width, height } = this.clearArea();
      const zx = (width - 2 * pad) / (this.w * BASE_CELL);
      const zy = (height - 2 * pad) / (this.h * BASE_CELL);
      this.zoom = clamp(Math.min(zx, zy), MIN_ZOOM, MAX_ZOOM);
      this.ox = (width - this.w * this.cellCss()) / 2;
      this.oy = (height - this.h * this.cellCss()) / 2;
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
      this.showZoom();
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
        const [fx, fy, fw, fh] = this.frame;
        const drawPhoto = () => {
          ctx.save();
          ctx.beginPath();
          ctx.rect(gx(0), gy(0), gx(this.w) - gx(0), gy(this.h) - gy(0));
          ctx.clip();
          ctx.imageSmoothingEnabled = true;
          ctx.drawImage(this.photo, gx(fx), gy(fy), gx(fx + fw) - gx(fx), gy(fy + fh) - gy(fy));
          ctx.restore();
        };
        if (this.comparing && this.photo?.complete) {
          ctx.fillStyle = `rgb(${this.fabric.join(",")})`;
          ctx.fillRect(gx(0), gy(0), gx(this.w) - gx(0), gy(this.h) - gy(0));
          drawPhoto();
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
            drawPhoto();
            ctx.globalAlpha = 1;
          }
          if (this.mode !== "colour" && big) this.drawSymbols(x0, y0, x1, y1, gx, gy, symbolsOnly);
          if (this.showGrid) this.drawGrid(x0, y0, x1, y1, gx, gy, cs / dpr);
          this.drawLayers(x0, y0, x1, y1, gx, gy);
          this.drawShape(gx, gy);
          this.drawBlend(gx, gy);
        }
      }
      if (this.showCentre) this.drawCentre(gx, gy);
      this.drawMirror(gx, gy);

      // Outline of the whole grid.
      ctx.strokeStyle = "rgba(0, 0, 0, 0.55)";
      ctx.lineWidth = Math.max(1, Math.round(dpr));
      ctx.strokeRect(gx(0) - 0.5, gy(0) - 0.5, gx(this.w) - gx(0) + 1, gy(this.h) - gy(0) + 1);

      this.drawBrush(gx, gy);
      this.drawStamp(gx, gy);
      this.drawSelection(gx, gy);
      this.drawBackEdit();
      this.drawFloating(gx, gy);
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

    /** Dashed lines through the middle of the design, with an arrow at each end outside the
     * grid, as on the printed chart. */
    drawCentre(gx, gy) {
      const ctx = this.ctx;
      const dpr = this.dpr;
      const cx = gx(this.w / 2);
      const cy = gy(this.h / 2);
      ctx.save();
      ctx.lineWidth = Math.max(1, Math.round(1.5 * dpr));
      ctx.setLineDash([6 * dpr, 4 * dpr]);
      ctx.strokeStyle = "rgba(20, 20, 20, 0.75)";
      ctx.beginPath();
      ctx.moveTo(cx, gy(0));
      ctx.lineTo(cx, gy(this.h));
      ctx.moveTo(gx(0), cy);
      ctx.lineTo(gx(this.w), cy);
      ctx.stroke();
      ctx.setLineDash([]);
      const s = 7 * dpr;
      const gap = 3 * dpr;
      ctx.fillStyle = "#111111";
      const arrow = (x, y, dx, dy) => {
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.lineTo(x - dx * s - dy * s * 0.6, y - dy * s - dx * s * 0.6);
        ctx.lineTo(x - dx * s + dy * s * 0.6, y - dy * s + dx * s * 0.6);
        ctx.fill();
      };
      arrow(cx, gy(0) - gap, 0, 1);
      arrow(cx, gy(this.h) + gap, 0, -1);
      arrow(gx(0) - gap, cy, 1, 0);
      arrow(gx(this.w) + gap, cy, -1, 0);
      ctx.restore();
    }

    /** The mirror lines while mirroring, in the accent colour, for tools it applies to. */
    drawMirror(gx, gy) {
      if (this.mirror === "off" || !this.mirrorApplies()) return;
      const ctx = this.ctx;
      ctx.save();
      ctx.strokeStyle = ACCENT;
      ctx.globalAlpha = 0.75;
      ctx.lineWidth = Math.max(2, Math.round(2.5 * this.dpr));
      ctx.beginPath();
      if (this.mirror !== "y") {
        ctx.moveTo(gx(this.w / 2), gy(0));
        ctx.lineTo(gx(this.w / 2), gy(this.h));
      }
      if (this.mirror !== "x") {
        ctx.moveTo(gx(0), gy(this.h / 2));
        ctx.lineTo(gx(this.w), gy(this.h / 2));
      }
      ctx.stroke();
      ctx.restore();
    }

    /** The shape being dragged out, in the thread's colour. */
    drawShape(gx, gy) {
      const d = this.shapeDrag;
      if (!d || !this.usable(this.colour)) return;
      const ctx = this.ctx;
      ctx.save();
      ctx.globalAlpha = 0.8;
      ctx.fillStyle = this.palette[this.colour].hex;
      for (const i of this.shapeIndices()) {
        if (this.selection && !this.selection[i]) continue;
        const x = i % this.w;
        const y = (i - x) / this.w;
        ctx.fillRect(gx(x), gy(y), gx(x + 1) - gx(x), gy(y + 1) - gy(y));
      }
      ctx.restore();
      const [ex, ey] = this.shapeEnd();
      const w = Math.abs(ex - d.sx) + 1;
      const h = Math.abs(ey - d.sy) + 1;
      this.sizeLabel(this.shapeKind === "line" ? `${Math.max(w, h)}` : `${w} × ${h}`, gx(Math.min(d.sx, ex)), gy(Math.min(d.sy, ey)));
    }

    drawBrush(gx, gy) {
      const c = this.hover;
      if (!c || this.gesture || this.comparing) return;
      if (this.tool !== "paint" && this.tool !== "erase" && this.tool !== "stamp") return;
      const start = Math.floor((this.brush - 1) / 2);
      const ctx = this.ctx;
      ctx.strokeStyle = this.tool === "erase" ? "#B3261E" : ACCENT;
      ctx.lineWidth = Math.max(2, Math.round(2 * this.dpr));
      const x = c.x - start;
      const y = c.y - start;
      ctx.strokeRect(gx(x), gy(y), gx(x + this.brush) - gx(x), gy(y + this.brush) - gy(y));
    }

    // Controls

    bindControls() {
      const root = this.root;
      root.querySelectorAll(".tool:not([data-tool-group])").forEach((b) =>
        b.addEventListener("click", () => this.setTool(b.dataset.tool)),
      );
      this.bindToolGroups();
      root.querySelectorAll("[data-brush]").forEach((b) =>
        b.addEventListener("click", () => this.setBrush(Number(b.dataset.brush))),
      );
      // A blank canvas has no photo to compare with: its page leaves those controls out.
      this.hasPicture = Boolean(root.querySelector("[data-control=compare]"));
      const on = (name, event, fn) => {
        const el = root.querySelector(`[data-control=${name}]`);
        if (el) el.addEventListener(event, fn);
        return el;
      };
      on("undo", "click", () => this.undo());
      on("sel-copy", "click", () => this.copySelection());
      on("sel-cut", "click", () => this.cutSelection());
      on("sel-delete", "click", () => this.deleteSelection());
      on("sel-paste", "click", () => this.startPaste());
      on("sel-flip-h", "click", () => this.flipFloating(true));
      on("sel-flip-v", "click", () => this.flipFloating(false));
      on("sel-rotate-cw", "click", () => this.rotateFloating(true));
      on("sel-rotate-ccw", "click", () => this.rotateFloating(false));
      on("wand-everywhere", "change", (e) => {
        this.wandEverywhere = e.target.checked;
      });
      on("centre", "change", (e) => {
        this.showCentre = e.target.checked;
        this.requestRender();
      });
      on("sel-place", "click", () => this.placeFloating());
      on("sel-cancel", "click", () => this.cancelFloating());
      root.querySelectorAll("[data-half-dir]").forEach((b) =>
        b.addEventListener("click", () => {
          this.halfDir = b.dataset.halfDir;
          this.updateControls();
        }),
      );
      on("wraps", "change", (e) => {
        this.wraps = Number(e.target.value);
      });
      on("strands-override", "change", (e) => {
        if (this.editingBack && this.backSel) this.setBackStrands(Number(e.target.value));
        else this.strandsOverride = Number(e.target.value);
      });
      root.querySelectorAll("[data-back-mode]").forEach((b) =>
        b.addEventListener("click", () => this.setBackMode(b.dataset.backMode)),
      );
      on("back-delete-line", "click", () => this.deleteBackLine());
      on("back-delete-point", "click", () => this.deleteBackPoint());
      on("back-recolour", "click", () => this.recolourBack());
      root.querySelectorAll("[data-strands]").forEach((el) =>
        el.addEventListener("change", () => this.setStrands(el.dataset.strands, Number(el.value))),
      );
      on("finish-line", "click", () => this.finishLine());
      root.querySelectorAll("[data-shape]").forEach((b) =>
        b.addEventListener("click", () => {
          this.shapeKind = b.dataset.shape;
          this.updateControls();
        }),
      );
      on("shape-fill", "change", (e) => {
        this.shapeFill = e.target.checked;
      });
      on("mirror", "change", (e) => this.setMirror(e.target.value));
      on("lock", "change", (e) => this.setLock(e.target.value));
      on("stamp-source", "click", () => this.armStamp());
      on("blend-swap", "click", () => this.swapBlend());
      on("sel-invert", "click", () => this.invertSelection());
      on("sel-grow", "click", () => this.growSelection(false));
      on("sel-shrink", "click", () => this.growSelection(true));
      on("sel-outline", "click", () => this.outlineSelection());
      const textInput = on("text-input", "input", (e) => this.setText(e.target.value));
      if (textInput) {
        // Enter hands over to the pattern, where the arrows nudge the text and Enter places it.
        textInput.addEventListener("keydown", (e) => {
          if (e.key !== "Enter") return;
          e.preventDefault();
          this.canvas.focus({ preventScroll: true });
        });
      }
      on("text-size", "change", (e) => this.setTextSize(e.target.value));
      on("text-again", "click", () => this.startText());
      on("sort", "change", (e) => {
        if (e.target.value) this.sortThreads(e.target.value);
        e.target.value = "";
      });
      on("open-similar", "click", () => this.openSimilarDialog());
      on("open-tidy", "click", () => this.openTidyDialog());
      on("open-canvas", "click", () => this.openCanvasDialog());
      const help = () => this.root.querySelector("[data-dialog=help]").showModal();
      on("open-help", "click", help);
      on("open-help-menu", "click", help);
      on("fit-menu", "click", () => this.fit());
      on("threads-toggle", "click", () => this.setThreadsOpen(root.dataset.threads !== "open", true));
      this.initThreadsPanel();
      this.optionsEl = root.querySelector(".editor-options");
      on("options-toggle", "click", (e) => {
        const open = this.optionsEl.dataset.options !== "open";
        this.optionsEl.dataset.options = open ? "open" : "closed";
        e.currentTarget.setAttribute("aria-expanded", String(open));
      });
      // A bar menu closes once a button in it is chosen, on a click elsewhere,
      // or when another opens. The View menu stays open while boxes are ticked.
      const menus = [...root.querySelectorAll("[data-menu]")];
      for (const menu of menus) {
        menu.addEventListener("click", (e) => {
          if (e.target.closest(".bar-menu-items button")) menu.open = false;
        });
        menu.addEventListener("toggle", () => {
          if (menu.open) for (const other of menus) if (other !== menu) other.open = false;
        });
      }
      document.addEventListener("pointerdown", (e) => {
        for (const menu of menus) if (menu.open && !menu.contains(e.target)) menu.open = false;
      });
      this.canvas.addEventListener("dblclick", () => {
        if (this.line) this.finishLine();
      });
      on("paste-erases", "change", (e) => {
        this.pasteErases = e.target.checked;
        this.requestRender();
      });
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

      // A dropdown used with the mouse hands the keyboard back to the pattern, or it would
      // swallow every shortcut. One worked from the keyboard keeps it.
      for (const select of root.querySelectorAll("select")) {
        if (select.closest("dialog")) continue;
        let byPointer = false;
        select.addEventListener("pointerdown", () => {
          byPointer = true;
        });
        select.addEventListener("keydown", () => {
          byPointer = false;
        });
        select.addEventListener("change", () => {
          if (byPointer) this.canvas.focus({ preventScroll: true });
          byPointer = false;
        });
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
      // Safari's own pinch events. Fingers on the screen already zoom through pointer events, so
      // these only count for a trackpad, which has no pointers down.
      canvas.addEventListener("gesturestart", (e) => {
        e.preventDefault();
        this.glide = null;
        this.trackpadPinch = this.pointers.size ? null : { zoom: this.zoom };
      });
      canvas.addEventListener("gesturechange", (e) => {
        e.preventDefault();
        if (!this.trackpadPinch) return;
        const p = this.localPoint(e);
        this.zoomAt(p.x, p.y, this.trackpadPinch.zoom * e.scale);
      });
      canvas.addEventListener("gestureend", (e) => {
        e.preventDefault();
        this.trackpadPinch = null;
      });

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
        this.settle();
        if (this.edits === this.savedEdits && !this.viewChanged) return;
        if (this.edits !== this.savedEdits) this.writeDraft();
        this.save();
      };
      window.addEventListener("pagehide", leaving);
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") leaving();
      });
      window.addEventListener("beforeunload", (e) => {
        this.settle();
        if (this.edits === this.savedEdits) return;
        this.writeDraft();
        if (!this.draftOk) e.preventDefault();
      });
      new ResizeObserver(() => this.resize()).observe(this.stage);
    }

    // Tools that share a button

    /**
     * A shared button uses the tool it shows. Press and hold (or right-click, or Alt and down)
     * opens a menu of the others; the one chosen, there or by its shortcut, becomes the one shown.
     */
    bindToolGroups() {
      this.toolGroups = [...this.root.querySelectorAll("[data-tool-group]")].map((button) => {
        const menu = this.root.querySelector(`[data-tool-menu=${button.dataset.toolGroup}]`);
        return { button, menu, items: [...menu.querySelectorAll("[data-tool]")] };
      });
      let faces = [];
      try {
        faces = Object.values(JSON.parse(sessionStorage.getItem(TOOL_FACES_KEY)) || {});
      } catch {
        // Nothing usable kept: every button starts with its first tool.
      }
      for (const group of this.toolGroups) {
        const kept = group.items.find((item) => faces.includes(item.dataset.tool));
        if (kept) this.setToolFace(group, kept);
        this.bindToolGroup(group);
      }
      document.addEventListener("pointerdown", (e) => {
        if (this.openGroup && !this.openGroup.menu.contains(e.target)) this.closeToolMenu();
      });
      this.root.querySelector(".editor-tools").addEventListener("scroll", () => this.closeToolMenu());
      window.addEventListener("resize", () => this.closeToolMenu());
    }

    bindToolGroup(group) {
      const { button, menu, items } = group;
      let timer = null;
      let start = null;
      let held = false; // this press opened the menu, so letting go isn't a click on the button
      const open = () => {
        clearTimeout(timer);
        held = start !== null;
        if (this.openGroup !== group) this.openToolMenu(group);
      };
      const itemAt = (e) => items.find((item) => item.contains(document.elementFromPoint(e.clientX, e.clientY)));
      button.addEventListener("pointerdown", (e) => {
        held = false;
        if (e.button !== 0) return;
        start = { x: e.clientX, y: e.clientY };
        clearTimeout(timer);
        timer = setTimeout(() => {
          open();
          // So a mouse can slide from the button to the menu, as a finger can.
          button.setPointerCapture(e.pointerId);
        }, LONG_PRESS_MS);
      });
      button.addEventListener("pointermove", (e) => {
        if (!start) return;
        if (held) itemAt(e)?.focus({ preventScroll: true });
        else if (Math.hypot(e.clientX - start.x, e.clientY - start.y) > 10) clearTimeout(timer);
      });
      button.addEventListener("pointerup", (e) => {
        clearTimeout(timer);
        start = null;
        const item = held && this.openGroup === group ? itemAt(e) : null;
        if (item) this.pickFromMenu(item.dataset.tool);
      });
      for (const ev of ["pointercancel", "pointerleave"]) {
        button.addEventListener(ev, () => {
          clearTimeout(timer);
          start = null;
        });
      }
      // With the menu open, sliding to a tool in it mustn't scroll the toolbar.
      button.addEventListener("touchmove", (e) => held && e.cancelable && e.preventDefault(), { passive: false });
      button.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        open();
      });
      button.addEventListener("click", (e) => {
        // detail is 0 for a click from the keyboard, which never follows a hold.
        if (held && e.detail) {
          held = false;
          return;
        }
        this.setTool(button.dataset.tool);
      });
      button.addEventListener("keydown", (e) => {
        if (!e.altKey || e.key !== "ArrowDown") return;
        e.preventDefault();
        e.stopPropagation();
        this.openToolMenu(group);
      });

      for (const item of items) item.addEventListener("click", () => this.pickFromMenu(item.dataset.tool));
      menu.addEventListener("contextmenu", (e) => e.preventDefault());
      menu.addEventListener("keydown", (e) => {
        const at = items.indexOf(document.activeElement);
        const to = {
          ArrowDown: (at + 1) % items.length,
          ArrowUp: (at - 1 + items.length) % items.length,
          Home: 0,
          End: items.length - 1,
        }[e.key];
        if (to !== undefined) items[to].focus();
        else if (e.key === "Escape" || e.key === "Tab") this.closeToolMenu();
        else if (e.key === "Enter" || e.key === " ") {
          if (!e.repeat && at >= 0) this.pickFromMenu(items[at].dataset.tool);
        } else return; // tool letters and Ctrl+S still work
        e.preventDefault();
        e.stopPropagation();
      });
    }

    openToolMenu(group) {
      this.closeToolMenu();
      const { button, menu, items } = group;
      this.openGroup = group;
      menu.hidden = false;
      button.setAttribute("aria-expanded", "true");
      // Beside the button, or above it where the tools are a strip along the bottom.
      const gap = 6;
      const at = button.getBoundingClientRect();
      const bar = this.root.querySelector(".editor-tools").getBoundingClientRect();
      const strip = bar.width > bar.height;
      const x = strip ? at.left : at.right + gap;
      const y = strip ? at.top - menu.offsetHeight - gap : at.top;
      menu.style.left = `${Math.max(gap, Math.min(x, window.innerWidth - menu.offsetWidth - gap))}px`;
      menu.style.top = `${Math.max(gap, Math.min(y, window.innerHeight - menu.offsetHeight - gap))}px`;
      items.find((item) => item.dataset.tool === button.dataset.tool).focus({ preventScroll: true });
    }

    closeToolMenu() {
      if (!this.openGroup) return;
      const { button, menu } = this.openGroup;
      this.openGroup = null;
      if (menu.contains(document.activeElement)) button.focus({ preventScroll: true });
      menu.hidden = true;
      button.setAttribute("aria-expanded", "false");
    }

    pickFromMenu(tool) {
      this.closeToolMenu();
      this.setTool(tool);
    }

    /** Make a shared button show, and use, one of its tools. */
    setToolFace({ button, items }, item) {
      const { tool, label } = item.dataset;
      const key = item.getAttribute("aria-keyshortcuts");
      button.dataset.tool = tool;
      button.title = `${label} (${key}): press and hold for more`;
      button.setAttribute("aria-keyshortcuts", key);
      button.querySelector("svg").replaceWith(item.querySelector("svg").cloneNode(true));
      button.querySelector("span").textContent = label;
      for (const other of items) other.setAttribute("aria-checked", String(other === item));
    }

    /** However the current tool was chosen, its button shows it from now on. */
    showToolFaces() {
      for (const group of this.toolGroups) {
        const item = group.items.find((i) => i.dataset.tool === this.tool);
        if (!item || group.button.dataset.tool === this.tool) continue;
        this.setToolFace(group, item);
        const faces = this.toolGroups.map(({ button }) => [button.dataset.toolGroup, button.dataset.tool]);
        try {
          sessionStorage.setItem(TOOL_FACES_KEY, JSON.stringify(Object.fromEntries(faces)));
        } catch {
          // Not kept: the buttons still remember until the page is left.
        }
      }
    }

    setComparing(on) {
      if (this.comparing === on || (on && (!this.photo || !this.hasPicture))) return;
      this.comparing = on;
      this.requestRender();
    }

    /** On its own, as it runs on every frame of a zoom. */
    showZoom() {
      const find = (name) => this.root.querySelector(`[data-control=${name}]`);
      find("zoom-out").disabled = this.zoom <= MIN_ZOOM + 1e-9;
      find("zoom-in").disabled = this.zoom >= MAX_ZOOM - 1e-9;
      find("zoom-level").textContent = `${Math.round(this.zoom * 100)}%`;
    }

    updateControls() {
      const root = this.root;
      this.showToolFaces();
      root.querySelectorAll(".tool").forEach((b) =>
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
      this.showZoom();
      root.querySelectorAll("[data-for]").forEach((el) => {
        el.hidden = !el.dataset.for.split(" ").includes(this.tool);
      });
      root.querySelectorAll("[data-back-for]").forEach((el) => {
        el.hidden = this.tool !== "back" || el.dataset.backFor !== this.backMode;
      });
      root.querySelectorAll("[data-back-mode]").forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.backMode === this.backMode)),
      );
      set("back-delete-line", "disabled", !this.backSel);
      set("back-delete-point", "disabled", !this.backSel || this.backPoint === null);
      set("back-recolour", "disabled", !this.backSel || !this.usable(this.colour) || this.backSel.t === this.colour);
      const lineStrands = this.editingBack && this.backSel ? this.backSel.strands || 0 : this.strandsOverride;
      set("strands-override", "value", String(lineStrands));
      root.querySelectorAll("[data-half-dir]").forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.halfDir === this.halfDir)),
      );
      const hasSel = !!this.selection;
      const selBar = root.querySelector("[data-selection-bar]");
      if (selBar) selBar.hidden = !this.selecting() && !this.floating;
      set("sel-copy", "disabled", !hasSel || !!this.floating);
      set("sel-cut", "disabled", !hasSel || !!this.floating);
      set("sel-delete", "disabled", !hasSel || !!this.floating);
      set("sel-paste", "disabled", !this.clipAvailable || !!this.floating);
      for (const n of ["sel-flip-h", "sel-flip-v", "sel-rotate-cw", "sel-rotate-ccw"]) {
        set(n, "disabled", !this.floating && !hasSel);
      }
      for (const n of ["sel-place", "sel-cancel"]) set(n, "hidden", !this.floating);
      const toolOptions = root.querySelector(".tool-options");
      this.optionsEl.hidden = toolOptions.hidden && selBar.hidden;
      root.querySelector("[data-options-title]").textContent =
        root.querySelector(`.tool[data-tool=${this.tool}] span`).textContent;
      // While something is being placed, the buttons for a selection make way for Place.
      root.querySelectorAll("[data-sel-only]").forEach((el) => {
        el.hidden = !!this.floating;
      });
      for (const n of ["sel-invert", "sel-grow", "sel-shrink", "sel-outline"]) {
        set(n, "disabled", !hasSel || !!this.floating);
      }
      set("lock", "value", this.lock);
      const source = root.querySelector("[data-control=stamp-source]");
      if (source) source.setAttribute("aria-pressed", String(this.stampArmed));
      set("text-again", "disabled", !!this.floating || !this.text.trim());
      for (const [name, v] of [["from", this.colourB], ["to", this.colour]]) {
        const t = this.usable(v) ? this.palette[v] : null;
        const swatch = root.querySelector(`[data-blend=${name}]`);
        if (!swatch) continue;
        swatch.style.background = t ? t.hex : "transparent";
        swatch.style.color = t ? t.ink : "inherit";
        swatch.textContent = t ? t.symbol : "?";
        swatch.title = t ? `DMC ${t.dmc} ${t.name}` : "No thread yet";
        root.querySelector(`[data-blend-name=${name}]`).textContent = t ? t.dmc : "none";
      }
      set("blend-swap", "disabled", !this.usable(this.colourB) || !this.usable(this.colour));
      root.querySelectorAll("[data-shape]").forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.shape === this.shapeKind)),
      );
      set("mirror", "value", this.mirror);
      const current = this.colour >= 0 ? this.palette[this.colour] : null;
      set("current", "textContent", current ? `${current.dmc} ${current.name}` : "None");
      this.updateCursor();
    }

    updateCounts() {
      this.countsDirty = false;
      this.countOthers();
      // Finished full stitches, per thread.
      const doneBy = new Array(this.palette.length).fill(0);
      let doneTotal = 0;
      for (let i = 0; i < this.done.length; i++) {
        if (this.done[i] && this.cells[i] >= 0) {
          doneBy[this.cells[i]]++;
          doneTotal++;
        }
      }
      let used = 0;
      let total = 0;
      let fullTotal = 0;
      this.palette.forEach((t, i) => {
        if (t.removed) return;
        const n = this.counts[i] + (this.otherCounts[i] || 0);
        const count = t.row.querySelector("[data-count]");
        const d = doneBy[i];
        if (d && d === this.counts[i]) {
          count.textContent = "All done";
          count.title = `All ${d.toLocaleString("en-GB")} full stitches stitched`;
        } else if (d) {
          count.textContent = `${(this.counts[i] - d).toLocaleString("en-GB")} left`;
          count.title = `${d.toLocaleString("en-GB")} of ${this.counts[i].toLocaleString("en-GB")} full stitches stitched`;
        } else {
          count.textContent = n.toLocaleString("en-GB");
          count.title = "";
        }
        t.row.classList.toggle("is-unused", n === 0);
        t.row.classList.toggle("is-finished", d > 0 && d === this.counts[i]);
        if (n) used++;
        total += n;
        fullTotal += this.counts[i];
      });
      const set = (name, text) => {
        const el = this.root.querySelector(`[data-stat=${name}]`);
        if (el) el.textContent = text;
      };
      set("used", `${used} colour${used === 1 ? "" : "s"}`);
      set("total", `${total.toLocaleString("en-GB")} stitch${total === 1 ? "" : "es"}`);
      set("threads", `${this.activeThreads()} of ${this.data.maxThreads}`);
      const pct = fullTotal ? Math.floor((doneTotal / fullTotal) * 100) : 0;
      set("progress", doneTotal ? `Stitched ${doneTotal.toLocaleString("en-GB")} of ${fullTotal.toLocaleString("en-GB")} (${pct}%)` : "");
    }

    // Thread order

    /** Show the thread list in this order (palette indices) and save the palette in it. */
    setOrder(order) {
      this.order = [...order];
      for (const i of this.order) this.threadList.append(this.palette[i].row);
      this.countsDirty = true;
      this.requestRender();
    }

    /** Sort the thread list: by DMC number, most stitches first, or colour. One undo step. */
    sortThreads(by) {
      this.countOthers();
      const stitches = (i) => this.counts[i] + (this.otherCounts[i] || 0);
      const keys = this.palette.map((t) => colourKey(t.hex));
      const compare = {
        dmc: (a, b) => dmcOrder(this.palette[a].dmc, this.palette[b].dmc),
        count: (a, b) => stitches(b) - stitches(a) || dmcOrder(this.palette[a].dmc, this.palette[b].dmc),
        colour: (a, b) => {
          for (let k = 0; k < 3; k++) if (keys[a][k] !== keys[b][k]) return keys[a][k] - keys[b][k];
          return dmcOrder(this.palette[a].dmc, this.palette[b].dmc);
        },
      }[by];
      const before = [...this.order];
      const after = [...this.order].sort(compare);
      if (after.every((v, k) => v === before[k])) {
        this.say("The threads were already in that order.");
        return;
      }
      this.setOrder(after);
      this.pushStep({ kind: "order", before, after });
      this.say("Threads sorted. The printed key follows this order.");
    }

    // Similar threads

    /** Pairs of threads in the pattern no further apart than `limit` (CIEDE2000), closest first. */
    similarPairs(limit) {
      const live = this.order.filter((i) => !this.palette[i].removed);
      const labs = new Map(live.map((i) => [i, hexToLab(this.palette[i].hex)]));
      const pairs = [];
      for (let a = 0; a < live.length; a++) {
        for (let b = a + 1; b < live.length; b++) {
          const d = deltaE2000(labs.get(live[a]), labs.get(live[b]));
          if (d <= limit) pairs.push({ a: live[a], b: live[b], d });
        }
      }
      return pairs.sort((p, q) => p.d - q.d);
    }

    /** Every stitch of one thread moves to another, and the first leaves the pattern: one step. */
    mergeThread(from, to) {
      if (from === to || !this.usable(from) || !this.usable(to)) return;
      const top = this.undoStack.at(-1);
      this.beginStroke();
      for (let i = 0; i < this.cells.length; i++) if (this.cells[i] === from) this.setCell(i, to);
      if (this.layersUsing(from)) {
        const swap = (list) => list.map((s) => (s.t === from ? { ...s, t: to } : s));
        this.setLayers(Object.fromEntries(LAYER_KINDS.map((k) => [k, swap(this.layers[k])])));
      }
      this.setRemoved(from, true);
      this.endStroke([], [{ kind: "thread", index: from, before: false, after: true }]);
      if (this.undoStack.at(-1) === top) {
        // No stitches moved (an unused thread): the removal is the whole step.
        this.pushStep({ kind: "thread", index: from, before: false, after: true });
      }
      const f = this.palette[from];
      const t = this.palette[to];
      this.say(`DMC ${f.dmc} merged into DMC ${t.dmc}.`);
    }

    openSimilarDialog() {
      const dialog = this.root.querySelector("[data-dialog=similar]");
      const threshold = dialog.querySelector("[data-similar-threshold]");
      const list = dialog.querySelector("[data-similar-list]");
      const empty = dialog.querySelector("[data-similar-empty]");
      const swatch = (t) => {
        const s = document.createElement("span");
        s.className = "thread-swatch";
        s.style.background = t.hex;
        s.style.color = t.ink;
        s.textContent = t.symbol;
        s.setAttribute("aria-hidden", "true");
        return s;
      };
      const show = () => {
        this.countOthers();
        const stitches = (i) => this.counts[i] + (this.otherCounts[i] || 0);
        const pairs = this.similarPairs(Number(threshold.value));
        list.replaceChildren(
          ...pairs.map(({ a, b, d }) => {
            const li = document.createElement("li");
            li.className = "similar-pair";
            const describe = (i) => {
              const t = this.palette[i];
              const span = document.createElement("span");
              span.className = "similar-thread";
              const label = document.createElement("span");
              const n = stitches(i);
              label.innerHTML = "<strong></strong> <span class=\"muted\"></span>";
              label.querySelector("strong").textContent = t.dmc;
              label.querySelector(".muted").textContent = `${t.name}, ${n.toLocaleString("en-GB")} stitch${n === 1 ? "" : "es"}`;
              span.append(swatch(t), label);
              return span;
            };
            const diff = document.createElement("span");
            diff.className = "muted similar-diff";
            diff.textContent = d < 2 ? "hard to tell apart" : d < 4 ? "very close" : "close";
            diff.title = `Colour difference ${d.toFixed(1)} (CIEDE2000)`;
            const actions = document.createElement("span");
            actions.className = "similar-actions";
            for (const [keep, drop] of [[a, b], [b, a]]) {
              const button = document.createElement("button");
              button.type = "button";
              button.className = "secondary";
              button.textContent = `Keep ${this.palette[keep].dmc}`;
              button.title = `Move every stitch of DMC ${this.palette[drop].dmc} onto DMC ${this.palette[keep].dmc}`;
              button.addEventListener("click", () => {
                this.mergeThread(drop, keep);
                show();
              });
              actions.append(button);
            }
            li.append(describe(a), describe(b), diff, actions);
            return li;
          }),
        );
        empty.hidden = pairs.length > 0;
      };
      threshold.onchange = show;
      show();
      dialog.showModal();
    }

    // Tidying stray stitches

    openTidyDialog() {
      const dialog = this.root.querySelector("[data-dialog=tidy]");
      const error = dialog.querySelector("[data-tidy-error]");
      error.hidden = true;
      dialog.querySelector("[data-tidy-scope]").textContent = this.selection
        ? "Only inside the selection."
        : "Across the whole pattern. Select an area first to tidy only there.";
      const go = dialog.querySelector("[data-action=tidy]");
      go.disabled = false;
      go.onclick = async () => {
        const level = Number(dialog.querySelector("input[name=tidy-level]:checked").value);
        go.disabled = true;
        try {
          const changed = await this.tidyStrays(level);
          dialog.close();
          this.say(
            changed
              ? `Tidied ${changed.toLocaleString("en-GB")} stray stitch${changed === 1 ? "" : "es"}.`
              : "No stray stitches to tidy.",
          );
        } catch (err) {
          error.textContent = `It couldn't be tidied: ${err.message}`;
          error.hidden = false;
          go.disabled = false;
        }
      };
      dialog.showModal();
    }

    /** Ask the server to tidy (the same tidy conversion uses) and apply the result here as one
     * undo step, only inside the selection if there is one. Returns how many changed. */
    async tidyStrays(level) {
      const threads = this.savedThreads();
      const back = this.order.filter((i) => !this.palette[i].removed); // saved index -> palette
      const response = await fetch("/api/tidy", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          width: this.w,
          height: this.h,
          full: this.compactCells(),
          hexes: threads.map((t) => t.hex),
          level,
        }),
      });
      if (!response.ok) throw new Error(`the server said ${response.status}`);
      const { full } = await response.json();
      if (full.length !== this.cells.length) throw new Error("the pattern changed size");
      const remap = this.remap();
      let changed = 0;
      this.beginStroke();
      for (let i = 0; i < full.length; i++) {
        if (this.selection && !this.selection[i]) continue;
        const now = this.cells[i] >= 0 ? remap[this.cells[i]] : NO_STITCH;
        if (full[i] === now || full[i] < 0) continue;
        this.setCell(i, back[full[i]]);
        changed++;
      }
      this.endStroke();
      return changed;
    }

    // Canvas size

    /** Everything a resize changes, to undo it exactly. */
    canvasState() {
      return {
        w: this.w,
        h: this.h,
        cells: Int16Array.from(this.cells),
        done: Uint8Array.from(this.done),
        layers: this.layers,
        frame: [...this.frame],
      };
    }

    setCanvas(s) {
      if (this.floating) this.cancelFloating();
      this.shapeDrag = null;
      this.blendDrag = null;
      this.lassoDrag = null;
      this.stamp = null;
      this.line = null;
      this.backSel = null;
      this.backPoint = null;
      this.backDrag = null;
      this.updateFinishButton();
      this.selection = null;
      this.selBounds = null;
      this.selDrag = null;
      this.strokeEnd = null;
      this.keyCursor = null;
      this.hover = null;
      this.w = s.w;
      this.h = s.h;
      this.cells = Int16Array.from(s.cells);
      this.done = Uint8Array.from(s.done);
      this.frame = [...s.frame];
      this.counts = this.palette.map(() => 0);
      for (const v of this.cells) if (v >= 0) this.counts[v]++;
      this.setLayers(s.layers);
      this.makeOffscreen();
      const set = (name, text) => {
        const el = this.root.querySelector(`[data-stat=${name}]`);
        if (el) el.textContent = text;
      };
      set("size", `${this.w} × ${this.h} stitches`);
      const count = this.data.fabricCount;
      const cm = (n) => ((n / count) * 2.54).toFixed(1);
      const inch = (n) => (n / count).toFixed(1);
      set("finished", `${cm(this.w)} × ${cm(this.h)} cm (${inch(this.w)} × ${inch(this.h)} in) on ${count} count`);
      this.canvas.setAttribute("aria-label", `Pattern, ${this.w} by ${this.h} stitches`);
      this.selectionChanged();
    }

    /** The canvas with `top`, `right`, `bottom` and `left` squares added (or trimmed, when
     * negative) on each side. Returns the state and how many stitches fall off. */
    resizedState(top, right, bottom, left) {
      const w = this.w + left + right;
      const h = this.h + top + bottom;
      const cells = new Int16Array(w * h).fill(NO_STITCH);
      const done = new Uint8Array(w * h);
      let lost = 0;
      for (let y = 0; y < this.h; y++) {
        for (let x = 0; x < this.w; x++) {
          const v = this.cells[y * this.w + x];
          const nx = x + left;
          const ny = y + top;
          if (nx < 0 || ny < 0 || nx >= w || ny >= h) {
            if (v >= 0) lost++;
            continue;
          }
          cells[ny * w + nx] = v;
          done[ny * w + nx] = this.done[y * this.w + x];
        }
      }
      const inCell = (x, y) => x >= 0 && y >= 0 && x < w && y < h;
      const onGrid = (x, y) => x >= 0 && y >= 0 && x <= w && y <= h;
      const layers = {};
      for (const kind of PARTIAL_KINDS) {
        layers[kind] = [];
        for (const s of this.layers[kind]) {
          const moved = { ...s, x: s.x + left, y: s.y + top };
          if (inCell(moved.x, moved.y)) layers[kind].push(moved);
          else lost++;
        }
      }
      layers.knot = [];
      for (const k of this.layers.knot) {
        const moved = { ...k, x: k.x + left, y: k.y + top };
        if (onGrid(moved.x, moved.y)) layers.knot.push(moved);
        else lost++;
      }
      // Backstitch keeps its runs of points that stay on the grid.
      layers.back = [];
      for (const b of this.layers.back) {
        let run = [];
        const flush = () => {
          if (run.length > 1) layers.back.push({ ...b, points: run });
          run = [];
        };
        b.points.forEach(([x, y], k) => {
          const p = [x + left, y + top];
          if (onGrid(...p)) run.push(p);
          else {
            if (k > 0) lost++;
            flush();
          }
        });
        flush();
      }
      const [fx, fy, fw, fh] = this.frame;
      return { state: { w, h, cells, done, layers, frame: [fx + left, fy + top, fw, fh] }, lost };
    }

    openCanvasDialog() {
      const dialog = this.root.querySelector("[data-dialog=canvas]");
      const inputs = [...dialog.querySelectorAll("[data-canvas-side]")];
      const summary = dialog.querySelector("[data-canvas-summary]");
      const go = dialog.querySelector("[data-action=canvas]");
      const { gridMin, gridMax } = this.data;
      const sides = () =>
        Object.fromEntries(inputs.map((el) => [el.dataset.canvasSide, Math.trunc(Number(el.value)) || 0]));
      const update = () => {
        const s = sides();
        const w = this.w + s.left + s.right;
        const h = this.h + s.top + s.bottom;
        const ok = w >= gridMin && h >= gridMin && w <= gridMax && h <= gridMax;
        let text = `${this.w} × ${this.h} becomes ${w} × ${h} stitches.`;
        if (!ok) text = `A pattern must be ${gridMin} to ${gridMax} stitches each way; that would be ${w} × ${h}.`;
        else if (s.top || s.right || s.bottom || s.left) {
          const { lost } = this.resizedState(s.top, s.right, s.bottom, s.left);
          if (lost) text += ` ${lost.toLocaleString("en-GB")} stitch${lost === 1 ? "" : "es"} fall outside and will go.`;
        }
        summary.textContent = text;
        go.disabled = !ok || !(s.top || s.right || s.bottom || s.left);
      };
      for (const el of inputs) {
        el.value = "0";
        el.oninput = update;
      }
      go.onclick = () => {
        const s = sides();
        this.resizeCanvas(s.top, s.right, s.bottom, s.left);
        dialog.close();
      };
      update();
      dialog.showModal();
    }

    resizeCanvas(top, right, bottom, left) {
      if (this.stroke) this.endStroke();
      const before = this.canvasState();
      const { state, lost } = this.resizedState(top, right, bottom, left);
      this.setCanvas(state);
      this.pushStep({ kind: "canvas", before, after: this.canvasState() });
      this.fit();
      this.say(
        `The canvas is now ${this.w} × ${this.h} stitches.` +
          (lost ? ` ${lost.toLocaleString("en-GB")} stitch${lost === 1 ? "" : "es"} fell outside.` : ""),
      );
    }

    updateCursor() {
      let cursor = "crosshair";
      if (this.gesture?.kind === "pan") cursor = "grabbing";
      else if (this.spaceDown || this.tool === "hand") cursor = "grab";
      else if (this.tool === "picker" || this.tool === "fill" || this.tool === "wand") cursor = "cell";
      else if (this.floating) cursor = "move";
      else if (this.editingBack) {
        const over = this.pointerFraction && this.backAt(...this.pointerAt(), this.backReach(false));
        cursor = this.backDrag ? "grabbing" : !over ? "default" : over.line === this.backSel ? "move" : "pointer";
      }
      this.canvas.style.cursor = cursor;
    }

    showPosition(c) {
      if (!this.positionEl) return;
      this.positionEl.textContent =
        c && this.inGrid(c) ? `Row ${c.y + 1}, column ${c.x + 1}` : "";
    }

    setStatus(text) {
      if (!this.statusEl) return;
      this.statusEl.textContent = text;
      // Small screens show only what needs reading: the Save button already
      // says whether there are unsaved changes.
      const routine = { "All changes saved": "saved", "Unsaved changes": "busy", "Saving…": "busy" };
      this.statusEl.dataset.state = routine[text] || "note";
    }

    // The threads panel: open with names, counts and options, or closed to a
    // strip of swatches that leaves the room to the pattern. On a phone the
    // open panel is a sheet over the pattern, so it always starts closed there.

    threadsSheet() {
      return matchMedia("(width < 40rem)").matches;
    }

    setThreadsOpen(open, remember) {
      this.root.dataset.threads = open ? "open" : "closed";
      const toggle = this.root.querySelector("[data-control=threads-toggle]");
      if (toggle) toggle.setAttribute("aria-expanded", String(open));
      if (remember && !this.threadsSheet()) {
        try {
          localStorage.setItem(THREADS_KEY, open ? "open" : "closed");
        } catch {
          // Private browsing: the choice lasts for this visit only.
        }
      }
      const current = this.palette?.[this.colour]?.row;
      if (current) current.scrollIntoView({ block: "nearest", inline: "nearest" });
    }

    initThreadsPanel() {
      let stored = null;
      try {
        stored = localStorage.getItem(THREADS_KEY);
      } catch {
        // No storage: fall back to the screen size.
      }
      const roomy = matchMedia("(width >= 62rem) and (height >= 52rem)").matches;
      this.setThreadsOpen(!this.threadsSheet() && (stored ? stored === "open" : roomy), false);
      const panel = this.root.querySelector(".editor-threads");
      document.addEventListener("pointerdown", (e) => {
        if (this.root.dataset.threads !== "open" || !this.threadsSheet()) return;
        if (!panel.contains(e.target) && !e.target.closest("dialog")) this.setThreadsOpen(false, false);
      });
    }

    // Pointer, wheel and keyboard

    localPoint(e) {
      const rect = this.canvas.getBoundingClientRect();
      return { x: e.clientX - rect.left, y: e.clientY - rect.top };
    }

    onPointerDown(e) {
      this.glide = null;
      this.keyCursor = null;
      this.canvas.focus({ preventScroll: true });
      try {
        this.canvas.setPointerCapture(e.pointerId);
      } catch {
        // Not a live pointer (some synthetic events); capture is only a nicety.
      }
      this.pointers.set(e.pointerId, this.localPoint(e));

      if (this.pointers.size === 2) {
        // A second finger: whatever the first started becomes a pinch.
        if (this.floating?.lifted) {
          // One turned or nudged stays lifted while zooming; one just grabbed goes back.
          if (!this.floating.standing) this.cancelFloating();
          this.drawing = null;
          this.press = null;
        } else {
          this.cancelStroke();
        }
        this.selDrag = null;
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

      const panning = e.button === 1 || (e.button === 0 && (this.spaceDown || this.tool === "hand"));
      if (panning) {
        this.gesture = { kind: "pan", last: this.localPoint(e) };
        this.updateCursor();
        e.preventDefault();
        return;
      }
      if (this.line && (e.button === 2 || (MAC && e.ctrlKey && e.button === 0))) {
        this.finishLine();
        return;
      }
      if (e.button !== 0) return;
      const cell = this.cellAt(e.clientX, e.clientY);
      this.trackPoint(e.clientX, e.clientY);
      // Alt and click picks up a colour without leaving the tool.
      if (e.altKey && !this.selecting() && !this.floating) {
        // With the Stamp, Alt and click chooses where to copy from instead.
        if (this.tool === "stamp") {
          this.setStampSource(cell);
          return;
        }
        const picked = this.pickAt(cell);
        if (picked >= 0) this.setColour(picked);
        return;
      }
      if (this.selecting() || this.floating) {
        if (this.selectDown(cell, e)) this.drawing = e.pointerId;
        return;
      }
      if (this.startTool(cell, e)) this.drawing = e.pointerId;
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
      if (this.trackPoint(e.clientX, e.clientY)) this.requestRender();
      if (this.selecting() || this.floating) {
        this.selectMove(c, e, this.drawing === e.pointerId);
      } else if (this.drawing === e.pointerId && this.backDrag) {
        this.moveBackEdit();
      } else if (this.drawing === e.pointerId && this.shapeDrag) {
        this.moveShape(c, e.shiftKey);
      } else if (this.drawing === e.pointerId && this.blendDrag) {
        this.moveBlend(c, e.shiftKey);
      } else if (this.drawing === e.pointerId && this.stroke) {
        const samples = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
        for (const s of samples.length ? samples : [e]) {
          this.trackPoint(s.clientX, s.clientY);
          this.continueStroke(this.cellAt(s.clientX, s.clientY));
        }
      }
      if (this.editingBack) this.updateCursor();
      if (!this.hover || this.hover.x !== c.x || this.hover.y !== c.y) {
        this.keyCursor = null;
        this.hover = c;
        this.showPosition(c);
        this.requestRender();
      }
    }

    onPointerUp(e) {
      this.pointers.delete(e.pointerId);
      if (this.drawing === e.pointerId) {
        this.drawing = null;
        if (this.selecting() || this.floating) this.selectUp(this.cellAt(e.clientX, e.clientY));
        else if (this.backDrag) this.commitBackEdit();
        else if (this.shapeDrag) this.commitShape();
        else if (this.blendDrag) this.commitBlend();
        else {
          if (this.stroke && !this.stroke.size && this.strokeLayers === this.layers) this.lockNote();
          if (this.stroke) this.finishStroke();
        }
        this.doneMarking = null;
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
        // Ctrl + scroll, and a trackpad pinch, which most browsers report the same way.
        // A mouse wheel notch is one zoom step; a pinch sends many small deltas.
        if (this.trackpadPinch) return; // Safari's pinch events are already doing it
        const p = this.localPoint(e);
        const delta = e.deltaY * unit;
        const factor = Math.abs(delta) >= 50 ? ZOOM_STEP ** -Math.sign(delta) : 2 ** (-delta * 0.02);
        this.glideZoom(p.x, p.y, factor);
      } else if (e.shiftKey && !e.deltaX) {
        this.panBy(-e.deltaY * unit, 0);
      } else {
        this.panBy(-e.deltaX * unit, -e.deltaY * unit);
      }
    }

    onKeyDown(e) {
      if (this.root.querySelector("dialog[open]")) return;
      const t = e.target;
      const mod = e.ctrlKey || e.metaKey;
      const typing =
        t.isContentEditable ||
        t.tagName === "TEXTAREA" ||
        (t.tagName === "SELECT" && !mod) || // Undo and the like still work from a dropdown
        (t.tagName === "INPUT" && !["checkbox", "radio", "button"].includes(t.type));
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
      if (mod && !e.altKey && ["a", "c", "x", "v"].includes(key)) {
        e.preventDefault();
        if (key === "a") this.selectAll();
        else if (key === "c") this.copySelection();
        else if (key === "x") this.cutSelection();
        else this.startPaste();
        return;
      }
      if (mod || e.altKey) return;

      const step = e.shiftKey ? 10 : 1;
      const moves = { arrowleft: [-step, 0], arrowright: [step, 0], arrowup: [0, -step], arrowdown: [0, step] };
      if (this.floating) {
        if (moves[key]) this.nudgeFloating(...moves[key]);
        else if (key === "enter") this.placeFloating();
        else if (key === "escape") this.cancelFloating();
        else if (key === "h") this.flipFloating(true);
        else if (key === "v") this.flipFloating(false);
        else if (key === "r") this.rotateFloating(!e.shiftKey);
        else if (key === " ") return this.onSpace(e, t);
        else return;
        e.preventDefault();
        return;
      }
      // Before the selection's keys: a line being drawn is what they're for.
      if (this.line && ["escape", "backspace", "delete"].includes(key)) {
        e.preventDefault();
        if (key === "escape") this.cancelLine();
        else this.removeLinePoint();
        return;
      }
      if (this.editingBack && this.backSel) {
        if (key === "delete" || key === "backspace") {
          e.preventDefault();
          if (this.backPoint === null) this.deleteBackLine();
          else this.deleteBackPoint();
          return;
        }
        if (key === "escape") {
          e.preventDefault();
          if (this.backDrag) this.cancelStroke();
          this.selectBack(this.backPoint === null ? null : this.backSel);
          this.say("");
          return;
        }
      }
      if (this.selection && this.selecting() && moves[key] && !this.selDrag && !this.lassoDrag) {
        e.preventDefault();
        this.floatSelection();
        this.nudgeFloating(...moves[key]);
        return;
      }
      if (this.selection && this.selecting() && key === "r") {
        e.preventDefault();
        this.rotateFloating(!e.shiftKey);
        return;
      }
      if (this.selection && (key === "delete" || key === "backspace")) {
        e.preventDefault();
        this.deleteSelection();
        return;
      }
      if (key === "escape" && (this.selection || this.selDrag || this.lassoDrag)) {
        e.preventDefault();
        this.clearSelection();
        return;
      }

      if (t === this.canvas && this.onCanvasKey(e, key)) {
        e.preventDefault();
        return;
      }
      if (e.key === " ") {
        this.onSpace(e, t);
        return;
      }
      if ((this.shapeDrag || this.blendDrag) && key === "escape") {
        e.preventDefault();
        this.shapeDrag = null;
        this.blendDrag = null;
        this.say("");
        this.requestRender();
        return;
      }
      if (this.line && key === "enter") {
        e.preventDefault();
        this.finishLine();
        return;
      }
      const tools = {
        p: "paint", e: "erase", f: "fill", i: "picker", s: "select", w: "wand", u: "shape",
        h: "half", q: "quarter", t: "three", b: "back", k: "knot", d: "done",
        n: "hand", o: "stamp", a: "text", l: "lasso", j: "blend",
      };
      const mirrors = ["off", "x", "y", "xy"];
      if (key === "b" && this.tool === "back") {
        this.setBackMode(this.backMode === "draw" ? "edit" : "draw");
      } else if (tools[key]) {
        this.setTool(tools[key]);
        if (tools[key] === "text") this.focusText();
      } else if (key === "m") this.setMirror(mirrors[(mirrors.indexOf(this.mirror) + 1) % mirrors.length]);
      else if (["1", "2", "3"].includes(key)) this.setBrush(Number(key));
      else if (key === "+" || key === "=") this.zoomBy(ZOOM_STEP);
      else if (key === "-" || key === "_") this.zoomBy(1 / ZOOM_STEP);
      else if (key === "0") this.fit();
      else if (e.key === "?") this.root.querySelector("[data-dialog=help]").showModal();
      else if (key === "g") {
        const box = this.root.querySelector("[data-control=grid]");
        box.checked = !box.checked;
        box.dispatchEvent(new Event("change"));
      } else if (key === "c" && !e.repeat) this.setComparing(true);
      else return;
      e.preventDefault();
    }

    /* Keyboard drawing on the focused canvas: arrows move a cursor (Shift: 10 squares),
     * Enter uses the current tool there. Backstitch and knots go on the cursor square's
     * top left corner; partial stitches in its top left quarter. */
    onCanvasKey(e, key) {
      const steps = { arrowleft: [-1, 0], arrowright: [1, 0], arrowup: [0, -1], arrowdown: [0, 1] };
      if (steps[key]) {
        const n = e.shiftKey ? 10 : 1;
        const from = this.keyCursor || this.hover || { x: 0, y: 0 };
        const c = this.clampCell({ x: from.x + steps[key][0] * n, y: from.y + steps[key][1] * n });
        this.moveKeyCursor(c);
        return true;
      }
      if (key !== "enter" || !this.keyCursor || this.selecting()) return false;
      const c = this.keyCursor;
      this.pointerFraction = { x: c.x, y: c.y, fx: 0.25, fy: 0.25 };
      this.hoverPoint = { x: c.x, y: c.y };
      if (this.editingBack) {
        this.backEditKey();
        return true;
      }
      if (this.tool === "shape" && this.shapeDrag) {
        // The second Enter finishes the shape the first one started.
        this.commitShape();
        this.describeCell(c);
        return true;
      }
      if (this.tool === "shape") {
        this.startTool(c, e);
        this.say("Move to the other end and press Enter to draw it; Esc cancels.");
        return true;
      }
      if (this.tool === "blend" && this.blendDrag) {
        this.commitBlend();
        return true;
      }
      if (this.tool === "blend") {
        if (this.startTool(c, e)) this.say("Move to where the second thread takes over and press Enter; Esc cancels.");
        return true;
      }
      if (this.startTool(c, e)) {
        const idle = !this.stroke.size && this.strokeLayers === this.layers;
        if (!(idle && this.lockNote())) this.describeCell(c);
        this.finishStroke();
      } else if (!["stamp", "text", "hand"].includes(this.tool)) {
        // Those three have said what happened, or have nothing to say.
        this.describeCell(c);
      }
      this.doneMarking = null;
      return true;
    }

    moveKeyCursor(c) {
      this.keyCursor = c;
      if (this.shapeDrag) this.moveShape(c, false);
      if (this.blendDrag) this.moveBlend(c, false);
      this.hover = c;
      this.hoverPoint = { x: c.x, y: c.y };
      this.showPosition(c);
      // Keep the cursor on screen.
      const size = this.cellCss();
      const rect = this.canvas.getBoundingClientRect();
      const margin = size * 2;
      const shift = (start, length) => {
        if (start < margin) return margin - start;
        if (start + size > length - margin) return length - margin - start - size;
        return 0;
      };
      const dx = shift(this.ox + c.x * size, rect.width);
      const dy = shift(this.oy + c.y * size, rect.height);
      this.ox += dx;
      this.oy += dy;
      if (dx || dy) this.viewMoved();
      else this.requestRender();
      this.describeCell(c);
    }

    describeCell(c) {
      const v = this.cells[c.y * this.w + c.x];
      const partial = this.partialAt.get(c.y * this.w + c.x);
      const t = v >= 0 ? this.palette[v] : partial ? this.palette[partial[0].s.t] : null;
      const what = t ? `${v >= 0 ? "" : "partial, "}${t.dmc} ${t.name}` : "empty";
      this.say(`Row ${c.y + 1}, column ${c.x + 1}: ${what}.`);
    }

    onSpace(e, target) {
      if (target.tagName === "BUTTON" && target.dataset.control === "compare") return;
      e.preventDefault();
      if (!this.spaceDown) {
        this.spaceDown = true;
        this.updateCursor();
      }
    }

    onKeyUp(e) {
      if (e.key === " ") {
        this.spaceDown = false;
        this.updateCursor();
      } else if (e.key.toLowerCase() === "c") {
        this.setComparing(false);
      }
    }

    // Selection, copy and paste

    say(text) {
      if (!this.messageEl) return;
      this.messageEl.textContent = text;
      // It floats over the pattern, so it goes once read, unless it says how to finish something.
      clearTimeout(this.messageTimer);
      if (!text) return;
      const clear = () => {
        const busy = this.floating || this.line || this.shapeDrag || this.blendDrag || this.stampArmed;
        if (busy) this.messageTimer = setTimeout(clear, MESSAGE_MS);
        else this.messageEl.textContent = "";
      };
      this.messageTimer = setTimeout(clear, MESSAGE_MS);
    }

    clampCell(c) {
      return { x: clamp(c.x, 0, this.w - 1), y: clamp(c.y, 0, this.h - 1) };
    }

    /** What a new selection does to the one there: Alt takes away, Shift adds. */
    selectMode(e) {
      return e.altKey ? "subtract" : e.shiftKey ? "add" : "replace";
    }

    /** Select the squares in `mask`, or add them to the selection, or take them out of it. */
    combineSelection(mask, mode) {
      const old = this.selection;
      if (mode === "subtract") {
        this.setSelectionMask(old && old.map((v, i) => (v && !mask[i] ? 1 : 0)));
      } else {
        this.setSelectionMask(mode === "add" && old ? old.map((v, i) => v | mask[i]) : mask);
      }
    }

    selectRect(x0, y0, x1, y1, mode = "replace") {
      const mask = new Uint8Array(this.w * this.h);
      for (let y = y0; y < y1; y++) mask.fill(1, y * this.w + x0, y * this.w + x1);
      this.combineSelection(mask, mode);
    }

    /** What the wand compares: a square's full stitch, or for a square of partial stitches
     * its first thread, kept apart from full stitches of that thread. */
    wandKeys() {
      const keys = Int16Array.from(this.cells);
      for (const [i, list] of this.partialAt) keys[i] = 1000 + list[0].s.t;
      return keys;
    }

    /** Select the squares like the one clicked: those touching it, or every one. */
    wandSelect(c, mode = "replace") {
      const keys = this.wandKeys();
      const start = c.y * this.w + c.x;
      const mask = new Uint8Array(this.w * this.h);
      if (this.wandEverywhere) {
        const k = keys[start];
        for (let i = 0; i < keys.length; i++) if (keys[i] === k) mask[i] = 1;
      } else {
        for (const i of floodRegion(keys, this.w, this.h, start)) mask[i] = 1;
      }
      this.combineSelection(mask, mode);
    }

    /** Select exactly the squares set in `mask` (null or empty selects nothing). */
    setSelectionMask(mask) {
      let bounds = null;
      if (mask) {
        for (let i = 0; i < mask.length; i++) {
          if (!mask[i]) continue;
          const x = i % this.w;
          const y = (i - x) / this.w;
          if (!bounds) bounds = { x0: x, y0: y, x1: x + 1, y1: y + 1 };
          else {
            bounds.x0 = Math.min(bounds.x0, x);
            bounds.y0 = Math.min(bounds.y0, y);
            bounds.x1 = Math.max(bounds.x1, x + 1);
            bounds.y1 = Math.max(bounds.y1, y + 1);
          }
        }
      }
      this.selection = bounds ? mask : null;
      this.selBounds = bounds;
      this.selectionChanged();
    }

    selectAll() {
      if (this.floating) return;
      if (!this.selecting()) this.setTool("select");
      this.selectRect(0, 0, this.w, this.h);
    }

    clearSelection() {
      this.selection = null;
      this.selBounds = null;
      this.selDrag = null;
      this.lassoDrag = null;
      this.selectionChanged();
    }

    /** Everything that wasn't selected, and nothing that was. */
    invertSelection() {
      if (!this.selection || this.floating) return;
      this.setSelectionMask(this.selection.map((v) => (v ? 0 : 1)));
    }

    /** One square more all round, or with `shrink` one fewer. */
    growSelection(shrink) {
      if (!this.selection || this.floating) return;
      this.setSelectionMask(growMask(this.selection, this.w, this.h, shrink));
    }

    /** Backstitch round the edge of the selection in the current thread: one undo step. */
    outlineSelection() {
      if (!this.selection || this.floating) return;
      if (!this.usable(this.colour)) {
        this.say("Choose a thread for the outline first.");
        return;
      }
      const t = this.colour;
      const key = (b) => `${b.t}:${b.points.join(";")}`;
      const have = new Set(this.layers.back.map(key));
      const lines = outlinePaths(this.selection, this.w, this.h)
        .map((points) => ({ t, points, ...this.strandsField("back") }))
        .filter((b) => !have.has(key(b)));
      if (!lines.length) {
        this.say("That outline is already there.");
        return;
      }
      this.beginStroke();
      this.setLayers(this.withLayers({ back: [...this.layers.back, ...lines] }));
      this.endStroke();
      const n = lines.reduce((sum, b) => sum + b.points.length - 1, 0);
      this.say(`Outlined in DMC ${this.palette[t].dmc}: ${n.toLocaleString("en-GB")} backstitches.`);
    }

    /** Select what the lasso went round, its own squares included. */
    lassoSelect(lasso) {
      this.combineSelection(enclosedMask(lasso.points, this.w, this.h), lasso.mode);
    }

    focusText() {
      const input = this.root.querySelector("[data-control=text-input]");
      // Not on a touch screen, where it would throw the keyboard over the pattern.
      if (input && matchMedia("(hover: hover) and (pointer: fine)").matches) input.select();
    }

    selectionChanged() {
      const b = this.selBounds;
      if (b) {
        let n = 0;
        for (const v of this.selection) n += v;
        this.say(`${b.x1 - b.x0} × ${b.y1 - b.y0} selected (${n.toLocaleString("en-GB")} squares)`);
      } else {
        this.say("");
      }
      this.updateControls();
      this.requestRender();
    }

    isSelected(c) {
      return !!this.selection && this.inGrid(c) && this.selection[c.y * this.w + c.x] === 1;
    }

    /** A grid point belongs to the cell below and right of it (the last row and column
     * keep the points on the grid's far edges). */
    pointSelected(x, y) {
      const cx = Math.min(Math.floor(x), this.w - 1);
      const cy = Math.min(Math.floor(y), this.h - 1);
      return this.selection[cy * this.w + cx] === 1;
    }

    /** Split the stitch layers by the selection: {inside, outside}, backstitch cut where it
     * leaves the selection (a segment is inside when both its ends are). */
    splitLayers() {
      const inside = {};
      const outside = {};
      for (const kind of PARTIAL_KINDS) {
        inside[kind] = [];
        outside[kind] = [];
        for (const s of this.layers[kind]) {
          (this.selection[s.y * this.w + s.x] ? inside : outside)[kind].push(s);
        }
      }
      inside.knot = [];
      outside.knot = [];
      for (const k of this.layers.knot) (this.pointSelected(k.x, k.y) ? inside : outside).knot.push(k);
      inside.back = [];
      outside.back = [];
      for (const line of this.layers.back) {
        const sel = line.points.map(([x, y]) => this.pointSelected(x, y));
        if (sel.every(Boolean)) {
          inside.back.push(line);
          continue;
        }
        if (!sel.some(Boolean)) {
          outside.back.push(line);
          continue;
        }
        // Runs of segments, each going to whichever side holds both its ends.
        let run = [line.points[0]];
        let runInside = null;
        const flush = () => {
          if (run.length > 1) (runInside ? inside : outside).back.push({ ...line, points: run });
        };
        for (let k = 1; k < line.points.length; k++) {
          const isIn = sel[k - 1] && sel[k];
          if (runInside !== null && isIn !== runInside) {
            flush();
            run = [line.points[k - 1]];
          }
          runInside = isIn;
          run.push(line.points[k]);
        }
        flush();
      }
      return { inside, outside };
    }

    layerStitchCount(layers) {
      let n = 0;
      for (const kind of [...PARTIAL_KINDS, "knot"]) n += layers[kind].length;
      for (const b of layers.back) n += b.points.length - 1;
      return n;
    }

    /** The selected cells as a clip. With `local`, cells hold palette indices (for moving
     * within this pattern); otherwise indices into the clip's own list of threads. */
    clipFromSelection(local) {
      const { x0, y0, x1, y1 } = this.selBounds;
      const w = x1 - x0;
      const h = y1 - y0;
      const cells = new Int16Array(w * h).fill(OUTSIDE);
      const threads = [];
      const index = new Map();
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const i = (y0 + y) * this.w + (x0 + x);
          if (!this.selection[i]) continue;
          let v = this.cells[i];
          if (v >= 0 && !local) {
            if (!index.has(v)) {
              const t = this.palette[v];
              index.set(v, threads.length);
              threads.push({ dmc: t.dmc, name: t.name, hex: t.hex });
            }
            v = index.get(v);
          }
          cells[y * w + x] = v;
        }
      }
      const ref = (t) => {
        if (local) return t;
        if (!index.has(t)) {
          const th = this.palette[t];
          index.set(t, threads.length);
          threads.push({ dmc: th.dmc, name: th.name, hex: th.hex });
        }
        return index.get(t);
      };
      const { inside } = this.splitLayers();
      const clip = { w, h, cells, threads, x: x0, y: y0, local: !!local };
      for (const kind of PARTIAL_KINDS) {
        clip[kind] = inside[kind].map((s) => ({ ...s, x: s.x - x0, y: s.y - y0, t: ref(s.t) }));
      }
      clip.knot = inside.knot.map((k) => ({ ...k, x: k.x - x0, y: k.y - y0, t: ref(k.t) }));
      clip.back = inside.back.map((b) => ({
        ...b,
        t: ref(b.t),
        points: b.points.map(([x, y]) => [x - x0, y - y0]),
      }));
      return clip;
    }

    /** Remove every stitch type inside the selection (within the current stroke). */
    clearSelectedLayers() {
      const { inside, outside } = this.splitLayers();
      if (this.layerStitchCount(inside)) this.setLayers(outside);
    }

    readClipboard() {
      try {
        const raw = sessionStorage.getItem(CLIPBOARD_KEY);
        if (!raw) return null;
        const c = JSON.parse(raw);
        const clip = { ...c, cells: Int16Array.from(c.cells) };
        for (const kind of LAYER_KINDS) clip[kind] = Array.isArray(c[kind]) ? c[kind] : [];
        return clip;
      } catch {
        return null;
      }
    }

    copySelection() {
      if (!this.selection || this.floating) return false;
      const clip = this.clipFromSelection(false);
      let stitches = this.layerStitchCount(clip);
      for (const v of clip.cells) if (v >= 0) stitches++;
      try {
        sessionStorage.setItem(
          CLIPBOARD_KEY,
          JSON.stringify({ ...clip, cells: Array.from(clip.cells), from: this.url }),
        );
      } catch {
        this.say("The browser wouldn't keep the copy; try a smaller selection.");
        return false;
      }
      this.clipAvailable = true;
      this.say(`Copied ${clip.w} × ${clip.h} (${stitches.toLocaleString("en-GB")} stitches).`);
      this.updateControls();
      return true;
    }

    /** Every selected cell emptied, as one undo step. */
    clearSelectedCells() {
      this.beginStroke();
      for (let i = 0; i < this.selection.length; i++) {
        if (this.selection[i]) this.setCell(i, NO_STITCH);
      }
      this.clearSelectedLayers();
      this.endStroke();
    }

    cutSelection() {
      if (!this.copySelection()) return;
      this.clearSelectedCells();
    }

    deleteSelection() {
      if (!this.selection || this.floating) return;
      this.clearSelectedCells();
    }

    startPaste() {
      const clip = this.readClipboard();
      if (!clip || this.floating) return;
      if (!this.selecting()) this.setTool("select");
      // Same place it came from, if it's this pattern and it still fits; else top left of view.
      let x = clip.x;
      let y = clip.y;
      if (clip.from !== this.url || x + clip.w > this.w || y + clip.h > this.h) {
        const size = this.cellCss();
        x = clamp(Math.floor(-this.ox / size) + 1, 0, Math.max(0, this.w - clip.w));
        y = clamp(Math.floor(-this.oy / size) + 1, 0, Math.max(0, this.h - clip.h));
      }
      this.floating = {
        clip,
        x,
        y,
        ax: Math.floor(clip.w / 2),
        ay: Math.floor(clip.h / 2),
        lifted: false,
      };
      this.say("Click or press Enter to place. Arrows nudge, H and V flip, R turns, Esc cancels.");
      this.updateControls();
      this.requestRender();
    }

    /** Lift the selection to move it: its cells are emptied now, inside the step that places it. */
    liftSelection(grab) {
      const clip = this.clipFromSelection(true);
      this.beginStroke();
      for (let i = 0; i < this.selection.length; i++) {
        if (this.selection[i]) this.setCell(i, NO_STITCH);
      }
      this.clearSelectedLayers();
      this.floating = {
        clip,
        origin: clip, // as lifted, so Cancel can select the same squares again
        x: clip.x,
        y: clip.y,
        ax: grab.x - clip.x,
        ay: grab.y - clip.y,
        lifted: true,
      };
      this.selection = null;
      this.selBounds = null;
      this.updateControls();
      this.requestRender();
    }

    /** Put down a selection that is still lifted, before anything that would otherwise see the
     * pattern without it: a save, another change, leaving the page. */
    settle() {
      if (this.floating?.lifted) this.placeFloating();
    }

    moveFloatingTo(c) {
      const f = this.floating;
      const x = c.x - f.ax;
      const y = c.y - f.ay;
      if (x === f.x && y === f.y) return;
      f.x = x;
      f.y = y;
      this.requestRender();
    }

    nudgeFloating(dx, dy) {
      const f = this.floating;
      // Keep at least one cell on the grid so it can't be lost off the edge.
      f.x = clamp(f.x + dx, 1 - f.clip.w, this.w - 1);
      f.y = clamp(f.y + dy, 1 - f.clip.h, this.h - 1);
      this.requestRender();
    }

    /** Flip and Rotate work on a selection that isn't moving yet by lifting it where it is. */
    floatSelection() {
      if (this.floating) return this.floating;
      if (!this.selection) return null;
      const b = this.selBounds;
      this.liftSelection({ x: Math.floor((b.x0 + b.x1 - 1) / 2), y: Math.floor((b.y0 + b.y1 - 1) / 2) });
      this.floating.standing = true;
      this.say("Turn or flip it again, drag or nudge it, then click or press Enter to place. Esc puts it back.");
      return this.floating;
    }

    rotateFloating(cw) {
      const f = this.floatSelection();
      if (!f) return;
      const { w, h } = f.clip;
      f.clip = rotateClip(f.clip, cw);
      // Turn about the middle, so it stays where it was.
      f.x += Math.floor((w - h) / 2);
      f.y += Math.floor((h - w) / 2);
      [f.ax, f.ay] = cw ? [h - 1 - f.ay, f.ax] : [f.ay, w - 1 - f.ax];
      this.updateControls();
      this.requestRender();
    }

    flipFloating(horizontal) {
      const f = this.floatSelection();
      if (!f) return;
      f.clip = flipClip(f.clip, horizontal);
      if (horizontal) f.ax = f.clip.w - 1 - f.ax;
      else f.ay = f.clip.h - 1 - f.ay;
      this.updateControls();
      this.requestRender();
    }

    cancelFloating() {
      const f = this.floating;
      if (!f) return;
      this.floating = null;
      if (f.lifted) {
        // Put the stitches back where they were and select them again.
        this.cancelStroke();
        this.selectClipCells(f.origin, f.origin.x, f.origin.y);
      }
      this.say("");
      this.updateControls();
      this.requestRender();
    }

    selectClipCells(clip, x, y) {
      this.selection = new Uint8Array(this.w * this.h);
      let bounds = null;
      for (let cy = 0; cy < clip.h; cy++) {
        for (let cx = 0; cx < clip.w; cx++) {
          const tx = x + cx;
          const ty = y + cy;
          if (clip.cells[cy * clip.w + cx] === OUTSIDE || tx < 0 || ty < 0 || tx >= this.w || ty >= this.h) continue;
          this.selection[ty * this.w + tx] = 1;
          bounds = bounds
            ? { x0: Math.min(bounds.x0, tx), y0: Math.min(bounds.y0, ty), x1: Math.max(bounds.x1, tx + 1), y1: Math.max(bounds.y1, ty + 1) }
            : { x0: tx, y0: ty, x1: tx + 1, y1: ty + 1 };
        }
      }
      this.selBounds = bounds;
      if (!bounds) this.selection = null;
    }

    /** Threads to use for a pasted clip: the same DMC if the pattern has it or it is owned,
     * else the nearest owned thread (CIEDE2000). Returns {map, steps, notes}. */
    mapClipThreads(clip) {
      const map = new Int16Array(clip.threads.length);
      const steps = [];
      const notes = [];
      const shades = this.data.addable;
      const owned = (dmc) => this.owned === null || this.owned.has(dmc);
      const nearestIn = (hex, list) => {
        const lab = hexToLab(hex);
        let best = null;
        let bestD = Infinity;
        for (const item of list) {
          const d = deltaE2000(lab, item.lab || (item.lab = hexToLab(item.hex)));
          if (d < bestD) {
            bestD = d;
            best = item;
          }
        }
        return best;
      };
      const activeList = () =>
        this.palette.map((t, i) => ({ i, hex: t.hex, dmc: t.dmc })).filter((t) => !this.palette[t.i].removed);
      clip.threads.forEach((t, k) => {
        // Already in this pattern: always fine, owned or not.
        const here = this.palette.findIndex((p) => p.dmc === t.dmc && !p.removed);
        if (here >= 0) {
          map[k] = here;
          return;
        }
        let shade = null;
        if (owned(t.dmc)) shade = shades.find((s) => s.dmc === t.dmc) || t;
        else {
          shade = nearestIn(t.hex, shades);
          if (shade) notes.push(`DMC ${t.dmc} isn't in your inventory, so DMC ${shade.dmc} was used.`);
        }
        const inPattern = shade && this.palette.findIndex((p) => p.dmc === shade.dmc && !p.removed);
        if (shade && inPattern >= 0) {
          map[k] = inPattern;
          return;
        }
        const added = shade && this.ensureThread(shade);
        if (added) {
          map[k] = added.index;
          if (added.step) steps.push(added.step);
          return;
        }
        // At the thread limit (or nothing owned): the nearest thread already in the pattern.
        const near = nearestIn(t.hex, activeList());
        map[k] = near ? near.i : NO_STITCH;
        if (near) {
          notes.push(`No room for DMC ${shade ? shade.dmc : t.dmc} (60 threads at most), so DMC ${near.dmc} was used.`);
        }
      });
      return { map, steps, notes };
    }

    placeFloating() {
      const f = this.floating;
      if (!f) return;
      const { clip } = f;
      let mapping = { map: null, steps: [], notes: [] };
      if (!f.lifted) {
        mapping = this.mapClipThreads(clip);
        this.beginStroke();
      }
      let dropped = 0;
      for (let cy = 0; cy < clip.h; cy++) {
        for (let cx = 0; cx < clip.w; cx++) {
          const v = clip.cells[cy * clip.w + cx];
          if (v === OUTSIDE) continue;
          const tx = f.x + cx;
          const ty = f.y + cy;
          if (tx < 0 || ty < 0 || tx >= this.w || ty >= this.h) {
            if (v >= 0) dropped++;
            continue;
          }
          const i = ty * this.w + tx;
          if (v === NO_STITCH) {
            if (this.pasteErases) this.setCell(i, NO_STITCH);
          } else {
            this.setCell(i, mapping.map ? mapping.map[v] : v);
          }
        }
      }
      // The other stitch types, moved and renumbered; whatever falls off the grid is dropped.
      const t = (v) => (mapping.map ? mapping.map[v] : v);
      const onGrid = (x, y) => x >= 0 && y >= 0 && x <= this.w && y <= this.h;
      for (const kind of PARTIAL_KINDS) {
        for (const st of clip[kind] || []) {
          const x = st.x + f.x;
          const y = st.y + f.y;
          if (x < 0 || y < 0 || x >= this.w || y >= this.h) {
            dropped++;
            continue;
          }
          this.addPartial(kind, { ...st, x, y, t: t(st.t) });
        }
      }
      const knots = [];
      for (const k of clip.knot || []) {
        const x = k.x + f.x;
        const y = k.y + f.y;
        if (!onGrid(x, y)) dropped++;
        else if (!this.layers.knot.some((q) => q.x === x && q.y === y)) knots.push({ ...k, x, y, t: t(k.t) });
      }
      const lines = [];
      for (const b of clip.back || []) {
        const pts = b.points.map(([x, y]) => [x + f.x, y + f.y]);
        if (pts.every(([x, y]) => onGrid(x, y))) lines.push({ ...b, t: t(b.t), points: pts });
        else dropped += b.points.length - 1;
      }
      if (knots.length || lines.length) {
        this.setLayers(
          this.withLayers({ knot: [...this.layers.knot, ...knots], back: [...this.layers.back, ...lines] }),
        );
      }
      // One undo step: any threads added, then the stitches.
      this.endStroke(mapping.steps);
      this.floating = null;
      // A paste or move stays selected, ready to move again; lettering is simply down.
      if (f.text) this.clearSelection();
      else this.selectClipCells(clip, f.x, f.y);
      const notes = [...mapping.notes];
      if (dropped) {
        notes.push(`${dropped.toLocaleString("en-GB")} stitch${dropped === 1 ? "" : "es"} fell outside the grid and ${dropped === 1 ? "was" : "were"} left out.`);
      }
      this.say(notes.join(" ") || (f.lifted ? "Moved." : f.text ? "Text placed." : "Pasted."));
      this.updateControls();
      this.requestRender();
    }

    selectDown(c, e) {
      const f = this.floating;
      if (f) {
        // Grab the floating clip where it was touched; a tap without moving places it.
        f.ax = c.x - f.x;
        f.ay = c.y - f.y;
        this.press = { x: c.x, y: c.y, moved: false };
        return true;
      }
      const mode = this.selectMode(e);
      if (mode === "replace" && this.isSelected(c)) {
        this.press = { x: c.x, y: c.y, moved: false };
        this.liftSelection(c);
        return true;
      }
      if (this.tool === "wand") {
        if (this.inGrid(c)) this.wandSelect(c, mode);
        else if (mode === "replace") this.clearSelection();
        return false;
      }
      const start = this.clampCell(c);
      this.pressAt = { x: e.clientX, y: e.clientY, moved: false };
      if (this.tool === "lasso") {
        this.lassoDrag = { points: [[start.x, start.y]], mode };
        this.requestRender();
        return true;
      }
      this.selDrag = { sx: start.x, sy: start.y, ex: start.x, ey: start.y, mode };
      this.requestRender();
      return true;
    }

    selectMove(c, e, pressed) {
      if (!this.hover || this.hover.x !== c.x || this.hover.y !== c.y) this.requestRender();
      const f = this.floating;
      if (f) {
        // A mouse carries the paste around; a finger or pen drags it.
        if (pressed || (e.pointerType === "mouse" && !f.lifted)) this.moveFloatingTo(c);
        if (pressed && this.press && (c.x !== this.press.x || c.y !== this.press.y)) this.press.moved = true;
        return;
      }
      const from = this.pressAt;
      if (pressed && from && Math.hypot(e.clientX - from.x, e.clientY - from.y) >= CLICK_PX) from.moved = true;
      if (pressed && this.selDrag) {
        const end = this.clampCell(c);
        this.selDrag.ex = end.x;
        this.selDrag.ey = end.y;
      }
      if (pressed && this.lassoDrag) {
        const end = this.clampCell(c);
        const points = this.lassoDrag.points;
        const [lx, ly] = points[points.length - 1];
        if (lx !== end.x || ly !== end.y) {
          points.push(...lineCells(lx, ly, end.x, end.y).slice(1));
          this.requestRender();
        }
      }
    }

    selectUp(c) {
      const press = this.press;
      this.press = null;
      const f = this.floating;
      if (f) {
        if (f.lifted && !f.standing) {
          if (press && !press.moved) {
            // A click inside the selection without dragging: put it back and deselect, or
            // with the wand, select by that square afresh.
            this.cancelFloating();
            if (this.tool === "wand") this.wandSelect(press);
            else this.clearSelection();
          } else {
            this.placeFloating();
          }
        } else if (press && !press.moved) {
          this.moveFloatingTo(c);
          this.placeFloating();
        }
        return;
      }
      const lasso = this.lassoDrag;
      const d = this.selDrag;
      const clicked = !this.pressAt?.moved;
      this.pressAt = null;
      this.lassoDrag = null;
      this.selDrag = null;
      // A click selects nothing: it lets go of the selection. With Shift or Alt it adds or
      // takes away the one square.
      if (clicked && (lasso || d)?.mode === "replace") {
        this.clearSelection();
        return;
      }
      if (lasso) {
        this.lassoSelect(lasso);
        return;
      }
      if (!d) return;
      this.selectRect(
        Math.min(d.sx, d.ex),
        Math.min(d.sy, d.ey),
        Math.max(d.sx, d.ex) + 1,
        Math.max(d.sy, d.ey) + 1,
        d.mode,
      );
    }

    sizeLabel(text, x, y) {
      const ctx = this.ctx;
      const dpr = this.dpr;
      ctx.font = `600 ${Math.round(12 * dpr)}px system-ui, sans-serif`;
      const pad = 4 * dpr;
      const w = ctx.measureText(text).width + 2 * pad;
      const h = 18 * dpr;
      const top = Math.max(0, y - h - 2 * dpr);
      ctx.fillStyle = "rgba(20, 20, 20, 0.85)";
      ctx.fillRect(x, top, w, h);
      ctx.fillStyle = "#FFFFFF";
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      ctx.fillText(text, x + pad, top + h / 2);
    }

    dashedPath(draw) {
      const ctx = this.ctx;
      const lw = Math.max(1, Math.round(1.5 * this.dpr));
      ctx.lineWidth = lw;
      ctx.beginPath();
      draw(ctx);
      ctx.setLineDash([]);
      ctx.strokeStyle = "#FFFFFF";
      ctx.stroke();
      ctx.setLineDash([5 * this.dpr, 4 * this.dpr]);
      ctx.strokeStyle = "#111111";
      ctx.stroke();
      ctx.setLineDash([]);
    }

    drawSelection(gx, gy) {
      const d = this.selDrag;
      if (d) {
        const x0 = Math.min(d.sx, d.ex);
        const y0 = Math.min(d.sy, d.ey);
        const x1 = Math.max(d.sx, d.ex) + 1;
        const y1 = Math.max(d.sy, d.ey) + 1;
        this.dashedPath((ctx) => ctx.rect(gx(x0), gy(y0), gx(x1) - gx(x0), gy(y1) - gy(y0)));
        this.sizeLabel(`${x1 - x0} × ${y1 - y0}`, gx(x0), gy(y0));
      }
      const lasso = this.lassoDrag;
      if (lasso) {
        this.dashedPath((ctx) => {
          lasso.points.forEach(([x, y], k) => {
            if (k) ctx.lineTo(gx(x + 0.5), gy(y + 0.5));
            else ctx.moveTo(gx(x + 0.5), gy(y + 0.5));
          });
          if (lasso.points.length > 2) ctx.closePath();
        });
      }
      const b = this.selBounds;
      if (!b || this.floating) return;
      const sel = this.selection;
      const w = this.w;
      const cs = this.cellCss() * this.dpr;
      // Only the part on screen.
      const vx0 = clamp(Math.floor(-this.ox * this.dpr / cs) - 1, b.x0, b.x1);
      const vy0 = clamp(Math.floor(-this.oy * this.dpr / cs) - 1, b.y0, b.y1);
      const vx1 = clamp(Math.ceil((this.canvas.width - this.ox * this.dpr) / cs) + 1, b.x0, b.x1);
      const vy1 = clamp(Math.ceil((this.canvas.height - this.oy * this.dpr) / cs) + 1, b.y0, b.y1);
      const on = (x, y) => x >= 0 && y >= 0 && x < w && y < this.h && sel[y * w + x] === 1;
      this.dashedPath((ctx) => {
        for (let y = vy0; y < vy1; y++) {
          for (let x = vx0; x < vx1; x++) {
            if (!sel[y * w + x]) continue;
            if (!on(x, y - 1)) { ctx.moveTo(gx(x), gy(y)); ctx.lineTo(gx(x + 1), gy(y)); }
            if (!on(x, y + 1)) { ctx.moveTo(gx(x), gy(y + 1)); ctx.lineTo(gx(x + 1), gy(y + 1)); }
            if (!on(x - 1, y)) { ctx.moveTo(gx(x), gy(y)); ctx.lineTo(gx(x), gy(y + 1)); }
            if (!on(x + 1, y)) { ctx.moveTo(gx(x + 1), gy(y)); ctx.lineTo(gx(x + 1), gy(y + 1)); }
          }
        }
      });
      if (!d) this.sizeLabel(`${b.x1 - b.x0} × ${b.y1 - b.y0}`, gx(b.x0), gy(b.y0));
    }

    drawFloating(gx, gy) {
      const f = this.floating;
      if (!f) return;
      const { clip } = f;
      const ctx = this.ctx;
      const colours = f.lifted ? this.palette.map((t) => t.hex) : clip.threads.map((t) => t.hex);
      ctx.globalAlpha = 0.85;
      for (let cy = 0; cy < clip.h; cy++) {
        const y = f.y + cy;
        if (y < 0 || y >= this.h) continue;
        for (let cx = 0; cx < clip.w; cx++) {
          const x = f.x + cx;
          const v = clip.cells[cy * clip.w + cx];
          if (x < 0 || x >= this.w || v === OUTSIDE) continue;
          if (v === NO_STITCH) {
            if (!this.pasteErases) continue;
            ctx.fillStyle = `rgb(${this.fabric.join(",")})`;
          } else {
            ctx.fillStyle = colours[v];
          }
          ctx.fillRect(gx(x), gy(y), gx(x + 1) - gx(x), gy(y + 1) - gy(y));
        }
      }
      const hexOf = (t) => colours[t] || "#000";
      this.drawLayers(-1, -1, this.w + 1, this.h + 1, gx, gy, clip, f.x, f.y, hexOf);
      ctx.globalAlpha = 1;
      const x0 = f.x;
      const y0 = f.y;
      this.dashedPath((c) => c.rect(gx(x0), gy(y0), gx(x0 + clip.w) - gx(x0), gy(y0 + clip.h) - gy(y0)));
      this.sizeLabel(`${clip.w} × ${clip.h}`, gx(x0), gy(y0));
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
        palette: this.savedThreads().map((t) => ({ dmc: t.dmc, name: t.name, hex: t.hex, symbol: t.symbol })),
        full: this.compactCells(),
        layers: this.compactLayers(),
        strands: { ...this.strands },
        grid: { width: this.w, height: this.h },
        done: this.doneList(),
        frame: this.savedFrame(),
      };
    }

    /** The threads still in the pattern, in the thread list's order: the palette as saved. */
    savedThreads() {
      return this.order.map((i) => this.palette[i]).filter((t) => !t.removed);
    }

    doneList() {
      const out = [];
      for (let i = 0; i < this.done.length; i++) if (this.done[i]) out.push(i);
      return out;
    }

    /** The photo's frame, or null when it covers the grid exactly. */
    savedFrame() {
      if (!this.hasPicture) return null; // a blank canvas has no picture to place
      const [x, y, w, h] = this.frame;
      return x === 0 && y === 0 && w === this.w && h === this.h ? null : [...this.frame];
    }

    /** The other stitch types with thread indices renumbered as saving renumbers them. */
    compactLayers() {
      const remap = this.remap();
      const out = {};
      for (const kind of LAYER_KINDS) {
        out[kind] = this.layers[kind].map((s) => ({ ...s, t: remap[s.t] }));
      }
      return out;
    }

    /** Palette index -> index in the saved palette (the thread list's order, removed threads
     * left out). */
    remap() {
      const remap = new Int16Array(this.palette.length).fill(NO_STITCH);
      let n = 0;
      for (const i of this.order) if (!this.palette[i].removed) remap[i] = n++;
      return remap;
    }

    compactCells() {
      const remap = this.remap();
      return Array.from(this.cells, (v) => (v >= 0 ? remap[v] : NO_STITCH));
    }

    scheduleDraft() {
      if (this.draftTimer) return;
      this.draftTimer = setTimeout(() => {
        this.draftTimer = null;
        // Not while a selection is lifted: the draft would have a hole in it.
        if (this.floating?.lifted) this.scheduleDraft();
        else if (this.edits !== this.savedEdits) this.writeDraft();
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
      const grid = draft?.grid || doc.grid;
      const fits =
        draft &&
        draft.base === doc.modified &&
        Array.isArray(draft.palette) &&
        Array.isArray(draft.full) &&
        Number.isInteger(grid.width) &&
        Number.isInteger(grid.height) &&
        draft.full.length === grid.width * grid.height &&
        draft.full.every((v) => Number.isInteger(v) && v >= NO_STITCH && v < draft.palette.length) &&
        draft.layers &&
        LAYER_KINDS.every((k) => Array.isArray(draft.layers[k])) &&
        draft.strands;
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
      this.settle();
      if (this.stroke) this.endStroke();
      const edits = this.edits;
      if (edits === this.savedEdits && !this.viewChanged) return;
      this.saving = true;
      this.updateControls();
      this.setStatus("Saving…");
      const body = { view: this.view() };
      if (edits !== this.savedEdits) {
        // Only the threads still in the pattern, renumbered in order.
        body.palette = this.savedThreads().map((t) => ({ dmc: t.dmc, symbol: t.symbol }));
        body.full = this.compactCells();
        body.stitches = this.compactLayers();
        body.strands = { ...this.strands };
        body.grid = { width: this.w, height: this.h };
        body.done = this.doneList();
        // The stitcher's own date, so the progress log follows their clock, not the server's.
        const now = new Date();
        const pad = (n) => String(n).padStart(2, "0");
        body.day = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
        body.frame = this.savedFrame();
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

  window.CrossStitchedEditor = {
    brushCells,
    lineCells,
    floodRegion,
    inkFor,
    hexToLab,
    deltaE2000,
    flipClip,
    flipStitch,
    rotateClip,
    rotateStitch,
    shapeCells,
    constrainEnd,
    mirrorFlips,
    dmcOrder,
    colourKey,
    cornersOf,
    cornerAt,
    longLegFor,
    snapHalf,
    segmentCrossesRect,
    enclosedMask,
    growMask,
    outlinePaths,
    blendPicksSecond,
    textCells,
    TEXT_SIZES,
    Editor,
  };

  const root = document.querySelector("[data-editor]");
  if (root) {
    const editor = new Editor(root);
    window.crossStitchedEditor = editor;
    editor.load().catch((err) => {
      root.querySelector("[data-save-status]").textContent = err.message;
    });
  }
})();
