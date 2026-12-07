/* Tindakan kecil yang dulu ditulis sebagai skrip atau handler sebaris di templat.
   Dipisah ke berkas agar Content-Security-Policy dapat melarang skrip sebaris. */
(function () {
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-print]")) window.print();
    if (e.target.closest("[data-reload]")) location.reload();
  });
  document.addEventListener("change", (e) => {
    const field = e.target.closest("[data-autosubmit]");
    if (field && field.form) field.form.submit();
  });

  function start() {
    // Gambar sampul/thumbnail: URL ditaruh di data-bg karena CSP melarang atribut style sebaris
    document.querySelectorAll("[data-bg]").forEach((el) => {
      el.style.backgroundImage = `url("${el.dataset.bg.replace(/["\\\n]/g, encodeURIComponent)}")`;
    });
    // Penampil citra di portal pasien
    if (window.EcoViewer) {
      document.querySelectorAll("[data-viewer-auto]").forEach((el) => new EcoViewer(el, JSON.parse(el.dataset.viewer)));
    }
    // Korsel artikel utama di halaman berita
    const hero = document.querySelector("[data-carousel]");
    if (hero) {
      const slides = [...hero.querySelectorAll(".news-slide")], dots = [...hero.querySelectorAll(".dots button")];
      let i = 0;
      const go = (n) => {
        i = (n + slides.length) % slides.length;
        slides.forEach((s, k) => s.classList.toggle("on", k === i));
        dots.forEach((d, k) => d.classList.toggle("on", k === i));
      };
      dots.forEach((d, k) => d.addEventListener("click", () => go(k)));
      if (slides.length > 1) setInterval(() => go(i + 1), 7000);
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
