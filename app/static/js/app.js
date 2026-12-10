/* ECO-RADIOLOGY — perilaku umum UI. */
(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const csrf = () => $('meta[name="csrf-token"]')?.content || "";

  async function fetchJSON(url, opts = {}) {
    const headers = Object.assign({ "X-CSRF-Token": csrf(), "X-Requested-With": "fetch", Accept: "application/json" }, opts.headers || {});
    const res = await fetch(url, Object.assign({ credentials: "same-origin" }, opts, { headers }));
    let data = null;
    try { data = await res.json(); } catch (_) { /* respons bukan JSON */ }
    if (!res.ok) throw new Error((data && data.detail) || `Gagal (${res.status})`);
    return data;
  }
  window.ECO = { csrf, fetchJSON };

  document.addEventListener("click", (e) => {
    const toggle = e.target.closest("[data-dropdown-toggle]");
    $$("[data-dropdown].open").forEach((d) => { if (!toggle || d !== toggle.closest("[data-dropdown]")) d.classList.remove("open"); });
    if (toggle) toggle.closest("[data-dropdown]").classList.toggle("open");
    if (e.target.closest("[data-toggle-nav]")) document.body.classList.toggle("nav-open");
    else if (document.body.classList.contains("nav-open") && !e.target.closest(".sidebar")) document.body.classList.remove("nav-open");
  });

  document.addEventListener("submit", (e) => {
    const msg = (e.submitter && e.submitter.dataset.confirm) || e.target.dataset.confirm;
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  const flash = $("[data-flash]");
  if (flash) setTimeout(() => { flash.style.transition = "opacity .4s"; flash.style.opacity = "0"; setTimeout(() => flash.remove(), 450); }, 6500);

  // Sparkline kartu statistik
  $$("svg[data-spark]").forEach((svg) => {
    const vals = svg.dataset.spark.split(",").map(Number);
    const max = Math.max(...vals, 1);
    const pts = vals.map((v, i) => [(i / Math.max(vals.length - 1, 1)) * 92 + 2, 32 - (v / max) * 26]);
    const d = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
    const last = pts[pts.length - 1];
    svg.innerHTML = `<path d="${d}" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>` +
      `<circle cx="${last[0]}" cy="${last[1]}" r="3.2" fill="currentColor"/>`;
  });

  // Grafik batang CT vs MRI
  function drawBars(svg, data) {
    const W = 640, H = 260, L = 44, B = 34, T = 12;
    const all = data.ct.concat(data.mri);
    const top = Math.max(4, Math.ceil(Math.max(...all, 1) / 4) * 4);
    let out = "";
    for (let k = 0; k <= 4; k++) {
      const y = T + (H - B - T) * (1 - k / 4);
      out += `<line x1="${L}" x2="${W - 8}" y1="${y}" y2="${y}" stroke="#dbe9ec" stroke-dasharray="${k ? "4 4" : ""}"/>`;
      out += `<text x="${L - 10}" y="${y + 4}" text-anchor="end" font-size="12" fill="#5f7682">${Math.round((top * k) / 4)}</text>`;
    }
    const n = data.labels.length, slot = (W - L - 16) / n, bw = Math.min(30, slot / 3);
    data.labels.forEach((label, i) => {
      const cx = L + 8 + slot * i + slot / 2;
      [[data.ct[i], "#11807f", -bw - 3], [data.mri[i], "#7fdcd6", 3]].forEach(([v, color, dx]) => {
        const h = ((H - B - T) * v) / top;
        out += `<rect x="${cx + dx}" y="${H - B - h}" width="${bw}" height="${Math.max(h, 0)}" rx="4" fill="${color}"><title>${label}: ${v}</title></rect>`;
      });
      out += `<text x="${cx}" y="${H - 10}" text-anchor="middle" font-size="12" fill="#29434f">${label}</text>`;
    });
    svg.innerHTML = out;
  }
  const chart = $("#bar-chart");
  if (chart) {
    drawBars(chart, JSON.parse(chart.dataset.chart));
    $$("[data-range] [data-days]").forEach((btn) => btn.addEventListener("click", async () => {
      $$("[data-range] [data-days]").forEach((b) => b.classList.toggle("active", b === btn));
      try { drawBars(chart, await fetchJSON(`/api/statistik?hari=${btn.dataset.days}`)); } catch (err) { console.error(err); }
    }));
  }

  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  // Rentang tanggal (satu kolom "Rentang Tanggal" seperti desain)
  $$("[data-date-range]").forEach((box) => {
    const label = box.querySelector("[data-date-range-label]");
    const [from, to] = box.querySelectorAll('input[type="date"]');
    const fmt = (v) => (v ? new Date(v + "T00:00").toLocaleDateString(window.ecoLocale || "id-ID", { day: "2-digit", month: "short", year: "numeric" }) : "…");
    const sync = () => { label.textContent = from.value || to.value ? `${fmt(from.value)} – ${fmt(to.value)}` : window.ecoT("Rentang Tanggal"); };
    box.querySelector("[data-date-range-toggle]").addEventListener("click", (e) => { e.stopPropagation(); box.classList.toggle("open"); });
    box.querySelector("[data-date-range-clear]").addEventListener("click", () => { from.value = ""; to.value = ""; sync(); });
    [from, to].forEach((el) => el.addEventListener("change", sync));
    document.addEventListener("click", (e) => { if (!box.contains(e.target)) box.classList.remove("open"); });
    sync();
  });

  // Dropdown chip kategori "Lainnya"
  $$("[data-chip-more]").forEach((wrap) => {
    wrap.querySelector("button").addEventListener("click", (e) => { e.stopPropagation(); wrap.classList.toggle("open"); });
    document.addEventListener("click", () => wrap.classList.remove("open"));
  });
})();

// Bagikan gambar kartu pasien (Web Share API: WhatsApp, dsb. di HP); tombol hanya tampil bila perangkat mendukung berbagi berkas.
document.querySelectorAll("[data-share-card]").forEach((btn) => {
  const probe = new File([new Blob()], "x.png", { type: "image/png" });
  if (!(navigator.canShare && navigator.canShare({ files: [probe] }))) return;
  btn.hidden = false;
  btn.addEventListener("click", async () => {
    try {
      const res = await fetch(btn.dataset.shareCard, { credentials: "same-origin" });
      const file = new File([await res.blob()], btn.dataset.shareName, { type: "image/png" });
      await navigator.share({ files: [file], title: btn.dataset.shareName, text: btn.dataset.shareText });
    } catch (err) {
      if (err && err.name !== "AbortError") window.location.href = btn.dataset.shareCard + "?unduh=1";
    }
  });
});

// Tabel responsif: di layar HP setiap baris tampil sebagai kartu (label kolom diambil dari header) — tanpa geser horizontal.
document.querySelectorAll("table.tbl").forEach((table) => {
  const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
  if (!heads.length) return;
  table.classList.add("stack");
  table.querySelectorAll("tbody tr").forEach((tr) => {
    [...tr.children].forEach((td, i) => {
      if (td.hasAttribute("colspan")) { td.dataset.label = ""; return; }
      if (!td.dataset.label) td.dataset.label = heads[i] || "";
      if (!td.querySelector(":scope > .cell")) {  // isi sel dibungkus agar label kiri + isi kanan tetap rapi saat bertumpuk
        const cell = document.createElement("div"); cell.className = "cell";
        while (td.firstChild) cell.appendChild(td.firstChild);
        td.appendChild(cell);
      }
    });
  });
});

// Satu akun satu perangkat: sinyal aktif berkala; bila sesi diambil alih / diakhiri admin, kembali ke halaman masuk.
if (document.body.dataset.auth === "1") {
  const ping = async () => {
    try {
      const res = await fetch("/api/sesi", { credentials: "same-origin", headers: { Accept: "application/json" }, cache: "no-store" });
      if (res.status === 401) {
        const info = await res.json().catch(() => ({}));
        window.location.href = "/welcome?next=" + encodeURIComponent(location.pathname + location.search) + (info.ended_elsewhere ? "&sesi=berakhir" : "");
      }
    } catch (_) { /* jaringan putus: coba lagi pada interval berikutnya */ }
  };
  setInterval(ping, 120000);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") ping(); });
}
