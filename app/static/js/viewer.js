/* ECO-RADIOLOGY — viewer citra CT/MRI (slice, zoom/pan, windowing visual, heatmap, kotak deteksi). */
(function () {
  "use strict";

  class EcoViewer {
    constructor(root, opts) {
      this.root = root;
      this.opts = Object.assign({ count: 0, base: "", start: 0, box: null, boxIndex: null, boxLabel: "", heat: null, series: [] }, opts || {});
      this.stage = root.querySelector("[data-stage]");
      this.layer = root.querySelector("[data-layer]");
      this.hud = root.querySelector("[data-hud]");
      this.thumbs = root.querySelector("[data-thumbs]");
      this.slider = root.querySelector("[data-slider]");
      this.sources = null;
      this.index = 0;
      this.scale = 1; this.tx = 0; this.ty = 0;
      this.filters = { b: 100, c: 100, inv: false };
      this.cache = new Map();

      this.img = document.createElement("img");
      this.img.className = "slice";
      this.img.alt = "Slice citra";
      this.img.draggable = false;
      this.heat = document.createElement("img");
      this.heat.className = "slice heat";
      this.heat.alt = "";
      this.heat.draggable = false;
      this.boxEl = document.createElement("div");
      this.boxEl.className = "box";
      this.boxEl.hidden = true;
      this.boxEl.innerHTML = "<span></span>";
      this.img.hidden = true;
      this.heat.hidden = true;
      this.layer.append(this.img, this.heat, this.boxEl);
      this.stage.tabIndex = 0;
      this.img.addEventListener("load", () => this.placeBox());
      window.addEventListener("resize", () => this.placeBox());
      this.bind();
      if (this.count() > 0) {
        this.buildThumbs();
        this.show(this.opts.start || 0);
      }
    }

    count() { return this.sources ? this.sources.length : this.opts.count; }
    urlFor(i) { return this.sources ? this.sources[i] : this.opts.base + i + ".png"; }

    setSources(list) {
      this.sources = list.slice();
      this.opts.box = null; this.opts.heat = null;
      const ph = this.root.querySelector("[data-placeholder]");
      if (ph) ph.hidden = this.sources.length > 0;
      this.img.hidden = this.sources.length === 0;
      this.buildThumbs();
      if (this.sources.length) this.show(0);
      else { this.img.removeAttribute("src"); this.hud.textContent = ""; }
    }

    show(i) {
      const n = this.count();
      if (!n) return;
      this.index = Math.max(0, Math.min(n - 1, i | 0));
      this.img.src = this.urlFor(this.index);
      this.img.hidden = false;
      if (this.slider) this.slider.value = this.index;
      const atBox = this.opts.boxIndex !== null && this.opts.boxIndex === this.index;
      if (this.opts.heat && atBox) { if (!this.heat.src) this.heat.src = this.opts.heat; this.heat.hidden = false; }
      else this.heat.hidden = true;
      this.boxEl.hidden = !(atBox && this.opts.box);
      this.boxEl.querySelector("span").textContent = this.opts.boxLabel || "";
      this.hud.textContent = n > 1 ? `Slice ${this.index + 1} / ${n}` : "";
      this.thumbs?.querySelectorAll("button").forEach((b) => b.classList.toggle("active", +b.dataset.i === this.index));
      for (const k of [this.index + 1, this.index - 1, this.index + 2]) {
        if (k >= 0 && k < n && !this.cache.has(k)) { const im = new Image(); im.src = this.urlFor(k); this.cache.set(k, im); }
      }
      this.placeBox();
    }

    placeBox() {
      const box = this.opts.box;
      if (!box || this.boxEl.hidden || !this.img.naturalWidth) return;
      const w = this.stage.clientWidth, h = this.stage.clientHeight;
      const s = Math.min(w / this.img.naturalWidth, h / this.img.naturalHeight);
      const dw = this.img.naturalWidth * s, dh = this.img.naturalHeight * s;
      const ox = (w - dw) / 2, oy = (h - dh) / 2;
      Object.assign(this.boxEl.style, {
        left: `${ox + box.x * dw}px`, top: `${oy + box.y * dh}px`, width: `${box.w * dw}px`, height: `${box.h * dh}px`,
      });
    }

    buildThumbs() {
      if (!this.thumbs) return;
      this.thumbs.innerHTML = "";
      const n = this.count();
      if (n < 2) { this.thumbs.hidden = true; return; }
      this.thumbs.hidden = false;
      const want = Math.min(n, 24);
      const set = new Set();
      for (let k = 0; k < want; k++) set.add(Math.round((k * (n - 1)) / Math.max(want - 1, 1)));
      if (this.opts.boxIndex !== null && this.opts.boxIndex !== undefined) set.add(this.opts.boxIndex);
      [...set].sort((a, b) => a - b).forEach((i) => {
        const b = document.createElement("button");
        b.type = "button"; b.dataset.i = i; b.title = `Slice ${i + 1}`;
        b.style.backgroundImage = `url("${this.urlFor(i)}")`;
        b.addEventListener("click", () => this.show(i));
        this.thumbs.appendChild(b);
      });
    }

    applyTransform() {
      this.layer.style.transform = `translate(${this.tx}px, ${this.ty}px) scale(${this.scale})`;
      const f = `brightness(${this.filters.b}%) contrast(${this.filters.c}%) invert(${this.filters.inv ? 1 : 0})`;
      this.img.style.filter = f;
    }

    zoom(factor) {
      this.scale = Math.max(1, Math.min(8, this.scale * factor));
      if (this.scale === 1) { this.tx = 0; this.ty = 0; }
      this.applyTransform();
    }

    reset() {
      this.scale = 1; this.tx = 0; this.ty = 0;
      this.filters = { b: 100, c: 100, inv: false };
      this.root.querySelectorAll("[data-brightness],[data-contrast]").forEach((r) => (r.value = 100));
      const inv = this.root.querySelector("[data-invert]"); if (inv) inv.checked = false;
      this.applyTransform();
    }

    bind() {
      this.root.querySelectorAll("[data-zoom]").forEach((btn) => btn.addEventListener("click", () => {
        const kind = btn.dataset.zoom;
        if (kind === "reset") this.reset(); else this.zoom(kind === "minus" ? 1 / 1.25 : kind === "in" ? 1.5 : 1.25);
      }));
      this.root.querySelector("[data-fullscreen]")?.addEventListener("click", () => {
        if (document.fullscreenElement) document.exitFullscreen(); else this.root.requestFullscreen?.();
      });
      document.addEventListener("fullscreenchange", () => setTimeout(() => this.placeBox(), 120));
      this.root.querySelector("[data-heat]")?.addEventListener("click", (e) => {
        if (this.opts.boxIndex !== null && this.index !== this.opts.boxIndex) this.show(this.opts.boxIndex);
        this.stage.classList.toggle("show-heat");
        e.currentTarget.classList.toggle("on", this.stage.classList.contains("show-heat"));
      });
      this.slider?.addEventListener("input", () => this.show(+this.slider.value));
      this.root.querySelector("[data-series]")?.addEventListener("change", (e) => this.show(+e.target.value));
      this.root.querySelector("[data-brightness]")?.addEventListener("input", (e) => { this.filters.b = +e.target.value; this.applyTransform(); });
      this.root.querySelector("[data-contrast]")?.addEventListener("input", (e) => { this.filters.c = +e.target.value; this.applyTransform(); });
      this.root.querySelector("[data-invert]")?.addEventListener("change", (e) => { this.filters.inv = e.target.checked; this.applyTransform(); });

      this.stage.addEventListener("wheel", (e) => {
        if (!this.count()) return;
        e.preventDefault();
        if (e.ctrlKey || e.metaKey || this.count() < 2) this.zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15);
        else this.show(this.index + (e.deltaY > 0 ? 1 : -1));
      }, { passive: false });

      this.stage.addEventListener("keydown", (e) => {
        const map = { ArrowDown: 1, ArrowRight: 1, PageDown: 10, ArrowUp: -1, ArrowLeft: -1, PageUp: -10 };
        if (e.key in map) { e.preventDefault(); this.show(this.index + map[e.key]); }
        if (e.key === "+") this.zoom(1.25);
        if (e.key === "-") this.zoom(1 / 1.25);
        if (e.key === "0") this.reset();
      });

      let drag = null;
      const pts = new Map();
      this.stage.addEventListener("pointerdown", (e) => {
        this.stage.setPointerCapture(e.pointerId);
        pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
        drag = { x: e.clientX, y: e.clientY, tx: this.tx, ty: this.ty, pinch: null };
        if (pts.size === 2) { const [a, b] = [...pts.values()]; drag.pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), s: this.scale }; }
        this.stage.classList.add("dragging");
      });
      this.stage.addEventListener("pointermove", (e) => {
        if (!drag || !pts.has(e.pointerId)) return;
        pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (drag.pinch && pts.size === 2) {
          const [a, b] = [...pts.values()];
          this.scale = Math.max(1, Math.min(8, drag.pinch.s * (Math.hypot(a.x - b.x, a.y - b.y) / drag.pinch.d)));
          this.applyTransform();
          return;
        }
        if (this.scale > 1) {
          this.tx = drag.tx + (e.clientX - drag.x);
          this.ty = drag.ty + (e.clientY - drag.y);
          this.applyTransform();
        } else if (this.count() > 1 && e.pointerType !== "mouse") {
          const step = Math.round((e.clientY - drag.y) / 12);
          if (step) { this.show(this.index + step); drag.y = e.clientY; }
        }
      });
      const end = (e) => { pts.delete(e.pointerId); if (!pts.size) { drag = null; this.stage.classList.remove("dragging"); } };
      this.stage.addEventListener("pointerup", end);
      this.stage.addEventListener("pointercancel", end);
      this.stage.addEventListener("dblclick", () => this.reset());
    }
  }

  window.EcoViewer = EcoViewer;
})();
