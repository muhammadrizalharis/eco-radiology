# Pemasangan dan teknis

Dokumen ini untuk pengelola server dan pengembang. Ringkasan platform ada di [README](../README.md), panduan pemakaian
untuk rumah sakit di [PANDUAN.md](PANDUAN.md), dan operasional harian (enkripsi, worker, pemantauan) di [OPERASIONAL.md](OPERASIONAL.md).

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
  W --> YL["Detektor lesi YOLO<br>ONNX Runtime, CPU"]
  W --> VLM["Ollama<br>MedGemma + penerjemah"]
  C["cadangan.sh"] -. terenkripsi .-> X[("Penyimpanan luar")]
  DB -.-> C
  S3 -.-> C
  M["pantau.py<br>tiap 5 menit"] -. email / Telegram .-> A["Pengelola"]
```

- **app** menyajikan halaman dan menerima unggahan. **worker** (bawaan 3 proses) mengambil pekerjaan dari antrean di basis
  data dengan `SELECT … FOR UPDATE SKIP LOCKED` plus pembaruan bersyarat, sehingga satu job tidak pernah dikerjakan dua worker.
  Tiap worker memberi detak tiap 20 detik dan memperpanjang sewa job-nya; job milik worker yang mati (detak berhenti lebih dari
  `WORKER_LEASE_SECONDS`) dikembalikan ke antrean, dan digagalkan setelah 3 percobaan. Saat mulai, tiap worker memuat semua
  model spesialis dan detektor lesi yang terpasang (beberapa detik), sehingga pemeriksaan pertama setelah pemasangan ulang tidak
  menunggu pemuatan model.
- Citra asli, potongan hasil konversi, gambar mini, dan peta sorotan disimpan di penyimpanan objek. Bucket tidak publik;
  citra hanya disajikan lewat aplikasi setelah hak akses diperiksa. Bila kunci penyimpanan dipasang, setiap objek dienkripsi
  AES-256-GCM oleh aplikasi sebelum dikirim ke penyimpanan (lihat [OPERASIONAL.md](OPERASIONAL.md)).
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

# 1. Salin .env.example menjadi .env dan isi (lihat tabel di bawah). Berkas .env tidak pernah masuk repositori.
# 2. Unduh bobot model spesialis (sekitar 700 MB) dan detektor lesi (sekitar 270 MB). Tanpa bobot spesialis, hanya
#    draf umum yang tersedia; tanpa bobot detektor, kotak lesi tidak muncul dan penampil memakai kotak dari peta sorotan.
./scripts/unduh_model.sh
MODEL_TAG=lesi-v1 ./scripts/unduh_model.sh models/lesi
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
| `LESI_ENABLED` | | `true` (bawaan): jalankan bantu deteksi lesi (YOLO11s, ONNX Runtime di CPU) bila bobot ada di `models/lesi` (`LESI_DIR`). |
| `LESI_CONF`, `LESI_IOU` | | Ambang keyakinan kotak (bawaan 0,25) dan ambang IoU penekanan kotak tumpang tindih (bawaan 0,7). Menaikkan `LESI_CONF` mengurangi kotak palsu tetapi lebih banyak lesi terlewat. |
| `LESI_THREADS` | | Utas ONNX Runtime per worker untuk detektor lesi (bawaan 4). |
| `LESI_MAX_SLICES` | | Slice yang diperiksa detektor per pemeriksaan (bawaan 48): diambil berselang, ditambah slice tercurigai model spesialis. |
| `LESI_GATE` | | `true` (bawaan): detektor dilewati bila model spesialis yang terkait menyatakan normal. `false`: detektor region selalu dijalankan (lebih peka, lebih banyak kotak palsu). |
| `MAX_UPLOAD_MB`, `MAX_PREVIEW_SLICES` | | Batas ukuran unggahan dan jumlah potongan yang disimpan. |
| `VIEWER_HIFI` | | `true` (bawaan): worker menyimpan salinan 16-bit tiap slice untuk window/level dan nilai HU di penampil. `false` menghemat penyimpanan; penampil kembali ke kecerahan dan kontras. |
| `SESSION_HOURS`, `SESSION_LOCK_MINUTES` | | Umur sesi, dan lama akun terkunci pada satu perangkat tanpa aktivitas. |
| `APP_PORT` | | Port aplikasi, bawaan 8096. |
| `CSP_EXTRA_SCRIPT_SRC`, `CSP_EXTRA_CONNECT_SRC` | | Asal HTTPS tambahan yang diizinkan Content-Security-Policy, dipisah spasi. Hanya perlu bila proxy Anda menyisipkan skrip pihak ketiga. |
| `SMTP_HOST`, `SMTP_PORT` | | Server email untuk tautan lupa kata sandi, pemberitahuan rujukan, dan peringatan akun terkunci. Kosong (bawaan) berarti ketiganya mati. Port bawaan 587; port 465 memakai SSL langsung. |
| `SMTP_USER`, `SMTP_PASSWORD` | | Akun SMTP bila server meminta login. |
| `SMTP_FROM` | | Alamat pengirim, misalnya `ECO-RADIOLOGY <no-reply@contoh.id>`. Wajib bersama `SMTP_HOST` agar fitur aktif. |
| `SMTP_STARTTLS` | | `true` (bawaan): naikkan koneksi ke TLS dengan STARTTLS. |
| `PRIVACY_CONTACT` | | Kontak pengelola data yang ditampilkan di halaman kebijakan privasi. Kosong: teks netral yang mengarahkan ke rumah sakit dan admin platform. |
| `BANTUAN_EMAIL` | | Email bantuan akun (lupa kata sandi, kehilangan HP autentikator) yang tampil di halaman masuk, verifikasi dua langkah, lupa kata sandi, Pengaturan, dan kebijakan privasi, bersama tautan Prodi Informatika dan Fakultas Teknik Unismuh. Kosong: alamat bawaan pengelola; `-`: disembunyikan. |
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
| `PANTAU_*` | | Ambang pemantauan; daftarnya di [OPERASIONAL.md](OPERASIONAL.md). |
| `PANTAU_HEARTBEAT_URL` | | URL ping layanan dead man's switch (misalnya Healthchecks.io), dipanggil tiap putaran pemantauan yang sehat. |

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
- Header Content-Security-Policy hanya mengizinkan skrip dan gaya dari berkas situs sendiri, sehingga skrip sisipan maupun
  atribut `style` sisipan tidak berjalan.
- Akses ke data pasien diberikan per rumah sakit lewat tiga jalan: pendaftaran pasien, pindai kode, atau rujukan.
- Satu akun hanya dapat dibuka di satu perangkat pada satu waktu, termasuk Super Admin.
- Verifikasi dua langkah (TOTP) dapat diaktifkan setiap pengguna di **Pengaturan → Akun Saya**. Rahasianya dienkripsi bila kunci penyimpanan dipasang; kode pemulihan disimpan sebagai hash.
- Token lupa kata sandi disimpan sebagai hash, berlaku 30 menit, sekali pakai, dan jawabannya sama untuk email terdaftar maupun tidak. Reset mengakhiri sesi yang sedang terbuka.
- Bila Super Admin terkunci (kehilangan HP autentikator dan kode pemulihan), jalankan di server:
  `python -m app.akun reset-2fa EMAIL`, `python -m app.akun akhiri-sesi EMAIL`, atau `python -m app.akun atur-sandi EMAIL`
  (di Docker: `docker compose exec app python -m app.akun …`; lihat [OPERASIONAL.md](OPERASIONAL.md#akses-darurat-super-admin)).
- Percobaan login, kode dua langkah, permintaan reset kata sandi, verifikasi tanggal lahir, dan pindai kode dibatasi. Pintu Super Admin
  punya batas tambahan per email, dan setiap kegagalannya dicatat di Audit Log serta dilaporkan pemantau bila menumpuk.
- Akun yang 20 kali salah sandi dalam 30 menit (dari alamat mana pun) dikunci sementara untuk perangkat baru; pemiliknya menerima
  email peringatan dan pemantau melaporkannya. Browser yang pernah berhasil masuk ke akun itu tetap bisa masuk, sehingga
  penyerang tidak dapat mengunci pemilik akun. Reset kata sandi (lewat email atau oleh admin) membuka kunci.
- Fasilitas baru hanya aktif setelah diverifikasi, dan identitas yang menjadi dasar verifikasi terkunci bagi admin fasilitas.
- Rumah sakit demo memakai nomor rekaan yang jelas bukan milik fasilitas sungguhan dan otomatis ditandai **RS uji**.
- Super Admin dapat menandai fasilitas sebagai RS uji (Admin → [RS] → Tandai sebagai RS uji). RS uji tidak terlihat oleh akun
  RS sungguhan (direktori, pencarian, pilihan rujukan), hanya bisa merujuk ke sesama RS uji sehingga email rujukan percobaan
  tidak sampai ke RS sungguhan, dan datanya tidak dihitung di statistik platform (halaman Super Admin dapat menyertakannya
  lewat tautan "Sertakan data uji"). Penandaan tercatat di Audit Log. Dasbor Super Admin mengikuti RS yang dipilih di
  Mode RS, sama dengan dasbor akun RS itu, termasuk bila RS itu RS uji.
- Akun dan RS uji tidak dikirimi email apa pun (pemberitahuan rujukan, peringatan akun terkunci, tautan reset kata sandi),
  karena alamat demo seperti `@rsud-demo.id` bisa saja domain milik orang lain; sandinya diatur ulang oleh admin RS atau
  Super Admin. Alamat berdomain khusus (`.test`, `.example`, `.invalid`, `.localhost`, `example.com`) tidak pernah dikirimi.

Menemukan celah keamanan? Lihat [SECURITY.md](../SECURITY.md).

## Pengujian

[![Uji otomatis](../../../actions/workflows/uji.yml/badge.svg)](../../../actions/workflows/uji.yml)

```bash
python3.11 -m venv .venv
.venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -r requirements.txt -c constraints.txt pytest
OMP_NUM_THREADS=4 TORCH_NUM_THREADS=4 .venv/bin/python -m pytest -q
```

Uji berjalan dengan SQLite dan penyimpanan lokal; MedGemma diganti tiruan. Untuk menjalankannya di PostgreSQL, isi
`TEST_DATABASE_URL` dengan basis data **kosong khusus uji** (bukan basis data produksi), misalnya
`TEST_DATABASE_URL=postgresql+psycopg://uji:uji@127.0.0.1:5432/uji`. GitHub Actions menjalankan uji pada tiap push dan pull request
dalam tiga job: SQLite, PostgreSQL 16, dan peramban. Cakupannya:

- konversi DICOM, NIfTI, ZIP, dan gambar; model spesialis; dekode, NMS, window, rute, dan tampilan detektor lesi (dengan sesi
  ONNX tiruan, tanpa bobot asli); foto layar HP dan peringatan pada hasil dari foto kamera;
- alur lengkap dari pendaftaran rumah sakit sampai portal pasien;
- pendaftaran dengan identitas resmi, verifikasi, dan isian profil yang terkunci;
- penolakan akses antar rumah sakit, CSRF, satu akun satu perangkat, pembatas percobaan login
  (per alamat+akun, per akun dari banyak alamat dengan email peringatan dan pengecualian perangkat dikenal, per alamat untuk
  banyak akun), pengalihan ke HTTPS, dan larangan
  skrip maupun gaya sebaris (setiap respons HTML dalam uji diperiksa);
- perpindahan ke instans Ollama cadangan saat instans utama tidak menjawab, pemilihan instans yang sudah memuat model, batas
  permintaan serentak per instans, dan cache draf;
- enkripsi penyimpanan (format, objek lama yang polos, penolakan bila kunci hilang atau salah) dan skrip migrasinya;
- dua worker yang berebut job secara bersamaan, pengambilalihan job dari worker yang mati, dan notifikasi pemantauan.

Seluruh uji berjalan dengan enkripsi penyimpanan aktif.

Uji peramban (`scripts/uji_browser.py`, Playwright) membuka sekitar 37 halaman untuk pengunjung, dokter, admin RS, dan
Super Admin pada lebar 1440 px dan 390 px, dan gagal bila ada pelanggaran Content-Security-Policy, galat JavaScript, jawaban
4xx/5xx, atau halaman yang harus digeser ke samping di HP.

Uji alur peramban (`scripts/uji_alur_browser.py`) lalu menjalankan seluruh alur lewat antarmuka, bersama worker sungguhan:
dua fasilitas mendaftar dengan data dan dokumen lengkap lalu diaktifkan Super Admin, admin RS menambah dokter dan mendaftarkan
pasien beserta persetujuannya, CT ginjal diunggah dan dianalisis, dokter menulis diagnosa, RS lain ditolak sampai memindai kode
ECO pasien, rujukan dibuat dan diterima, pasien membuka portal dari tautan QR di HP, dan halaman diagnosa dibuka dalam bahasa
Inggris. Model spesialis yang dipakai adalah paket uji berbobot acak (`scripts/model_uji.py`), jadi hasil analisisnya tidak
bermakna klinis; yang diuji adalah alurnya. Bila gagal, tangkapan layar halaman terakhir disimpan (di CI menjadi artefak
`tangkapan-uji-gagal`). Menjalankan keduanya di komputer sendiri, dari salinan kode tanpa model asli (`models/specialist`
diisi paket uji):

```bash
.venv/bin/pip install playwright && .venv/bin/python -m playwright install chromium
export DATABASE_URL=sqlite:////tmp/eco/demo.db STORAGE_BACKEND=local LOCAL_STORAGE_DIR=/tmp/eco/storage SECRET_KEY=uji \
  SUPERADMIN_EMAIL=super@eco.test SUPERADMIN_PASSWORD=Super12345 SEED_DEMO=true DEMO_PASSWORD=DemoLokal123 \
  ADMIN_LOGIN_PATH=masuk-admin VLM_ENABLED=false
.venv/bin/python scripts/model_uji.py models/specialist
# terminal 1: aplikasi berisi data demo (SQLite sekali pakai); terminal 2: worker (dengan variabel yang sama)
.venv/bin/python -m uvicorn app.main:app --port 8000
.venv/bin/python -m app.worker
# terminal 3 (dengan variabel yang sama)
.venv/bin/python scripts/uji_browser.py --base http://127.0.0.1:8000 --db /tmp/eco/demo.db
.venv/bin/python scripts/uji_alur_browser.py --base http://127.0.0.1:8000 --db /tmp/eco/demo.db
```

## Bahasa antarmuka

Templat ditulis dalam bahasa Indonesia. Bahasa Inggris dipilih lewat tombol bahasa (bilah atas, menu pengguna, halaman masuk,
portal pasien), lewat tautan `/bahasa/en` atau `/bahasa/id`, atau dengan menambahkan `?lang=en` pada alamat mana pun; pilihan
diingat di cookie `bahasa`. Terjemahan berada di `app/bahasa/en.json` (kunci = teks Indonesia persis; kunci `templat.html|teks`
berlaku hanya di templat itu, untuk kata yang padanannya berbeda per halaman) dan dipasang oleh
`app/i18n.py` saat templat dimuat, sehingga templat Indonesia tidak berubah. Teks hasil analisis versi Inggris disusun ulang dari
data hasil (`app/teks_hasil.py`), draf MedGemma memakai teks asli model, dan teks yang dibuat JavaScript ada di
`app/static/js/bahasa.js`. Nilai formulir dan kode yang tersimpan tetap berbahasa Indonesia.

Halaman Super Admin, berita, dan kebijakan privasi (teks hukum yang mengacu pada UU 27/2022) tetap berbahasa Indonesia. Setelah
mengubah teks templat, jalankan `python -m app.i18n` untuk melihat teks yang belum punya padanan; uji `tests/test_bahasa.py`
gagal bila ada yang terlewat.

## Struktur repositori

```
app/            aplikasi: rute, templat, model data, pekerja, dan modul AI
android/        pembangun APK
docs/           dokumentasi (operasional, cadangan, keterbatasan) dan gambar README
samples/        dua citra contoh untuk data demo dan pengujian
scripts/        unduh model, cadangan dan pemulihan, enkripsi objek lama, pemantauan, pembaruan daftar wilayah, uji peramban
tests/          uji otomatis
unduhan/        tempat APK hasil bangun (tidak masuk repositori)
```
