<p align="center">
  <img src="docs/assets/hero.svg" width="100%" alt="ECO-RADIOLOGY, platform radiologi berbantuan AI">
</p>

<p align="center">
  <b>Rumah sakit mengunggah CT Scan dan MRI. Pasien membawa kode QR. Rumah sakit rujukan memindainya dan langsung melihat citra, hasil AI, serta diagnosa dokter.</b>
</p>

<p align="center">
  <a href="#cara-kerja">Cara kerja</a> ·
  <a href="#tampilan">Tampilan</a> ·
  <a href="#fitur">Fitur</a> ·
  <a href="#model-ai">Model AI</a> ·
  <a href="#arsitektur">Arsitektur</a> ·
  <a href="#memulai">Memulai</a> ·
  <a href="#keamanan">Keamanan</a> ·
  <a href="#keterbatasan">Keterbatasan</a> ·
  <a href="#lisensi">Lisensi</a>
</p>

<p align="center">
  <sub>Python 3.11 · FastAPI · PostgreSQL 16 · MinIO (S3) · PyTorch · Ollama · Docker</sub>
</p>

> **In English.** ECO-RADIOLOGY is a web platform for inter-hospital CT/MRI referral. A hospital uploads a study, deep learning
> models draft a finding that a radiologist verifies, and the patient receives a QR code and barcode. The receiving hospital scans
> the code to open the images, the AI output, and the diagnosis. Every access is recorded. The interface is in Indonesian.

## Cara kerja

<p align="center">
  <img src="docs/assets/alur.svg" width="100%" alt="Alur: RS asal mengunggah, AI menganalisis, dokter memverifikasi, pasien membawa QR, RS rujukan memindai">
</p>

| Langkah | Yang terjadi |
|---|---|
| **1. RS asal** | Petugas mengunggah CT/MRI: DICOM, folder DICOM, ZIP, NIfTI, JPG/PNG, PDF, atau foto layar dari kamera HP. |
| **2. Analisis AI** | Model spesialis menyebut penyakit beserta saran kode ICD-10 dan tingkat keyakinan. MedGemma menulis draf temuan, kesan, dan rekomendasi. |
| **3. Dokter radiologi** | Dokter memeriksa citra dan draf, lalu menetapkan diagnosa. Hanya akun dokter yang bisa melakukannya. |
| **4. Pasien** | Pasien mendapat kartu berisi kode QR dan barcode. Kartu bisa dicetak atau dikirim lewat WhatsApp. |
| **5. RS rujukan** | Rumah sakit tujuan memindai kode, mendapat akses ke rekam pencitraan pasien itu, dan aksesnya tercatat. |

## Tampilan

<p align="center">
  <img src="docs/assets/demo.gif" width="100%" alt="Tur singkat: dasbor, diagnosa, kartu pasien, rujukan, pindai kode, direktori, pendaftaran, verifikasi">
</p>

<details>
<summary><b>Tangkapan layar satu per satu</b></summary>
<br>

| Diagnosa with AI | Kartu pasien |
|---|---|
| <img src="docs/assets/layar-diagnosa.png" alt="Halaman diagnosa: citra CT, hasil model, dan diagnosa dokter"> | <img src="docs/assets/layar-kartu-pasien.png" alt="Profil pasien dengan kode QR dan barcode"> |

| Pendaftaran fasilitas | Verifikasi oleh Super Admin |
|---|---|
| <img src="docs/assets/layar-pendaftaran.png" alt="Formulir pendaftaran dengan kode Kemenkes, perizinan, dan akreditasi"> | <img src="docs/assets/layar-verifikasi.png" alt="Halaman verifikasi dengan pemeriksaan otomatis dan tautan ke RS Online"> |

</details>

<p align="center">
  <img src="docs/assets/ponsel.png" width="78%" alt="Tampilan di ponsel: dasbor, diagnosa, dan daftar pasien">
</p>

Semua nama, nomor, dan kode pada gambar adalah data demo rekaan. Citra CT pada gambar berasal dari dataset terbuka
(lihat [Data dan atribusi](#data-dan-atribusi)).

## Fitur

**Pencitraan dan diagnosa**

| Fitur | Keterangan |
|---|---|
| Unggah | DICOM, folder DICOM, ZIP, NIfTI, JPG/PNG, PDF, dan foto kamera. Orientasi foto dikoreksi dan area pemindaian dipotong otomatis. Hasil dari foto kamera diberi peringatan "belum tervalidasi". |
| Penampil | Penampil kanvas untuk telaah cepat (bukan penampil diagnostik bersertifikat): gulir slice dengan roda tetikus, usap, penggeser, atau tombol ↑↓/PgUp/PgDn/Home/End; cine dengan pilihan fps; slice di sekitar dimuat lebih dulu. Seri DICOM baru: window/level langsung dalam HU (seret klik kanan, preset Otak, Subdural, Stroke, Tulang, Paru, Abdomen, Mediastinum), ukur jarak dalam mm dari PixelSpacing, dan nilai HU di titik. Perbesar, geser, cubit di HP, putar, balik, balik warna, layar penuh. Keterangan seri tanpa identitas pasien. Peta sorotan model ditumpuk atau berdampingan dengan pengatur opasitas. Citra non-DICOM dan pemeriksaan lama memakai kecerahan dan kontras. |
| Hasil AI | Nama penyakit, saran kode ICD-10, tingkat keyakinan, sensitivitas dan presisi terukur, skor per potongan. |
| Diagnosa dokter | Diagnosa kerja, kode ICD-10, temuan, kesan, rekomendasi, dan kesesuaian dengan AI. Laporan dapat dicetak atau disimpan sebagai PDF. |

**Rujukan dan akses**

| Fitur | Keterangan |
|---|---|
| Kartu pasien | Kode QR dan barcode Code 128 berbentuk `ECO-XXXX-XXXX`. Kode dapat dibuat ulang; kode lama langsung tidak berlaku. |
| Pindai | Kamera, foto barcode, pemindai USB, atau ketik kode. |
| Rujukan | Rujukan keluar dan masuk, tingkat urgensi, terima, tolak, selesai, dan surat rujukan ber-QR. RS tujuan otomatis mendapat akses. |
| Portal pasien | Pasien memindai QR dengan HP, memasukkan tanggal lahir, lalu melihat hasilnya sendiri selama 30 menit. |
| Direktori | Daftar rumah sakit yang terhubung beserta kelas dan status akreditasinya. |

**Pengelolaan**

| Fitur | Keterangan |
|---|---|
| Pendaftaran fasilitas | Kode Rumah Sakit Kemenkes, jenis pelayanan, kelas, kepemilikan, NIB, nomor izin, akreditasi, alamat sampai kelurahan, kontak, pimpinan, dan penanggung jawab akun. Setiap isian diperiksa dan kesalahannya dijelaskan di tempat. |
| Dokumen perizinan | Pendaftar mengunggah izin operasional (wajib) dan sertifikat akreditasi (wajib bila terakreditasi): PDF, JPG, atau PNG, maks. 5 MB, diperiksa dari isi berkasnya. Berkas tidak pernah disajikan publik; hanya Super Admin dan admin RS itu sendiri yang dapat membukanya, dan admin RS dapat mengunggah versi baru di Pengaturan. |
| Verifikasi | Super Admin melihat seluruh data pendaftar, dokumen yang diunggah, catatan pemeriksaan otomatis, dan tautan ke profil RS Online Kemenkes sebelum mengaktifkan. |
| Peran | Super Admin, admin RS, dokter atau radiolog, dan petugas atau radiografer. |
| Mode RS | Super Admin dapat membuka semua menu atas nama satu rumah sakit. Jejaknya tetap tercatat atas nama Super Admin. |
| Kebijakan privasi | Halaman publik `/kebijakan-privasi` berdasarkan UU 27/2022 dan Permenkes 24/2022, bernomor versi, ditautkan dari kaki halaman, halaman masuk, dan pendaftaran. |
| Persetujuan pasien | Saat mendaftarkan pasien, petugas mencatat persetujuan pasien/wali (lisan atau tertulis, siapa yang memintanya, waktu, versi kebijakan). Kartu, QR Code, WhatsApp, dan rujukan baru terkunci sampai persetujuan tercatat. |
| Verifikasi dua langkah | Opsional untuk semua akun, termasuk Super Admin: kode 6 digit dari aplikasi autentikator (TOTP) dan 10 kode pemulihan sekali pakai. Super Admin dapat mereset dua langkah akun rumah sakit. |
| Lupa kata sandi | Tautan reset lewat email, berlaku 30 menit dan sekali pakai. Hanya aktif setelah SMTP diatur; tanpa SMTP, kata sandi direset oleh admin RS. |
| Audit log | Setiap lihat, unduh, pindai, rujukan, diagnosa, persetujuan, perubahan profil, dan peristiwa akun (dua langkah, reset kata sandi, dokumen) dicatat. |
| Berita | Artikel edukasi penyakit dengan editor untuk admin. |
| Aplikasi | PWA, dan APK Android yang diunduh dari situs sendiri tanpa toko aplikasi. |
| Cadangan | Cadangan terenkripsi ke penyimpanan luar, uji pulih, dan pemulihan. Lihat [docs/CADANGAN.md](docs/CADANGAN.md). |

Cara memakainya dari sisi rumah sakit, langkah demi langkah, ada di [docs/PANDUAN.md](docs/PANDUAN.md).

## Model AI

Platform memakai dua lapis model.

**1. Model spesialis** menyebut penyakit. Arsitektur dan konfigurasi tiap pemeriksaan dipilih hanya dengan data validasi,
lalu diuji satu kali pada data uji. Pembagian data dilakukan per grup: duplikat identik, citra yang nyaris identik, dan
pasien yang sama tidak pernah terbagi antara data latih dan data uji.

| Pemeriksaan | Penyakit yang dikenali (saran ICD-10) | Konfigurasi | Akurasi per citra | Akurasi per pemeriksaan |
|---|---|---|---|---|
| CT kepala | Stroke hemoragik (I62.9), stroke iskemik (I63.9) | ConvNeXt-Tiny × 3 + CNN autoencoder × 3 | 96,3% | 97,5% |
| MRI kepala | Glioma (C71.9), meningioma (D32.0), tumor hipofisis (D35.2) | ConvNeXt-Tiny × 3 + ViT-S/16 × 3 + TTA | 98,8% | 99,0% |
| CT toraks | Adenokarsinoma, karsinoma sel besar, karsinoma sel skuamosa paru (C34.9) | ViT-S/16 | 98,1% | 97,5% |
| CT toraks | Pneumonia COVID-19 (U07.1) | ViT-S/16 | 87,0% | 87,0% |
| CT ginjal | Kista (N28.1), batu (N20.0), tumor ginjal (D41.0) | ConvNeXt-Tiny + TTA | 93,1% | 97,4% |
| CT ginjal | Batu ginjal (N20.0) | ConvNeXt-Tiny | 98,6% | 98,5% |

Pemeriksaan di luar enam jenis ini tetap bisa diunggah dan dirujuk, tetapi hanya mendapat draf umum berlabel "belum divalidasi".

**2. MedGemma** (lewat Ollama) menulis draf narasi untuk semua CT dan MRI, lalu draf itu diterjemahkan ke Bahasa Indonesia.
MedGemma tidak menentukan label penyakit, karena tanpa pelatihan khusus akurasinya hanya 25,0–56,5% pada data uji yang sama.

**Yang perlu diketahui sebelum memakai hasilnya:**

- Sensitivitas di bawah 90% untuk tumor ginjal (67,1%), pneumonia COVID-19 (72,7%), dan stroke iskemik (85,9%).
- Pada citra ginjal dari dataset lain, akurasi model ginjal turun menjadi 77,2% dan 64,7%. Karena itu platform memberi
  peringatan bila kedua model ginjal tidak sepakat tentang batu ginjal.
- Peta sorotan hanya menunjukkan area yang memengaruhi model, bukan lokasi lesi. Pada uji dengan masker tumor, puncaknya
  berada di dalam lesi paling banyak pada 37,4% potongan.
- Foto layar dari kamera HP jauh kurang andal daripada citra hasil ekspor. Pada 430 foto HP layar CT kepala dari satu rumah sakit di
  Indonesia, sistem stroke hanya menandai 53,7% foto berlabel stroke iskemik (spesifisitas 92,4%).
- Model dilatih pada dataset terbuka. Selain uji foto HP di atas, model belum divalidasi pada data rumah sakit di Indonesia.

> Semua keluaran AI berstatus **draf**. Diagnosa hanya dapat ditetapkan oleh akun dokter.

## Arsitektur

```mermaid
flowchart LR
  U["Browser, PWA,<br>atau APK Android"] -->|HTTPS| APP["app<br>FastAPI + Jinja2"]
  P["Pasien<br>kartu QR"] -->|pindai| APP
  APP --> DB[("PostgreSQL 16")]
  APP --> S3[("MinIO / S3")]
  APP -. antrean job .-> W["worker × N"]
  W --> DB
  W --> S3
  W --> SP["Model spesialis<br>PyTorch, CPU"]
  W --> VLM["Ollama<br>MedGemma + penerjemah"]
  C["cadangan.sh"] -. terenkripsi .-> X[("Penyimpanan luar")]
  DB -.-> C
  S3 -.-> C
  M["pantau.py<br>tiap 5 menit"] -. email / Telegram .-> A["Pengelola"]
```

- **app** menyajikan halaman dan menerima unggahan. **worker** (bawaan 3 proses) mengambil pekerjaan dari antrean di basis
  data dengan `SELECT … FOR UPDATE SKIP LOCKED` plus pembaruan bersyarat, sehingga satu job tidak pernah dikerjakan dua worker.
  Tiap worker memberi detak tiap 20 detik dan memperpanjang sewa job-nya; job milik worker yang mati (detak berhenti lebih dari
  `WORKER_LEASE_SECONDS`) dikembalikan ke antrean, dan digagalkan setelah 3 percobaan.
- Citra asli, potongan hasil konversi, gambar mini, dan peta sorotan disimpan di penyimpanan objek. Bucket tidak publik;
  citra hanya disajikan lewat aplikasi setelah hak akses diperiksa. Bila kunci penyimpanan dipasang, setiap objek dienkripsi
  AES-256-GCM oleh aplikasi sebelum dikirim ke penyimpanan (lihat [docs/OPERASIONAL.md](docs/OPERASIONAL.md)).
- Untuk penampil, worker juga menyimpan tiap slice sebagai PNG 16-bit tanpa kompresi rugi (`slices/hf/`) beserta
  `viewer.json` (jarak piksel, tebal slice, lokasi, window bawaan). Satu slice 512×512 kira-kira 150–250 KB, dibanding
  sekitar 45 KB untuk pratinjau 8-bit; 600 slice menambah paling banyak sekitar 120 MB per pemeriksaan. Pemeriksaan lama
  yang berkas aslinya masih ada dapat dilengkapi dengan `docker compose exec worker python -m app.worker --isi-penampil
  [id_pemeriksaan ...]`; tanpa argumen semua pemeriksaan diperiksa.
- Penyimpanan objek dapat diganti ke layanan S3 mana pun lewat `S3_ENDPOINT`, `S3_ACCESS_KEY`, dan `S3_SECRET_KEY`.
- Instans Ollama dipilih menurut keadaannya: yang sudah memuat model (`/api/ps`) didahulukan, yang jauh lebih lambat
  diakhirkan, dan yang tidak menjawab dalam `VLM_QUICK_TIMEOUT` detik dilewati selama 10 menit. Model dibiarkan termuat
  (`OLLAMA_KEEP_ALIVE`), permintaan serentak aplikasi ini per instans dibatasi, dan draf untuk citra yang identik diambil dari cache.
- `scripts/pantau.py` memeriksa situs, worker, antrean, disk, cadangan, dan Ollama tiap 5 menit, lalu memberi tahu lewat email
  atau Telegram hanya saat status berubah.

## Memulai

**Prasyarat:** Docker dengan Compose. Untuk draf narasi, Ollama dengan model `medgemma1.5:4b`, `medgemma:4b`,
`gemma4:latest`, dan `qwen2.5:7b-instruct`. Tanpa Ollama, platform tetap berjalan dengan model spesialis saja
(`VLM_ENABLED=false`).

```bash
git clone <URL-repositori-ini> eco-radiology && cd eco-radiology

# 1. Buat berkas .env di folder ini (lihat tabel di bawah). Berkas ini tidak pernah masuk repositori.
# 2. Unduh bobot model spesialis (sekitar 700 MB). Tanpa bobot, hanya draf umum yang tersedia.
./scripts/unduh_model.sh
# 3. (Disarankan) Buat kunci enkripsi penyimpanan di luar repositori, lalu tulis letaknya di .env:
#    STORAGE_KEY_ENV_FILE=/letak/kunci-penyimpanan.env     (lihat docs/OPERASIONAL.md)
# 4. Bangun dan jalankan.
docker compose up -d --build
curl http://localhost:8096/healthz
```

Buka `http://localhost:8096`. Dari komputer lain di jaringan yang sama, pakai alamat server, misalnya `http://10.x.x.x:8096`.

| Pintu | Untuk |
|---|---|
| `/welcome` | Admin RS, dokter, dan petugas |
| `/daftar` | Pendaftaran fasilitas baru |
| `/` + `ADMIN_LOGIN_PATH` | Super Admin. Login di pintu yang salah ditolak dengan pesan umum yang sama. |
| `/android` | Unduhan aplikasi Android |

### Konfigurasi

Isi `.env` dengan nilai Anda sendiri. Buat rahasia dengan `openssl rand -hex 32`.

| Variabel | Wajib | Arti |
|---|---|---|
| `SECRET_KEY` | ya | Kunci penanda tangan sesi, minimal 32 karakter. Situs HTTPS menolak berjalan dengan kunci bawaan. |
| `POSTGRES_PASSWORD` | ya | Kata sandi basis data. |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY` | ya | Kredensial penyimpanan objek. |
| `SUPERADMIN_EMAIL`, `SUPERADMIN_PASSWORD` | ya | Akun Super Admin yang dibuat saat pertama dijalankan. |
| `ADMIN_LOGIN_PATH` | disarankan | Alamat pintu masuk Super Admin. Pilih sendiri agar tidak mudah ditebak. |
| `PUBLIC_BASE_URL` | ya | Alamat yang ditulis ke kode QR dan pesan WhatsApp. Pakai alamat HTTPS. |
| `RS_AUTO_APPROVE` | | `false` (bawaan): pendaftar menunggu verifikasi Super Admin. `true` hanya untuk uji coba. |
| `SEED_DEMO`, `DEMO_PASSWORD` | | Membuat dua rumah sakit demo beserta akunnya. Jangan diaktifkan di situs sungguhan. |
| `VLM_ENABLED`, `OLLAMA_URL`, `OLLAMA_FALLBACK_URLS` | | Draf narasi MedGemma dan alamat Ollama. |
| `VLM_MODEL`, `VLM_FALLBACK_MODEL`, `TRANSLATE_MODELS`, `VLM_TIMEOUT` | | Nama model dan batas waktu. |
| `VLM_QUICK_TIMEOUT` | | Batas waktu percobaan pertama bila ada instans Ollama cadangan (bawaan 60 detik; 0 untuk mematikan). |
| `MAX_UPLOAD_MB`, `MAX_PREVIEW_SLICES` | | Batas ukuran unggahan dan jumlah potongan yang disimpan. |
| `VIEWER_HIFI` | | `true` (bawaan): worker menyimpan salinan 16-bit tiap slice untuk window/level dan nilai HU di penampil. `false` menghemat penyimpanan; penampil kembali ke kecerahan dan kontras. |
| `SESSION_HOURS`, `SESSION_LOCK_MINUTES` | | Umur sesi, dan lama akun terkunci pada satu perangkat tanpa aktivitas. |
| `APP_PORT` | | Port aplikasi, bawaan 8096. |
| `CSP_EXTRA_SCRIPT_SRC`, `CSP_EXTRA_CONNECT_SRC` | | Asal HTTPS tambahan yang diizinkan Content-Security-Policy, dipisah spasi. Hanya perlu bila proxy Anda menyisipkan skrip pihak ketiga. |
| `SMTP_HOST`, `SMTP_PORT` | | Server email untuk tautan lupa kata sandi. Kosong (bawaan) berarti fitur lupa kata sandi mati. Port bawaan 587; port 465 memakai SSL langsung. |
| `SMTP_USER`, `SMTP_PASSWORD` | | Akun SMTP bila server meminta login. |
| `SMTP_FROM` | | Alamat pengirim, misalnya `ECO-RADIOLOGY <no-reply@contoh.id>`. Wajib bersama `SMTP_HOST` agar fitur aktif. |
| `SMTP_STARTTLS` | | `true` (bawaan): naikkan koneksi ke TLS dengan STARTTLS. |
| `PRIVACY_CONTACT` | | Kontak pengelola data yang ditampilkan di halaman kebijakan privasi. Kosong: teks netral yang mengarahkan ke rumah sakit dan admin platform. |
| `STORAGE_KEY_ENV_FILE` | disarankan | Letak berkas kunci enkripsi penyimpanan di host (buatan `python -m app.kunci buat`). Compose membacanya sebagai `env_file`. |
| `STORAGE_ENCRYPTION_KEY`, `STORAGE_ENCRYPTION_KEY_FILE` | | Kunci induk (base64 32 byte) langsung, atau letak berkasnya di dalam kontainer/proses. Isi salah satu saja; di Docker cukup `STORAGE_KEY_ENV_FILE`. |
| `WORKER_REPLICAS` | | Jumlah proses worker, bawaan 3. Bisa juga `docker compose up -d --scale worker=N`. |
| `WORKER_TORCH_THREADS`, `APP_TORCH_THREADS` | | Utas PyTorch per worker (bawaan 8) dan per proses aplikasi (bawaan 4). `TORCH_NUM_THREADS=auto` membagi CPU yang tersedia rata ke semua worker. |
| `ECO_CPUSET` | | CPU yang boleh dipakai semua kontainer, bawaan `0-39`. |
| `WORKER_HEARTBEAT_SECONDS`, `WORKER_LEASE_SECONDS` | | Selang detak worker (bawaan 20 detik) dan lama sewa job sebelum diambil alih (bawaan 120 detik). |
| `OLLAMA_KEEP_ALIVE` | | Lama model tetap termuat di Ollama setelah dipakai, bawaan `10m`. Kosongkan untuk memakai pengaturan instans. |
| `VLM_MAX_PARALLEL_PER_INSTANCE` | | Permintaan serentak aplikasi ini ke satu instans Ollama (bawaan 2; 0 = tanpa batas). |
| `VLM_CACHE_HOURS` | | Umur cache draf untuk citra identik (bawaan 168 jam; 0 = mati). |
| `ALERT_EMAIL_TO` | | Penerima notifikasi pemantauan lewat email; memakai pengaturan `SMTP_*` di atas. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | | Notifikasi pemantauan lewat Telegram. |
| `PANTAU_*` | | Ambang pemantauan; daftarnya di [docs/OPERASIONAL.md](docs/OPERASIONAL.md). |

### HTTPS

Kamera untuk memindai QR, pemasangan PWA, dan aplikasi Android hanya berfungsi lewat HTTPS. Taruh aplikasi di belakang
proxy HTTPS yang mengirim header `X-Forwarded-Proto`, lalu isi `PUBLIC_BASE_URL` dengan alamat `https://`. Setelah itu:

- pengunjung yang datang lewat `http://` dialihkan ke HTTPS;
- cookie sesi diberi tanda `Secure` dan header HSTS dikirim.

Beberapa proxy menyisipkan skrip analitik ke setiap halaman. Skrip semacam itu diblokir oleh Content-Security-Policy
kecuali asalnya didaftarkan di `CSP_EXTRA_SCRIPT_SRC` dan `CSP_EXTRA_CONNECT_SRC`. Untuk aplikasi yang menampilkan data
pasien, membiarkannya terblokir adalah pilihan yang lebih aman.

### Aplikasi Android

`android/bangun-apk.cjs` membangun APK bertanda tangan yang membuka situs Anda sebagai aplikasi layar penuh
(Trusted Web Activity). Alamat situs, nama paket, dan kunci tanda tangan dibaca dari variabel lingkungan, jadi tidak ada
yang tertulis di repositori. Hasilnya ditaruh di `unduhan/` dan disajikan di `/android`. Simpan kunci tanda tangan di luar
repositori dan buat cadangannya: tanpa kunci yang sama, versi berikutnya tidak bisa dipasang di atas versi lama.

## Keamanan

- Kata sandi disimpan dengan bcrypt. Cookie sesi bertanda tangan. Semua formulir dilindungi token CSRF.
- Header Content-Security-Policy hanya mengizinkan skrip dari berkas situs sendiri, sehingga skrip sisipan tidak berjalan.
- Akses ke data pasien diberikan per rumah sakit lewat tiga jalan: pendaftaran pasien, pindai kode, atau rujukan.
- Satu akun hanya dapat dibuka di satu perangkat pada satu waktu, termasuk Super Admin.
- Verifikasi dua langkah (TOTP) dapat diaktifkan setiap pengguna di **Pengaturan → Akun Saya**. Kode pemulihan disimpan sebagai hash.
- Token lupa kata sandi disimpan sebagai hash, berlaku 30 menit, sekali pakai, dan jawabannya sama untuk email terdaftar maupun tidak. Reset mengakhiri sesi yang sedang terbuka.
- Bila Super Admin terkunci (kehilangan HP autentikator dan kode pemulihan), jalankan di server:
  `python -m app.akun reset-2fa EMAIL`, `python -m app.akun akhiri-sesi EMAIL`, atau `python -m app.akun atur-sandi EMAIL`.
- Percobaan login, kode dua langkah, permintaan reset kata sandi, verifikasi tanggal lahir, dan pindai kode dibatasi.
- Fasilitas baru hanya aktif setelah diverifikasi, dan identitas yang menjadi dasar verifikasi terkunci bagi admin fasilitas.
- Rumah sakit demo memakai nomor rekaan yang jelas bukan milik fasilitas sungguhan.

Menemukan celah keamanan? Lihat [SECURITY.md](SECURITY.md).

## Pengujian

[![Uji otomatis](../../actions/workflows/uji.yml/badge.svg)](../../actions/workflows/uji.yml)

```bash
python3.11 -m venv .venv
.venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -r requirements.txt -c constraints.txt pytest
OMP_NUM_THREADS=4 TORCH_NUM_THREADS=4 .venv/bin/python -m pytest -q
```

Uji berjalan dengan SQLite dan penyimpanan lokal; MedGemma diganti tiruan. GitHub Actions menjalankan uji yang sama pada tiap push dan
pull request. Cakupannya:

- konversi DICOM, NIfTI, ZIP, dan gambar; model spesialis; foto layar HP dan peringatan pada hasil dari foto kamera;
- alur lengkap dari pendaftaran rumah sakit sampai portal pasien;
- pendaftaran dengan identitas resmi, verifikasi, dan isian profil yang terkunci;
- penolakan akses antar rumah sakit, CSRF, satu akun satu perangkat, pembatas percobaan login, pengalihan ke HTTPS, dan larangan
  skrip sebaris;
- perpindahan ke instans Ollama cadangan saat instans utama tidak menjawab, pemilihan instans yang sudah memuat model, batas
  permintaan serentak per instans, dan cache draf;
- enkripsi penyimpanan (format, objek lama yang polos, penolakan bila kunci hilang atau salah) dan skrip migrasinya;
- dua worker yang berebut job secara bersamaan, pengambilalihan job dari worker yang mati, dan notifikasi pemantauan.

Seluruh uji berjalan dengan enkripsi penyimpanan aktif.

## Keterbatasan

Platform ini alat bantu skrining dan rujukan, bukan alat kesehatan terdaftar, dan belum melalui uji klinis prospektif.
Daftar lengkapnya ada di [docs/KETERBATASAN.md](docs/KETERBATASAN.md).

## Struktur repositori

```
app/            aplikasi: rute, templat, model data, pekerja, dan modul AI
android/        pembangun APK
docs/           dokumentasi (operasional, cadangan, keterbatasan) dan gambar README
samples/        dua citra contoh untuk data demo dan pengujian
scripts/        unduh model, cadangan dan pemulihan, enkripsi objek lama, pemantauan, pembaruan daftar wilayah
tests/          uji otomatis
unduhan/        tempat APK hasil bangun (tidak masuk repositori)
```

## Data dan atribusi

- **Dataset pelatihan.** Tujuh dataset terbuka untuk ginjal, otak, dan paru. Bobot model disediakan sebagai GitHub Release
  dan tunduk pada ketentuan masing-masing dataset.
- **Citra contoh** di `samples/` berasal dari dataset CT batu ginjal oleh Abdalla dkk., lisensi CC BY 4.0.
  Rinciannya ada di [samples/SUMBER.md](samples/SUMBER.md).
- **Daftar provinsi dan kabupaten/kota** dari Badan Pusat Statistik.
- **Ikon** dari [Lucide](https://lucide.dev) (ISC). **Huruf** [Inter](https://rsms.me/inter/) (SIL OFL 1.1).
  **Pembaca kode** [ZXing](https://github.com/zxing-js/library) (Apache 2.0). Teks lisensinya ada di `app/static/`.
- **MedGemma** adalah model Google yang dijalankan lewat Ollama dan tunduk pada ketentuan pemakaiannya sendiri.

## Sitasi

Platform ini dikembangkan sebagai bagian dari penelitian di Universitas Muhammadiyah Makassar. Naskah ilmiahnya sedang
disiapkan; cara mengutip akan ditambahkan di sini setelah terbit.

## Lisensi

Kode di repositori ini berlisensi [Apache License 2.0](LICENSE). Karya pihak lain yang disertakan, beserta lisensinya,
tercantum di [NOTICE](NOTICE). Bobot model tidak termasuk dalam lisensi ini.
