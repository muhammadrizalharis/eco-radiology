#!/usr/bin/env bash
# Memasang cadangan harian sebagai timer systemd milik pengguna (tanpa sudo).
#
#   scripts/pasang_cadangan_otomatis.sh [JAM]        JAM bawaan 02:30 (waktu server)
#
# Variabel CADANGAN_* yang sedang diatur (mis. CADANGAN_REMOTE, CADANGAN_FOLDER_TAMBAHAN) ikut disimpan di layanan.
# Agar tetap berjalan saat tidak ada yang masuk ke server:  loginctl enable-linger "$USER"
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
TIME=${1:-02:30}
UNIT_DIR=$HOME/.config/systemd/user
NAME=eco-radiology-cadangan
mkdir -p "$UNIT_DIR"

{
  echo "[Unit]"
  echo "Description=Cadangan ECO-RADIOLOGY ke penyimpanan luar"
  echo
  echo "[Service]"
  echo "Type=oneshot"
  echo "WorkingDirectory=$ROOT"
  # Layanan systemd tidak mewarisi PATH dari shell; sebutkan letak rclone dan docker secara eksplisit
  echo "Environment=\"PATH=$(dirname "$(command -v rclone)"):$(dirname "$(command -v docker)"):/usr/local/bin:/usr/bin:/bin\""
  for name in CADANGAN_REMOTE CADANGAN_FOLDER_TAMBAHAN CADANGAN_SIMPAN_DB_HARI CADANGAN_SIMPAN_OBJEK_LAMA_HARI CADANGAN_STATE_DIR; do
    [ -z "${!name:-}" ] || echo "Environment=\"$name=${!name}\""
  done
  echo "ExecStart=$ROOT/scripts/cadangan.sh"
  echo "Nice=10"
  echo "IOSchedulingClass=idle"
} > "$UNIT_DIR/$NAME.service"

cat > "$UNIT_DIR/$NAME.timer" <<UNIT
[Unit]
Description=Cadangan harian ECO-RADIOLOGY

[Timer]
OnCalendar=*-*-* $TIME:00
RandomizedDelaySec=600
Persistent=true

[Install]
WantedBy=timers.target
UNIT

systemctl --user daemon-reload
systemctl --user enable --now "$NAME.timer"
systemctl --user list-timers "$NAME.timer" --no-pager
echo "Jalankan sekarang : systemctl --user start $NAME.service"
echo "Lihat catatan     : journalctl --user -u $NAME.service -n 50"
