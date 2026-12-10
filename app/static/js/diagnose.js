/* Halaman "Diagnosa with AI": pilih/drag berkas, kamera, unggah bertahap + progres, lalu proses. */
(function () {
  "use strict";
  const form = document.getElementById("analysis-form");
  if (!form) return;
  const viewer = new window.EcoViewer(document.getElementById("viewer"), { count: 0 });
  const list = document.getElementById("file-list");
  const errorBox = document.getElementById("form-error");
  const startBtn = document.getElementById("start-btn");
  const IMAGE_RE = /\.(png|jpe?g|bmp|webp)$/i;
  const MAX_BATCH_FILES = 50;
  const MAX_BATCH_BYTES = 64 * 1024 * 1024;
  let files = [];
  let previews = [];

  const fmt = (b) => (b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB");
  const showError = (msg) => { errorBox.textContent = msg; errorBox.hidden = !msg; };

  function render() {
    previews.forEach((u) => URL.revokeObjectURL(u));
    const images = files.filter((f) => IMAGE_RE.test(f.name) || f.type.startsWith("image/"));
    previews = images.slice(0, 200).map((f) => URL.createObjectURL(f));
    viewer.setSources(previews);
    const others = files.length - images.length;
    const ph = document.querySelector("[data-placeholder]");
    if (ph && !previews.length && others) {
      ph.hidden = false;
      ph.querySelector("p").innerHTML = `${others} berkas (DICOM/NIfTI/ZIP) siap diunggah.<br><span class="small">Pratinjau tampil setelah diproses server.</span>`;
    }
    const total = files.reduce((s, f) => s + f.size, 0);
    list.innerHTML = files.length
      ? `<div><strong>${files.length} berkas</strong><strong>${fmt(total)}</strong></div>` +
        files.slice(0, 60).map((f) => `<div><span>${f.webkitRelativePath || f.name}</span><span class="muted">${fmt(f.size)}</span></div>`).join("") +
        (files.length > 60 ? `<div class="muted">… dan ${files.length - 60} berkas lain</div>` : "")
      : "";
  }

  function add(newFiles) {
    const seen = new Set(files.map((f) => (f.webkitRelativePath || f.name) + f.size));
    for (const f of newFiles) {
      const key = (f.webkitRelativePath || f.name) + f.size;
      if (!seen.has(key) && f.size > 0 && !f.name.startsWith(".")) { files.push(f); seen.add(key); }
    }
    showError("");
    render();
  }

  document.getElementById("file-input").addEventListener("change", (e) => { add(e.target.files); e.target.value = ""; });
  document.getElementById("folder-input").addEventListener("change", (e) => { add(e.target.files); e.target.value = ""; });

  const zone = document.querySelector("[data-dropzone]");
  ["dragenter", "dragover"].forEach((t) => zone.addEventListener(t, (e) => { e.preventDefault(); zone.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((t) => zone.addEventListener(t, () => zone.classList.remove("drag")));
  zone.addEventListener("drop", async (e) => {
    e.preventDefault();
    const items = [...(e.dataTransfer.items || [])];
    const entries = items.map((i) => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
    if (!entries.length) return add(e.dataTransfer.files);
    const collected = [];
    const walk = (entry) => new Promise((resolve) => {
      if (entry.isFile) entry.file((f) => { collected.push(f); resolve(); }, resolve);
      else if (entry.isDirectory) {
        const reader = entry.createReader();
        const readAll = () => reader.readEntries(async (batch) => {
          if (!batch.length) return resolve();
          await Promise.all(batch.map(walk));
          readAll();
        }, resolve);
        readAll();
      } else resolve();
    });
    await Promise.all(entries.map(walk));
    add(collected);
  });

  form.querySelectorAll('input[name="modality"]').forEach((r) => r.addEventListener("change", () => {
    const mri = form.modality.value === "MRI";
    document.getElementById("viewer-title").textContent = window.ecoT(mri ? "Citra MRI" : "Citra CT Scan");
    const select = document.getElementById("region");
    const exams = JSON.parse(select.dataset.exams)[form.modality.value];
    const keep = select.value;
    select.innerHTML = exams.map(([key, label, ai]) => `<option value="${key}">${label}${ai ? "" : window.ecoT(" — draf AI umum")}</option>`).join("");
    select.value = exams.some((e) => e[0] === keep) ? keep : exams[0][0];
    updateHint();
  }));

  const HINTS = {
    "CT:kepala": "AI spesialis tervalidasi: stroke hemoragik, stroke iskemik, atau normal + draf laporan MedGemma.",
    "MRI:kepala": "AI spesialis tervalidasi: glioma, meningioma, adenoma hipofisis, atau tanpa tumor + draf laporan MedGemma.",
    "CT:thorax": "AI spesialis tervalidasi: kanker paru (adenokarsinoma, karsinoma sel besar, karsinoma sel skuamosa) dan pneumonia COVID-19 + draf laporan MedGemma.",
    "CT:ginjal": "AI spesialis tervalidasi: kista ginjal, batu ginjal, tumor/massa ginjal, atau normal + draf laporan MedGemma.",
    "CT:abdomen": "AI spesialis tervalidasi (ginjal): kista ginjal, batu ginjal, tumor/massa ginjal, atau normal + draf laporan MedGemma.",
  };
  function updateHint() {
    const key = `${form.modality.value}:${form.region.value}`;
    const hint = document.getElementById("mode-hint");
    hint.textContent = window.ecoT(form.mode.value === "deskripsi" ? "Hanya draf laporan AI radiologi umum (MedGemma) — belum divalidasi untuk diagnosis."
      : HINTS[key] || "Belum ada model spesialis tervalidasi untuk jenis ini: hasil hanya draf laporan AI umum (MedGemma) yang belum divalidasi. Citra tetap tersimpan dan dapat dirujuk.");
  }
  form.region.addEventListener("change", updateHint);
  form.mode.addEventListener("change", updateHint);
  updateHint();

  // Kamera: getUserMedia butuh HTTPS/localhost; jika tidak tersedia pakai input kamera bawaan HP.
  const camInput = document.getElementById("camera-input");
  camInput.addEventListener("change", (e) => { add(e.target.files); e.target.value = ""; });
  document.getElementById("camera-btn").addEventListener("click", async () => {
    if (!(window.isSecureContext && navigator.mediaDevices?.getUserMedia)) return camInput.click();
    const dlg = document.createElement("dialog");
    dlg.innerHTML = `<h3 class="mb-1">${window.ecoT("Ambil Foto Citra")}</h3><video class="u-w-100pct u-r-12px u-bg-000" autoplay playsinline></video>
      <div class="row mt-1 u-jc-flex-end"><button type="button" class="btn outline" data-x>${window.ecoT("Batal")}</button><button type="button" class="btn" data-shot>${window.ecoT("Ambil foto")}</button></div>`;
    document.body.appendChild(dlg);
    let stream;
    const close = () => { stream?.getTracks().forEach((t) => t.stop()); dlg.close(); dlg.remove(); };
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1920 } } });
    } catch (err) { dlg.remove(); return camInput.click(); }
    const video = dlg.querySelector("video");
    video.srcObject = stream;
    dlg.querySelector("[data-x]").onclick = close;
    dlg.querySelector("[data-shot]").onclick = () => {
      const c = document.createElement("canvas");
      c.width = video.videoWidth; c.height = video.videoHeight;
      c.getContext("2d").drawImage(video, 0, 0);
      c.toBlob((blob) => { add([new File([blob], `kamera-${Date.now()}.jpg`, { type: "image/jpeg" })]); close(); }, "image/jpeg", 0.92);
    };
    dlg.showModal();
  });

  function batches() {
    const out = [];
    let cur = [], size = 0;
    for (const f of files) {
      if (cur.length && (cur.length >= MAX_BATCH_FILES || size + f.size > MAX_BATCH_BYTES)) { out.push(cur); cur = []; size = 0; }
      cur.push(f); size += f.size;
    }
    if (cur.length) out.push(cur);
    return out;
  }

  function uploadBatch(url, batch, onProgress) {
    return new Promise((resolve, reject) => {
      const fd = new FormData();
      batch.forEach((f) => fd.append("files", f, (f.webkitRelativePath || f.name).replace(/\//g, "__")));
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url);
      xhr.setRequestHeader("X-CSRF-Token", window.ECO.csrf());
      xhr.setRequestHeader("X-Requested-With", "fetch");
      xhr.setRequestHeader("Accept", "application/json");
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded);
      xhr.onload = () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (_) { /* bukan JSON */ }
        xhr.status < 300 ? resolve(data) : reject(new Error(data.detail || window.ecoT("Unggah gagal ({0})", xhr.status)));
      };
      xhr.onerror = () => reject(new Error("Koneksi terputus saat mengunggah."));
      xhr.send(fd);
    });
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!files.length) return showError(window.ecoT("Pilih minimal satu berkas citra (DICOM, NIfTI, ZIP, JPG, atau PNG)."));
    showError("");
    startBtn.disabled = true;
    const bar = document.getElementById("progress-bar");
    const pct = document.getElementById("progress-pct");
    const text = document.getElementById("progress-text");
    document.getElementById("upload-progress").hidden = false;
    try {
      const meta = new FormData();
      ["patient_id", "region", "mode", "study_date", "clinical_info"].forEach((k) => meta.append(k, form.elements[k].value));
      meta.append("modality", form.modality.value);
      meta.append("contrast", form.elements.contrast.checked ? "on" : "");
      const study = await window.ECO.fetchJSON("/api/pemeriksaan", { method: "POST", body: meta });
      const total = files.reduce((s, f) => s + f.size, 0) || 1;
      let done = 0;
      const groups = batches();
      for (let i = 0; i < groups.length; i++) {
        text.textContent = `Mengunggah ke cloud (${i + 1}/${groups.length})…`;
        const size = groups[i].reduce((s, f) => s + f.size, 0);
        await uploadBatch(`/api/pemeriksaan/${study.id}/berkas`, groups[i], (loaded) => {
          const p = Math.min(99, Math.round(((done + loaded) / total) * 100));
          bar.style.width = p + "%"; pct.textContent = p + "%";
        });
        done += size;
      }
      text.textContent = "Memulai analisis AI…";
      bar.style.width = "100%"; pct.textContent = "100%";
      const res = await window.ECO.fetchJSON(`/api/pemeriksaan/${study.id}/proses`, { method: "POST" });
      window.location.href = res.view_url;
    } catch (err) {
      showError(err.message);
      startBtn.disabled = false;
    }
  });
})();
