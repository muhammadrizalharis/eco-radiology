"""Kunci enkripsi penyimpanan objek.

    python -m app.kunci buat [BERKAS]   membuat kunci acak baru (izin 0600) dan hanya mencetak letak berkasnya
    python -m app.kunci periksa         memeriksa kunci yang terpasang dan penanda enkripsi di penyimpanan

Kunci dibaca dari STORAGE_ENCRYPTION_KEY (base64 32 byte) atau dari berkas STORAGE_ENCRYPTION_KEY_FILE.
Berkas buatan `buat` berbentuk satu baris `STORAGE_ENCRYPTION_KEY=...`, sehingga dapat dipakai langsung sebagai env_file
Docker Compose (lihat docker-compose.yml) maupun sebagai STORAGE_ENCRYPTION_KEY_FILE.
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

from .enkripsi import Cipher, StorageCryptoError, parse_key

DEFAULT_FILE = Path.home() / ".config" / "eco-radiology" / "kunci-penyimpanan.env"


def load_master_key() -> bytes | None:
    """None bila enkripsi tidak diatur. Galat bila diatur tetapi tidak dapat dipakai (tidak pernah diam-diam dilewati)."""
    inline = os.environ.get("STORAGE_ENCRYPTION_KEY", "").strip()
    path = os.environ.get("STORAGE_ENCRYPTION_KEY_FILE", "").strip()
    if inline and path:
        raise StorageCryptoError("Isi salah satu saja: STORAGE_ENCRYPTION_KEY atau STORAGE_ENCRYPTION_KEY_FILE.")
    if inline:
        return parse_key(inline)
    if path:
        try:
            text = Path(path).read_text()
        except OSError as exc:
            raise StorageCryptoError(f"Berkas kunci enkripsi penyimpanan (STORAGE_ENCRYPTION_KEY_FILE) tidak dapat dibaca: "
                                     f"{exc.strerror or exc}") from exc
        return parse_key(text)
    return None


def load_cipher() -> Cipher | None:
    key = load_master_key()
    return Cipher(key) if key else None


def create_key_file(path: Path) -> Path:
    path = path.expanduser().resolve()
    if path.exists():
        raise FileExistsError(f"{path} sudah ada; kunci lama tidak ditimpa.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    value = base64.b64encode(os.urandom(32)).decode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("# Kunci enkripsi penyimpanan ECO-RADIOLOGY. Tanpa kunci ini citra terenkripsi tidak dapat dibuka.\n")
        handle.write(f"STORAGE_ENCRYPTION_KEY={value}\n")
    os.chmod(path, 0o600)
    return path


def main(argv: list[str]) -> int:
    command = argv[0] if argv else ""
    if command == "buat":
        try:
            path = create_key_file(Path(argv[1]) if len(argv) > 1 else DEFAULT_FILE)
        except FileExistsError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(path)
        return 0
    if command == "periksa":
        from .storage import check_encryption_state, get_raw_storage

        try:
            cipher = load_cipher()
            state = check_encryption_state(get_raw_storage(), cipher)
        except StorageCryptoError as exc:
            print(f"GAGAL: {exc}", file=sys.stderr)
            return 1
        print(state)
        return 0
    print(__doc__.strip())
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
