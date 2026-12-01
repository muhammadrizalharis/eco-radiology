"""Penyimpanan objek: S3/MinIO (cloud) atau folder lokal (untuk uji), dengan enkripsi saat diam yang transparan.

`get_storage()` mengembalikan pembungkus yang mengenkripsi setiap objek baru (AES-256-GCM, lihat app/enkripsi.py) bila kunci
STORAGE_ENCRYPTION_KEY / STORAGE_ENCRYPTION_KEY_FILE diatur, dan membaca objek terenkripsi maupun objek lama yang masih
polos. Penanda `_eco/enkripsi.json` di penyimpanan mencatat id kunci yang dipakai; aplikasi dan worker menolak berjalan bila
penanda ada tetapi kunci tidak terpasang atau berbeda (lihat `verify_storage_encryption`).
"""
from __future__ import annotations

import itertools
import json
import logging
import os
import shutil
import uuid
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Protocol

from .config import get_settings
from .enkripsi import HEADER_LEN, MAGIC, Cipher, StorageCryptoError, is_encrypted

log = logging.getLogger("eco.storage")
MARKER_KEY = "_eco/enkripsi.json"
INTERNAL_PREFIX = "_eco/"


class Storage(Protocol):
    def put_file(self, key: str, fileobj: BinaryIO, content_type: str) -> None: ...
    def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    def get_bytes(self, key: str) -> bytes: ...
    def stream(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]: ...
    def download_to(self, key: str, path: Path) -> None: ...
    def delete_prefix(self, prefix: str) -> None: ...
    def healthy(self) -> bool: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("Kunci objek tidak valid")
        return path

    def _write_atomic(self, path: Path, fileobj: BinaryIO, expected_etag: str | None = None) -> bool:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.sementara")
        try:
            with temp.open("wb") as out:
                shutil.copyfileobj(fileobj, out)
            if expected_etag is not None:
                info = self.head(str(path.relative_to(self.root.resolve())))
                if info is None or info["etag"] != expected_etag:
                    return False
            os.replace(temp, path)
            return True
        finally:
            temp.unlink(missing_ok=True)

    def put_file(self, key, fileobj, content_type):
        self._write_atomic(self._path(key), fileobj)

    def put_bytes(self, key, data, content_type):
        import io

        self._write_atomic(self._path(key), io.BytesIO(data))

    def get_bytes(self, key):
        return self._path(key).read_bytes()

    def stream(self, key, chunk_size=1 << 20):
        with self._path(key).open("rb") as handle:
            while chunk := handle.read(chunk_size):
                yield chunk

    def download_to(self, key, path):
        shutil.copyfile(self._path(key), path)

    def delete_prefix(self, prefix):
        target = self._path(prefix.rstrip("/"))
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()

    def healthy(self):
        return self.root.exists()

    # ---- operasi mentah untuk enkripsi & migrasi ----
    def exists(self, key):
        return self._path(key).is_file()

    def iter_keys(self, prefix=""):
        root = self.root.resolve()
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.name.endswith(".sementara"):
                key = path.relative_to(root).as_posix()
                if key.startswith(prefix):
                    yield key

    def head(self, key):
        path = self._path(key)
        if not path.is_file():
            return None
        stat = path.stat()
        return {"size": stat.st_size, "etag": f"{stat.st_mtime_ns}-{stat.st_size}", "content_type": None}

    def read_head(self, key, size):
        with self._path(key).open("rb") as handle:
            return handle.read(size)

    def put_file_if_unchanged(self, key, fileobj, content_type, etag):
        """Timpa objek hanya bila belum berubah sejak `head()` (etag sama). False bila berubah/terhapus."""
        return self._write_atomic(self._path(key), fileobj, expected_etag=etag)


class S3Storage:
    def __init__(self):
        import boto3
        from botocore.config import Config

        settings = get_settings()
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3", endpoint_url=settings.s3_endpoint, aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key, region_name=settings.s3_region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          retries={"max_attempts": 5, "mode": "standard"}),
        )

    def ensure_bucket(self) -> None:
        from botocore.exceptions import ClientError

        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError:
            self.client.create_bucket(Bucket=self.bucket)

    def put_file(self, key, fileobj, content_type):
        self.client.upload_fileobj(fileobj, self.bucket, key, ExtraArgs={"ContentType": content_type})

    def put_bytes(self, key, data, content_type):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get_bytes(self, key):
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def stream(self, key, chunk_size=1 << 20):
        body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
        try:
            yield from body.iter_chunks(chunk_size)
        finally:
            body.close()

    def download_to(self, key, path):
        self.client.download_file(self.bucket, key, str(path))

    def delete_prefix(self, prefix):
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            objects = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            if objects:
                self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": objects})

    def healthy(self):
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return True
        except Exception:
            return False

    # ---- operasi mentah untuk enkripsi & migrasi ----
    def exists(self, key):
        return self.head(key) is not None

    def iter_keys(self, prefix=""):
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                yield item["Key"]

    def head(self, key):
        from botocore.exceptions import ClientError

        try:
            info = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise
        return {"size": info["ContentLength"], "etag": info["ETag"], "content_type": info.get("ContentType")}

    def read_head(self, key, size):
        body = self.client.get_object(Bucket=self.bucket, Key=key, Range=f"bytes=0-{size - 1}")["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def put_file_if_unchanged(self, key, fileobj, content_type, etag):
        """PUT bersyarat If-Match; bila server tidak mendukungnya, periksa ETag tepat sebelum menimpa."""
        from botocore.exceptions import ClientError

        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=fileobj, ContentType=content_type, IfMatch=etag)
            return True
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"PreconditionFailed", "412", "NoSuchKey", "404", "ConditionalRequestConflict"}:
                return False
            if code not in {"NotImplemented", "501"}:
                raise
        info = self.head(key)
        if info is None or info["etag"] != etag:
            return False
        fileobj.seek(0)
        self.client.put_object(Bucket=self.bucket, Key=key, Body=fileobj, ContentType=content_type)
        return True


class EncryptedStorage:
    """Pembungkus transparan: menulis terenkripsi bila ada kunci, membaca objek terenkripsi maupun polos."""

    def __init__(self, raw, cipher: Cipher | None):
        self.raw = raw
        self.cipher = cipher

    def _need_cipher(self, key: str) -> Cipher:
        if self.cipher is None:
            message = (f"Objek {key} terenkripsi tetapi kunci enkripsi penyimpanan tidak terpasang "
                       "(STORAGE_ENCRYPTION_KEY / STORAGE_ENCRYPTION_KEY_FILE).")
            log.critical(message)
            raise StorageCryptoError(message)
        return self.cipher

    def _decrypt(self, key: str, pieces):
        try:
            yield from self._need_cipher(key).decrypt_iter(pieces)
        except StorageCryptoError as exc:
            log.critical("Objek %s tidak dapat didekripsi: %s", key, exc)
            raise

    def put_file(self, key, fileobj, content_type):
        if self.cipher is None:
            return self.raw.put_file(key, fileobj, content_type)
        return self.raw.put_file(key, self.cipher.encrypting_reader(fileobj), content_type)

    def put_bytes(self, key, data, content_type):
        if self.cipher is not None:
            data = self.cipher.encrypt_bytes(data)
        return self.raw.put_bytes(key, data, content_type)

    def get_bytes(self, key):
        data = self.raw.get_bytes(key)
        if is_encrypted(data):
            return b"".join(self._decrypt(key, [data]))
        return data

    def stream(self, key, chunk_size=1 << 20):
        pieces = iter(self.raw.stream(key, chunk_size))
        first = bytearray()
        for piece in pieces:
            first.extend(piece)
            if len(first) >= len(MAGIC):
                break
        chained = itertools.chain([bytes(first)], pieces)
        if is_encrypted(bytes(first)):
            yield from self._decrypt(key, chained)
        else:
            yield from (piece for piece in chained if piece)

    def download_to(self, key, path):
        path = Path(path)
        with path.open("wb") as out:
            for piece in self.stream(key):
                out.write(piece)

    def delete_prefix(self, prefix):
        if not prefix.strip("/") or INTERNAL_PREFIX.startswith(prefix):
            raise ValueError("Awalan hapus terlalu luas")
        return self.raw.delete_prefix(prefix)

    def healthy(self):
        return self.raw.healthy()

    @property
    def encrypted(self) -> bool:
        return self.cipher is not None


@lru_cache
def get_raw_storage():
    settings = get_settings()
    if settings.storage_backend == "s3":
        storage = S3Storage()
        storage.ensure_bucket()
        return storage
    return LocalStorage(settings.local_storage_dir)


@lru_cache
def get_storage() -> Storage:
    from .kunci import load_cipher

    cipher = load_cipher()
    if cipher is not None:
        log.info("Enkripsi penyimpanan objek aktif (id kunci %s).", cipher.key_id.hex())
    return EncryptedStorage(get_raw_storage(), cipher)


def read_marker(raw) -> dict | None:
    try:
        if not raw.exists(MARKER_KEY):
            return None
        return json.loads(raw.get_bytes(MARKER_KEY))
    except (ValueError, TypeError) as exc:
        raise StorageCryptoError(f"Penanda {MARKER_KEY} rusak: {exc}") from exc


def check_encryption_state(raw, cipher: Cipher | None) -> str:
    """Cocokkan kunci terpasang dengan penanda di penyimpanan; tulis penanda saat kunci pertama kali dipakai.

    Galat (StorageCryptoError) bila penyimpanan memuat objek terenkripsi tetapi kunci tidak ada atau berbeda.
    """
    marker = read_marker(raw)
    if cipher is None:
        if marker:
            raise StorageCryptoError(
                f"Penyimpanan memuat objek terenkripsi (id kunci {marker.get('id_kunci')}) tetapi kunci enkripsi "
                "penyimpanan tidak terpasang. Atur STORAGE_ENCRYPTION_KEY_FILE/STORAGE_ENCRYPTION_KEY (lihat "
                "docs/CADANGAN.md); aplikasi tidak dijalankan agar citra tidak terbaca setengah.")
        return "enkripsi tidak aktif (objek disimpan polos)"
    kid = cipher.key_id.hex()
    if marker:
        if marker.get("id_kunci") != kid:
            raise StorageCryptoError(
                f"Kunci enkripsi penyimpanan yang terpasang (id {kid}) berbeda dengan kunci yang dipakai objek di "
                f"penyimpanan (id {marker.get('id_kunci')}). Pasang kunci yang benar.")
        return f"enkripsi aktif (id kunci {kid})"
    raw.put_bytes(MARKER_KEY, json.dumps({"versi": 1, "id_kunci": kid}).encode(), "application/json")
    return f"enkripsi aktif (id kunci {kid}); penanda baru ditulis"


def verify_storage_encryption() -> None:
    """Dipanggil saat aplikasi/worker mulai. Konfigurasi kunci yang salah → berhenti; penyimpanan tak terjangkau → peringatan."""
    from .kunci import load_cipher

    cipher = load_cipher()
    try:
        state = check_encryption_state(get_raw_storage(), cipher)
    except StorageCryptoError:
        log.critical("Konfigurasi enkripsi penyimpanan tidak cocok dengan isi penyimpanan; berhenti.")
        raise
    except Exception as exc:  # penyimpanan sedang tidak terjangkau: jangan mematikan aplikasi, tetapi catat jelas
        get_raw_storage.cache_clear()
        log.warning("Status enkripsi penyimpanan belum dapat diperiksa (%s); diperiksa lagi saat objek dibaca.", exc)
        return
    log.info("Penyimpanan objek: %s.", state)


__all__ = ["EncryptedStorage", "LocalStorage", "S3Storage", "Storage", "StorageCryptoError", "HEADER_LEN",
           "check_encryption_state", "get_raw_storage", "get_storage", "verify_storage_encryption"]
