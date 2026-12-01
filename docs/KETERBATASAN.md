# Keterbatasan yang diketahui

Daftar ini ditulis agar siapa pun yang memasang atau menilai ECO-RADIOLOGY tahu batasnya. Angka kinerja model berasal dari
penelitian yang menyertai platform ini.

## Status

ECO-RADIOLOGY adalah alat bantu skrining dan rujukan. Ia bukan alat kesehatan terdaftar dan belum melalui uji klinis
prospektif. Semua keluaran AI berstatus draf dan harus diverifikasi dokter.

## Model dan hasil analisis

| Hal | Keadaan |
|---|---|
| Cakupan | Model spesialis hanya untuk 6 jenis pemeriksaan (12 penyakit). Pemeriksaan lain hanya mendapat draf umum berlabel "belum divalidasi". |
| Sensitivitas rendah | Tumor ginjal 67,1%, pneumonia COVID-19 72,7%, stroke iskemik 85,9%. |
| Data pelatihan | Dataset terbuka. Selain uji foto HP di bawah, model belum divalidasi pada data rumah sakit di Indonesia. Pada dataset ginjal lain, akurasi model ginjal turun menjadi 77,2% dan 64,7%. |
| Per potongan, bukan volume | Paling banyak 600 potongan disimpan dan 256 potongan dianalisis per pemeriksaan; sisanya diambil berselang. |
| Peta sorotan | Bukan lokasi lesi. Pada uji dengan masker tumor, puncaknya berada di dalam lesi paling banyak pada 37,4% potongan. Model CT toraks berbasis transformer tidak punya peta sorotan. |
| Foto dari HP | Akurasi pada citra hasil ekspor tidak berlaku untuk foto layar. Pada 430 foto HP layar CT kepala dari satu rumah sakit, sistem stroke hanya menandai 53,7% foto berlabel stroke iskemik (spesifisitas 92,4%). Model dilatih pada potongan aksial dari citra hasil ekspor, sedangkan foto juga memuat potongan koronal dan sagital, dan bidang potongan tidak dikenali oleh platform. Pemotongan area pemindaian memakai aturan sederhana. Hasil dari foto kamera diberi peringatan di halaman hasil dan laporan; foto yang data pemotretannya sudah hilang (misalnya setelah dikirim lewat aplikasi pesan) hanya dikenali bila tampak sebagai foto layar. |
| Draf MedGemma | Bisa keliru, dan bergantung pada layanan Ollama yang tersedia. Bila instans utama sedang penuh, draf pertama tertunda sampai batas waktu percobaan habis sebelum instans cadangan dipakai. |
| Kecepatan | Model spesialis berjalan di CPU. Pada server pengembang yang dipakai bersama, hasil spesialis keluar dalam median 2–3 detik untuk satu citra dan 20–29 detik untuk pemeriksaan berisi 256 citra (CT kepala, MRI kepala, CT ginjal; berkas PNG kecil). Waktu untuk seri DICOM asli belum diukur. |
| Penampil | Menampilkan citra hasil konversi. Bukan penampil DICOM diagnostik: tidak ada pengaturan window HU, pengukuran, atau rekonstruksi. |

## Keamanan dan operasional

| Hal | Keadaan |
|---|---|
| Verifikasi fasilitas | Platform memeriksa format dan konsistensi identitas yang diisi, lalu Super Admin mencocokkannya secara manual. Platform tidak menanyakan registri Kemenkes atau OSS secara otomatis. Salinan izin operasional dan sertifikat akreditasi kini diunggah saat pendaftaran, tetapi keasliannya tetap diperiksa manual oleh Super Admin; platform hanya memeriksa jenis dan ukuran berkas. Fasilitas yang mendaftar sebelum fitur ini belum punya dokumen sampai admin RS-nya mengunggah di Pengaturan. |
| Content-Security-Policy | Skrip dibatasi ke berkas situs sendiri. Gaya sebaris (`style="…"`) masih diizinkan karena dipakai di banyak templat. |
| Enkripsi saat diam | Citra dan basis data di server tidak dienkripsi oleh aplikasi. Cadangan ke luar server dienkripsi. |
| Login | Verifikasi dua langkah (TOTP) tersedia tetapi opsional, termasuk untuk Super Admin; platform tidak mewajibkannya. Rahasia TOTP disimpan di basis data tanpa enkripsi tambahan (kode pemulihan disimpan sebagai hash), sehingga siapa pun yang memegang salinan basis data dapat membuat kode. |
| Lupa kata sandi | Reset mandiri lewat email hanya berfungsi setelah `SMTP_*` diisi. Tanpa itu, kata sandi direset oleh admin RS atau Super Admin. Email dikirim dari proses aplikasi tanpa antrean ulang; bila server SMTP gagal, kegagalan hanya tercatat di log dan pengguna perlu meminta ulang. |
| Pembatas percobaan | Percobaan login, tanggal lahir di portal pasien, dan pindai kode dihitung di basis data, sehingga batasnya sama untuk semua proses aplikasi. Batas berlaku per alamat pengunjung dan akun; serangan dari banyak alamat sekaligus tidak tertahan oleh pembatas ini. |
| Persetujuan pasien | Halaman kebijakan privasi tersedia, dan persetujuan pasien/wali dicatat saat pendaftaran pasien (cara, petugas, waktu, versi kebijakan). Sistem hanya mencatat pernyataan petugas; formulir tertulis yang ditandatangani tetap disimpan rumah sakit di luar platform. Pasien lama perlu dicatat persetujuannya sebelum kartu atau rujukan baru dibuat. Teks kebijakan belum ditinjau ahli hukum. |
| Ketersediaan | Dirancang untuk satu server dan satu pekerja. Analisis antre satu per satu. |
| Pemantauan | Tidak ada peringatan otomatis bila layanan mati. Cadangan yang terlewat ditandai di halaman Super Admin. |
| Uji otomatis | Berjalan di GitHub Actions pada tiap perubahan, dengan SQLite dan MedGemma tiruan. Belum ada uji lewat peramban, uji rutin pada PostgreSQL, atau uji keamanan oleh pihak lain. |

## Fitur yang belum ada

- Integrasi PACS/DICOMweb dan SATUSEHAT.
- Pemberitahuan rujukan masuk lewat WhatsApp atau email.
- Panduan pengguna untuk rumah sakit.

## Pengujian yang belum dilakukan

- Uji beban untuk unggahan DICOM serentak. Uji beban sejauh ini hanya permintaan halaman dengan 50 pengguna.
- Uji keamanan oleh pihak independen.
- Uji kegunaan bersama staf rumah sakit.
