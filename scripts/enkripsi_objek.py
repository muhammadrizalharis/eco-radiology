"""Enkripsi objek lama (polos) di penyimpanan ECO-RADIOLOGY dengan kunci STORAGE_ENCRYPTION_KEY / STORAGE_ENCRYPTION_KEY_FILE.

Aman diulang dan dilanjutkan: objek yang sudah terenkripsi dilewati. Setiap objek diunduh, dienkripsi ke berkas sementara,
didekripsi kembali dan dibandingkan (SHA-256) dengan aslinya, lalu baru menimpa objek asli dengan syarat objek itu belum berubah
sejak dibaca (ETag sama). Bekerja untuk penyimpanan S3/MinIO maupun folder lokal (mengikuti STORAGE_BACKEND).

Di server (kontainer memakai .env dan berkas kunci yang sama dengan aplikasi):
    docker compose stop worker
    docker compose run --rm --no-deps worker python scripts/enkripsi_objek.py --uji-kering
    docker compose run --rm --no-deps worker python scripts/enkripsi_objek.py
    docker compose up -d worker
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.enkripsi import HEADER_LEN, MAGIC, Cipher, StorageCryptoError, is_encrypted  # noqa: E402
from app.kunci import load_cipher  # noqa: E402
from app.storage import INTERNAL_PREFIX, check_encryption_state, get_raw_storage  # noqa: E402

log = logging.getLogger("enkripsi_objek")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _download(raw, key: str, target: Path) -> None:
    with target.open("wb") as out:
        for piece in raw.stream(key):
            out.write(piece)


def encrypt_object(raw, cipher: Cipher, key: str, workdir: Path) -> str:
    """Hasil: 'sudah', 'dienkripsi', 'berubah' (objek berubah/terhapus saat diproses, dilewati), atau galat."""
    head = raw.read_head(key, HEADER_LEN)
    if is_encrypted(head):
        if len(head) >= len(MAGIC) + 9 and head[len(MAGIC) + 1:len(MAGIC) + 9] != cipher.key_id:
            raise StorageCryptoError(f"{key} terenkripsi dengan kunci lain (id {head[len(MAGIC) + 1:len(MAGIC) + 9].hex()}).")
        return "sudah"
    info = raw.head(key)
    if info is None:
        return "berubah"
    plain, sealed = workdir / "polos", workdir / "sandi"
    try:
        _download(raw, key, plain)
        original = _sha256_file(plain)
        with plain.open("rb") as source, sealed.open("wb") as out:
            for piece in cipher.encrypt_iter(source.read):
                out.write(piece)
        check = hashlib.sha256()
        with sealed.open("rb") as handle:
            for piece in cipher.decrypt_iter(iter(lambda: handle.read(1 << 20), b"")):
                check.update(piece)
        if check.hexdigest() != original:
            raise StorageCryptoError(f"{key}: hasil dekripsi tidak sama dengan aslinya; objek tidak ditimpa.")
        content_type = info.get("content_type") or "application/octet-stream"
        with sealed.open("rb") as handle:
            if not raw.put_file_if_unchanged(key, handle, content_type, info["etag"]):
                return "berubah"
        if not is_encrypted(raw.read_head(key, len(MAGIC))):
            raise StorageCryptoError(f"{key}: setelah ditimpa objek tidak terbaca sebagai objek terenkripsi.")
        return "dienkripsi"
    finally:
        plain.unlink(missing_ok=True)
        sealed.unlink(missing_ok=True)


def run(raw, cipher: Cipher | None, *, dry_run: bool, prefix: str = "", limit: int | None = None,
        workdir: Path | None = None) -> dict[str, int]:
    counts = {"diperiksa": 0, "sudah": 0, "dienkripsi": 0, "akan_dienkripsi": 0, "berubah": 0, "galat": 0, "byte": 0}
    if cipher is None:
        raise StorageCryptoError("Kunci enkripsi penyimpanan belum diatur (STORAGE_ENCRYPTION_KEY_FILE / STORAGE_ENCRYPTION_KEY).")
    if not dry_run:
        log.info(check_encryption_state(raw, cipher))   # penanda ditulis lebih dulu agar aplikasi tanpa kunci menolak berjalan
    with tempfile.TemporaryDirectory(prefix="eco_enkripsi_", dir=workdir) as temp:
        for key in raw.iter_keys(prefix):
            if key.startswith(INTERNAL_PREFIX):
                continue
            if limit is not None and counts["dienkripsi"] + counts["akan_dienkripsi"] >= limit:
                break
            counts["diperiksa"] += 1
            try:
                if dry_run:
                    if is_encrypted(raw.read_head(key, len(MAGIC))):
                        counts["sudah"] += 1
                    else:
                        counts["akan_dienkripsi"] += 1
                        counts["byte"] += (raw.head(key) or {}).get("size", 0)
                    continue
                result = encrypt_object(raw, cipher, key, Path(temp))
                counts[result] += 1
                if result == "berubah":
                    log.warning("%s berubah/terhapus saat diproses; dilewati (jalankan ulang skrip)", key)
            except Exception as exc:
                counts["galat"] += 1
                log.error("%s: %s", key, exc)
            if counts["diperiksa"] % 500 == 0:
                log.info("kemajuan: %s", counts)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enkripsi objek lama di penyimpanan ECO-RADIOLOGY (aman diulang).")
    parser.add_argument("--uji-kering", "--dry-run", dest="dry_run", action="store_true",
                        help="hanya hitung objek yang akan dienkripsi; tidak ada yang ditulis")
    parser.add_argument("--awalan", default="", help="hanya objek dengan awalan kunci ini (mis. studies/)")
    parser.add_argument("--batas", type=int, default=None, help="berhenti setelah sekian objek (untuk uji bertahap)")
    parser.add_argument("--folder-kerja", type=Path, default=None, help="folder berkas sementara (bawaan: folder sementara sistem)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    started = time.monotonic()
    try:
        counts = run(get_raw_storage(), load_cipher(), dry_run=args.dry_run, prefix=args.awalan, limit=args.batas,
                     workdir=args.folder_kerja)
    except StorageCryptoError as exc:
        log.error("%s", exc)
        return 2
    mode = "UJI KERING (tidak ada yang ditulis)" if args.dry_run else "selesai"
    log.info("%s dalam %.0f detik: %s", mode, time.monotonic() - started, counts)
    return 1 if counts["galat"] or counts["berubah"] else 0


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
