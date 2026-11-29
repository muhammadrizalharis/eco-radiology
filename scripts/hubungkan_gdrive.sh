#!/usr/bin/env bash
# Menyiapkan tujuan cadangan terenkripsi di Google Drive untuk scripts/cadangan.sh. Cukup dijalankan sekali.
#
#   scripts/hubungkan_gdrive.sh [folder-kunci]
#
# Langkahnya:
#   1. Bila remote Google Drive (CADANGAN_DRIVE_REMOTE, bawaan "eco-gdrive") belum ada, rclone meminta izin lewat browser.
#      Izin yang diminta hanya "drive.file": rclone hanya dapat melihat berkas yang dibuatnya sendiri.
#   2. Membuat remote terenkripsi (CADANGAN_REMOTE, bawaan "eco-cadangan") di folder CADANGAN_DRIVE_FOLDER
#      (bawaan "ECO-RADIOLOGY-Backups"). Isi dan nama berkas dienkripsi sebelum diunggah.
#   3. Menyimpan dua kata sandi enkripsi ke <folder-kunci>/kunci-enkripsi.txt (bawaan ~/.config/eco-radiology).
#      SALIN BERKAS ITU KE TEMPAT LAIN. Tanpa keduanya, cadangan tidak dapat dibuka bila server ini hilang.
set -euo pipefail

DRIVE=${CADANGAN_DRIVE_REMOTE:-eco-gdrive}
REMOTE=${CADANGAN_REMOTE:-eco-cadangan}
FOLDER=${CADANGAN_DRIVE_FOLDER:-ECO-RADIOLOGY-Backups}
KEY_DIR=${1:-$HOME/.config/eco-radiology}
KEY_FILE="$KEY_DIR/kunci-enkripsi.txt"
command -v rclone > /dev/null || { echo "rclone belum terpasang: https://rclone.org/install/" >&2; exit 1; }

if ! rclone listremotes | grep -qx "$DRIVE:"; then
  echo "Menghubungkan Google Drive sebagai remote '$DRIVE'. Ikuti tautan izin yang ditampilkan rclone."
  rclone config create "$DRIVE" drive scope=drive.file
fi
rclone about "$DRIVE:" > /dev/null || { echo "Remote '$DRIVE' tidak dapat diakses." >&2; exit 1; }

if rclone listremotes | grep -qx "$REMOTE:"; then
  echo "Remote '$REMOTE' sudah ada; tidak diubah."
else
  umask 077
  mkdir -p "$KEY_DIR"
  [ ! -e "$KEY_FILE" ] || { echo "$KEY_FILE sudah ada. Pindahkan dulu agar kunci lama tidak tertimpa." >&2; exit 1; }
  secret() { head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40; }
  PASSWORD=$(secret)
  SALT=$(secret)
  CONFIG=$(rclone config file | tail -n 1)
  # Ditulis langsung ke berkas konfigurasi agar kata sandi tidak pernah tampil di daftar proses
  printf '\n[%s]\ntype = crypt\nremote = %s:%s\npassword = %s\npassword2 = %s\nfilename_encryption = standard\ndirectory_name_encryption = true\n' \
    "$REMOTE" "$DRIVE" "$FOLDER" "$(printf '%s' "$PASSWORD" | rclone obscure -)" "$(printf '%s' "$SALT" | rclone obscure -)" >> "$CONFIG"
  {
    echo "Kunci enkripsi cadangan ECO-RADIOLOGY (dibuat $(date '+%F %T'))"
    echo "Folder di Google Drive : $FOLDER"
    echo "password  (kata sandi) : $PASSWORD"
    echo "password2 (salt)       : $SALT"
    echo
    echo "Untuk membuka cadangan di komputer lain, buat remote rclone bertipe crypt di atas folder tersebut dengan"
    echo "kedua nilai ini, filename_encryption = standard, dan directory_name_encryption = true."
  } > "$KEY_FILE"
  echo "Remote terenkripsi '$REMOTE' dibuat. Kunci disimpan di $KEY_FILE"
fi

# Uji tulis, baca, dan hapus
PROBE="uji-$(date +%s).txt"
printf 'uji cadangan\n' | rclone rcat "$REMOTE:$PROBE"
[ "$(rclone cat "$REMOTE:$PROBE")" = "uji cadangan" ] || { echo "Uji baca gagal." >&2; exit 1; }
rclone deletefile "$REMOTE:$PROBE"
echo "Tujuan cadangan siap: $REMOTE → $DRIVE:$FOLDER (terenkripsi)."
echo "PENTING: salin $KEY_FILE ke tempat lain (pengelola kata sandi atau kertas). Jangan simpan di Google Drive yang sama."
