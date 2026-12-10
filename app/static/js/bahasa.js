/* Teks antarmuka yang dibuat JavaScript, mengikuti bahasa halaman (<html lang>). Teks Indonesia adalah kunci; {0}, {1} = isian. */
(() => {
  const EN = {
    "Nilai {0}": "Value {0}", "Piksel {0} (8-bit)": "Pixel {0} (8-bit)", "Lokasi {0} mm": "Location {0} mm",
    "Tebal {0} mm": "Thickness {0} mm", "Piksel {0} mm": "Pixel {0} mm",
    "Kecerahan {0}% · Kontras {1}%": "Brightness {0}% · Contrast {1}%", "Pratinjau lokal": "Local preview",
    "Pratinjau 8-bit": "8-bit preview", "Putar {0}°": "Rotate {0}°", "Balik H": "Flip H", "Balik V": "Flip V",
    "Heatmap di slice {0}": "Heat map on slice {0}", "Bantu deteksi: {0} kotak (bukan diagnosis)": "Detection aid: {0} boxes (not a diagnosis)",
    "Gagal memuat slice": "Failed to load slice", "Jeda cine (spasi)": "Pause cine (space)", "Putar cine (spasi)": "Play cine (space)",
    "Keluar layar penuh (Esc)": "Exit full screen (Esc)", "Layar penuh (f)": "Full screen (f)",
    "Bawaan": "Default", "Gambar unggahan": "Uploaded images", "Otomatis": "Automatic", "Dari DICOM": "From DICOM", "Kustom": "Custom",
    "Otak 40/80": "Brain 40/80", "Tulang 500/2000": "Bone 500/2000", "Paru −600/1500": "Lung −600/1500",
    "Abdomen/jaringan lunak 40/400": "Abdomen/soft tissue 40/400",
    " — draf AI umum": " — general AI draft", "Citra MRI": "MRI Image", "Citra CT Scan": "CT Scan Image",
    "AI spesialis tervalidasi: stroke hemoragik, stroke iskemik, atau normal + draf laporan MedGemma.":
      "Validated specialist AI: haemorrhagic stroke, ischaemic stroke or normal + MedGemma draft report.",
    "AI spesialis tervalidasi: glioma, meningioma, adenoma hipofisis, atau tanpa tumor + draf laporan MedGemma.":
      "Validated specialist AI: glioma, meningioma, pituitary adenoma or no tumour + MedGemma draft report.",
    "AI spesialis tervalidasi: kanker paru (adenokarsinoma, karsinoma sel besar, karsinoma sel skuamosa) dan pneumonia COVID-19 + draf laporan MedGemma.":
      "Validated specialist AI: lung cancer (adenocarcinoma, large cell carcinoma, squamous cell carcinoma) and COVID-19 pneumonia + MedGemma draft report.",
    "AI spesialis tervalidasi: kista ginjal, batu ginjal, tumor/massa ginjal, atau normal + draf laporan MedGemma.":
      "Validated specialist AI: kidney cyst, kidney stone, kidney tumour/mass or normal + MedGemma draft report.",
    "AI spesialis tervalidasi (ginjal): kista ginjal, batu ginjal, tumor/massa ginjal, atau normal + draf laporan MedGemma.":
      "Validated specialist AI (kidney): kidney cyst, kidney stone, kidney tumour/mass or normal + MedGemma draft report.",
    "Hanya draf laporan AI radiologi umum (MedGemma) — belum divalidasi untuk diagnosis.":
      "General radiology AI draft report only (MedGemma) — not validated for diagnosis.",
    "Belum ada model spesialis tervalidasi untuk jenis ini: hasil hanya draf laporan AI umum (MedGemma) yang belum divalidasi. Citra tetap tersimpan dan dapat dirujuk.":
      "No validated specialist model for this type yet: the result is only an unvalidated general AI (MedGemma) draft report. The images are still stored and can be referred.",
    "Ambil Foto Citra": "Take an Image Photo", "Batal": "Cancel", "Ambil foto": "Take photo", "Unggah gagal ({0})": "Upload failed ({0})",
    "Pilih minimal satu berkas citra (DICOM, NIfTI, ZIP, JPG, atau PNG).": "Choose at least one image file (DICOM, NIfTI, ZIP, JPG or PNG).",
    "Pustaka pemindai belum termuat.": "The scanner library has not loaded yet.", "Kamera tidak dapat dibuka: ": "The camera cannot be opened: ",
    "Barcode tidak terbaca. Pastikan foto jelas, tidak buram, dan QR terlihat penuh.":
      "The barcode could not be read. Make sure the photo is clear, not blurred, and the whole QR is visible.",
    "Rentang Tanggal": "Date Range", "Antrean ke-{0}": "Queue position {0}",
  };
  const english = document.documentElement.lang === "en";
  window.ecoLocale = english ? "en-GB" : "id-ID";
  window.ecoT = (text, ...args) => {
    let out = english && EN[text] !== undefined ? EN[text] : text;
    args.forEach((value, i) => { out = out.split(`{${i}}`).join(String(value)); });
    return out;
  };
})();
