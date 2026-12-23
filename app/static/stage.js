// The picture stage on the new pattern and pattern pages.
//
// A stage shows one picture at a time: the original, or the stitched version
// (the live preview, or the finished pattern). On the new pattern page the
// original carries a marquee: drag over the photo to draw a crop, drag inside
// it to move it, drag a handle to resize it. The crop goes into the settings
// form as percentages off each edge, and the form's change event asks htmx
// for a new preview, which the server places exactly over the crop.
//
// Plain JavaScript, no build step. Loaded on every page (htmx swaps pages
// without reloading scripts), so it sets up any stage it finds.

(() => {
  "use strict";

  const KEEP = 5; // percent of the picture a crop keeps each way, as the server insists
  const SIDES = ["left", "top", "right", "bottom"];

  const clamp = (value, low, high) => Math.min(Math.max(value, low), high);
  const tidy = (value) => Math.round(value * 10) / 10;

  function setUpAll(root) {
    for (const stage of root.querySelectorAll("[data-stage]")) {
      if (stage.dataset.ready) continue;
      stage.dataset.ready = "true";
      setUpToggle(stage);
      if (stage.querySelector("[data-marquee]")) setUpCrop(stage);
      if (stage.querySelector("[data-zoom]")) setUpZoom(stage);
      if (document.querySelector("[data-background]")) setUpBackground(stage);
    }
  }

  // Removing the background on the new pattern page: press the button, then
  // click the backdrop in the preview. Each click is kept as a place in the
  // photo (percent from its top left) in the settings form, and the server
  // leaves out the squares joined to it that are close to its colour.
  function setUpBackground(stage) {
    const field = document.querySelector("[data-background]");
    const frame = stage.querySelector("[data-frame]");
    const input = field.querySelector("[data-bg-input]");
    const pick = field.querySelector("[data-bg-pick]");
    const clear = field.querySelector("[data-bg-clear]");
    const amount = field.querySelector("[data-bg-amount]");
    const form = input.form;
    const LIMIT = 12; // as the server allows
    if (!frame || !form) return;

    const points = () => input.value.split(";").filter(Boolean);

    function show() {
      const n = points().length;
      clear.hidden = n === 0;
      amount.hidden = n === 0;
      pick.textContent = stage.classList.contains("is-picking")
        ? "Done"
        : n
          ? "Remove more"
          : "Remove the background";
    }

    function setPicking(on) {
      stage.classList.toggle("is-picking", on);
      pick.setAttribute("aria-pressed", String(on));
      if (on) stage.querySelector('[data-view-button="preview"]')?.click();
      show();
    }

    function commit(value) {
      input.value = value;
      show();
      form.dispatchEvent(new Event("change", { bubbles: true }));
    }

    pick.addEventListener("click", () => setPicking(!stage.classList.contains("is-picking")));
    clear.addEventListener("click", () => {
      setPicking(false);
      commit("");
    });
    // Looking at the original means cropping, not picking.
    for (const button of stage.querySelectorAll("[data-view-button]")) {
      if (button.dataset.viewButton !== "preview") button.addEventListener("click", () => setPicking(false));
    }
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && stage.isConnected) setPicking(false);
    });

    frame.addEventListener("click", (event) => {
      if (!stage.classList.contains("is-picking")) return;
      const preview = frame.querySelector(".frame-preview");
      if (!preview || preview.hidden) return;
      const inside = preview.getBoundingClientRect();
      if (
        event.clientX < inside.left ||
        event.clientX > inside.right ||
        event.clientY < inside.top ||
        event.clientY > inside.bottom
      ) {
        return;
      }
      const box = frame.getBoundingClientRect();
      const x = clamp(((event.clientX - box.left) / box.width) * 100, 0, 100);
      const y = clamp(((event.clientY - box.top) / box.height) * 100, 0, 100);
      const next = [...points(), `${Math.round(x * 100) / 100},${Math.round(y * 100) / 100}`];
      commit(next.slice(-LIMIT).join(";"));
    });

    show();
  }

  function setUpToggle(stage) {
    const buttons = stage.querySelectorAll("[data-view-button]");
    for (const button of buttons) {
      button.addEventListener("click", () => {
        stage.dataset.view = button.dataset.viewButton;
        for (const b of buttons) b.setAttribute("aria-pressed", String(b === button));
        // A picture that takes a moment to draw is only fetched once it is asked for.
        for (const img of stage.querySelectorAll(`img[data-src][data-for-view="${stage.dataset.view}"]`)) {
          img.src = img.dataset.src;
          img.removeAttribute("data-src");
        }
      });
    }
  }

  // The stitched picture on the pattern page: click or pinch to look closer, drag to move
  // about. Close up, a larger picture is fetched, so each cross is drawn in full.
  const STITCH_PX = 22; // how large a stitch gets at the closest zoom, in CSS pixels
  const ZOOM_STEP = 2;

  // Keep a zoomed picture covering its box: `at` is its top left, in the box's pixels.
  function keepInside(view, box) {
    const zoom = clamp(view.zoom, 1, view.most);
    return {
      ...view,
      zoom,
      x: clamp(view.x, box.width * (1 - zoom), 0),
      y: clamp(view.y, box.height * (1 - zoom), 0),
    };
  }

  // Zoom to `zoom`, holding the point (px, py) of the box still.
  function zoomAbout(view, box, zoom, px, py) {
    const next = clamp(zoom, 1, view.most);
    const k = next / view.zoom;
    return keepInside({ ...view, zoom: next, x: px - (px - view.x) * k, y: py - (py - view.y) * k }, box);
  }

  function setUpZoom(stage) {
    const cloth = stage.querySelector("[data-zoom]");
    const img = cloth.querySelector("img");
    const zoomIn = stage.querySelector("[data-zoom-in]");
    const zoomOut = stage.querySelector("[data-zoom-out]");
    const fit = stage.querySelector("[data-zoom-fit]");
    const stitches = Number(cloth.dataset.stitches) || 100;
    let view = { zoom: 1, x: 0, y: 0, most: 2 };
    const pointers = new Map();
    let moved = false;
    let pinch = null;

    const box = () => cloth.getBoundingClientRect();

    function show(next) {
      const b = box();
      view = keepInside({ ...next, most: Math.max(2, (STITCH_PX * stitches) / (b.width || 1)) }, b);
      img.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.zoom})`;
      cloth.classList.toggle("is-zoomed", view.zoom > 1);
      cloth.dataset.zoomLevel = String(Math.round(view.zoom * 100) / 100);
      if (zoomOut) zoomOut.disabled = view.zoom <= 1;
      if (fit) fit.disabled = view.zoom <= 1;
      if (zoomIn) zoomIn.disabled = view.zoom >= view.most;
      // Close up, swap in the larger picture once it has arrived.
      if (view.zoom > 1.2 && img.dataset.detailSrc && !img.dataset.src) {
        const detail = new Image();
        const src = img.dataset.detailSrc;
        img.removeAttribute("data-detail-src");
        detail.addEventListener("load", () => {
          img.src = src;
        });
        detail.src = src;
      }
    }

    function zoomBy(factor, px, py) {
      const b = box();
      show(zoomAbout(view, b, view.zoom * factor, px ?? b.width / 2, py ?? b.height / 2));
    }

    zoomIn?.addEventListener("click", () => zoomBy(ZOOM_STEP));
    zoomOut?.addEventListener("click", () => zoomBy(1 / ZOOM_STEP));
    fit?.addEventListener("click", () => show({ ...view, zoom: 1, x: 0, y: 0 }));

    cloth.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
      if (pointers.size === 1) moved = false;
      pinch = null;
      cloth.setPointerCapture(event.pointerId);
    });

    cloth.addEventListener("pointermove", (event) => {
      const last = pointers.get(event.pointerId);
      if (!last) return;
      const here = { x: event.clientX, y: event.clientY };
      pointers.set(event.pointerId, here);
      const b = box();
      if (pointers.size === 2) {
        const [p, q] = [...pointers.values()];
        const apart = Math.hypot(p.x - q.x, p.y - q.y) || 1;
        const mid = { x: (p.x + q.x) / 2 - b.left, y: (p.y + q.y) / 2 - b.top };
        if (pinch) {
          const zoomed = zoomAbout(view, b, (view.zoom * apart) / pinch.apart, mid.x, mid.y);
          show({ ...zoomed, x: zoomed.x + mid.x - pinch.mid.x, y: zoomed.y + mid.y - pinch.mid.y });
        }
        pinch = { apart, mid };
        moved = true;
        cloth.classList.add("is-panning");
        return;
      }
      const dx = here.x - last.x;
      const dy = here.y - last.y;
      if (!moved && Math.hypot(dx, dy) < 3) {
        pointers.set(event.pointerId, last); // not a drag yet: keep measuring from the start
        return;
      }
      moved = true;
      if (view.zoom <= 1) return;
      cloth.classList.add("is-panning");
      show({ ...view, x: view.x + dx, y: view.y + dy });
    });

    function lift(event) {
      if (!pointers.delete(event.pointerId)) return;
      pinch = null;
      if (pointers.size) return;
      cloth.classList.remove("is-panning");
      // A click, not a drag: step closer where it landed, and back out from the closest.
      if (!moved && event.type === "pointerup") {
        const b = box();
        if (view.zoom >= view.most) show({ ...view, zoom: 1, x: 0, y: 0 });
        else zoomBy(ZOOM_STEP, event.clientX - b.left, event.clientY - b.top);
      }
    }

    cloth.addEventListener("pointerup", lift);
    cloth.addEventListener("pointercancel", lift);

    // A pinch on a trackpad arrives as a wheel with Ctrl held; a plain wheel scrolls the page.
    cloth.addEventListener(
      "wheel",
      (event) => {
        if (!event.ctrlKey && !event.metaKey) return;
        event.preventDefault();
        const b = box();
        zoomBy(Math.exp(-event.deltaY / 120), event.clientX - b.left, event.clientY - b.top);
      },
      { passive: false },
    );

    cloth.addEventListener("keydown", (event) => {
      const pan = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[event.key];
      if (pan && view.zoom > 1) {
        const b = box();
        show({ ...view, x: view.x + (pan[0] * b.width) / 4, y: view.y + (pan[1] * b.height) / 4 });
      } else if (event.key === "+" || event.key === "=") zoomBy(ZOOM_STEP);
      else if (event.key === "-") zoomBy(1 / ZOOM_STEP);
      else if (event.key === "0" || event.key === "Escape") show({ ...view, zoom: 1, x: 0, y: 0 });
      else return;
      event.preventDefault();
    });

    window.addEventListener("resize", () => {
      if (cloth.isConnected) show(view);
    });
  }

  window.CrossStitchedStage = { keepInside, zoomAbout };

  function setUpCrop(stage) {
    const frame = stage.querySelector("[data-frame]");
    const marquee = stage.querySelector("[data-marquee]");
    const shade = stage.querySelector("[data-crop-shade]");
    const reset = stage.querySelector("[data-crop-reset]");
    const inputs = Object.fromEntries(
      [...document.querySelectorAll("[data-trim]")].map((input) => [input.dataset.trim, input]),
    );
    const form = inputs.left?.form;
    if (!frame || !form) return;

    // The crop: percent taken off each edge.
    let crop = Object.fromEntries(SIDES.map((side) => [side, Number(inputs[side].value) || 0]));

    function show() {
      const whole = SIDES.every((side) => crop[side] === 0);
      for (const box of [marquee, shade]) {
        if (!box) continue;
        for (const side of SIDES) box.style[side] = `${crop[side]}%`;
        box.classList.toggle("is-whole", whole);
      }
      marquee.setAttribute(
        "aria-valuetext",
        whole
          ? "Whole picture"
          : `${tidy(100 - crop.left - crop.right)}% wide, ${tidy(100 - crop.top - crop.bottom)}% high`,
      );
      if (reset) reset.hidden = whole;
    }

    function commit() {
      let changed = false;
      for (const side of SIDES) {
        const value = String(tidy(crop[side]));
        if (inputs[side].value !== value) {
          inputs[side].value = value;
          changed = true;
        }
      }
      show();
      // The settings form re-renders the preview on change.
      if (changed) form.dispatchEvent(new Event("change", { bubbles: true }));
    }

    // Pointer position as percent of the photo, kept inside it.
    function at(event) {
      const box = frame.getBoundingClientRect();
      return {
        x: clamp(((event.clientX - box.left) / box.width) * 100, 0, 100),
        y: clamp(((event.clientY - box.top) / box.height) * 100, 0, 100),
      };
    }

    let drag = null;

    frame.addEventListener("pointerdown", (event) => {
      if (stage.dataset.view !== "original" || event.button !== 0) return;
      event.preventDefault();
      const start = at(event);
      const handle = event.target.closest("[data-handle]")?.dataset.handle;
      const inside = !marquee.classList.contains("is-whole") && event.target.closest("[data-marquee]");
      drag = {
        mode: handle ? "resize" : inside ? "move" : "draw",
        handle,
        start,
        before: { ...crop },
        moved: false,
      };
      frame.setPointerCapture(event.pointerId);
      marquee.focus({ preventScroll: true });
      stage.classList.add("is-cropping");
    });

    frame.addEventListener("pointermove", (event) => {
      if (!drag) return;
      const p = at(event);
      const dx = p.x - drag.start.x;
      const dy = p.y - drag.start.y;
      if (!drag.moved && Math.hypot(dx, dy) < 0.8) return;
      drag.moved = true;
      const b = drag.before;
      if (drag.mode === "draw") {
        crop = {
          left: Math.min(drag.start.x, p.x),
          top: Math.min(drag.start.y, p.y),
          right: 100 - Math.max(drag.start.x, p.x),
          bottom: 100 - Math.max(drag.start.y, p.y),
        };
      } else if (drag.mode === "move") {
        const shiftX = clamp(dx, -b.left, b.right);
        const shiftY = clamp(dy, -b.top, b.bottom);
        crop = {
          left: b.left + shiftX,
          right: b.right - shiftX,
          top: b.top + shiftY,
          bottom: b.bottom - shiftY,
        };
      } else {
        crop = { ...b };
        const h = drag.handle;
        if (h.includes("n")) crop.top = clamp(p.y, 0, 100 - b.bottom - KEEP);
        if (h.includes("s")) crop.bottom = clamp(100 - p.y, 0, 100 - b.top - KEEP);
        if (h.includes("w")) crop.left = clamp(p.x, 0, 100 - b.right - KEEP);
        if (h.includes("e")) crop.right = clamp(100 - p.x, 0, 100 - b.left - KEEP);
      }
      show();
    });

    function endDrag() {
      if (!drag) return;
      stage.classList.remove("is-cropping");
      if (drag.mode === "draw") {
        const wide = 100 - crop.left - crop.right;
        const high = 100 - crop.top - crop.bottom;
        // A click, or a scribble too small to stitch, keeps the crop as it was.
        if (!drag.moved || wide < KEEP || high < KEEP) crop = drag.before;
      }
      drag = null;
      commit();
    }

    frame.addEventListener("pointerup", endDrag);
    frame.addEventListener("pointercancel", endDrag);
    frame.addEventListener("lostpointercapture", endDrag);

    // Keyboard: arrows move the crop, Shift and arrows resize it from the bottom right.
    marquee.addEventListener("keydown", (event) => {
      const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
      if (!step) return;
      event.preventDefault();
      const [dx, dy] = step;
      if (event.shiftKey) {
        crop.right = clamp(crop.right - dx, 0, 100 - crop.left - KEEP);
        crop.bottom = clamp(crop.bottom - dy, 0, 100 - crop.top - KEEP);
      } else {
        const shiftX = clamp(dx, -crop.left, crop.right);
        const shiftY = clamp(dy, -crop.top, crop.bottom);
        crop.left += shiftX;
        crop.right -= shiftX;
        crop.top += shiftY;
        crop.bottom -= shiftY;
      }
      commit();
    });

    reset?.addEventListener("click", () => {
      crop = { left: 0, top: 0, right: 0, bottom: 0 };
      commit();
      marquee.focus({ preventScroll: true });
    });

    show();
  }

  // A menu in a page's bar (the pattern page's Download) closes on a click elsewhere or on
  // Escape. One listener for the document, since htmx swaps pages without reloading this.
  const openMenus = () => document.querySelectorAll("details[data-page-menu][open]");
  document.addEventListener("pointerdown", (event) => {
    for (const menu of openMenus()) if (!menu.contains(event.target)) menu.open = false;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    for (const menu of openMenus()) {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });

  setUpAll(document);
  document.addEventListener("htmx:load", (event) => setUpAll(event.detail.elt.parentElement ?? document));
})();
