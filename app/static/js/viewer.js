/* ECO-RADIOLOGY — penampil citra CT/MRI berbasis canvas.
 * Tumpukan slice (roda/geser/slider/keyboard, cine), window/level langsung dari data 16-bit (HU) bila tersedia,
 * kecerahan/kontras untuk pratinjau 8-bit, zoom/pan/pinch, putar/balik/invert, ukur jarak (mm), nilai piksel/HU,
 * keterangan teknis non-identitas, heatmap AI (tumpang/berdampingan), layar penuh. Bukan penampil diagnostik tersertifikasi. */
(function () {
  "use strict";

  const CT_PRESETS = [
    ["otak", "Otak 40/80", 40, 80], ["subdural", "Subdural 75/215", 75, 215], ["stroke", "Stroke 32/8", 32, 8],
    ["stroke2", "Stroke 40/40", 40, 40], ["tulang", "Tulang 500/2000", 500, 2000], ["paru", "Paru −600/1500", -600, 1500],
    ["abdomen", "Abdomen/jaringan lunak 40/400", 40, 400], ["mediastinum", "Mediastinum 50/350", 50, 350],
  ];
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const coarse = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
  const canInflate = typeof DecompressionStream === "function";
  const fmtNum = (v, d = 0) => (Math.abs(v) >= 1000 || d === 0 ? Math.round(v) : +v.toFixed(d)).toLocaleString("id-ID", { useGrouping: false });
  const fmtFix = (v, d) => v.toLocaleString("id-ID", { minimumFractionDigits: d, maximumFractionDigits: d, useGrouping: false });

  /* ---------- PNG 16-bit grayscale (dari worker) → Uint16Array ---------- */
  async function inflate(bytes) {
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate"));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }

  async function decodePng16(buffer) {
    const d = new Uint8Array(buffer);
    const dv = new DataView(buffer);
    if (d.length < 33 || d[0] !== 0x89 || d[1] !== 0x50) throw new Error("bukan PNG");
    let p = 8, w = 0, h = 0, depth = 0, ctype = 0, interlace = 0, total = 0;
    const parts = [];
    while (p + 8 <= d.length) {
      const len = dv.getUint32(p);
      const type = String.fromCharCode(d[p + 4], d[p + 5], d[p + 6], d[p + 7]);
      const s = p + 8;
      if (type === "IHDR") { w = dv.getUint32(s); h = dv.getUint32(s + 4); depth = d[s + 8]; ctype = d[s + 9]; interlace = d[s + 12]; }
      else if (type === "IDAT") { parts.push(d.subarray(s, s + len)); total += len; }
      else if (type === "IEND") break;
      p = s + len + 4;
    }
    if (depth !== 16 || ctype !== 0 || interlace) throw new Error("PNG bukan 16-bit grayscale");
    const comp = new Uint8Array(total);
    let o = 0;
    for (const part of parts) { comp.set(part, o); o += part.length; }
    const raw = await inflate(comp);
    const stride = w * 2;
    if (raw.length < h * (stride + 1)) throw new Error("PNG terpotong");
    const out = new Uint16Array(w * h);
    let prev = new Uint8Array(stride), cur = new Uint8Array(stride);
    for (let y = 0; y < h; y++) {
      const base = y * (stride + 1), f = raw[base];
      const row = raw.subarray(base + 1, base + 1 + stride);
      if (f === 0) cur.set(row);
      else if (f === 1) for (let i = 0; i < stride; i++) cur[i] = row[i] + (i >= 2 ? cur[i - 2] : 0);
      else if (f === 2) for (let i = 0; i < stride; i++) cur[i] = row[i] + prev[i];
      else if (f === 3) for (let i = 0; i < stride; i++) cur[i] = row[i] + (((i >= 2 ? cur[i - 2] : 0) + prev[i]) >> 1);
      else if (f === 4) {
        for (let i = 0; i < stride; i++) {
          const a = i >= 2 ? cur[i - 2] : 0, b = prev[i], c = i >= 2 ? prev[i - 2] : 0;
          const pa = Math.abs(b - c), pb = Math.abs(a - c), pc = Math.abs(a + b - 2 * c);
          cur[i] = row[i] + (pa <= pb && pa <= pc ? a : pb <= pc ? b : c);
        }
      } else throw new Error("filter PNG tidak dikenal");
      const off = y * w;
      for (let x = 0; x < w; x++) out[off + x] = (cur[2 * x] << 8) | cur[2 * x + 1];
      const t = prev; prev = cur; cur = t;
    }
    return { w, h, data: out };
  }

  /* ---------- gambar 8-bit (PNG/JPG) → abu-abu Uint8Array atau RGBA ---------- */
  function loadImg(url) {
    return new Promise((resolve, reject) => {
      const im = new Image();
      im.onload = () => resolve(im);
      im.onerror = () => reject(new Error("gambar gagal dimuat"));
      im.src = url;
    });
  }

  /* src: Blob, atau URL blob:/data: (CSP connect-src tidak mengizinkan fetch ke blob:, tetapi img-src mengizinkan) */
  async function decodeImage(input) {
    let src;
    if (typeof input === "string") src = await loadImg(input);
    else if (window.createImageBitmap) src = await createImageBitmap(input);
    else {
      const url = URL.createObjectURL(input);
      try { src = await loadImg(url); } finally { URL.revokeObjectURL(url); }
    }
    const w = src.width, h = src.height;
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const cx = c.getContext("2d", { willReadFrequently: true });
    cx.drawImage(src, 0, 0);
    if (src.close) src.close();
    const rgba = cx.getImageData(0, 0, w, h).data;
    let gray = true;
    for (let i = 0; i < rgba.length; i += 4 * 7) {
      if (rgba[i] !== rgba[i + 1] || rgba[i] !== rgba[i + 2]) { gray = false; break; }
    }
    if (!gray) return { w, h, kind: "rgb", data: rgba, bytes: rgba.length };
    const g = new Uint8Array(w * h);
    for (let i = 0, j = 0; j < g.length; i += 4, j++) g[j] = rgba[i];
    return { w, h, kind: "gray", data: g, bytes: g.length };
  }

  class EcoViewer {
    constructor(root, opts) {
      this.root = root;
      this.opts = Object.assign({ count: 0, base: "", hfBase: "", info: "", start: 0, box: null, boxIndex: null, boxLabel: "",
        lesions: [], heat: null, series: [], modality: "" }, opts || {});
      this.q = (sel) => root.querySelector(sel);
      this.stage = this.q("[data-stage]");
      this.thumbs = this.q("[data-thumbs]");
      this.slider = this.q("[data-slider]");
      this.ov = {}; root.querySelectorAll("[data-ov]").forEach((el) => { this.ov[el.dataset.ov] = el; });
      this.markers = { r: this.q('[data-marker="r"]'), l: this.q('[data-marker="l"]') };
      this.loadingEl = this.q("[data-loading]");
      this.sources = null;
      this.info = null;
      this.index = 0;
      this.view = { zoom: 1, panX: 0, panY: 0, rot: 0, flipH: false, flipV: false, invert: false };
      this.wl = null; this.wlSeries = -1; this.wlLabel = "Bawaan";
      this.tool = coarse ? "gulir" : "geser";
      this.showInfo = true;
      this.heatMode = "off"; this.heatOpacity = 0.6; this.heatImg = null;
      this.measures = new Map(); this.draft = null; this.probe = null;
      this.cache = new Map(); this.cacheBytes = 0; this.pending = new Map(); this.failedHf = new Set(); this.failed = new Set();
      this.budget = ((navigator.deviceMemory || 4) <= 2 ? 48 : 128) * 1048576;
      this.useHf = canInflate && !(navigator.connection && navigator.connection.saveData);
      this.playing = false; this.fps = 10; this.dir = 1;
      this.lut = null; this.lutKey = ""; this.workKey = "";

      this.canvas = document.createElement("canvas");
      this.canvas.className = "vcanvas";
      this.ctx = this.canvas.getContext("2d");
      this.work = document.createElement("canvas");
      this.wctx = this.work.getContext("2d");
      this.stage.prepend(this.canvas);
      if (!this.stage.hasAttribute("tabindex")) this.stage.tabIndex = 0;

      this.bind();
      this.setTool(this.tool);
      new ResizeObserver(() => this.resize()).observe(this.stage);
      this.resize();
      if (this.count() > 0) this.startup();
      if (this.opts.info && this.count() > 0) this.loadInfo();
    }

    /* ---------- data & seri ---------- */
    count() { return this.sources ? this.sources.length : this.opts.count; }
    urlFor(i) { return this.sources ? this.sources[i] : this.opts.base + i + ".png"; }

    async loadInfo() {
      try {
        const res = await fetch(this.opts.info, { credentials: "same-origin" });
        if (!res.ok) return;
        const info = await res.json();
        if (!info || !Array.isArray(info.slices) || info.slices.length !== this.count()) return;
        this.info = info;
        this.wlSeries = -1;
        this.show(this.index);
      } catch (e) { /* tetap memakai pratinjau 8-bit */ }
    }

    sliceInfo(i) { return (this.info && this.info.slices[i]) || {}; }
    seriesIndex(i) {
      if (this.info) return this.sliceInfo(i).s || 0;
      const list = this.opts.series || [];
      for (let k = list.length - 1; k >= 0; k--) if (i >= list[k].start) return k;
      return 0;
    }
    seriesInfo(i) {
      const k = this.seriesIndex(i);
      if (this.info && this.info.series[k]) return this.info.series[k];
      const s = (this.opts.series || [])[k];
      return s ? { name: s.name, start: s.start, count: s.count } : { name: "", start: 0, count: this.count() };
    }
    hfFor(i) {
      if (!this.useHf || this.sources || !this.opts.hfBase || this.failedHf.has(i)) return null;
      const sl = this.sliceInfo(i), se = this.seriesInfo(i);
      return sl.hf && se.hf ? se.hf : null;
    }
    key(i) { return (this.hfFor(i) ? "h" : "p") + i; }

    load(i) {
      const hf = this.hfFor(i), key = (hf ? "h" : "p") + i;
      if (this.cache.has(key)) return Promise.resolve(this.cache.get(key));
      if (this.pending.has(key)) return this.pending.get(key);
      const gen = this.gen || 0;
      const job = (async () => {
        let entry;
        if (hf) {
          try {
            const res = await fetch(this.opts.hfBase + i + ".png", { credentials: "same-origin" });
            if (!res.ok) throw new Error(res.status);
            const img = await decodePng16(await res.arrayBuffer());
            entry = { w: img.w, h: img.h, kind: "hf", data: img.data, bytes: img.data.byteLength, slope: hf.slope, intercept: hf.intercept };
          } catch (e) {
            this.failedHf.add(i);
            this.pending.delete(key);
            return this.load(i);
          }
        } else {
          const url = this.urlFor(i);
          if (/^(blob|data):/.test(url)) entry = await decodeImage(url);
          else {
            const res = await fetch(url, { credentials: "same-origin" });
            if (!res.ok) throw new Error(res.status);
            entry = await decodeImage(await res.blob());
          }
        }
        if (gen !== (this.gen || 0)) throw new Error("sumber berganti");
        this.cache.set(key, entry);
        this.cacheBytes += entry.bytes;
        this.evict();
        return entry;
      })();
      this.pending.set(key, job);
      job.catch(() => { if (gen === (this.gen || 0)) this.failed.add(key); });
      job.finally(() => { this.pending.delete(key); this.pump(); }).catch(() => {});
      return job;
    }

    evict() {
      if (this.cacheBytes <= this.budget) return;
      const keys = [...this.cache.keys()].sort((a, b) => Math.abs(+b.slice(1) - this.index) - Math.abs(+a.slice(1) - this.index));
      for (const k of keys) {
        if (this.cacheBytes <= this.budget * 0.85) break;
        if (+k.slice(1) === this.index) continue;
        this.cacheBytes -= this.cache.get(k).bytes;
        this.cache.delete(k);
      }
    }

    pump() {
      const n = this.count();
      if (!n) return;
      const radius = this.hfFor(this.index) ? 8 : 12;
      for (let d = 1; d <= radius && this.pending.size < 4; d++) {
        for (const k of [this.index + d * this.dir, this.index - d * this.dir]) {
          if (k < 0 || k >= n || this.pending.size >= 4) continue;
          const key = this.key(k);
          if (!this.cache.has(key) && !this.pending.has(key) && !this.failed.has(key)) this.load(k).catch(() => {});
        }
      }
    }

    /* ---------- navigasi ---------- */
    startup() {
      this.buildThumbs();
      this.syncRows();
      this.show(this.opts.start || 0);
    }

    setSources(list) {
      this.stop();
      this.sources = list.slice();
      this.gen = (this.gen || 0) + 1;
      this.opts.box = null; this.opts.lesions = []; this.opts.heat = null; this.opts.series = []; this.info = null;
      this.cache.clear(); this.cacheBytes = 0; this.pending.clear(); this.failed.clear(); this.measures.clear();
      this.heatMode = "off"; this.wl = null; this.wlSeries = -1; this.workKey = "";
      const ph = this.q("[data-placeholder]");
      if (ph) ph.hidden = this.sources.length > 0;
      this.buildThumbs();
      this.syncRows();
      if (this.sources.length) this.show(0);
      else { this.current = null; this.render(); }
    }

    syncRows() {
      const n = this.count();
      const rs = this.q("[data-row-slice]"), rw = this.q("[data-row-wl]");
      if (rs) rs.hidden = n < 2;
      if (rw) rw.hidden = n < 1;
      if (this.slider) { this.slider.max = Math.max(0, n - 1); this.slider.value = this.index; }
    }

    show(i) {
      const n = this.count();
      if (!n) return;
      const prev = this.index;
      this.index = clamp(i | 0, 0, n - 1);
      if (this.index !== prev) this.dir = this.index > prev ? 1 : -1;
      if (this.slider) this.slider.value = this.index;
      const sel = this.q("[data-series]");
      if (sel) {
        const k = this.seriesIndex(this.index), s = (this.opts.series || [])[k];
        if (s && +sel.value !== s.start) sel.value = String(s.start);
      }
      this.thumbs?.querySelectorAll("button").forEach((b) => b.classList.toggle("active", +b.dataset.i === this.index));
      const want = this.index;
      const hit = this.cache.get(this.key(want));
      if (hit) { this.current = { i: want, img: hit }; this.setLoading(false); this.ensureWindow(); this.render(); }
      else {
        this.setLoading(true);
        this.failed.delete(this.key(want));
        this.load(want).then((img) => {
          if (this.index !== want) return;
          this.current = { i: want, img }; this.setLoading(false); this.ensureWindow(); this.render();
        }).catch(() => { if (this.index === want) { this.setLoading(false); this.loadError = true; this.render(); } });
      }
      this.loadError = false;
      this.pump();
      this.updateOverlay();
    }

    setLoading(on) { if (this.loadingEl) this.loadingEl.hidden = !on; }

    play() {
      if (this.count() < 2) return;
      this.playing = true;
      this.updatePlayButton();
      let last = performance.now();
      const tick = (t) => {
        if (!this.playing) return;
        if (t - last >= 1000 / this.fps) {
          const s = this.seriesInfo(this.index);
          const start = s.start || 0, end = start + (s.count || this.count()) - 1;
          const next = this.index >= end ? start : this.index + 1;
          this.dir = 1;
          if (this.cache.has(this.key(next)) || this.failed.has(this.key(next))) { last = t; this.show(next); }
          else this.load(next).catch(() => {});
        }
        this.raf = requestAnimationFrame(tick);
      };
      this.raf = requestAnimationFrame(tick);
    }
    stop() { this.playing = false; cancelAnimationFrame(this.raf); this.updatePlayButton(); }
    updatePlayButton() {
      const b = this.q('[data-act="play"]');
      if (!b) return;
      b.classList.toggle("on", this.playing);
      const use = b.querySelector("use");
      if (use) use.setAttribute("href", use.getAttribute("href").replace(/#.*$/, this.playing ? "#pause" : "#play"));
      b.title = window.ecoT(this.playing ? "Jeda cine (spasi)" : "Putar cine (spasi)");
    }

    /* ---------- window/level ---------- */
    isHf() { return this.current && this.current.img.kind === "hf"; }
    isCT() { const s = this.seriesInfo(this.index); return this.isHf() && s.unit === "HU"; }

    defaultWindow() {
      const img = this.current && this.current.img;
      if (!img || img.kind !== "hf") return { l: 127.5, w: 255 };
      const s = this.seriesInfo(this.index);
      if (s.wl0) return { l: s.wl0[0], w: s.wl0[1] };
      return this.autoWindow();
    }

    autoWindow() {
      const img = this.current && this.current.img;
      if (!img) return { l: 127.5, w: 255 };
      const vals = [];
      const step = Math.max(1, Math.floor(img.w * img.h / 20000));
      const n = img.w * img.h;
      for (let k = 0; k < n; k += step) {
        if (img.kind === "rgb") vals.push(img.data[k * 4]);
        else vals.push(img.kind === "hf" ? img.data[k] * img.slope + img.intercept : img.data[k]);
      }
      vals.sort((a, b) => a - b);
      const lo = vals[Math.floor(vals.length * 0.005)], hi = vals[Math.floor(vals.length * 0.995)];
      const w = Math.max(hi - lo, img.kind === "hf" ? (img.slope || 1) : 1);
      return { l: lo + w / 2, w };
    }

    ensureWindow() {
      const s = this.seriesIndex(this.index);
      const hf = this.isHf();
      if (this.wl && this.wlSeries === s && this.wlHf === hf) return;
      this.wlSeries = s; this.wlHf = hf;
      this.wl = this.defaultWindow(); this.wlLabel = "bawaan";
      this.fillPresets();
    }

    setWindow(l, w, label) {
      this.wl = { l, w: Math.max(w, this.isHf() ? 1e-6 : 1) };
      this.wlLabel = label || "kustom";
      const sel = this.q("[data-preset]");
      if (sel) sel.value = [...sel.options].some((o) => o.value === this.wlLabel) ? this.wlLabel : "kustom";
      this.syncBC();
      this.render();
    }

    applyPreset(id) {
      const img = this.current && this.current.img;
      if (!img) return;
      if (id === "bawaan") { const d = this.defaultWindow(); this.setWindow(d.l, d.w, id); return; }
      if (id === "auto") { const d = this.autoWindow(); this.setWindow(d.l, d.w, id); return; }
      if (id === "dicom") {
        const sl = this.sliceInfo(this.index);
        if (sl.wc !== undefined && sl.ww) this.setWindow(sl.wc, sl.ww, id);
        return;
      }
      const p = CT_PRESETS.find((x) => x[0] === id);
      if (p) this.setWindow(p[2], p[3], id);
    }

    fillPresets() {
      const sel = this.q("[data-preset]");
      if (!sel) return;
      const opts = [["bawaan", "Bawaan"], ["auto", "Otomatis"]];
      const sl = this.sliceInfo(this.index);
      if (this.isHf() && sl.wc !== undefined && sl.ww) opts.push(["dicom", "Dari DICOM"]);
      if (this.isCT()) CT_PRESETS.forEach((p) => opts.push([p[0], p[1]]));
      opts.push(["kustom", "Kustom"]);
      sel.innerHTML = "";
      for (const [v, t] of opts) { const o = document.createElement("option"); o.value = v; o.textContent = window.ecoT(t); sel.appendChild(o); }
      sel.value = this.wlLabel in { bawaan: 1, auto: 1, dicom: 1 } || CT_PRESETS.some((p) => p[0] === this.wlLabel) ? this.wlLabel : "kustom";
      this.root.querySelectorAll("[data-bc]").forEach((el) => { el.hidden = this.isHf(); });
      this.syncBC();
    }

    syncBC() {
      if (this.isHf() || !this.wl) return;
      const c = this.q("[data-contrast]"), b = this.q("[data-brightness]");
      if (c) c.value = Math.round(25500 / this.wl.w);
      if (b) b.value = Math.round(100 + (127.5 - this.wl.l) / 1.275);
    }
    fromBC() {
      const c = +(this.q("[data-contrast]")?.value || 100), b = +(this.q("[data-brightness]")?.value || 100);
      this.setWindow(127.5 - (b - 100) * 1.275, 25500 / c, "kustom");
    }

    buildLut(img, invert) {
      const hf = img.kind === "hf";
      const key = [hf, hf ? img.slope : 0, hf ? img.intercept : 0, this.wl.l, this.wl.w, invert].join("|");
      if (key === this.lutKey) return this.lut;
      const size = hf ? 65536 : 256;
      const lut = this.lut && this.lut.length === size ? this.lut : new Uint8Array(size);
      const lo = this.wl.l - this.wl.w / 2, k = 255 / this.wl.w;
      const slope = hf ? img.slope : 1, icpt = hf ? img.intercept : 0;
      for (let s = 0; s < size; s++) {
        let v = ((s * slope + icpt) - lo) * k;
        v = v < 0 ? 0 : v > 255 ? 255 : v;
        lut[s] = invert ? 255 - v : v;
      }
      this.lut = lut; this.lutKey = key;
      return lut;
    }

    effectiveInvert() { return this.view.invert !== !!(this.isHf() && this.sliceInfo(this.index).inv); }

    paintWork() {
      const { i, img } = this.current;
      const inv = this.effectiveInvert();
      const lut = this.buildLut(img, inv);
      const key = i + ":" + img.kind + ":" + this.lutKey;
      if (key === this.workKey && this.work.width === img.w) return;
      if (this.work.width !== img.w || this.work.height !== img.h) { this.work.width = img.w; this.work.height = img.h; this.imgData = null; }
      if (!this.imgData) this.imgData = this.wctx.createImageData(img.w, img.h);
      const out = this.imgData.data, src = img.data, n = img.w * img.h;
      if (img.kind === "rgb") {
        for (let p = 0; p < n * 4; p += 4) { out[p] = lut[src[p]]; out[p + 1] = lut[src[p + 1]]; out[p + 2] = lut[src[p + 2]]; out[p + 3] = 255; }
      } else {
        const o32 = new Uint32Array(out.buffer);
        for (let p = 0; p < n; p++) { const v = lut[src[p]]; o32[p] = 0xff000000 | (v << 16) | (v << 8) | v; }
      }
      this.wctx.putImageData(this.imgData, 0, 0);
      this.workKey = key;
    }

    /* ---------- geometri ---------- */
    resize() {
      const r = this.stage.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 3);
      this.cw = Math.max(1, r.width); this.ch = Math.max(1, r.height); this.dpr = dpr;
      this.canvas.width = Math.round(this.cw * dpr); this.canvas.height = Math.round(this.ch * dpr);
      this.render();
    }

    viewports() {
      const side = this.heatActive() && this.heatMode === "side";
      if (!side) return [{ x: 0, y: 0, w: this.cw, h: this.ch, heat: false }];
      if (this.cw >= this.ch) return [{ x: 0, y: 0, w: this.cw / 2, h: this.ch, heat: false }, { x: this.cw / 2, y: 0, w: this.cw / 2, h: this.ch, heat: true }];
      return [{ x: 0, y: 0, w: this.cw, h: this.ch / 2, heat: false }, { x: 0, y: this.ch / 2, w: this.cw, h: this.ch / 2, heat: true }];
    }

    fitScale(vp, img) {
      const odd = this.view.rot % 2 === 1;
      const iw = odd ? img.h : img.w, ih = odd ? img.w : img.h;
      return Math.min(vp.w / iw, vp.h / ih);
    }

    matrix(vp, img) {
      const v = this.view, s = this.fitScale(vp, img) * v.zoom;
      return new DOMMatrix()
        .translateSelf(vp.x + vp.w / 2 + v.panX, vp.y + vp.h / 2 + v.panY)
        .rotateSelf(v.rot * 90)
        .scaleSelf(s * (v.flipH ? -1 : 1), s * (v.flipV ? -1 : 1))
        .translateSelf(-img.w / 2, -img.h / 2);
    }

    vpAt(x, y) { return this.viewports().find((vp) => x >= vp.x && x < vp.x + vp.w && y >= vp.y && y < vp.y + vp.h) || this.viewports()[0]; }

    toImage(x, y) {
      if (!this.current) return null;
      const p = this.matrix(this.vpAt(x, y), this.current.img).inverse().transformPoint(new DOMPoint(x, y));
      return { x: p.x, y: p.y };
    }

    localPoint(e) { const r = this.stage.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }

    zoomAt(pt, factor) {
      const v = this.view;
      const z = clamp(v.zoom * factor, 0.25, 20);
      factor = z / v.zoom;
      const vp = this.vpAt(pt.x, pt.y);
      const cx = vp.x + vp.w / 2, cy = vp.y + vp.h / 2;
      v.panX = pt.x - cx - (pt.x - cx - v.panX) * factor;
      v.panY = pt.y - cy - (pt.y - cy - v.panY) * factor;
      v.zoom = z;
      this.render();
    }

    fit() { Object.assign(this.view, { zoom: 1, panX: 0, panY: 0 }); this.render(); }

    reset() {
      this.stop();
      Object.assign(this.view, { zoom: 1, panX: 0, panY: 0, rot: 0, flipH: false, flipV: false, invert: false });
      this.measures.delete(this.index); this.probe = null;
      if (this.current) { const d = this.defaultWindow(); this.setWindow(d.l, d.w, "bawaan"); }
      this.render();
    }

    /* ---------- heatmap ---------- */
    heatActive() {
      return this.opts.heat && this.heatMode !== "off" && this.opts.boxIndex !== null && this.opts.boxIndex === this.index && this.heatImg;
    }

    setHeatMode(mode) {
      this.heatMode = mode;
      const btn = this.q("[data-heat]"), row = this.q("[data-heatrow]"), sel = this.q("[data-heatmode]");
      if (btn) btn.classList.toggle("on", mode !== "off");
      if (row) row.hidden = mode === "off";
      if (sel) sel.value = mode;
      if (mode !== "off" && !this.heatImg && this.opts.heat) {
        fetch(this.opts.heat, { credentials: "same-origin" }).then((r) => r.blob()).then((b) => createImageBitmap(b))
          .then((bmp) => { this.heatImg = bmp; this.render(); }).catch(() => {});
      }
      if (mode !== "off" && this.opts.boxIndex !== null && this.index !== this.opts.boxIndex) this.show(this.opts.boxIndex);
      this.render();
    }

    /* ---------- render ---------- */
    render() {
      if (this.rq) return;
      this.rq = requestAnimationFrame(() => { this.rq = 0; this.draw(); });
    }

    draw() {
      const ctx = this.ctx, dpr = this.dpr || 1;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, this.canvas.width, this.canvas.height);
      if (!this.current || !this.count()) { this.updateOverlay(); return; }
      this.paintWork();
      const img = this.current.img;
      const base = new DOMMatrix([dpr, 0, 0, dpr, 0, 0]);
      const vps = this.viewports();
      const s = this.fitScale(vps[0], img) * this.view.zoom;
      for (const vp of vps) {
        ctx.save();
        ctx.setTransform(base);
        ctx.beginPath(); ctx.rect(vp.x, vp.y, vp.w, vp.h); ctx.clip();
        const m = this.matrix(vp, img);
        ctx.setTransform(base.multiply(m));
        ctx.imageSmoothingEnabled = s < 3;
        ctx.imageSmoothingQuality = "high";
        if (vp.heat) ctx.drawImage(this.heatImg, 0, 0, img.w, img.h);
        else {
          ctx.drawImage(this.work, 0, 0);
          if (this.heatActive() && this.heatMode === "overlay") {
            ctx.globalAlpha = this.heatOpacity;
            ctx.drawImage(this.heatImg, 0, 0, img.w, img.h);
            ctx.globalAlpha = 1;
          }
        }
        ctx.setTransform(base);
        this.drawAnnotations(ctx, m, img);
        ctx.restore();
      }
      if (vps.length > 1) {
        ctx.setTransform(base);
        ctx.strokeStyle = "#2b4652"; ctx.lineWidth = 2; ctx.beginPath();
        if (vps[1].x > 0) { ctx.moveTo(vps[1].x, 0); ctx.lineTo(vps[1].x, this.ch); } else { ctx.moveTo(0, vps[1].y); ctx.lineTo(this.cw, vps[1].y); }
        ctx.stroke();
      }
      this.updateOverlay();
    }

    label(ctx, text, x, y, color) {
      ctx.font = "600 12px Inter, system-ui, sans-serif";
      const w = ctx.measureText(text).width + 8;
      ctx.fillStyle = "rgba(0,0,0,.65)"; ctx.fillRect(x, y - 15, w, 18);
      ctx.fillStyle = color; ctx.fillText(text, x + 4, y - 2);
    }

    lesionsHere() {
      return (this.opts.lesions || []).filter((d) => d.i === this.index);
    }

    drawAnnotations(ctx, m, img) {
      const tp = (x, y) => m.transformPoint(new DOMPoint(x, y));
      const box = this.opts.box;
      if (box && this.opts.boxIndex === this.index) {
        const pts = [[box.x, box.y], [box.x + box.w, box.y], [box.x + box.w, box.y + box.h], [box.x, box.y + box.h]].map(([x, y]) => tp(x * img.w, y * img.h));
        ctx.strokeStyle = "#ff3b3b"; ctx.lineWidth = 2.5; ctx.beginPath();
        pts.forEach((p, k) => (k ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y))); ctx.closePath(); ctx.stroke();
        if (this.opts.boxLabel) {
          const top = pts.reduce((a, p) => (p.y < a.y || (p.y === a.y && p.x < a.x) ? p : a));
          ctx.font = "700 12px Inter, system-ui, sans-serif";
          const w = ctx.measureText(this.opts.boxLabel).width + 10;
          ctx.fillStyle = "#ff3b3b"; ctx.fillRect(top.x - 1, top.y - 20, w, 19);
          ctx.fillStyle = "#fff"; ctx.fillText(this.opts.boxLabel, top.x + 4, top.y - 6);
        }
      }
      // kotak bantu deteksi lesi (detektor YOLO): hijau, label kelas + keyakinan
      // label disusun dari keyakinan tertinggi; label yang menumpuk label lain dilewati (kotaknya tetap digambar)
      const placed = [];
      const lesions = this.lesionsHere().slice().sort((a, b) => b.conf - a.conf);
      const tops = lesions.map((d) => {
        const pts = [[d.x, d.y], [d.x + d.w, d.y], [d.x + d.w, d.y + d.h], [d.x, d.y + d.h]].map(([x, y]) => tp(x * img.w, y * img.h));
        ctx.strokeStyle = "#4ade80"; ctx.lineWidth = 2; ctx.beginPath();
        pts.forEach((p, k) => (k ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y))); ctx.closePath(); ctx.stroke();
        return pts.reduce((a, p) => (p.y < a.y || (p.y === a.y && p.x < a.x) ? p : a));
      });
      lesions.forEach((d, k) => {
        const top = tops[k];
        const text = `${d.short || d.label} ${Math.round(d.conf * 100)}%`;
        ctx.font = "700 12px Inter, system-ui, sans-serif";
        const w = ctx.measureText(text).width + 10;
        const y = top.y - 20 < 0 ? top.y + 1 : top.y - 20;
        const r = { x: top.x - 1, y, w, h: 19 };
        if (placed.some((q) => r.x < q.x + q.w && q.x < r.x + r.w && r.y < q.y + q.h && q.y < r.y + r.h)) return;
        placed.push(r);
        ctx.fillStyle = "rgba(22,101,52,.92)"; ctx.fillRect(r.x, r.y, r.w, r.h);
        ctx.fillStyle = "#fff"; ctx.fillText(text, top.x + 4, y + 14);
      });
      const list = (this.measures.get(this.index) || []).concat(this.draft ? [this.draft] : []);
      for (const ms of list) {
        const a = tp(ms.a.x, ms.a.y), b = tp(ms.b.x, ms.b.y);
        ctx.strokeStyle = "#ffd23f"; ctx.lineWidth = 1.6; ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
        for (const p of [a, b]) { ctx.beginPath(); ctx.arc(p.x, p.y, 3, 0, Math.PI * 2); ctx.fillStyle = "#ffd23f"; ctx.fill(); }
        this.label(ctx, this.distanceText(ms), (a.x + b.x) / 2 + 6, (a.y + b.y) / 2 - 4, "#ffd23f");
      }
      if (this.probe && this.probe.i === this.index && this.probe.pinned) {
        const p = tp(this.probe.x + 0.5, this.probe.y + 0.5);
        ctx.strokeStyle = "#5ee7df"; ctx.lineWidth = 1.2; ctx.beginPath();
        ctx.moveTo(p.x - 9, p.y); ctx.lineTo(p.x - 3, p.y); ctx.moveTo(p.x + 3, p.y); ctx.lineTo(p.x + 9, p.y);
        ctx.moveTo(p.x, p.y - 9); ctx.lineTo(p.x, p.y - 3); ctx.moveTo(p.x, p.y + 3); ctx.lineTo(p.x, p.y + 9); ctx.stroke();
        const t = this.probeText(); if (t) this.label(ctx, t, p.x + 10, p.y - 8, "#5ee7df");
      }
    }

    distanceText(ms) {
      const ps = this.sliceInfo(this.index).ps;
      const dx = ms.b.x - ms.a.x, dy = ms.b.y - ms.a.y;
      if (ps && ps[0] > 0 && ps[1] > 0) return `${fmtFix(Math.hypot(dx * ps[1], dy * ps[0]), 1)} mm`;
      return `${Math.hypot(dx, dy).toFixed(0)} px`;
    }

    valueAt(x, y) {
      const img = this.current && this.current.img;
      if (!img) return null;
      x = Math.floor(x); y = Math.floor(y);
      if (x < 0 || y < 0 || x >= img.w || y >= img.h) return null;
      const k = y * img.w + x;
      if (img.kind === "hf") return { v: img.data[k] * img.slope + img.intercept, hf: true };
      if (img.kind === "rgb") return { rgb: [img.data[k * 4], img.data[k * 4 + 1], img.data[k * 4 + 2]] };
      return { v: img.data[k] };
    }

    probeText() {
      if (!this.probe || this.probe.i !== this.index) return "";
      const r = this.valueAt(this.probe.x, this.probe.y);
      if (!r) return "";
      if (r.rgb) return `RGB ${r.rgb.join(", ")}`;
      if (r.hf) return this.isCT() ? `${fmtNum(r.v)} HU` : window.ecoT("Nilai {0}", fmtNum(r.v, 1));
      return window.ecoT("Piksel {0} (8-bit)", r.v);
    }

    updateOverlay() {
      const n = this.count();
      const counter = this.q("[data-counter]");
      if (counter) counter.textContent = n ? `${this.index + 1} / ${n}` : "";
      const show = this.showInfo && n > 0;
      for (const el of Object.values(this.ov)) el.hidden = !show;
      this.updateMarkers();
      if (!show) return;
      const s = this.seriesInfo(this.index), sl = this.sliceInfo(this.index), img = this.current && this.current.img;
      const mod = s.modality || this.opts.modality || "";
      const tl = [];
      if (mod || s.desc) tl.push([mod, s.desc].filter(Boolean).join(" · "));
      if (s.name && s.name !== s.desc) tl.push(window.ecoT(s.name));
      const tr = [];
      if (n > 1) {
        const local = this.index - (s.start || 0) + 1;
        tr.push(s.count && s.count !== n ? `Slice ${local}/${s.count} (${this.index + 1}/${n})` : `Slice ${this.index + 1}/${n}`);
      }
      if (sl.loc !== undefined) tr.push(window.ecoT("Lokasi {0} mm", fmtNum(sl.loc, 1)));
      if (sl.th) tr.push(window.ecoT("Tebal {0} mm", fmtNum(sl.th, 2)));
      if (sl.ps) tr.push(window.ecoT("Piksel {0} mm", `${fmtFix(sl.ps[1], 2)}×${fmtFix(sl.ps[0], 2)}`));
      const bl = [];
      if (img && this.wl) {
        if (img.kind === "hf") bl.push(`W ${fmtNum(this.wl.w, 1)}  L ${fmtNum(this.wl.l, 1)}${this.isCT() ? " HU" : ""}`);
        else {
          bl.push(window.ecoT("Kecerahan {0}% · Kontras {1}%", Math.round(100 + (127.5 - this.wl.l) / 1.275), Math.round(25500 / this.wl.w)));
          bl.push(window.ecoT(this.sources ? "Pratinjau lokal" : "Pratinjau 8-bit"));
        }
      }
      if (this.effectiveInvert()) bl.push("Invert");
      const br = [];
      if (img) br.push(`Zoom ${Math.round(this.fitScale(this.viewports()[0], img) * this.view.zoom * 100)}%`);
      if (this.view.rot || this.view.flipH || this.view.flipV) br.push([this.view.rot ? window.ecoT("Putar {0}°", this.view.rot * 90) : "", this.view.flipH ? window.ecoT("Balik H") : "", this.view.flipV ? window.ecoT("Balik V") : ""].filter(Boolean).join(" · "));
      if (this.opts.heat && this.heatMode !== "off" && this.opts.boxIndex !== this.index && this.opts.boxIndex !== null) br.push(window.ecoT("Heatmap di slice {0}", this.opts.boxIndex + 1));
      const nl = this.lesionsHere().length;
      if (nl) br.push(window.ecoT("Bantu deteksi: {0} kotak (bukan diagnosis)", nl));
      const pt = this.probeText(); if (pt) br.push(pt);
      if (this.loadError) br.push(window.ecoT("Gagal memuat slice"));
      const put = (el, lines) => { if (el) el.textContent = lines.join("\n"); };
      put(this.ov.tl, tl); put(this.ov.tr, tr); put(this.ov.bl, bl); put(this.ov.br, br);
    }

    updateMarkers() {
      const { r, l } = this.markers;
      if (!r || !l) return;
      const hide = this.view.rot % 2 === 1 || !this.count();
      r.hidden = hide; l.hidden = hide;
      const swap = this.view.flipH !== (this.view.rot === 2);
      r.textContent = swap ? "L" : "R"; l.textContent = swap ? "R" : "L";
    }

    /* ---------- thumbnail ---------- */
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
      const marked = new Set((this.opts.lesions || []).map((d) => d.i));
      marked.forEach((i) => set.add(i));
      const io = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
        for (const en of entries) if (en.isIntersecting) { en.target.style.backgroundImage = `url("${en.target.dataset.src}")`; io.unobserve(en.target); }
      }, { root: this.thumbs, rootMargin: "200px" }) : null;
      [...set].sort((a, b) => a - b).forEach((i) => {
        const b = document.createElement("button");
        b.type = "button"; b.dataset.i = i; b.title = marked.has(i) ? `Slice ${i + 1} — ada kotak bantu deteksi` : `Slice ${i + 1}`; b.dataset.src = this.urlFor(i);
        if (marked.has(i)) b.classList.add("lesi");
        if (io) io.observe(b); else b.style.backgroundImage = `url("${b.dataset.src}")`;
        b.addEventListener("click", () => this.show(i));
        this.thumbs.appendChild(b);
      });
    }

    /* ---------- layar penuh ---------- */
    isFull() { return document.fullscreenElement === this.root || document.webkitFullscreenElement === this.root || this.root.classList.contains("is-max"); }
    toggleFull() {
      if (this.isFull()) {
        if (this.root.classList.contains("is-max")) { this.root.classList.remove("is-max"); document.body.classList.remove("viewer-max"); }
        else (document.exitFullscreen || document.webkitExitFullscreen).call(document);
        this.afterFull();
        return;
      }
      const req = this.root.requestFullscreen || this.root.webkitRequestFullscreen;
      const pseudo = () => { this.root.classList.add("is-max"); document.body.classList.add("viewer-max"); this.afterFull(); };
      if (req) { try { const r = req.call(this.root); if (r && r.catch) r.catch(pseudo); } catch (e) { pseudo(); } }
      else pseudo();
    }
    afterFull() {
      const on = this.isFull();
      this.root.classList.toggle("is-full", on);
      const b = this.q("[data-fullscreen]"), use = b && b.querySelector("use");
      if (use) use.setAttribute("href", use.getAttribute("href").replace(/#.*$/, on ? "#minimize" : "#maximize"));
      if (b) b.title = window.ecoT(on ? "Keluar layar penuh (Esc)" : "Layar penuh (f)");
      if (on) this.stage.focus({ preventScroll: true });
      setTimeout(() => this.resize(), 60);
    }

    /* ---------- alat & interaksi ---------- */
    setTool(t) {
      this.tool = t;
      this.root.querySelectorAll("button[data-tool]").forEach((b) => b.classList.toggle("on", b.dataset.tool === t));
      this.stage.dataset.tool = t;
      if (t !== "probe" && this.probe) { this.probe.pinned = false; this.render(); }
    }

    action(act) {
      const v = this.view, c = { x: this.cw / 2, y: this.ch / 2 };
      switch (act) {
        case "zoom-in": this.zoomAt(c, 1.25); break;
        case "zoom-out": this.zoomAt(c, 1 / 1.25); break;
        case "fit": this.fit(); break;
        case "invert": v.invert = !v.invert; this.render(); break;
        case "rotate": v.rot = (v.rot + 1) % 4; v.panX = v.panY = 0; this.render(); break;
        case "flip-h": v.flipH = !v.flipH; this.render(); break;
        case "flip-v": v.flipV = !v.flipV; this.render(); break;
        case "clear": this.measures.delete(this.index); this.probe = null; this.render(); break;
        case "reset": this.reset(); break;
        case "info": this.showInfo = !this.showInfo; this.q('[data-act="info"]')?.classList.toggle("on", this.showInfo); this.updateOverlay(); break;
        case "play": if (this.playing) this.stop(); else this.play(); break;
      }
      this.q('[data-act="invert"]')?.classList.toggle("on", v.invert);
    }

    bind() {
      const root = this.root, stage = this.stage;
      root.querySelectorAll("button[data-tool]").forEach((b) => b.addEventListener("click", () => this.setTool(b.dataset.tool)));
      root.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", () => this.action(b.dataset.act)));
      root.querySelector("[data-fullscreen]")?.addEventListener("click", () => this.toggleFull());
      document.addEventListener("fullscreenchange", () => this.afterFull());
      document.addEventListener("webkitfullscreenchange", () => this.afterFull());
      root.querySelector("[data-heat]")?.addEventListener("click", () => this.setHeatMode(this.heatMode === "off" ? "overlay" : "off"));
      root.querySelector("[data-heatmode]")?.addEventListener("change", (e) => this.setHeatMode(e.target.value));
      root.querySelector("[data-opacity]")?.addEventListener("input", (e) => { this.heatOpacity = +e.target.value / 100; this.render(); });
      this.slider?.addEventListener("input", () => this.show(+this.slider.value));
      root.querySelector("[data-series]")?.addEventListener("change", (e) => { this.stop(); this.show(+e.target.value); });
      root.querySelector("[data-fps]")?.addEventListener("change", (e) => { this.fps = +e.target.value || 10; });
      root.querySelector("[data-preset]")?.addEventListener("change", (e) => this.applyPreset(e.target.value));
      root.querySelectorAll("[data-brightness],[data-contrast]").forEach((el) => el.addEventListener("input", () => this.fromBC()));

      let wheelAcc = 0;
      stage.addEventListener("wheel", (e) => {
        if (!this.count()) return;
        e.preventDefault();
        const pt = this.localPoint(e);
        const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
        if (e.ctrlKey || e.metaKey || e.altKey || this.count() < 2) { this.zoomAt(pt, Math.exp(-dy * 0.0025)); return; }
        if (Math.abs(dy) >= 50) { wheelAcc = 0; this.show(this.index + Math.sign(dy)); return; }
        wheelAcc += dy;
        while (Math.abs(wheelAcc) >= 25) { const st = Math.sign(wheelAcc); wheelAcc -= st * 25; this.show(this.index + st); }
      }, { passive: false });

      root.addEventListener("keydown", (e) => {
        const tag = (e.target.tagName || "").toLowerCase();
        if (tag === "input" || tag === "select" || tag === "textarea" || e.ctrlKey || e.metaKey || e.altKey) return;
        const s = this.seriesInfo(this.index);
        const nav = { ArrowDown: 1, ArrowRight: 1, PageDown: 10, ArrowUp: -1, ArrowLeft: -1, PageUp: -10 };
        let used = true;
        if (e.key in nav) this.show(this.index + nav[e.key]);
        else if (e.key === "Home") this.show(s.start || 0);
        else if (e.key === "End") this.show((s.start || 0) + (s.count || this.count()) - 1);
        else if (e.key === "+" || e.key === "=") this.action("zoom-in");
        else if (e.key === "-") this.action("zoom-out");
        else if (e.key === "0") this.reset();
        else if (e.key === " " && tag !== "button") this.action("play");
        else if (e.key === "i") this.action("invert");
        else if (e.key === "r") this.action("rotate");
        else if (e.key === "h") this.action("flip-h");
        else if (e.key === "v") this.action("flip-v");
        else if (e.key === "f") this.toggleFull();
        else if (e.key === "m") this.setTool("ukur");
        else if (e.key === "w") this.setTool("wl");
        else if (e.key === "p") this.setTool("probe");
        else if (e.key === "g") this.setTool("gulir");
        else if (e.key === "Escape" && this.root.classList.contains("is-max")) this.toggleFull();
        else if (/^[1-8]$/.test(e.key) && this.isCT()) this.applyPreset(CT_PRESETS[+e.key - 1][0]);
        else used = false;
        if (used) e.preventDefault();
      });

      stage.addEventListener("contextmenu", (e) => e.preventDefault());
      const pts = new Map();
      let drag = null, pinch = null, lastTap = 0;
      stage.addEventListener("pointerdown", (e) => {
        if (!this.count() || !this.current) return;
        stage.focus({ preventScroll: true });
        try { stage.setPointerCapture(e.pointerId); } catch (err) { /* abaikan */ }
        const pt = this.localPoint(e);
        pts.set(e.pointerId, pt);
        if (pts.size === 2) {
          this.draft = null; drag = null;
          const [a, b] = [...pts.values()];
          pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, mid: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, zoom: this.view.zoom, panX: this.view.panX, panY: this.view.panY };
          return;
        }
        if (pts.size > 2) return;
        let mode = this.tool;
        if (e.pointerType === "mouse") {
          if (e.button === 2) mode = "wl";
          else if (e.button === 1) { mode = "geser"; e.preventDefault(); }
          else if (e.shiftKey) mode = "geser";
        }
        drag = { mode, x: pt.x, y: pt.y, sx: pt.x, sy: pt.y, panX: this.view.panX, panY: this.view.panY, wl: Object.assign({}, this.wl), acc: 0, t: performance.now() };
        if (mode === "ukur") { const a = this.toImage(pt.x, pt.y); this.draft = { a, b: Object.assign({}, a) }; }
        if (mode === "probe") this.setProbe(pt, true);
        stage.classList.add("dragging");
      });
      stage.addEventListener("pointermove", (e) => {
        const pt = this.localPoint(e);
        if (!pts.has(e.pointerId)) {
          if (e.pointerType === "mouse" && this.current && this.tool !== "probe") this.setProbe(pt, false);
          return;
        }
        pts.set(e.pointerId, pt);
        if (pinch && pts.size >= 2) {
          const [a, b] = [...pts.values()];
          const d = Math.hypot(a.x - b.x, a.y - b.y), mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
          const z = clamp(pinch.zoom * d / pinch.d, 0.25, 20), f = z / pinch.zoom;
          const vp = this.vpAt(pinch.mid.x, pinch.mid.y), cx = vp.x + vp.w / 2, cy = vp.y + vp.h / 2;
          this.view.zoom = z;
          this.view.panX = mid.x - cx - (pinch.mid.x - cx - pinch.panX) * f;
          this.view.panY = mid.y - cy - (pinch.mid.y - cy - pinch.panY) * f;
          this.render();
          return;
        }
        if (!drag) return;
        const dx = pt.x - drag.x, dy = pt.y - drag.y;
        if (drag.mode === "geser") { this.view.panX = drag.panX + pt.x - drag.sx; this.view.panY = drag.panY + pt.y - drag.sy; this.render(); }
        else if (drag.mode === "gulir") {
          drag.acc += dy;
          const step = e.pointerType === "mouse" ? 6 : 10;
          const k = Math.trunc(drag.acc / step);
          if (k) { drag.acc -= k * step; this.show(this.index + k); }
        } else if (drag.mode === "wl" && this.wl) {
          const sens = this.isHf() ? Math.max(drag.wl.w, 20) / 250 : 1;
          this.setWindow(drag.wl.l + (pt.y - drag.sy) * sens, Math.max(drag.wl.w + (pt.x - drag.sx) * sens, this.isHf() ? 1 : 2), "kustom");
        } else if (drag.mode === "ukur" && this.draft) { this.draft.b = this.toImage(pt.x, pt.y); this.render(); }
        else if (drag.mode === "probe") this.setProbe(pt, true);
        drag.x = pt.x; drag.y = pt.y;
      });
      const end = (e) => {
        if (!pts.has(e.pointerId)) return;
        pts.delete(e.pointerId);
        if (pinch) { if (pts.size < 2) pinch = null; drag = null; this.draft = null; if (!pts.size) stage.classList.remove("dragging"); return; }
        if (drag) {
          const moved = Math.hypot(drag.x - drag.sx, drag.y - drag.sy);
          if (drag.mode === "ukur" && this.draft) {
            const m = this.toImage(0, 0), n = this.toImage(1, 0);
            const pxPerScreen = Math.hypot(n.x - m.x, n.y - m.y) || 1;
            const len = Math.hypot(this.draft.b.x - this.draft.a.x, this.draft.b.y - this.draft.a.y) / pxPerScreen;
            if (len > 4) { const list = this.measures.get(this.index) || []; list.push(this.draft); this.measures.set(this.index, list); }
            this.draft = null; this.render();
          }
          if (e.type === "pointerup" && moved < 6 && performance.now() - drag.t < 300) {
            if (performance.now() - lastTap < 320) { this.fit(); lastTap = 0; } else lastTap = performance.now();
          }
        }
        drag = null;
        if (!pts.size) stage.classList.remove("dragging");
      };
      stage.addEventListener("pointerup", end);
      stage.addEventListener("pointercancel", end);
      stage.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse" && this.probe && !this.probe.pinned) { this.probe = null; this.updateOverlay(); } });
    }

    setProbe(pt, pinned) {
      const p = this.toImage(pt.x, pt.y);
      if (!p) return;
      this.probe = { i: this.index, x: Math.floor(p.x), y: Math.floor(p.y), pinned };
      if (pinned) this.render(); else this.updateOverlay();
    }
  }

  window.EcoViewer = EcoViewer;
  window.EcoViewer.decodePng16 = decodePng16;
})();
