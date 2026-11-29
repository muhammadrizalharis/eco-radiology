#!/usr/bin/env bash
# Cadangan ECO-RADIOLOGY ke penyimpanan luar (mis. Google Drive) lewat rclone, dalam bentuk terenkripsi.
#
# Yang dicadangkan:
#   1. basis data PostgreSQL (pg_dump format custom)        → <tujuan>/db/eco-TANGGAL-JAM.dump
#   2. seluruh objek penyimpanan citra (bucket S3/MinIO)     → <tujuan>/objek
#      (objek yang berubah atau terhapus dipindah ke <tujuan>/objek-lama/TANGGAL-JAM)
#   3. folder tambahan bila CADANGAN_FOLDER_TAMBAHAN diisi   → <tujuan>/tambahan (mis. kunci tanda tangan aplikasi Android)
#
# Tujuan = remote rclone bernama CADANGAN_REMOTE (bawaan "eco-cadangan"), yaitu remote bertipe crypt di atas
# remote Google Drive. Cara menyiapkannya ada di docs/CADANGAN.md.
#
# Pemakaian:
#   scripts/cadangan.sh            menjalankan cadangan
#   scripts/cadangan.sh --daftar   menampilkan cadangan basis data yang ada di tujuan
#   scripts/cadangan.sh --periksa  membandingkan objek di server dengan yang ada di tujuan
set -euo pipefail
source "$(dirname "$0")/_cadangan_umum.sh"

KEEP_DB_DAYS=${CADANGAN_SIMPAN_DB_HARI:-30}
KEEP_OLD_DAYS=${CADANGAN_SIMPAN_OBJEK_LAMA_HARI:-90}

case "${1:-}" in
  --daftar)  rclone lsl "$REMOTE:db" | sort -k2,3; exit 0 ;;
  --periksa) rclone cryptcheck "ecosumber:$BUCKET" "$REMOTE:objek" --one-way; exit $? ;;
  "") ;;
  *) echo "Pilihan tidak dikenal: $1" >&2; exit 64 ;;
esac

# Satu cadangan pada satu waktu
exec 9> "$STATE/cadangan.lock"
flock -n 9 || { log "Cadangan lain masih berjalan."; exit 0; }

STAMP=$(date '+%Y%m%d-%H%M%S')
TMP=$(mktemp -d "$STATE/cadangan.XXXXXX")
trap 'rm -rf "$TMP"' EXIT

log "mulai cadangan ke $REMOTE"
DUMP="$TMP/eco-$STAMP.dump"
$DB_EXEC pg_dump -U eco -d eco -Fc > "$DUMP"
# Dump harus bisa dibaca kembali sebelum dianggap sah
TABLES=$($DB_EXEC pg_restore --list < "$DUMP" | grep -c "TABLE DATA" || true)
[ "$TABLES" -gt 0 ] || { log "GAGAL: dump basis data tidak terbaca"; exit 1; }
log "basis data: $(du -h "$DUMP" | cut -f1), $TABLES tabel"
rclone copyto "$DUMP" "$REMOTE:db/eco-$STAMP.dump"

log "objek penyimpanan citra (bucket $BUCKET)"
rclone sync "ecosumber:$BUCKET" "$REMOTE:objek" --backup-dir "$REMOTE:objek-lama/$STAMP" --transfers 4 --stats-one-line --stats 0
OBJECTS=$(rclone size "ecosumber:$BUCKET" --json | sed -E 's/.*"count":([0-9]+).*"bytes":([0-9]+).*/\1 objek, \2 byte/')
log "objek: $OBJECTS"

if [ -n "${CADANGAN_FOLDER_TAMBAHAN:-}" ] && [ -d "$CADANGAN_FOLDER_TAMBAHAN" ]; then
  rclone sync "$CADANGAN_FOLDER_TAMBAHAN" "$REMOTE:tambahan"
  log "folder tambahan disalin"
fi

rclone delete "$REMOTE:db" --min-age "${KEEP_DB_DAYS}d"
rclone delete "$REMOTE:objek-lama" --min-age "${KEEP_OLD_DAYS}d" 2>/dev/null || true
rclone rmdirs "$REMOTE:objek-lama" --leave-root 2>/dev/null || true

printf '%s | basis data %s tabel | %s\n' "$(date '+%F %T')" "$TABLES" "$OBJECTS" > "$STATE/cadangan-terakhir.txt"
# Catat di audit log agar Super Admin melihat kapan cadangan terakhir berhasil
echo "INSERT INTO audit_logs (id, created_at, action, detail, ip) VALUES (gen_random_uuid(), now(), 'cadangan', :'detail', '');" \
  | $DB_EXEC psql -U eco -d eco -q -v ON_ERROR_STOP=1 -v detail="Cadangan ke $REMOTE berhasil: basis data $TABLES tabel; $OBJECTS" \
  || log "peringatan: catatan audit tidak tertulis"
log "SELESAI"
