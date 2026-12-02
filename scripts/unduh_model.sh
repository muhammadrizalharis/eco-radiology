#!/usr/bin/env bash
# Mengunduh bobot model spesialis dari GitHub Release ke models/specialist/ lalu memverifikasi SHA-256.
#
#   ./scripts/unduh_model.sh [folder_tujuan]
#   MODEL_TAG=lesi-v1 ./scripts/unduh_model.sh models/lesi     # detektor lesi YOLO (ONNX)
#
# Dengan GitHub CLI yang sudah login (`gh auth login`), unduhan memakai `gh`. Tanpa itu, berkas diambil dengan curl dari
# alamat rilis publik. Variabel: MODEL_TAG (bawaan model-v1), MODEL_REPO (bawaan repo asal folder ini),
# MODEL_BASE_URL (alamat dasar unduhan curl, bila rilis disalin ke tempat lain).
set -euo pipefail
TAG=${MODEL_TAG:-model-v1}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
DEST=${1:-$ROOT/models/specialist}
REPO=${MODEL_REPO:-$(git -C "$ROOT" remote get-url origin | sed -E 's#^(git@github\.com:|https://([^@/]*@)?github\.com/)##; s#\.git$##')}
mkdir -p "$DEST"
# Unduh ke folder sementara di sebelah tujuan, verifikasi, baru dipindahkan (berkas lama hanya ditimpa bila unduhan utuh).
TMP=$(mktemp -d "$(dirname "$DEST")/.unduh-model.XXXXXX")
trap 'rm -rf "$TMP"' EXIT
if [ -z "${MODEL_BASE_URL:-}" ] && command -v gh > /dev/null && gh auth status > /dev/null 2>&1; then
  gh release download "$TAG" --repo "$REPO" --dir "$TMP"
else
  BASE=${MODEL_BASE_URL:-https://github.com/$REPO/releases/download/$TAG}
  curl -fsSL --retry 3 -o "$TMP/SHA256SUMS" "$BASE/SHA256SUMS"
  # Nama berkas pada SHA256SUMS adalah kolom kedua (tanda * di depan nama menandai mode biner)
  awk '{print $2}' "$TMP/SHA256SUMS" | sed 's/^\*//' | while read -r name; do
    case "$name" in */* | "" | .*) echo "Nama berkas tidak wajar di SHA256SUMS: $name" >&2; exit 1 ;; esac
    echo "mengunduh $name"
    curl -fL --retry 3 -sS -o "$TMP/$name" "$BASE/$name"
  done
fi
(cd "$TMP" && sha256sum -c SHA256SUMS)
mv -f "$TMP"/* "$DEST"/
echo "Bobot model $TAG siap di $DEST"
