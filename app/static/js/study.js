/* Halaman hasil pemeriksaan: viewer, polling status, grafik probabilitas, draf AI. */
(function () {
  "use strict";
  const root = document.getElementById("study");
  const viewerEl = document.getElementById("viewer");
  if (!root || !viewerEl) return;

  const viewer = new window.EcoViewer(viewerEl, JSON.parse(viewerEl.dataset.viewer || "{}"));
  document.querySelectorAll("[data-goto]").forEach((a) => a.addEventListener("click", (e) => {
    e.preventDefault();
    viewer.show(+a.dataset.goto);
    viewerEl.scrollIntoView({ behavior: "smooth", block: "center" });
  }));

  const box = document.getElementById("lightbox");
  document.querySelectorAll("[data-lightbox]").forEach((img) => img.addEventListener("click", () => {
    box.querySelector("img").src = img.src;
    box.showModal();
  }));

  document.querySelectorAll("svg[data-probs]").forEach((svg) => {
    const probs = svg.dataset.probs.split(",").map(Number);
    const sliceOf = svg.dataset.index ? svg.dataset.index.split(",").map(Number) : probs.map((_, i) => i);
    const thr = +svg.dataset.threshold || 0.5;
    const n = probs.length, w = 300 / n;
    let out = `<line x1="0" x2="300" y1="${68 - thr * 64}" y2="${68 - thr * 64}" stroke="#e5484d" stroke-dasharray="4 3"/>`;
    probs.forEach((p, i) => {
      const h = Math.max(1, p * 64);
      out += `<rect x="${i * w + 0.5}" y="${68 - h}" width="${Math.max(w - 1, 1)}" height="${h}" fill="${p >= thr ? "#e5484d" : "#2dc2bb"}" data-i="${sliceOf[i]}"><title>Slice ${sliceOf[i] + 1}: ${(p * 100).toFixed(1)}%</title></rect>`;
    });
    svg.innerHTML = out;
    svg.style.cursor = "pointer";
    svg.addEventListener("click", (e) => { const i = e.target.dataset.i; if (i !== undefined) viewer.show(+i); });
  });

  const useAi = document.getElementById("use-ai");
  if (useAi) useAi.addEventListener("click", () => {
    const form = document.getElementById("dx-form");
    const set = (name, value) => { const el = form.elements[name]; if (el && value && !el.value) el.value = value; };
    set("findings", useAi.dataset.findings);
    set("impression", useAi.dataset.impression);
    set("recommendation", useAi.dataset.reco);
    set("diagnosis", useAi.dataset.dx);
    set("icd10", useAi.dataset.icd);
    form.elements.impression.focus();
  });

  const busy = ["diproses", "analisis_ai"];
  if (busy.includes(root.dataset.status)) {
    let signature = null;
    const tick = async () => {
      try {
        const data = await window.ECO.fetchJSON(`/api/pemeriksaan/${root.dataset.study}/status`);
        const sig = JSON.stringify([data.status, data.num_slices, data.ai.map((a) => a.status)]);
        if (signature !== null && sig !== signature) return window.location.reload();
        signature = sig;
        const info = document.getElementById("queue-info");
        if (info) info.textContent = data.queue_position ? window.ecoT("Antrean ke-{0}", data.queue_position + 1) : "";
        if (!busy.includes(data.status)) return window.location.reload();
      } catch (err) { console.warn(err); }
      setTimeout(tick, 2500);
    };
    setTimeout(tick, 1500);
  }
})();
