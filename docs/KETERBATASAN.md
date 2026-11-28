# Keterbatasan yang diketahui dan pekerjaan berikutnya

Keadaan per 28 November 2026. Daftar ini hanya mencakup web; angka kinerja model berasal dari notebook penelitian (lihat [README](../README.md)).

## Keamanan dan operasional

| # | Kekurangan | Keadaan sekarang | Tindak lanjut |
|---|---|---|---|
| 1 | HTTP biasa belum dialihkan ke HTTPS | Di situs publik, alamat `http://` dijawab langsung. Cookie sesi tanpa tanda `Secure`, dan header HSTS tidak ada | PR #1 (belum di-merge, belum dipasang) |
| 2 | Tidak ada Content-Security-Policy | Header keamanan lain sudah ada (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`) | Belum dikerjakan |
| 3 | Belum ada cadangan otomatis | Basis data dan penyimpanan citra hanya ada di satu server | Belum dikerjakan |
| 4 | Penyimpanan belum dienkripsi | Citra dan basis data disimpan tanpa enkripsi saat diam | Belum dikerjakan |
| 5 | Tidak ada verifikasi dua langkah | Login hanya dengan email dan kata sandi | Belum dikerjakan |
| 6 | Tidak ada "lupa kata sandi" mandiri | Kata sandi hanya bisa direset oleh admin RS atau Super Admin; aplikasi tidak mengirim email | Belum dikerjakan |
| 7 | Tidak ada halaman kebijakan privasi dan persetujuan pasien | Persetujuan pasien tidak dicatat di sistem | Perlu keputusan pemilik |
| 8 | Akun demo masih aktif di situs publik | Dua RS demo memakai satu kata sandi bersama | Perlu keputusan pemilik |
| 9 | Data uji sistem masih tersimpan | 4 RS uji (nonaktif) dengan 60 pemeriksaan; ikut terhitung di dasbor Super Admin | Perlu keputusan pemilik |
| 10 | Pembatas percobaan login per proses | Hitungan disimpan di memori tiap proses; dengan dua proses aplikasi, batasnya efektif dua kali lipat dan kembali nol saat restart | Belum dikerjakan |
| 11 | Satu server, satu worker | Tidak ada cadangan layanan; analisis antre satu per satu | Belum dikerjakan |
| 12 | Tidak ada pemantauan otomatis | Tidak ada peringatan bila layanan mati | Belum dikerjakan |
| 13 | Uji otomatis dijalankan manual | Belum ada CI di GitHub | Belum dikerjakan |

## Model dan hasil analisis

- **Cakupan terbatas.** Model spesialis hanya untuk 6 jenis pemeriksaan (12 penyakit). Pemeriksaan lain hanya mendapat draf umum berlabel "belum divalidasi".
- **Sensitivitas rendah untuk tiga penyakit.** Tumor ginjal 67,1%, pneumonia COVID-19 72,7%, stroke iskemik 85,9%.
- **Belum divalidasi pada data rumah sakit di Indonesia.** Model dilatih pada dataset publik. Pada dataset ginjal lain, akurasi model ginjal turun menjadi 77,2% dan 64,7%.
- **Analisis per potongan, bukan volume.** Paling banyak 600 potongan disimpan dan 256 potongan dianalisis per pemeriksaan; sisanya diambil secara berselang.
- **Heatmap bukan lokasi lesi.** Pada uji masker tumor, puncak heatmap berada di dalam lesi paling banyak pada 37,4% potongan. CT thorax (kanker paru, COVID-19) tidak punya heatmap karena modelnya transformer.
- **Foto HP.** Potongan koronal dan sagital tidak dikenali atau ditolak, padahal model hanya dilatih pada potongan aksial. Pemotongan area pemindaian memakai aturan sederhana.
- **Draf MedGemma bisa keliru.** Draf bergantung pada layanan Ollama di GPU yang dipakai bersama.
- **Kecepatan.** Analisis berjalan di CPU, sekitar 2–3 detik per citra. Waktu untuk seri DICOM penuh belum diukur.
- **Penampil citra.** Menampilkan citra hasil konversi, bukan penampil DICOM diagnostik (tanpa pengaturan window HU, pengukuran, atau rekonstruksi).

## Fitur yang belum ada

- APK Android (PWA sudah tersedia).
- Panduan pengguna untuk rumah sakit.
- Pemberitahuan rujukan masuk lewat WhatsApp atau email.
- Integrasi PACS/DICOMweb dan SATUSEHAT.

## Pengujian yang belum dilakukan

- Scan QR dengan kamera, kirim kartu lewat WhatsApp, dan pemasangan PWA di HP sungguhan.
- Uji beban untuk unggahan DICOM serentak (uji beban sejauh ini hanya permintaan halaman, 50 pengguna).
- Uji keamanan oleh pihak lain.

## Status hukum

Platform ini alat bantu skrining dan rujukan, bukan alat kesehatan terdaftar. Semua hasil analisis berstatus draf dan harus diverifikasi dokter.
