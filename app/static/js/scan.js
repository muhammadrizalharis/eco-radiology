/* Pindai QR/barcode pasien dengan ZXing (kamera langsung bila HTTPS, atau dari foto). */
(function () {
  "use strict";
  const form = document.getElementById("scan-form");
  const input = document.getElementById("code");
  const note = document.getElementById("scan-note");
  const video = document.getElementById("scan-video");
  let reader = null;
  let done = false;

  function submit(text) {
    if (done || !text) return;
    done = true;
    input.value = text;
    if (reader) reader.reset();
    note.textContent = "Barcode terbaca, membuka rekam pencitraan…";
    form.submit();
  }

  function getReader() {
    if (!window.ZXing) throw new Error(window.ecoT("Pustaka pemindai belum termuat."));
    if (!reader) reader = new window.ZXing.BrowserMultiFormatReader();
    return reader;
  }

  const secure = window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia;
  const startBtn = document.getElementById("start-camera");
  if (!secure) {
    startBtn.disabled = true;
    document.getElementById("secure-note").hidden = false;
  }
  startBtn.addEventListener("click", async () => {
    try {
      const r = getReader();
      document.getElementById("scan-idle").hidden = true;
      video.hidden = false;
      document.getElementById("scan-frame").hidden = false;
      await r.decodeFromVideoDevice(undefined, video, (result) => { if (result) submit(result.getText()); });
      startBtn.disabled = true;
    } catch (err) {
      note.textContent = window.ecoT("Kamera tidak dapat dibuka: ") + err.message;
      document.getElementById("scan-idle").hidden = false;
    }
  });

  document.getElementById("scan-photo").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const url = URL.createObjectURL(file);
    note.textContent = "Membaca barcode dari foto…";
    try {
      const result = await getReader().decodeFromImageUrl(url);
      submit(result.getText());
    } catch (err) {
      note.textContent = window.ecoT("Barcode tidak terbaca. Pastikan foto jelas, tidak buram, dan QR terlihat penuh.");
    } finally {
      URL.revokeObjectURL(url);
      e.target.value = "";
    }
  });
})();
