/* Formulir identitas fasilitas: menampilkan isian sesuai jenis fasilitas dan status akreditasi,
   serta membatasi pilihan kabupaten/kota pada provinsi yang dipilih. Tanpa skrip ini semua isian tetap tampil
   dan pemeriksaan dilakukan di server. */
(function () {
  const form = document.querySelector("[data-facility-form]");
  if (!form) return;
  const HOSPITAL = form.dataset.hospitalKind;
  const valueOf = (name) => { const el = form.elements[name]; return el ? el.value : ""; };

  // data-when="a=1;b!=2|c=3" → (a = 1) DAN (b ≠ 2 ATAU c = 3)
  function matches(expression) {
    return expression.split(";").every((group) => group.split("|").some((rule) => {
      const negate = rule.includes("!=");
      const [name, expected] = rule.split(negate ? "!=" : "=");
      return (valueOf(name.trim()) === expected.trim()) !== negate;
    }));
  }

  const regency = form.querySelector("[data-regency]");
  const province = form.querySelector("[data-province]");
  const regencies = [...regency.querySelectorAll("optgroup")].flatMap((group) =>
    [...group.querySelectorAll("option")].map((o) => ({ province: group.dataset.provinceCode, code: o.value, name: o.textContent })));

  function fillRegencies() {
    const current = regency.value;
    const options = regencies.filter((r) => r.province === province.value);
    regency.replaceChildren(new Option(province.value ? "Pilih…" : "Pilih provinsi dahulu", ""),
      ...options.map((r) => new Option(r.name, r.code, false, r.code === current)));
  }

  function apply() {
    form.querySelectorAll("[data-when]").forEach((box) => {
      const show = matches(box.dataset.when) && !box.parentElement.closest("[data-when][hidden]");
      box.hidden = !show;
      box.querySelectorAll("input,select,textarea").forEach((el) => { if (!el.hasAttribute("data-locked")) el.disabled = !show; });
    });
    const code = form.querySelector("[data-registry]");
    const hospital = valueOf("kind") === HOSPITAL;
    code.required = hospital;
    code.inputMode = hospital ? "numeric" : "text";
    if (hospital) { code.pattern = "[0-9]{7}"; code.title = "7 digit angka"; code.placeholder = "7 digit"; }
    else { code.removeAttribute("pattern"); code.removeAttribute("title"); code.placeholder = ""; }
  }

  province.addEventListener("change", fillRegencies);
  form.addEventListener("change", apply);
  fillRegencies();
  apply();

  // Bawa pengguna ke isian pertama yang ditolak server
  const firstError = form.querySelector(".field.invalid");
  if (firstError) firstError.scrollIntoView({ block: "center" });
})();
