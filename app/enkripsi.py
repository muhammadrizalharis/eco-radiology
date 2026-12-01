"""Enkripsi amplop untuk objek penyimpanan (AES-256-GCM, dibaca dan ditulis bertahap).

Setiap objek mendapat kunci data acak 32 byte. Kunci data dibungkus (dienkripsi) dengan kunci induk dari
STORAGE_ENCRYPTION_KEY / STORAGE_ENCRYPTION_KEY_FILE dan disimpan di kepala objek. Isi objek dipotong per 1 MiB; tiap potongan
dienkripsi AES-GCM dengan nonce = awalan acak + nomor urut + tanda potongan terakhir, dan kepala objek ikut diautentikasi,
sehingga potongan yang ditukar, dibuang, atau dipotong di ujung terdeteksi.

Susunan objek terenkripsi (versi 1):
    MAGIC (11) | versi (1) | id kunci induk (8) | ukuran potongan (4, big-endian) | nonce pembungkus (12)
    | kunci data terbungkus (48) | awalan nonce potongan (7) | potongan…  (tiap potongan = sandi + tag 16 byte)

Objek lama yang belum dienkripsi tidak diawali MAGIC dan tetap dibaca apa adanya.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import os
import struct
from collections.abc import Iterable, Iterator
from typing import BinaryIO

MAGIC = b"\x89ECOENC\r\n\x1a\n"
VERSION = 1
CHUNK = 1 << 20
TAG = 16
_FIXED = struct.Struct(">B8sI12s48s7s")
HEADER_LEN = len(MAGIC) + _FIXED.size


class StorageCryptoError(RuntimeError):
    """Objek terenkripsi tidak dapat dibuka: kunci tidak ada, kunci berbeda, atau isi rusak/diubah."""


def is_encrypted(head: bytes) -> bool:
    return head[:len(MAGIC)] == MAGIC


def key_id(master: bytes) -> bytes:
    """Sidik kunci induk (bukan rahasia): untuk mengenali objek yang dienkripsi dengan kunci lain."""
    return hmac.new(master, b"eco-radiology/penyimpanan/id-kunci", hashlib.sha256).digest()[:8]


def parse_key(text: str) -> bytes:
    """Kunci induk dalam base64 (boleh berbentuk baris `STORAGE_ENCRYPTION_KEY=...`, komentar # diabaikan)."""
    import base64
    import binascii

    value = ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        value = line.split("=", 1)[1].strip().strip("'\"") if line.startswith("STORAGE_ENCRYPTION_KEY=") else line
        break
    try:
        key = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise StorageCryptoError("Kunci enkripsi penyimpanan bukan base64 yang sah.") from exc
    if len(key) != 32:
        raise StorageCryptoError(f"Kunci enkripsi penyimpanan harus 32 byte (AES-256), bukan {len(key)} byte.")
    return key


class Cipher:
    def __init__(self, master: bytes):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if len(master) != 32:
            raise StorageCryptoError("Kunci induk harus 32 byte.")
        self._master = AESGCM(master)
        self.key_id = key_id(master)

    # ---- enkripsi ----
    def _new_header(self, chunk: int = CHUNK) -> tuple[bytes, object, bytes]:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        data_key = os.urandom(32)
        wrap_nonce = os.urandom(12)
        prefix = os.urandom(7)
        aad = MAGIC + bytes([VERSION]) + self.key_id
        wrapped = self._master.encrypt(wrap_nonce, data_key, aad)
        header = MAGIC + _FIXED.pack(VERSION, self.key_id, chunk, wrap_nonce, wrapped, prefix)
        return header, AESGCM(data_key), prefix

    def encrypt_iter(self, read, chunk: int = CHUNK) -> Iterator[bytes]:
        """read(n) → bytes; menghasilkan kepala lalu potongan terenkripsi. Isi tidak pernah ditampung utuh di memori."""
        header, aead, prefix = self._new_header(chunk)
        yield header
        index = 0
        current = _read_full(read, chunk)
        while True:
            following = _read_full(read, chunk) if len(current) == chunk else b""
            last = not following
            yield aead.encrypt(_nonce(prefix, index, last), current, header)
            if last:
                return
            current, index = following, index + 1

    def encrypt_bytes(self, data: bytes) -> bytes:
        return b"".join(self.encrypt_iter(io.BytesIO(data).read))

    def encrypting_reader(self, fileobj: BinaryIO) -> BinaryIO:
        return _IterReader(self.encrypt_iter(fileobj.read))

    # ---- dekripsi ----
    def decrypt_iter(self, pieces: Iterable[bytes]) -> Iterator[bytes]:
        """pieces = potongan mentah objek terenkripsi dengan ukuran sembarang (mis. dari body S3)."""
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        source = iter(pieces)
        buffer = bytearray()

        def fill(size: int) -> bool:
            while len(buffer) < size:
                piece = next(source, None)
                if piece is None:
                    return False
                buffer.extend(piece)
            return True

        if not fill(HEADER_LEN) or not is_encrypted(bytes(buffer[:len(MAGIC)])):
            raise StorageCryptoError("Objek bukan objek terenkripsi ECO-RADIOLOGY atau terpotong.")
        header = bytes(buffer[:HEADER_LEN])
        version, kid, chunk, wrap_nonce, wrapped, prefix = _FIXED.unpack(header[len(MAGIC):])
        if version != VERSION:
            raise StorageCryptoError(f"Versi enkripsi objek {version} tidak dikenal.")
        if kid != self.key_id:
            raise StorageCryptoError(f"Objek dienkripsi dengan kunci lain (id {kid.hex()}), bukan kunci yang terpasang "
                                     f"(id {self.key_id.hex()}).")
        try:
            aead = AESGCM(self._master.decrypt(wrap_nonce, wrapped, MAGIC + bytes([version]) + kid))
        except InvalidTag as exc:
            raise StorageCryptoError("Kunci data objek tidak dapat dibuka: kepala objek rusak atau kunci salah.") from exc
        del buffer[:HEADER_LEN]
        block = chunk + TAG
        index = 0
        while True:
            fill(block + 1)                       # satu byte lebih untuk tahu apakah ini potongan terakhir
            last = len(buffer) <= block
            sealed = bytes(buffer[:block])
            del buffer[:block]
            if len(sealed) < TAG:
                raise StorageCryptoError("Objek terenkripsi terpotong.")
            try:
                yield aead.decrypt(_nonce(prefix, index, last), sealed, header)
            except InvalidTag as exc:
                raise StorageCryptoError(f"Potongan {index} objek gagal diautentikasi: isi rusak, diubah, atau terpotong.") from exc
            if last:
                return
            index += 1

    def decrypt_bytes(self, data: bytes) -> bytes:
        return b"".join(self.decrypt_iter([data]))


def _nonce(prefix: bytes, index: int, last: bool) -> bytes:
    if index >= 1 << 32:
        raise StorageCryptoError("Objek terlalu besar untuk satu kunci data.")
    return prefix + struct.pack(">I", index) + (b"\x01" if last else b"\x00")


def _read_full(read, size: int) -> bytes:
    parts, got = [], 0
    while got < size:
        piece = read(size - got)
        if not piece:
            break
        parts.append(piece)
        got += len(piece)
    return b"".join(parts)


class _IterReader(io.RawIOBase):
    """Objek berkas hanya-baca dari iterator bytes (untuk upload_fileobj boto3)."""

    def __init__(self, iterator: Iterator[bytes]):
        self._iter = iterator
        self._buffer = b""

    def readable(self) -> bool:
        return True

    def readinto(self, target) -> int:
        while not self._buffer:
            piece = next(self._iter, None)
            if piece is None:
                return 0
            self._buffer = piece
        size = min(len(target), len(self._buffer))
        target[:size] = self._buffer[:size]
        self._buffer = self._buffer[size:]
        return size
