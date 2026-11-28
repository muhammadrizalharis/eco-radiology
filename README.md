# ECO-RADIOLOGY

**AI-Powered Radiology Platform**: rekam pencitraan CT Scan & MRI yang ikut pasien ke rumah sakit mana pun.

Rumah sakit mengunggah CT/MRI ke penyimpanan cloud, lalu AI membuat draf diagnosa yang diverifikasi dokter. Pasien mendapat **QR Code/barcode**. Saat dirujuk, RS tujuan cukup memindai barcode untuk langsung melihat citra, hasil AI, dan diagnosa dokter.

## Fitur

| Menu | Fungsi |
|---|---|
| **Dashboard** | Statistik pasien, RS, analisis AI, CT/MRI (+ tren 30 hari), grafik CT vs MRI 7/30/90 hari, citra terbaru, analisis AI terbaru, berita |
| **Diagnosa with AI** | Unggah CT/MRI (DICOM, folder DICOM, ZIP, NIfTI, JPG/PNG, PDF) atau ambil foto kamera → analisis AI realtime → viewer slice (zoom/pan, kecerahan/kontras, invert, heatmap, kotak deteksi) → diagnosa dokter → laporan cetak/PDF |
| **Daftar Pasien** | Filter RS/modalitas/tanggal, profil, riwayat pemeriksaan, hasil CT/MRI, QR Code + kartu pasien (QR + barcode Code128) |
| **Rujukan** | Rujukan masuk/keluar, urgensi, terima/tolak/selesai, surat rujukan cetak ber-QR. RS tujuan otomatis mendapat akses |
| **Pindai QR Pasien** | Kamera (HTTPS), foto barcode, scanner barcode USB, atau ketik kode `ECO-XXXX-XXXX` → akses rekam pencitraan |
| **Daftar Rumah Sakit** | Direktori RS yang terhubung |
| **Berita & Informasi Penyakit** | Artikel edukasi per kategori, artikel utama, editor untuk admin |
| **Portal pasien** | Pasien memindai QR dengan HP → verifikasi tanggal lahir → melihat hasil sendiri (30 menit) |
| **Pengaturan / Admin** | Profil RS, pengguna (admin/dokter/petugas), verifikasi RS oleh superadmin, audit log |
| **Super Admin (Mode RS)** | Super Admin memiliki semua hak admin/dokter/petugas dan dapat membuka **semua menu & fitur tanpa kecuali**. Pemilih **Mode RS** di topbar (atau tombol *Buka sebagai RS* di Verifikasi RS) menentukan RS yang dipakai untuk fitur operasional; dasbor dan daftar analisis menampilkan seluruh platform. Aktivitas tetap tercatat atas nama Super Admin di audit log |

## AI

1. **AI Batu Ginjal**: CNN Autoencoder EfficientNet-B3 dari riset KK Desi Anggreani (varian `C_full`, seed 46, split grouped bebas duplikat). Hasil uji: akurasi 98,8%, AUC 0,999, sensitivitas 97,8%, spesifisitas 99,6%.
   - Berjalan otomatis untuk **CT region ginjal/abdomen**: prediksi per slice, Grad-CAM, kotak lokasi, dan sisi ginjal (konvensi radiologis).
2. **AI Radiologi Umum**: **MedGemma 1.5** (via Ollama) untuk **semua CT/MRI**.
   - Menulis draf TEMUAN/KESAN/REKOMENDASI, lalu diterjemahkan ke Bahasa Indonesia oleh **Gemma 4** (cadangan: Qwen 2.5) dengan glosarium radiologi.
   - Jika output rusak, sistem beralih ke `medgemma:4b`.

> Semua hasil AI berstatus **draf**. Diagnosa final hanya dapat ditetapkan oleh akun **dokter**.

## Arsitektur

```
Browser/PWA ──► app (FastAPI + Jinja2, :8096) ──► PostgreSQL (127.0.0.1:55446)
                     │                         └► MinIO S3 / cloud storage (127.0.0.1:59096)
                     └─ antrean job ──► worker (konversi DICOM/NIfTI + AI ginjal CPU)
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
docker compose up -d --build
curl http://<IP-SERVER>:8096/healthz   # {"db":true,"storage":true,"ai_umum":true,"ai_ginjal":true}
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
- **Satu akun, satu perangkat** (berlaku untuk semua peran, termasuk Super Admin):
  - Selama akun aktif di satu perangkat, login dari perangkat lain ditolak. Pesan penolakan menyebut jenis perangkat dan waktu aktif terakhir.
  - Halaman yang terbuka mengirim sinyal aktif tiap 2 menit.
  - Akun bebas lagi setelah logout, atau setelah `SESSION_LOCK_MINUTES` (default 10) menit tanpa aktivitas. Dalam kasus kedua, perangkat lama otomatis keluar.
  - Admin RS dan Super Admin (Mode RS) dapat **mengakhiri sesi** pengguna di Pengaturan → Pengguna. Sesi juga berakhir saat akun dinonaktifkan atau sandinya direset.
- Model yang harus ada di Ollama tujuan: `medgemma1.5:4b`, `medgemma:4b`, `gemma4:latest`, `qwen2.5:7b-instruct`.
- `OLLAMA_FALLBACK_URLS` (opsional, dipisah koma): instance Ollama cadangan yang dicoba berurutan bila instance utama gagal/timeout (mis. GPU utama sedang dipakai pelatihan).
- Bobot model ginjal ada di `models/kidney_stone_cae_seed46.pt`. Untuk membuat ulang dari folder riset, jalankan `scripts/export_kidney_model.py`.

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
- konversi DICOM/NIfTI/ZIP/gambar dan model ginjal;
- alur lengkap: daftar RS → pasien → unggah → AI → diagnosa dokter → scan barcode RS lain → rujukan → portal pasien;
- penolakan akses, CSRF, dan modul berita.

## Catatan

- **Kamera langsung & instalasi PWA** butuh HTTPS. Di `http://<IP-SERVER>` gunakan **Foto Barcode** (membuka kamera HP), scanner USB, atau ketik kode. Aktifkan HTTPS (domain/reverse proxy) untuk produksi, lalu set `SESSION_HTTPS_ONLY=true`.
- Contoh citra di `samples/` berasal dari dataset riset KK Desi. Lisensi sumber dataset masih perlu diverifikasi, jadi jangan dipublikasikan.
- Desain UI/UX mengikuti mockup ECO-RADIOLOGY (Dashboard, Diagnosa with AI, Daftar Pasien, Berita & Informasi Penyakit).
