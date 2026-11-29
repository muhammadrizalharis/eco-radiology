# ECO-RADIOLOGY

**AI-Powered Radiology Platform**: rekam pencitraan CT Scan & MRI yang ikut pasien ke rumah sakit mana pun.

Rumah sakit mengunggah CT/MRI ke penyimpanan cloud, lalu AI membuat draf diagnosa yang diverifikasi dokter. Pasien mendapat **QR Code/barcode**. Saat dirujuk, RS tujuan cukup memindai barcode untuk langsung melihat citra, hasil AI, dan diagnosa dokter.

## Fitur

| Menu | Fungsi |
|---|---|
| **Dashboard** | Statistik pasien, RS, analisis AI, CT/MRI (+ tren 30 hari), grafik CT vs MRI 7/30/90 hari, citra terbaru, analisis AI terbaru, berita |
| **Diagnosa with AI** | Unggah CT/MRI (DICOM, folder DICOM, ZIP, NIfTI, JPG/PNG, PDF) atau ambil foto kamera → analisis AI realtime → viewer slice (zoom/pan, kecerahan/kontras, invert, heatmap dan kotak area sorotan model) → diagnosa dokter → laporan cetak/PDF |
| **Daftar Pasien** | Filter RS/modalitas/tanggal, profil, riwayat pemeriksaan, hasil CT/MRI, QR Code + kartu pasien (QR + barcode Code128) |
| **Rujukan** | Rujukan masuk/keluar, urgensi, terima/tolak/selesai, surat rujukan cetak ber-QR. RS tujuan otomatis mendapat akses |
| **Pindai QR Pasien** | Kamera (HTTPS), foto barcode, scanner barcode USB, atau ketik kode `ECO-XXXX-XXXX` → akses rekam pencitraan |
| **Daftar Rumah Sakit** | Direktori RS yang terhubung |
| **Berita & Informasi Penyakit** | Artikel edukasi per kategori, artikel utama, editor untuk admin |
| **Portal pasien** | Pasien memindai QR dengan HP → verifikasi tanggal lahir → melihat hasil sendiri (30 menit) |
| **Pengaturan / Admin** | Profil RS, pengguna (admin/dokter/petugas), verifikasi RS oleh superadmin, audit log |
| **Super Admin (Mode RS)** | Super Admin memiliki semua hak admin/dokter/petugas dan dapat membuka **semua menu & fitur tanpa kecuali**. Pemilih **Mode RS** di topbar (atau tombol *Buka sebagai RS* di Verifikasi RS) menentukan RS yang dipakai untuk fitur operasional; dasbor dan daftar analisis menampilkan seluruh platform. Aktivitas tetap tercatat atas nama Super Admin di audit log |

## AI

1. **Model spesialis** (menyebut penyakit spesifik). Bobot dan metriknya berasal dari notebook paper `09_ekspor_model_ke_web.ipynb`.
   - Arsitektur dan konfigurasi tiap pemeriksaan dipilih **hanya dengan data validasi**, lalu diuji satu kali pada data test.
   - Split dibuat per grup: duplikat identik, citra nyaris identik, dan pasien yang sama tidak pernah terbagi antara data latih dan data uji.

   | Pemeriksaan | Penyakit yang dikenali (saran ICD-10) | Konfigurasi terpasang | Akurasi uji per citra | Akurasi uji per pemeriksaan |
   |---|---|---|---|---|
   | CT kepala | Stroke hemoragik (I62.9), stroke iskemik (I63.9) | ConvNeXt-Tiny × 3 seed + CNN Autoencoder × 3 seed | 96,3% | 97,5% |
   | MRI kepala | Glioma (C71.9), meningioma (D32.0), tumor hipofisis (D35.2) | ConvNeXt-Tiny × 3 seed + ViT-S/16 × 3 seed + TTA | 98,8% | 99,0% |
   | CT thorax | Kanker paru: adenokarsinoma, karsinoma sel besar, karsinoma sel skuamosa (C34.9) | ViT-S/16 | 98,1% | 97,5% |
   | CT thorax | Pneumonia COVID-19 (U07.1) | ViT-S/16 | 87,0% | 87,0% |
   | CT ginjal/abdomen | Kista (N28.1), batu (N20.0), tumor/massa ginjal (D41.0) | ConvNeXt-Tiny + TTA | 93,1% | 97,4% |
   | CT ginjal/abdomen | Batu ginjal (N20.0) | ConvNeXt-Tiny | 98,6% | 98,5% |

   - Cakupannya **12 penyakit**, sama persis dengan paper.
   - Tiap hasil menampilkan nama penyakit, saran kode ICD-10, tingkat keyakinan, sensitivitas dan presisi terukur untuk penyakit itu, skor per slice, dan heatmap Grad-CAM.
   - Keterbatasan yang terukur ditampilkan apa adanya:
     - Sensitivitas di bawah 90% untuk tumor ginjal (67,1%), pneumonia COVID-19 (72,7%), dan stroke iskemik (85,9%).
     - Akurasi model ginjal turun pada citra dari dataset lain: 77,2% dan 64,7% pada uji lintas-dataset, dibanding 98,7% dan 95,2% pada data uji internal. Karena itu web memberi peringatan bila kedua model ginjal tidak sepakat tentang batu ginjal.
     - Heatmap dan kotak hanya menandai **area sorotan model**, bukan lokasi lesi. Pada uji masker tumor, puncak Grad-CAM berada di dalam lesi paling banyak pada 37,4% slice.
   - Pemeriksaan di luar enam jenis di atas tetap bisa diunggah dan dirujuk, tetapi hanya mendapat draf AI umum berlabel "belum divalidasi".
   - Foto HP dari layar CT: orientasi EXIF dikoreksi dan area pemindaian dipotong otomatis sebelum dianalisis.
2. **AI Radiologi Umum**: **MedGemma 1.5** (via Ollama) untuk **semua CT/MRI**.
   - Menulis draf TEMUAN/KESAN/REKOMENDASI, lalu diterjemahkan ke Bahasa Indonesia oleh **Gemma 4** (cadangan: Qwen 2.5) dengan glosarium radiologi.
   - Jika output rusak, sistem beralih ke `medgemma:4b`.
   - Hanya menulis draf narasi. Label penyakit selalu berasal dari model spesialis, karena MedGemma tanpa pelatihan khusus hanya mencapai akurasi 25,0–56,5% pada uji paper.

> Semua hasil AI berstatus **draf**. Diagnosa final hanya dapat ditetapkan oleh akun **dokter**.

## Arsitektur

```
Browser/PWA ──► app (FastAPI + Jinja2, :8096) ──► PostgreSQL (127.0.0.1:55446)
                     │                         └► MinIO S3 / cloud storage (127.0.0.1:59096)
                     └─ antrean job ──► worker (konversi DICOM/NIfTI + model spesialis, CPU)
                                           └► Ollama ollama-gpu1 (127.0.0.1:11436): MedGemma + Gemma 4
```

- `app` & `worker` memakai `network_mode: host` agar bisa menjangkau Ollama yang hanya mendengarkan di localhost. DB & MinIO hanya terbuka di localhost.
- Storage bisa diganti ke AWS S3 / GCS (S3-compatible) lewat `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`.
- Keamanan:
  - Kata sandi bcrypt, cookie sesi bertanda tangan, dan CSRF di semua form.
  - Rate limit untuk login, verifikasi tanggal lahir, dan pindai.
  - Akses pasien per RS (pendaftaran / scan barcode / rujukan), dan setiap akses tercatat di audit log.
  - Citra hanya disajikan lewat aplikasi (bucket tidak publik).

## Menjalankan

```bash
# buat file .env (tidak disimpan di repo); daftar variabel ada di app/config.py
./scripts/unduh_model.sh           # bobot model spesialis dari GitHub Release
docker compose up -d --build
curl http://<IP-SERVER>:8096/healthz   # {"db":true,"storage":true,"ai_umum":true,"ai_spesialis":["brain_tumor_mri","covid_ct",...]}
```

- Buka `http://<IP-SERVER>:8096`.
- Dengan `SEED_DEMO=true`, tersedia 2 RS demo:
  - `admin@rsud-demo.id`, `dokter@rsud-demo.id`, `petugas@rsud-demo.id`
  - `admin@rs-rujukan-demo.id`, `dokter@rs-rujukan-demo.id`
  - Kata sandi semuanya = `DEMO_PASSWORD`.
- Superadmin: `SUPERADMIN_EMAIL` / `SUPERADMIN_PASSWORD`.
- Halaman login terpisah:
  - Akun rumah sakit (admin RS, dokter, petugas) masuk lewat **`/welcome`**. `/` dan `/masuk` dialihkan ke sana.
  - Super Admin hanya bisa masuk lewat **`/REDACTED`**; path ini bisa diubah dengan `ADMIN_LOGIN_PATH`.
  - Login di pintu yang salah ditolak dengan pesan umum yang sama, supaya alamat pintu admin tidak terungkap.
- `PUBLIC_BASE_URL` dipakai untuk tautan QR kartu pasien dan pesan WhatsApp. Gunakan alamat HTTPS, karena pindai QR dengan kamera HP hanya berfungsi di HTTPS.
- Bila `PUBLIC_BASE_URL` diawali `https://` dan aplikasi disajikan lewat proxy (mis. Cloudflare Tunnel) yang mengirim header `X-Forwarded-Proto`:
  - pengunjung yang datang lewat `http://` dialihkan ke alamat HTTPS;
  - untuk pengunjung HTTPS, cookie diberi tanda `Secure` dan header HSTS dikirim;
  - akses langsung ke port aplikasi (healthcheck, uji otomatis) tidak berubah.
- **Satu akun, satu perangkat** (berlaku untuk semua peran, termasuk Super Admin):
  - Selama akun aktif di satu perangkat, login dari perangkat lain ditolak. Pesan penolakan menyebut jenis perangkat dan waktu aktif terakhir.
  - Halaman yang terbuka mengirim sinyal aktif tiap 2 menit.
  - Akun bebas lagi setelah logout, atau setelah `SESSION_LOCK_MINUTES` (default 10) menit tanpa aktivitas. Dalam kasus kedua, perangkat lama otomatis keluar.
  - Admin RS dan Super Admin (Mode RS) dapat **mengakhiri sesi** pengguna di Pengaturan → Pengguna. Sesi juga berakhir saat akun dinonaktifkan atau sandinya direset.
- Model yang harus ada di Ollama tujuan: `medgemma1.5:4b`, `medgemma:4b`, `gemma4:latest`, `qwen2.5:7b-instruct`.
- `OLLAMA_FALLBACK_URLS` (opsional, dipisah koma): instance Ollama cadangan yang dicoba berurutan bila instance utama gagal/timeout (mis. GPU utama sedang dipakai pelatihan).
- Bobot model spesialis (16 berkas `.pt` + `registry.json`, sekitar 700 MB) tidak disimpan di riwayat Git, melainkan sebagai GitHub Release `model-v1` di repo ini:
  - Unduh dengan `./scripts/unduh_model.sh` (butuh GitHub CLI yang sudah `gh auth login`). Skrip menaruh berkas di `models/specialist/` dan memverifikasi SHA-256.
  - Jalankan sebelum `docker compose up -d --build`, karena bobot ikut dimasukkan ke image. Tanpa bobot, web tetap berjalan dengan AI umum saja.
  - Bobot dibuat oleh notebook paper `09_ekspor_model_ke_web.ipynb`.

Perintah operasional:

```bash
docker compose ps
docker compose logs -f worker      # progres konversi & AI
docker compose restart app worker
```

## Pengembangan & uji

```bash
python3.11 -m venv .venv
.venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -r requirements.txt -c constraints.txt pytest ruff
.venv/bin/python -m pytest -q      # SQLite + storage lokal, MedGemma di-mock
```

Tes mencakup:
- konversi DICOM/NIfTI/ZIP/gambar, model spesialis, foto layar HP, dan peringatan ketidaksepakatan model ginjal;
- alur lengkap: daftar RS → pasien → unggah → AI → diagnosa dokter → scan barcode RS lain → rujukan → portal pasien;
- penolakan akses, CSRF, dan modul berita.

## Catatan

- **Kamera langsung & instalasi PWA** butuh HTTPS. Di `http://<IP-SERVER>` gunakan **Foto Barcode** (membuka kamera HP), scanner USB, atau ketik kode. Aktifkan HTTPS (domain/reverse proxy) untuk produksi, lalu set `SESSION_HTTPS_ONLY=true`.
- Contoh citra di `samples/` berasal dari dataset riset KK Desi. Lisensi sumber dataset masih perlu diverifikasi, jadi jangan dipublikasikan.
- Desain UI/UX mengikuti mockup ECO-RADIOLOGY (Dashboard, Diagnosa with AI, Daftar Pasien, Berita & Informasi Penyakit).
- Keterbatasan yang diketahui dan pekerjaan berikutnya dicatat di [docs/KETERBATASAN.md](docs/KETERBATASAN.md).
