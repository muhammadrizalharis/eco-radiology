# Bagian bersama scripts/cadangan.sh dan scripts/pulihkan.sh (di-source, bukan dijalankan).
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
REMOTE=${CADANGAN_REMOTE:-eco-cadangan}
STATE=${CADANGAN_STATE_DIR:-$HOME/.local/state/eco-radiology}
# Perintah untuk menjalankan alat PostgreSQL di dalam kontainer basis data
DB_EXEC=${CADANGAN_DB_EXEC:-docker compose exec -T db}
mkdir -p "$STATE"
cd "$ROOT"

log() { echo "[$(date '+%F %T')] $*"; }
# Kegagalan tidak boleh diam-diam: baris yang gagal selalu dicatat
trap 'log "GAGAL di baris $LINENO (kode $?)"' ERR

env_value() { { grep -E "^$1=" "$ROOT/.env" || true; } | tail -n 1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"; }

# Kredensial penyimpanan dibaca dari .env dan diteruskan ke rclone lewat variabel lingkungan (tidak tampil di daftar proses)
BUCKET=${CADANGAN_S3_BUCKET:-$(env_value S3_BUCKET)}
BUCKET=${BUCKET:-eco-radiology}
export RCLONE_CONFIG_ECOSUMBER_TYPE=s3 RCLONE_CONFIG_ECOSUMBER_PROVIDER=Minio
export RCLONE_CONFIG_ECOSUMBER_ENDPOINT=${CADANGAN_S3_ENDPOINT:-http://127.0.0.1:59096}
export RCLONE_CONFIG_ECOSUMBER_ACCESS_KEY_ID=${CADANGAN_S3_ACCESS_KEY:-$(env_value S3_ACCESS_KEY)}
export RCLONE_CONFIG_ECOSUMBER_SECRET_ACCESS_KEY=${CADANGAN_S3_SECRET_KEY:-$(env_value S3_SECRET_KEY)}
if [ -z "$RCLONE_CONFIG_ECOSUMBER_ACCESS_KEY_ID" ] || [ -z "$RCLONE_CONFIG_ECOSUMBER_SECRET_ACCESS_KEY" ]; then
  log "S3_ACCESS_KEY / S3_SECRET_KEY tidak ditemukan di $ROOT/.env"
  exit 2
fi
if ! rclone listremotes | grep -qx "$REMOTE:"; then
  log "Tujuan cadangan '$REMOTE' belum disiapkan di rclone. Ikuti docs/CADANGAN.md."
  exit 3
fi
