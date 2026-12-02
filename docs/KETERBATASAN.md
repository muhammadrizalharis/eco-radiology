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
| Draf MedGemma | Bisa keliru, dan bergantung pada layanan Ollama yang dipakai bersama pengguna lain di server. Instans yang sudah memuat model didahulukan dan model dibiarkan termuat 10 menit, tetapi bila semua instans penuh oleh pekerjaan pihak lain, draf tetap tertunda sampai batas waktu habis. Batas permintaan serentak hanya mengatur permintaan aplikasi ini, bukan antrean instans. Cache draf hanya berguna untuk citra yang benar-benar identik (misalnya unggahan ganda). |
| Kecepatan | Model spesialis berjalan di CPU. Pada server pengembang yang dipakai bersama, hasil spesialis keluar dalam median 2–3 detik untuk satu citra dan 20–29 detik untuk pemeriksaan berisi 256 citra (CT kepala, MRI kepala, CT ginjal; berkas PNG kecil). Untuk seri DICOM asli (CT publik dari Imaging Data Commons, 3 ulangan per seri, `scripts/ukur_dicom.py`; server pengembang dipakai bersama, beban tinggi dari pelatihan model lain, 8 utas CPU per worker), median waktunya: CT kepala 31 slice, pengolahan unggahan 3,3 detik + spesialis 2,8 detik; CT toraks 118 slice, 9,2 + 5,8 detik; CT toraks 251 slice, 33,9 + 11,9 detik. Draf MedGemma diukur terpisah tanpa cache: median 17,6–32,8 detik (rentang 16–35 detik), dan draf pertama saat model belum termuat 165 detik karena satu instans Ollama tidak menjawab dalam batas 60 detik. Jadi hasil spesialis untuk seri 250 slice tersedia sekitar 46 detik setelah job mulai, dan seluruh hasil termasuk draf sekitar 1 menit, belum termasuk waktu unggah dan antrean. Waktu memuat model spesialis (0,4–2,8 detik, sekali per worker) tidak termasuk. |
| Penampil | Penampil web ringan untuk telaah, bukan penampil DICOM diagnostik bersertifikat dan tidak terdaftar sebagai alat kesehatan (FDA atau Kemenkes). Untuk seri DICOM yang diunggah setelah pembaruan ini tersedia window/level dalam HU, ukur jarak dalam mm, dan nilai HU di titik; datanya disimpan sebagai PNG 16-bit pada ukuran pratinjau (sisi terpanjang paling besar 1024 piksel), sehingga citra yang lebih besar diperkecil dan jarak pikselnya disesuaikan. Pemeriksaan lama, foto, JPG/PNG, dan PDF hanya punya pratinjau 8-bit, sehingga hanya kecerahan dan kontras yang bisa diatur dan nilai piksel tidak berarti HU. Ukuran memakai PixelSpacing tanpa koreksi kalibrasi; bila PixelSpacing tidak ada, ukuran ditulis dalam piksel. Tidak ada rekonstruksi multiplanar (MPR), anotasi tersimpan, perbandingan dua pemeriksaan, atau kalibrasi monitor. Bila seri lebih dari 600 slice, slice diambil berselang. |

## Keamanan dan operasional

| Hal | Keadaan |
|---|---|
| Verifikasi fasilitas | Platform memeriksa format dan konsistensi identitas yang diisi, lalu Super Admin mencocokkannya secara manual. Platform tidak menanyakan registri Kemenkes atau OSS secara otomatis. Salinan izin operasional dan sertifikat akreditasi kini diunggah saat pendaftaran, tetapi keasliannya tetap diperiksa manual oleh Super Admin; platform hanya memeriksa jenis dan ukuran berkas. Fasilitas yang mendaftar sebelum fitur ini belum punya dokumen sampai admin RS-nya mengunggah di Pengaturan. |
| Content-Security-Policy | Skrip dibatasi ke berkas situs sendiri. Gaya sebaris (`style="…"`) masih diizinkan karena dipakai di banyak templat. |
| Enkripsi saat diam | Citra dan berkas pemeriksaan dienkripsi aplikasi (AES-256-GCM) bila kunci penyimpanan dipasang; objek yang tersimpan sebelum itu tetap polos sampai `scripts/enkripsi_objek.py` dijalankan. **Basis data PostgreSQL (termasuk nama, NIK, nomor RM, dan tanggal lahir pasien) tidak dienkripsi** oleh aplikasi: kolom itu dipakai untuk pencarian sebagian (`ILIKE`), keunikan NIK, dan verifikasi portal pasien, sehingga enkripsi per kolom akan mematahkan fitur tersebut dan memerlukan migrasi data produksi yang berisiko. Perlindungan yang disarankan untuk volume basis data adalah enkripsi disk (LUKS) di tingkat server. Kunci penyimpanan berada di server yang sama, jadi enkripsi ini melindungi dari bocornya isi bucket/cadangan/disk lepas, bukan dari orang yang menguasai server yang sedang berjalan. Cadangan ke luar server dienkripsi. |
| Login | Verifikasi dua langkah (TOTP) tersedia tetapi opsional, termasuk untuk Super Admin; platform tidak mewajibkannya. Rahasia TOTP dienkripsi (AES-256-GCM, turunan kunci penyimpanan) bila kunci penyimpanan dipasang; rahasia lama dienkripsi otomatis saat aplikasi mulai. Tanpa kunci penyimpanan rahasia tetap tersimpan polos (dengan peringatan di log). Kunci berada di server yang sama, jadi enkripsi ini melindungi salinan basis data atau cadangan yang bocor, bukan server yang dikuasai penyerang. Bila kunci penyimpanan hilang, TOTP semua akun harus direset. Kode pemulihan disimpan sebagai hash. Kegagalan login di pintu Super Admin dicatat di log audit dan dilaporkan pemantau bila menumpuk. |
| Lupa kata sandi | Reset mandiri lewat email hanya berfungsi setelah `SMTP_*` diisi. Tanpa itu, kata sandi direset oleh admin RS atau Super Admin. Email dikirim dari proses aplikasi tanpa antrean ulang; bila server SMTP gagal, kegagalan hanya tercatat di log dan pengguna perlu meminta ulang. |
| Pembatas percobaan | Percobaan login, tanggal lahir di portal pasien, dan pindai kode dihitung di basis data, sehingga batasnya sama untuk semua proses aplikasi. Batas berlaku per alamat pengunjung dan akun; serangan dari banyak alamat sekaligus tidak tertahan oleh pembatas ini. Pintu login Super Admin punya batas tambahan per email (5 kali gagal per 15 menit, dari alamat mana pun); akibatnya orang yang mengetahui alamat pintu dan email Super Admin dapat membuat akun itu terkunci sementara selama 15 menit. |
| Persetujuan pasien | Halaman kebijakan privasi tersedia, dan persetujuan pasien/wali dicatat saat pendaftaran pasien (cara, petugas, waktu, versi kebijakan). Sistem hanya mencatat pernyataan petugas; formulir tertulis yang ditandatangani tetap disimpan rumah sakit di luar platform. Pasien lama perlu dicatat persetujuannya sebelum kartu atau rujukan baru dibuat. Teks kebijakan belum ditinjau ahli hukum. |
| Ketersediaan | Satu server. Beberapa proses worker (bawaan 3) mengerjakan antrean bersamaan dan saling menggantikan bila satu mati, tetapi basis data, penyimpanan objek, dan aplikasi tetap satu salinan di satu mesin. Semua kontainer dibatasi ke CPU 0–39 karena server dipakai bersama. |
| Pemantauan | `scripts/pantau.py` (timer systemd tiap 5 menit) memeriksa situs, worker, antrean, disk, cadangan, dan Ollama, lalu memberi tahu lewat email/Telegram saat status berubah. Pemantau berjalan di server yang sama, jadi bila server mati seluruhnya ia tidak bisa mengirim pemberitahuan. Untuk itu tersedia `/healthz` publik untuk layanan uptime luar dan ping heartbeat (`PANTAU_HEARTBEAT_URL`) untuk layanan dead-man's-switch, tetapi keduanya baru aktif setelah pengelola mendaftar di layanan tersebut (lihat [OPERASIONAL.md](OPERASIONAL.md)). Kontainer aplikasi berstatus *unhealthy* bila tidak ada worker yang hidup. |
| Uji otomatis | Berjalan di GitHub Actions pada tiap perubahan, dengan SQLite dan MedGemma tiruan. Belum ada uji lewat peramban, uji rutin pada PostgreSQL, atau uji keamanan oleh pihak lain. |

## Fitur yang belum ada

- Integrasi PACS/DICOMweb dan SATUSEHAT.
- Pemberitahuan rujukan masuk lewat WhatsApp atau email.
- Panduan pengguna untuk rumah sakit.

## Pengujian yang belum dilakukan

- Uji beban untuk unggahan DICOM serentak. Uji beban sejauh ini hanya permintaan halaman dengan 50 pengguna.
- Uji keamanan oleh pihak independen.
- Uji kegunaan bersama staf rumah sakit.
