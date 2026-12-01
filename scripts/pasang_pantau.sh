#!/usr/bin/env bash
# Memasang pemantauan tiap 5 menit sebagai timer systemd milik pengguna (tanpa sudo).
#
#   scripts/pasang_pantau.sh
#
# Pengaturan (PANTAU_*, ALERT_EMAIL_TO, SMTP_*, TELEGRAM_*) dibaca pemantau dari .env setiap kali berjalan, jadi tidak perlu
# memasang ulang setelah mengubahnya. Agar tetap berjalan saat tidak ada yang masuk ke server:  loginctl enable-linger "$USER"
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
UNIT_DIR=$HOME/.config/systemd/user
NAME=eco-radiology-pantau
mkdir -p "$UNIT_DIR"
command -v python3 >/dev/null || { echo "python3 tidak ditemukan" >&2; exit 2; }
command -v docker >/dev/null || { echo "docker tidak ditemukan" >&2; exit 2; }

# Layanan systemd tidak mewarisi PATH dari shell; sebutkan letak docker dan python3 secara eksplisit
UNIT_PATH="$(dirname "$(command -v docker)"):$(dirname "$(command -v python3)"):/usr/local/bin:/usr/bin:/bin"
sed -e "s#@ROOT@#$ROOT#g" -e "s#@PATH@#$UNIT_PATH#g" "$ROOT/scripts/systemd/$NAME.service" > "$UNIT_DIR/$NAME.service"
cp "$ROOT/scripts/systemd/$NAME.timer" "$UNIT_DIR/$NAME.timer"

systemctl --user daemon-reload
systemctl --user enable --now "$NAME.timer"
systemctl --user list-timers "$NAME.timer" --no-pager
echo "Periksa sekarang   : python3 $ROOT/scripts/pantau.py --status"
echo "Uji notifikasi     : python3 $ROOT/scripts/pantau.py --uji"
echo "Lihat catatan      : journalctl --user -u $NAME.service -n 50"
