#!/usr/bin/env bash
# Mengunduh bobot model spesialis dari GitHub Release ke models/specialist/ lalu memverifikasi SHA-256.
# Prasyarat: GitHub CLI yang sudah login (`gh auth login`) dengan akses ke repo ini.
# Pemakaian: ./scripts/unduh_model.sh [folder_tujuan]   (versi lain: MODEL_TAG=model-v2 ./scripts/unduh_model.sh)
set -euo pipefail
TAG=${MODEL_TAG:-model-v1}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
DEST=${1:-$ROOT/models/specialist}
REPO=${MODEL_REPO:-$(git -C "$ROOT" remote get-url origin | sed -E 's#^(git@github\.com:|https://([^@/]*@)?github\.com/)##; s#\.git$##')}
mkdir -p "$DEST"
gh release download "$TAG" --repo "$REPO" --dir "$DEST" --clobber
(cd "$DEST" && sha256sum -c SHA256SUMS)
echo "Bobot model $TAG siap di $DEST"
