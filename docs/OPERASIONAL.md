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
| `situs_publik` | `/healthz` di `PANTAU_URL_PUBLIK` (bawaan `PUBLIC_BASE_URL`) tidak menjawab baik |
| `aplikasi` | `/healthz` lokal (`PANTAU_URL_APP`, bawaan `http://127.0.0.1:APP_PORT`) tidak menjawab baik |
| `worker` | worker dengan detak ≤ `PANTAU_DETAK_MAKS_DETIK` (180) kurang dari `PANTAU_JUMLAH_WORKER` (bawaan `WORKER_REPLICAS`) |
| `antrean` | job tertua yang menunggu lebih dari `PANTAU_ANTREAN_MAKS_MENIT` (30) |
| `disk` | ruang kosong di `PANTAU_DISK_PATHS` (folder repositori dan `/`) < `PANTAU_DISK_MIN_PERSEN` (5) atau < `PANTAU_DISK_MIN_GB` (20) |
| `cadangan` | cadangan terakhir lebih tua dari `PANTAU_CADANGAN_MAKS_JAM` (48; 0 = tidak diperiksa) |
| `ollama` | tidak ada satu pun instans Ollama yang menjawab (dilewati bila `VLM_ENABLED=false`) |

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
`~/.config/systemd/user/`. Pemantau berjalan di server yang sama; bila server mati seluruhnya, hanya pemantau dari luar (misalnya
layanan uptime yang memanggil `/healthz` publik) yang dapat memberi tahu.
