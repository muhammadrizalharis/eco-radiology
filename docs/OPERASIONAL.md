# Operasional server

Panduan untuk pengelola server: enkripsi penyimpanan, jumlah worker dan batas CPU, pemakaian Ollama, dan pemantauan.
Cadangan dan pemulihan dijelaskan di [CADANGAN.md](CADANGAN.md).

## Enkripsi penyimpanan

Bila kunci penyimpanan dipasang, aplikasi mengenkripsi setiap objek (citra asli, potongan, gambar mini, peta sorotan, laporan)
sebelum dikirim ke MinIO/S3 atau folder lokal, dan mendekripsinya saat dibaca.

- **Format**: amplop AES-256-GCM. Tiap objek mendapat kunci data acak 256 bit yang dibungkus kunci induk. Isi dienkripsi per
  potongan 1 MiB (nonce unik per potongan, potongan terakhir ditandai), sehingga objek besar tidak perlu ditampung utuh di memori
  dan objek yang dipotong atau diubah ditolak. Kepala objek memuat penanda `\x89ECOENC`, versi format, dan sidik kunci induk.
- **Objek lama yang polos tetap terbaca.** Objek tanpa penanda dibaca apa adanya, jadi enkripsi dapat dinyalakan tanpa henti layanan.
- **Tidak bisa setengah terpasang.** Saat kunci pertama kali dipakai, aplikasi menulis penanda `_eco/enkripsi.json` (berisi sidik
  kunci, bukan kuncinya) di penyimpanan. Aplikasi dan worker menolak menyala bila penanda itu ada tetapi kunci tidak terpasang,
  berkas kunci tidak terbaca, atau kuncinya berbeda. `/healthz` melaporkan `penyimpanan_terenkripsi`.
- **Rahasia TOTP** (verifikasi dua langkah) di tabel `users` juga dienkripsi AES-256-GCM dengan subkunci turunan kunci induk,
  diikat ke akun pemiliknya (disimpan berawalan `enc1:`). Rahasia lama yang masih polos dienkripsi otomatis saat aplikasi mulai
  dan saat dibaca. Tanpa kunci penyimpanan rahasia disimpan polos dengan peringatan di log. Bila kunci induk hilang atau diganti,
  kode TOTP ditolak: reset verifikasi dua langkah akun terkait (lihat [Akses darurat](#akses-darurat-super-admin)).
- **Basis data tidak dienkripsi** oleh aplikasi; alasannya di [KETERBATASAN.md](KETERBATASAN.md). Gunakan enkripsi disk (LUKS)
  untuk volume PostgreSQL bila diperlukan.

### Memasang

```bash
# 1. Buat kunci (hanya letak berkas yang dicetak; berkas dibuat dengan izin 600 dan tidak pernah ditimpa)
python3 -m app.kunci buat                       # bawaan ~/.config/eco-radiology/kunci-penyimpanan.env
# 2. Simpan salinan berkas itu bersama kunci cadangan, DI LUAR server. Tanpa kunci ini citra terenkripsi tidak dapat dibuka.
# 3. Tulis letaknya di .env, lalu buat ulang kontainer
echo 'STORAGE_KEY_ENV_FILE=/letak/kunci-penyimpanan.env' >> .env
docker compose up -d --build
docker compose exec app python -m app.kunci periksa      # "enkripsi aktif (id kunci …)"
```

Docker Compose membaca berkas kunci di host (sebagai `env_file`) saat membuat kontainer, jadi berkas cukup bisa dibaca pengguna
yang menjalankan `docker compose`. Di luar Docker, isi `STORAGE_ENCRYPTION_KEY_FILE=/letak/berkas` atau `STORAGE_ENCRYPTION_KEY`
(base64 32 byte); jangan keduanya.

### Mengenkripsi objek lama

`scripts/enkripsi_objek.py` mengenkripsi objek yang masih polos. Setiap objek diunduh, dienkripsi, didekripsi kembali dan
dicocokkan (SHA-256) dengan aslinya, lalu ditimpa hanya bila objek di penyimpanan belum berubah sejak diunduh (S3 `If-Match`,
atau pemeriksaan ETag/mtime). Objek yang sudah terenkripsi dilewati, jadi skrip aman diulang dan dilanjutkan setelah terputus.

```bash
docker compose run --rm --no-deps worker python scripts/enkripsi_objek.py --uji-kering   # hanya menghitung, tidak menulis
docker compose run --rm --no-deps worker python scripts/enkripsi_objek.py --batas 20     # coba sedikit dulu
docker compose run --rm --no-deps worker python scripts/enkripsi_objek.py                # semua objek
```

Pilihan lain: `--awalan studies/` untuk sebagian objek, `--folder-kerja` untuk berkas sementara. Keluar dengan kode 1 bila ada
objek yang gagal atau berubah saat diproses (jalankan ulang), dan kode 2 bila kunci belum diatur.

### Kembali tanpa enkripsi

Kode versi lama tidak dapat membaca objek terenkripsi. Untuk mundur ke versi lama, objek harus didekripsi lebih dulu; selama kode
ini yang berjalan, cukup biarkan kuncinya tetap terpasang.

## Worker dan batas CPU

- Job diambil secara atomik: di PostgreSQL dengan `SELECT … FOR UPDATE SKIP LOCKED`, dan di semua basis data dengan `UPDATE`
  bersyarat `status = 'pending'`, sehingga satu job hanya dikerjakan satu worker.
- Setiap worker mencatat detak di tabel `worker_heartbeats` tiap `WORKER_HEARTBEAT_SECONDS` (20 detik) dan memperpanjang sewa
  job-nya (`jobs.heartbeat_at`). Job yang sewanya lewat `WORKER_LEASE_SECONDS` (120 detik) dikembalikan ke antrean oleh worker lain;
  setelah 3 percobaan job digagalkan dan pemeriksaan ditandai gagal. Worker yang sewanya sudah diambil alih tidak dapat menutup job itu.
- Jumlah worker: `WORKER_REPLICAS` di `.env` (bawaan 3), atau sementara `docker compose up -d --scale worker=N`.

Server dipakai bersama, jadi semua kontainer dibatasi ke CPU `ECO_CPUSET` (bawaan `0-39`, 40 core). Hitungan bawaan:

| Layanan | Proses × utas | Core |
|---|---|---|
| worker | 3 × `WORKER_TORCH_THREADS` 8 | 24 |
| app | 2 proses uvicorn × `APP_TORCH_THREADS` 4 | 8 |
| PostgreSQL, MinIO | — | sisanya, dalam cpuset yang sama |

Bila jumlah worker dinaikkan, turunkan `WORKER_TORCH_THREADS` agar `WORKER_REPLICAS × WORKER_TORCH_THREADS + 8 ≤ 40`, misalnya
4 × 6. `TORCH_NUM_THREADS=auto` membagi CPU yang tersedia rata ke `WORKER_REPLICAS`.

### Mengukur waktu proses DICOM

`scripts/ukur_dicom.py` menjalankan fungsi worker produksi (pengolahan unggahan, AI spesialis, bantu deteksi lesi, draf MedGemma
tanpa cache) pada seri DICOM (atau citra) di folder lokal, dengan basis data dan penyimpanan sementara sehingga data produksi tidak tersentuh. Hasil terakhir
ada di baris Kecepatan [KETERBATASAN.md](KETERBATASAN.md). Seri yang dipakai: CT publik Imaging Data Commons berlisensi CC BY 4.0
(koleksi CMB-MEL, RIDER Lung PET-CT, CPTAC-LSCC), diunduh dengan `idc-index` di luar repositori.

```bash
taskset -c 0-39 .venv/bin/python scripts/ukur_dicom.py --ulang 3 --json hasil.json \
    kepala=/data/seri_31 thorax=/data/seri_118 thorax=/data/seri_251 MRI:kepala=/data/seri_mri
# --tanpa-vlm: lewati MedGemma; --tanpa-lesi: lewati detektor lesi
```

## Ollama (MedGemma)

Instans Ollama dipakai bersama pengguna lain di server. Pengukuran pada server pengembang (MedGemma 1.5 4B, satu citra 896 px):
memuat model dingin sekitar 15 detik, menjawab saat model sudah termuat kurang dari 1 detik. Karena itu:

- **Model dibiarkan termuat** (`OLLAMA_KEEP_ALIVE`, bawaan `10m`) di instans yang kita pakai; memori GPU (sekitar 3,5 GB) dilepas
  setelah 10 menit tanpa permintaan.
- **Instans dipilih menurut keadaannya**: yang sudah memuat model (`/api/ps`, dicek paling sering tiap 15 detik) didahulukan, yang
  rata-rata jawabannya jauh lebih lambat diakhirkan, dan yang tidak menjawab dilewati 10 menit.
- **Permintaan serentak dibatasi** `VLM_MAX_PARALLEL_PER_INSTANCE` (bawaan 2) per instans untuk semua worker sekaligus (kunci
  advisory PostgreSQL). Bila semua slot penuh, worker menunggu slot kosong sampai `VLM_TIMEOUT`.
- **Citra yang dikirim dibatasi**: paling banyak 3 potongan, diperkecil ke sisi 896 px.
- **Cache**: draf untuk citra, metadata, model, dan prompt yang identik disimpan `VLM_CACHE_HOURS` (bawaan 7 hari). Analisis ulang
  yang diminta dokter selalu meminta draf baru.

## Pemantauan

`scripts/pantau.py` (hanya pustaka standar Python, berjalan di host) memeriksa:

| Pemeriksaan | Masalah bila |
|---|---|
| `situs_publik` | `/healthz` di `PANTAU_URL_PUBLIK` (bawaan `PUBLIC_BASE_URL`) tidak menjawab baik lewat alamat IP mana pun dari domain itu (alamat tanpa rute dari server, mis. IPv6 di server tanpa IPv6, dilewati) |
| `jalur_edge` | sebagian alamat IP situs (mis. satu dari dua alamat edge Cloudflare) tidak terjangkau dari server, padahal situs menjawab lewat alamat lain. Biasanya gangguan jaringan antara server dan alamat itu; pengunjung dari jaringan lain umumnya tidak terdampak. Hanya peringatan: tidak menahan heartbeat |
| `aplikasi` | `/healthz` lokal (`PANTAU_URL_APP`, bawaan `http://127.0.0.1:APP_PORT`) tidak menjawab baik |
| `worker` | worker dengan detak ≤ `PANTAU_DETAK_MAKS_DETIK` (180) kurang dari `PANTAU_JUMLAH_WORKER` (bawaan `WORKER_REPLICAS`) |
| `antrean` | job tertua yang menunggu lebih dari `PANTAU_ANTREAN_MAKS_MENIT` (30) |
| `disk` | ruang kosong di `PANTAU_DISK_PATHS` (folder repositori dan `/`) < `PANTAU_DISK_MIN_PERSEN` (5) atau < `PANTAU_DISK_MIN_GB` (20) |
| `cadangan` | cadangan terakhir lebih tua dari `PANTAU_CADANGAN_MAKS_JAM` (48; 0 = tidak diperiksa) |
| `ollama` | tidak ada satu pun instans Ollama yang menjawab (dilewati bila `VLM_ENABLED=false`) |
| `login_admin` | ≥ `PANTAU_LOGIN_ADMIN_MAKS` (5; 0 = tidak diperiksa) login gagal di pintu Super Admin dalam `PANTAU_LOGIN_ADMIN_MENIT` (30) menit terakhir; langsung dilaporkan tanpa menunggu putaran berikutnya |
| `akun_dikunci` | Ada akun yang terkunci karena 20 kali sandi salah dalam 30 menit (aksi audit `login_akun_dikunci`) dalam `PANTAU_AKUN_DIKUNCI_MENIT` (60; 0 = tidak diperiksa) menit terakhir; langsung dilaporkan |

Pemberitahuan hanya dikirim saat status berubah: OK → masalah setelah `PANTAU_GAGAL_BERTURUT` (2) kali berturut-turut, dan
masalah → pulih. Salurannya email (`ALERT_EMAIL_TO` dipisah koma, dengan `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`,
`SMTP_FROM`, `SMTP_STARTTLS`) dan/atau Telegram (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`); keduanya opsional. Setiap perubahan juga
ditulis ke journal, ke `~/.local/state/eco-radiology/pantau.log`, dan ke Audit Log (aksi `pemantauan`) sehingga tampil di kotak
**Status layanan** pada halaman Super Admin, bersama detak worker, antrean, dan cadangan terakhir. Pengaturan dibaca dari
lingkungan lalu dari `.env`; perintah basis data memakai `docker compose exec -T db psql` (ubah dengan `PANTAU_DB_EXEC`).

```bash
scripts/pasang_pantau.sh                 # timer systemd pengguna tiap 5 menit (berkas unit di scripts/systemd/)
loginctl enable-linger "$USER"           # agar tetap berjalan saat tidak ada yang masuk ke server
python3 scripts/pantau.py --status       # hasil pemeriksaan sekarang, tanpa notifikasi
python3 scripts/pantau.py --uji          # kirim notifikasi uji
journalctl --user -u eco-radiology-pantau.service -n 50
```

Untuk mencopot: `systemctl --user disable --now eco-radiology-pantau.timer`, lalu hapus kedua berkas unit dari
`~/.config/systemd/user/`. Pemantau berjalan di server yang sama; bila server mati seluruhnya, hanya pemantau dari luar (bagian
berikut) yang dapat memberi tahu.

### `/healthz`

`GET /healthz` (juga `HEAD`, bawaan sebagian layanan uptime) publik, tanpa login, ringan (tidak memanggil Ollama setiap kali; status MedGemma disimpan 60 detik) dan tidak
memuat versi, nama host, alamat, atau letak berkas. Jawabannya `Cache-Control: no-store`:

```json
{"status": "ok", "db": true, "storage": true, "worker": true, "worker_hidup": 3, "detak_terakhir_detik": 4,
 "ai_umum": true, "ai_spesialis": 6, "ai_deteksi_lesi": 7, "penyimpanan_terenkripsi": true}
```

Kode **200** bila basis data, penyimpanan objek, dan minimal satu worker (detak ≤ maks(60 detik, 3 × `WORKER_HEARTBEAT_SECONDS`))
baik; selain itu **503** dengan `"status": "terganggu"`. MedGemma (`ai_umum`) hanya dilaporkan dan tidak membuat 503, karena
Ollama dipakai bersama dan pemeriksaan tetap berjalan tanpa draf. `ai_deteksi_lesi` adalah jumlah detektor lesi yang bobotnya
terpasang (0 bila `LESI_ENABLED=false` atau bobot belum diunduh). HEALTHCHECK Docker kontainer `app` memakai alamat yang sama,
jadi `docker compose ps` menampilkan `app` *unhealthy* bila semua worker mati.

### Pemantau dari luar (gratis)

Dua lapis yang saling melengkapi; keduanya cukup akun gratis dan tidak perlu memasang apa pun di server selain mengisi `.env`.

1. **Uptime dari luar** — memanggil `/healthz` publik lewat Cloudflare Tunnel, jadi ikut mendeteksi tunnel, DNS, atau server mati.
   - *UptimeRobot*: New monitor → HTTP(s) → URL `https://<domain-publik>/healthz`, interval 5 menit. Status 503 dianggap mati.
     Untuk memeriksa isi, pilih jenis *Keyword* dengan kata `"status": "ok"` (ada).
   - *Better Stack Uptime*: Create monitor → *URL becomes unavailable* (atau *URL doesn't contain keyword* `"status": "ok"`),
     interval 3–5 menit, tambahkan email/Telegram/aplikasi sebagai penerima.
   - Jangan pasang interval lebih rapat dari 1 menit; tiap panggilan membuka koneksi basis data dan MinIO.
2. **Dead man's switch** — `scripts/pantau.py` memanggil `PANTAU_HEARTBEAT_URL` setiap putaran (5 menit) yang **semua**
   pemeriksaan utamanya OK (peringatan `jalur_edge` tidak dihitung). Bila server, timer, atau salah satu layanan bermasalah, ping
   berhenti dan layanan luar memberi peringatan.
   - *Healthchecks.io*: Add check → Period 5 menit, Grace 10–15 menit → salin *Ping URL* (`https://hc-ping.com/<uuid>`).
   - *Better Stack Heartbeat* juga dapat dipakai dengan cara sama.
   - Isi di `.env` (bukan di repositori; URL ini berisi token): `PANTAU_HEARTBEAT_URL=https://hc-ping.com/<uuid>`.
   - Uji: `python3 scripts/pantau.py` lalu periksa log; keluaran hanya `heartbeat terkirim`, `heartbeat tidak dikirim (ada
     masalah)`, atau `heartbeat GAGAL (...)`, tanpa URL. `--status` dan `--uji` tidak mengirim heartbeat.

## Akses darurat Super Admin

Verifikasi dua langkah (TOTP) bersifat opsional untuk semua akun. Pengamanan tambahan pintu login Super Admin (`ADMIN_LOGIN_PATH`)
yang tidak menambah langkah bagi pengguna:

- Batas khusus per email: 5 kali gagal dalam 15 menit dari alamat mana pun, di samping batas umum per alamat dan akun.
- Setiap kegagalan dicatat di Audit Log (aksi `login_admin_gagal`, berisi email yang dicoba dan alamat pengunjung) dan
  dilaporkan pemantau (pemeriksaan `login_admin`) bila menumpuk.

Bila Super Admin kehilangan aplikasi autentikator dan kode pemulihan, terkunci oleh pembatas, atau kunci penyimpanan berganti,
jalankan dari folder repositori di server:

```bash
docker compose exec app python -m app.akun reset-2fa EMAIL      # matikan TOTP; login cukup dengan kata sandi
docker compose exec app python -m app.akun atur-sandi EMAIL     # atur kata sandi baru (ditanyakan, tidak tampil)
docker compose exec app python -m app.akun akhiri-sesi EMAIL    # keluarkan semua sesi akun itu
```

Penguncian pembatas hilang sendiri setelah 15 menit. TOTP dapat diaktifkan kembali dari halaman Pengaturan.

### Permintaan bantuan dari pengguna RS

Halaman masuk, verifikasi dua langkah, lupa kata sandi, dan Pengaturan menampilkan email bantuan (`BANTUAN_EMAIL`). Bila
pengguna kehilangan HP autentikator sekaligus kode pemulihan:

1. Pastikan email permintaan dikirim dari alamat akun tersebut, lalu konfirmasi ke admin atau penanggung jawab RS-nya lewat
   nomor yang tercatat di platform (bukan nomor yang diberikan di email).
2. Super Admin membuka **Admin → [RS] → daftar pengguna → Reset verifikasi dua langkah**. Tindakan ini tercatat di Audit Log.
3. Minta pengguna masuk dengan kata sandi dan mengaktifkan kembali verifikasi dua langkah dengan HP baru.

Jangan pernah meminta kata sandi atau kode pemulihan lewat email.
