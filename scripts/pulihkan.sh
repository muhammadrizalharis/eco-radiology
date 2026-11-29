#!/usr/bin/env bash
# Memulihkan cadangan ECO-RADIOLOGY yang dibuat scripts/cadangan.sh.
#
#   scripts/pulihkan.sh --uji               Uji pulih. Dump terbaru dipulihkan ke basis data sementara (kontainer sekali pakai),
#                                           jumlah barisnya dibandingkan dengan data berjalan, dan objek di tujuan dicocokkan.
#                                           Tidak mengubah apa pun di server.
#   scripts/pulihkan.sh --terapkan [NAMA]   MENIMPA basis data dan objek di server dengan isi cadangan.
#                                           NAMA = nama berkas dump (lihat scripts/cadangan.sh --daftar); bawaan: yang terbaru.
set -euo pipefail
source "$(dirname "$0")/_cadangan_umum.sh"

MODE=${1:-}
[ "$MODE" = "--uji" ] || [ "$MODE" = "--terapkan" ] || { sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 64; }
NAME=${2:-$(rclone lsf "$REMOTE:db" --include "eco-*.dump" | sort | tail -n 1)}
[ -n "$NAME" ] || { log "Tidak ada cadangan basis data di $REMOTE:db"; exit 1; }

TMP=$(mktemp -d "$STATE/pulih.XXXXXX")
SCRATCH=""
cleanup() { [ -z "$SCRATCH" ] || docker rm -f "$SCRATCH" > /dev/null 2>&1 || true; rm -rf "$TMP"; }
trap cleanup EXIT

log "mengambil $NAME dari $REMOTE"
rclone copyto "$REMOTE:db/$NAME" "$TMP/$NAME"
counts() { "$@" psql -U eco -d eco -At -c "SELECT table_name || ' ' || (xpath('/row/c/text()', query_to_xml('SELECT count(*) AS c FROM ' || quote_ident(table_name), false, true, '')))[1]::text FROM information_schema.tables WHERE table_schema = 'public' ORDER BY 1"; }

if [ "$MODE" = "--uji" ]; then
  SCRATCH="eco-uji-pulih-$$"
  umask 077
  printf 'POSTGRES_USER=eco\nPOSTGRES_DB=eco\nPOSTGRES_PASSWORD=%s\n' "$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')" > "$TMP/env"
  docker run -d --name "$SCRATCH" --env-file "$TMP/env" "${CADANGAN_DB_IMAGE:-postgres:16-alpine}" > /dev/null
  for _ in $(seq 1 60); do docker exec "$SCRATCH" pg_isready -q -h 127.0.0.1 -U eco -d eco && break; sleep 1; done
  docker exec -i "$SCRATCH" pg_restore -U eco -d eco --no-owner --exit-on-error < "$TMP/$NAME"
  counts docker exec "$SCRATCH" > "$TMP/pulih.txt"
  counts $DB_EXEC > "$TMP/berjalan.txt"
  log "jumlah baris per tabel (cadangan | berjalan sekarang):"
  join -a 1 -a 2 -e "-" -o 0,1.2,2.2 "$TMP/pulih.txt" "$TMP/berjalan.txt" | awk '{printf "    %-24s %8s | %8s%s\n", $1, $2, $3, ($2 == $3 ? "" : "   (berbeda)")}'
  [ -s "$TMP/pulih.txt" ] || { log "GAGAL: basis data hasil pulih kosong"; exit 1; }
  log "mencocokkan objek di server dengan cadangan"
  if rclone cryptcheck "ecosumber:$BUCKET" "$REMOTE:objek" --one-way 2> "$TMP/cek.txt"; then
    log "objek: semua objek di server ada di cadangan dan isinya sama"
  else
    tail -n 4 "$TMP/cek.txt"
    log "objek: ada yang berbeda atau belum tercadang (wajar bila ada unggahan setelah cadangan terakhir)"
  fi
  log "UJI PULIH SELESAI: $NAME terbaca dan dapat dipulihkan"
  exit 0
fi

echo "PERINGATAN: basis data dan seluruh citra di server ini akan DITIMPA dengan isi cadangan $NAME."
if [ "${PULIHKAN_YA:-}" != "1" ]; then
  read -r -p "Ketik PULIHKAN untuk melanjutkan: " answer
  [ "$answer" = "PULIHKAN" ] || { echo "Dibatalkan."; exit 1; }
fi
SERVICES=${CADANGAN_APP_SERVICES-app worker}
[ -z "$SERVICES" ] || docker compose stop $SERVICES
log "memulihkan basis data"
$DB_EXEC pg_restore -U eco -d eco --clean --if-exists --no-owner --exit-on-error < "$TMP/$NAME"
log "memulihkan objek penyimpanan citra"
rclone sync "$REMOTE:objek" "ecosumber:$BUCKET" --transfers 4 --stats-one-line --stats 0
[ -z "$SERVICES" ] || docker compose start $SERVICES
log "PEMULIHAN SELESAI dari $NAME"
