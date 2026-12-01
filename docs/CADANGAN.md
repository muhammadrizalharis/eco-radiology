# Cadangan dan pemulihan

Basis data dan citra pasien hanya ada di server tempat ECO-RADIOLOGY berjalan. Bila disk server rusak, semuanya hilang.
Skrip di folder `scripts/` menyalin keduanya ke penyimpanan luar (misalnya Google Drive) dalam bentuk terenkripsi, lalu
memungkinkan Anda menguji dan menjalankan pemulihan.

| Skrip | Kegunaan |
|---|---|
| `scripts/hubungkan_gdrive.sh` | Menyiapkan tujuan cadangan terenkripsi di Google Drive. Sekali saja. |
| `scripts/cadangan.sh` | Menjalankan cadangan. |
| `scripts/pasang_cadangan_otomatis.sh` | Memasang cadangan harian (timer systemd milik pengguna). |
| `scripts/pulihkan.sh --uji` | Uji pulih tanpa mengubah apa pun di server. |
| `scripts/pulihkan.sh --terapkan` | Menimpa data server dengan isi cadangan. |

## Yang dicadangkan

| Isi | Asal | Letak di tujuan |
|---|---|---|
| Basis data | `pg_dump` format custom dari layanan `db` | `db/eco-TANGGAL-JAM.dump` |
| Citra dan berkas pemeriksaan | Seluruh objek di bucket MinIO | `objek/` |
| Objek yang berubah atau terhapus | Versi sebelumnya | `objek-lama/TANGGAL-JAM/` |
| Folder tambahan (opsional) | `CADANGAN_FOLDER_TAMBAHAN`, misalnya kunci tanda tangan APK | `tambahan/` |

Dump basis data disimpan 30 hari dan versi lama objek 90 hari. Keduanya dapat diubah lewat
`CADANGAN_SIMPAN_DB_HARI` dan `CADANGAN_SIMPAN_OBJEK_LAMA_HARI`.

Berkas `.env` tidak ikut dicadangkan. Simpan salinannya sendiri di tempat aman, karena pemulihan ke server baru
memerlukan `SECRET_KEY` dan kata sandi layanan yang sama.

Bila enkripsi penyimpanan aktif ([OPERASIONAL.md](OPERASIONAL.md#enkripsi-penyimpanan)), objek dicadangkan apa adanya, yaitu
tetap terenkripsi oleh aplikasi. **Berkas kunci penyimpanan (`STORAGE_KEY_ENV_FILE`) tidak ikut dicadangkan dan wajib disimpan
bersama kunci cadangan** (`kunci-enkripsi.txt`). Tanpa kunci penyimpanan, citra di cadangan tidak dapat dibuka walaupun cadangannya
berhasil dipulihkan; aplikasi yang dijalankan tanpa kunci itu menolak menyala.

## Menyiapkan

Prasyarat: [rclone](https://rclone.org/install/) versi 1.60 atau lebih baru, dan layanan `db` serta `minio` sedang berjalan.

```bash
scripts/hubungkan_gdrive.sh
```

Skrip ini meminta izin Google Drive lewat browser dengan cakupan `drive.file`, sehingga rclone hanya dapat melihat berkas
yang dibuatnya sendiri. Setelah itu skrip membuat remote terenkripsi `eco-cadangan` di folder `ECO-RADIOLOGY-Backups`.
Isi dan nama berkas dienkripsi di server sebelum diunggah, jadi pengelola akun Google tidak dapat membacanya.

Bila remote Google Drive sudah ada di rclone, pakai yang itu:

```bash
CADANGAN_DRIVE_REMOTE=nama-remote scripts/hubungkan_gdrive.sh
```

> **Simpan kunci enkripsi di luar server.** Skrip menulis dua kata sandi ke `~/.config/eco-radiology/kunci-enkripsi.txt`
> (atau folder yang Anda sebut sebagai argumen). Salin berkas itu ke pengelola kata sandi atau cetak. Jangan menaruhnya di
> Google Drive yang sama. Tanpa kedua kata sandi itu cadangan tidak dapat dibuka.

Tujuan selain Google Drive juga bisa: buat sendiri remote rclone bertipe `crypt` di atas penyimpanan apa pun, lalu sebut
namanya lewat `CADANGAN_REMOTE`.

## Menjalankan

```bash
scripts/cadangan.sh             # cadangan sekarang
scripts/cadangan.sh --daftar    # dump basis data yang tersimpan
scripts/cadangan.sh --periksa   # cocokkan objek di server dengan cadangan
```

Cadangan pertama mengunggah semua citra dan bisa lama, karena Google Drive membatasi unggahan berkas kecil sekitar satu
sampai dua berkas per detik. Cadangan berikutnya hanya mengirim yang baru.

Setiap cadangan yang berhasil dicatat di Audit Log dengan aksi `cadangan`. Halaman Daftar Rumah Sakit milik Super Admin
menampilkan waktu cadangan terakhir dan memberi peringatan bila sudah lebih dari dua hari.

### Harian otomatis

```bash
scripts/pasang_cadangan_otomatis.sh          # setiap hari pukul 02:30 waktu server
scripts/pasang_cadangan_otomatis.sh 23:00    # jam lain
loginctl enable-linger "$USER"               # agar tetap berjalan saat tidak ada yang masuk ke server
```

Variabel `CADANGAN_*` yang sedang diatur saat skrip dijalankan ikut tersimpan di layanan. Contoh untuk menyertakan folder
kunci tanda tangan APK:

```bash
CADANGAN_FOLDER_TAMBAHAN=/jalur/ke/kunci-android scripts/pasang_cadangan_otomatis.sh
```

Catatan jalannya: `journalctl --user -u eco-radiology-cadangan.service -n 50`.

## Menguji pemulihan

Cadangan yang belum pernah dipulihkan belum terbukti. Jalankan ini sesekali:

```bash
scripts/pulihkan.sh --uji
```

Dump terbaru diunduh, dipulihkan ke kontainer PostgreSQL sementara, lalu jumlah baris setiap tabel dibandingkan dengan
data yang sedang berjalan. Objek di server dicocokkan dengan salinannya di tujuan. Kontainer sementara dihapus setelah
selesai dan data server tidak disentuh.

## Memulihkan

```bash
scripts/pulihkan.sh --terapkan                           # dump terbaru
scripts/pulihkan.sh --terapkan eco-20261129-214827.dump  # dump tertentu
```

Perintah ini menghentikan layanan `app` dan `worker`, menimpa basis data dan seluruh objek dengan isi cadangan, lalu
menyalakan layanan kembali. Data yang masuk setelah cadangan itu hilang, jadi skrip meminta Anda mengetik `PULIHKAN`.

Pemulihan ke server baru:

1. Pasang Docker dan rclone, lalu salin repositori ini, berkas `.env` lama, dan berkas kunci penyimpanan (letaknya sesuai
   `STORAGE_KEY_ENV_FILE`, izin `600`).
2. Buat kembali remote Google Drive dan remote `crypt` dengan dua kata sandi dari `kunci-enkripsi.txt`
   (`filename_encryption = standard`, `directory_name_encryption = true`).
3. `docker compose up -d db minio`, lalu `scripts/pulihkan.sh --terapkan`.
4. `docker compose up -d --build`.

## Variabel

| Variabel | Bawaan | Arti |
|---|---|---|
| `CADANGAN_REMOTE` | `eco-cadangan` | Remote rclone tujuan |
| `CADANGAN_DRIVE_REMOTE` | `eco-gdrive` | Remote Google Drive yang dibungkus (hanya `hubungkan_gdrive.sh`) |
| `CADANGAN_DRIVE_FOLDER` | `ECO-RADIOLOGY-Backups` | Folder di Google Drive (hanya `hubungkan_gdrive.sh`) |
| `CADANGAN_FOLDER_TAMBAHAN` | kosong | Folder lokal yang ikut dicadangkan |
| `CADANGAN_SIMPAN_DB_HARI` | `30` | Umur dump basis data sebelum dihapus |
| `CADANGAN_SIMPAN_OBJEK_LAMA_HARI` | `90` | Umur versi lama objek sebelum dihapus |
| `CADANGAN_STATE_DIR` | `~/.local/state/eco-radiology` | Berkas kerja sementara dan kunci proses |
| `CADANGAN_S3_ENDPOINT` | `http://127.0.0.1:59096` | Alamat MinIO dari sisi host |

## Batasan

- Cadangan dijalankan saat layanan hidup. Dump basis data konsisten, tetapi unggahan yang berlangsung tepat saat itu bisa
  baru ikut pada cadangan berikutnya.
- Kegagalan cadangan otomatis tidak mengirim pemberitahuan sendiri. `scripts/pantau.py` (lihat
  [OPERASIONAL.md](OPERASIONAL.md#pemantauan)) memberi tahu lewat email atau Telegram bila cadangan terakhir lebih tua dari
  `PANTAU_CADANGAN_MAKS_JAM` (bawaan 48 jam); tanpa pemantauan, tandanya hanya peringatan di halaman Super Admin dan `journalctl`.
- Setelah objek lama dienkripsi dengan `scripts/enkripsi_objek.py`, cadangan berikutnya mengunggah ulang semua objek, dan versi
  polos sebelumnya tersimpan di `objek-lama/` sampai `CADANGAN_SIMPAN_OBJEK_LAMA_HARI` lewat (tetap terenkripsi oleh rclone).
- Enkripsi melindungi isi cadangan dari pihak yang memegang akun penyimpanan, bukan dari orang yang menguasai server ini.
