"""AI radiologi umum (semua CT/MRI) memakai MedGemma lewat Ollama. Hasilnya draf, wajib diverifikasi dokter."""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import re
import threading
import time
import zlib
from collections import Counter
from contextlib import contextmanager

import httpx
import numpy as np
from PIL import Image

from ..config import get_settings
from ..labels import REGIONS_EN

log = logging.getLogger(__name__)

SECTION_EN = ("FINDINGS", "IMPRESSION", "RECOMMENDATION")
SECTION_ID = ("TEMUAN", "KESAN", "REKOMENDASI")


COOLDOWN_SECONDS = 600
_failed_at: dict[str, float] = {}   # instance Ollama → waktu terakhir tidak menjawab (dicatat per proses)
_latency: dict[str, float] = {}     # instance → rata-rata bergerak lama jawaban (detik), per proses
PS_TTL_SECONDS = 15
PS_TIMEOUT_SECONDS = 2
_ps_cache: dict[str, tuple[float, frozenset[str] | None]] = {}
SLOW_FACTOR, SLOW_MIN_SECONDS = 2.0, 20.0
SLOT_LOCK_ID = 72130002             # kelas kunci advisory PostgreSQL untuk slot permintaan per instance
SLOT_WAIT_SECONDS = 2.0
PROMPT_VERSION = "2026-05-1"        # naikkan bila prompt/alur draf berubah agar cache lama tidak dipakai
_local_slots: dict[str, threading.BoundedSemaphore] = {}
_local_slots_lock = threading.Lock()


class VLMError(RuntimeError):
    pass


def _loaded_models(url: str) -> frozenset[str] | None:
    """Model yang sedang dimuat di instance (GET /api/ps, di-cache sebentar). None = tidak diketahui."""
    now = time.monotonic()
    cached = _ps_cache.get(url)
    if cached and now - cached[0] < PS_TTL_SECONDS:
        return cached[1]
    try:
        response = httpx.get(f"{url}/api/ps", timeout=PS_TIMEOUT_SECONDS)
        response.raise_for_status()
        names = frozenset(item.get("name", "") for item in response.json().get("models", []))
    except Exception:
        names = None
    _ps_cache[url] = (now, names)
    return names


def _is_warm(url: str, model: str) -> bool:
    names = _loaded_models(url)
    return bool(names) and (model in names or f"{model}:latest" in names)


def _instances(model: str | None = None) -> list[str]:
    """Urutan instance Ollama yang dicoba.

    Instance yang baru saja tidak menjawab dicoba paling akhir sampai masa jedanya habis, agar permintaan berikutnya tidak menunggu
    lagi di instance yang sedang penuh. Di antara instance yang siap, instance yang sudah memuat model didahulukan (memuat model
    dingin ±14 detik), lalu instance yang jauh lebih lambat dari yang tercepat diakhirkan; sisanya mengikuti urutan konfigurasi.
    """
    settings = get_settings()
    now = time.monotonic()
    urls = list(dict.fromkeys((settings.ollama_url, *settings.ollama_fallback_urls)))
    resting = [u for u in urls if u in _failed_at and now - _failed_at[u] < COOLDOWN_SECONDS]
    ready = [u for u in urls if u not in resting]
    if model and len(ready) > 1:
        known = [_latency[u] for u in ready if u in _latency]
        fastest = min(known) if known else 0.0

        def slow(url: str) -> bool:
            value = _latency.get(url)
            return value is not None and value > max(SLOW_MIN_SECONDS, SLOW_FACTOR * fastest)

        ready.sort(key=lambda u: (not _is_warm(u, model), slow(u), urls.index(u)))
    return ready + sorted(resting, key=_failed_at.__getitem__)


def _record_latency(url: str, seconds: float) -> None:
    previous = _latency.get(url)
    _latency[url] = seconds if previous is None else 0.7 * previous + 0.3 * seconds


@contextmanager
def _instance_slot(url: str):
    """Batasi permintaan serentak aplikasi ini ke satu instance (VLM_MAX_PARALLEL_PER_INSTANCE), lintas proses worker.

    PostgreSQL: kunci advisory per slot pada koneksi khusus (lepas otomatis bila proses mati). Basis data lain: semafor per proses.
    Menghasilkan True bila slot didapat, False bila semua slot instance itu sedang dipakai.
    """
    limit = get_settings().vlm_max_parallel_per_instance
    if limit <= 0:
        yield True
        return
    from ..db import engine

    if engine.dialect.name == "postgresql":
        from sqlalchemy import text

        try:
            conn = engine.connect()
        except Exception as exc:
            log.warning("Slot Ollama lintas proses tidak tersedia (%s); memakai batas per proses", exc)
        else:
            held = None
            try:
                for index in range(limit):
                    key = zlib.crc32(f"{url}#{index}".encode()) & 0x7FFFFFFF
                    if conn.execute(text("SELECT pg_try_advisory_lock(CAST(:a AS integer), CAST(:b AS integer))"), {"a": SLOT_LOCK_ID, "b": key}).scalar():
                        held = key
                        break
                conn.commit()
                yield held is not None
            finally:
                if held is not None:
                    try:
                        conn.execute(text("SELECT pg_advisory_unlock(CAST(:a AS integer), CAST(:b AS integer))"), {"a": SLOT_LOCK_ID, "b": held})
                        conn.commit()
                    except Exception:
                        pass
                conn.close()
            return
    with _local_slots_lock:
        semaphore = _local_slots.setdefault(url, threading.BoundedSemaphore(limit))
    acquired = semaphore.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired:
            semaphore.release()


def _encode(image: np.ndarray) -> str:
    pil = Image.fromarray(image).convert("RGB")
    pil.thumbnail((896, 896))
    buffer = io.BytesIO()
    pil.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def clean_output(text: str) -> str:
    text = re.sub(r"<unused94>.*?<unused95>", "", text, flags=re.S)
    if "<unused95>" in text:
        text = text.split("<unused95>", 1)[1]
    text = re.sub(r"<unused\d+>|<start_of_image>|<end_of_image>", "", text)
    text = text.replace("**", "").strip()
    return text


def is_degenerate(text: str) -> bool:
    if len(text.strip()) < 20 or "box_2d" in text:
        return True
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and Counter(lines).most_common(1)[0][1] >= 4:
        return True
    return False


def parse_sections(text: str, headings: tuple[str, str, str]) -> dict[str, str]:
    pattern = r"(?im)^\s*[#*\-\s]*(" + "|".join(headings) + r")\s*:?\s*"
    parts = re.split(pattern, text)
    sections: dict[str, str] = {}
    for index in range(1, len(parts) - 1, 2):
        key = parts[index].upper()
        sections[key] = parts[index + 1].strip()
    return sections


GLOSSARY = (
    "Glossary: unremarkable = dalam batas normal; calculus/stone = batu; nonobstructing = non-obstruktif; "
    "imaging = pencitraan; follow-up = kontrol/evaluasi ulang; hydronephrosis = hidronefrosis; "
    "perinephric stranding = stranding perinefrik; lower pole = pole bawah; lesion = lesi; mass = massa; "
    "enhancement = penyangatan; attenuation = atenuasi; hemorrhage = perdarahan; infarct = infark; nodule = nodul; "
    "effusion = efusi; consolidation = konsolidasi; ground-glass opacity = ground-glass opacity; midline shift = pergeseran garis tengah."
)


def _chat(model: str, messages: list[dict], max_tokens: int = 700, think: bool | None = None) -> str:
    settings = get_settings()
    body = {
        "model": model, "stream": False, "messages": messages,
        "options": {"temperature": 0.1, "num_predict": max_tokens, "repeat_penalty": 1.15, "num_ctx": 8192},
    }
    if think is not None:
        body["think"] = think
    if settings.ollama_keep_alive:
        body["keep_alive"] = settings.ollama_keep_alive
    error: Exception | None = None
    # Bila ada instance cadangan, putaran pertama memakai batas waktu pendek supaya instance yang sedang penuh cepat dilewati.
    # Bila semua instance gagal, putaran kedua memberi tiap instance batas waktu penuh.
    quick = settings.vlm_quick_timeout
    timeouts = [quick, settings.vlm_timeout] if len(_instances()) > 1 and 0 < quick < settings.vlm_timeout else [settings.vlm_timeout]
    started = time.monotonic()
    while True:
        skipped = False   # ada instance yang dilewati karena semua slot permintaan aplikasi ini di sana sedang terpakai
        for timeout in timeouts:
            for url in _instances(model):
                with _instance_slot(url) as acquired:
                    if not acquired:
                        skipped = True
                        continue
                    began = time.monotonic()
                    try:
                        response = httpx.post(f"{url}/api/chat", json=body, timeout=timeout)
                        response.raise_for_status()
                    except httpx.TransportError as exc:   # tidak terhubung, atau tidak menjawab dalam batas waktu
                        _failed_at[url] = time.monotonic()
                        log.warning("Ollama %s tidak menjawab dalam %s detik (%s); mencoba instance berikutnya", url, timeout, exc)
                        error = exc
                    except httpx.HTTPError as exc:        # instance menjawab dengan galat, misalnya model tidak terpasang di sana
                        log.warning("Ollama %s gagal (%s); mencoba instance berikutnya", url, exc)
                        error = exc
                    else:
                        _failed_at.pop(url, None)
                        _record_latency(url, time.monotonic() - began)
                        _ps_cache.pop(url, None)
                        return clean_output(response.json().get("message", {}).get("content", ""))
        if not skipped or time.monotonic() - started > settings.vlm_timeout:
            break
        time.sleep(SLOT_WAIT_SECONDS)   # tunggu slot kosong alih-alih menumpuk permintaan di instance bersama
    if error is None:
        raise VLMError("Semua slot layanan AI umum sedang dipakai; coba lagi nanti.")
    raise VLMError(f"Layanan AI umum tidak dapat dihubungi: {error}") from error


def has_sections(text: str, headings: tuple[str, ...]) -> bool:
    return bool(re.search(r"(?im)^\s*[#*\-\s]*(" + "|".join(headings[:2]) + r")\s*:", text))


def _prompt_en(count: int, modality: str, region: str, contrast: bool, clinical: str) -> str:
    modality_en = "CT" if modality == "CT" else "MRI"
    contrast_en = "with contrast" if contrast else "without contrast"
    return (
        f"These are {count} representative {modality_en} image(s) ({contrast_en}) of the {REGIONS_EN.get(region, 'body')}. "
        f"Clinical information: {clinical.strip() or 'not provided'}.\n"
        "Write a concise preliminary radiology report using exactly this format:\n"
        "FINDINGS: ...\nIMPRESSION: ...\nRECOMMENDATION: ...\n"
        "Describe only what is visible. If image quality or coverage is insufficient, state it."
    )


def _prompt_id(count: int, modality: str, region: str, contrast: bool, clinical: str) -> str:
    from ..labels import REGIONS

    return (
        f"Ini {count} citra {modality} representatif ({'dengan' if contrast else 'tanpa'} kontras) region {REGIONS.get(region, region)}. "
        f"Info klinis: {clinical.strip() or 'tidak ada'}.\n"
        "Tulis laporan radiologi awal yang ringkas dengan format persis:\nTEMUAN: ...\nKESAN: ...\nREKOMENDASI: ...\n"
        "Jelaskan hanya yang terlihat pada citra."
    )


def translate_report(report_en: str) -> tuple[str, str]:
    """Terjemahkan laporan ke Bahasa Indonesia; kembalikan (teks, model). Gagal → ('', '')."""
    prompt = (
        "Translate the following preliminary radiology report into formal Indonesian (Bahasa Indonesia) medical language. "
        "Use exactly the section labels TEMUAN:, KESAN:, and REKOMENDASI:. Output only the translation.\n"
        f"{GLOSSARY}\n\n{report_en}"
    )
    for model in get_settings().translate_models:
        try:
            text = _chat(model, [{"role": "user", "content": prompt}], max_tokens=900, think=False)
        except VLMError:
            continue
        if not is_degenerate(text) and has_sections(text, SECTION_ID):
            return text, model
    return "", ""


def analyze(images: list[np.ndarray], modality: str, region: str, contrast: bool, clinical: str) -> dict:
    settings = get_settings()
    encoded = [_encode(image) for image in images]
    system = {"role": "system", "content": "You are an expert radiologist preparing a preliminary read for a physician. Be factual and concise."}
    report_en = _chat(settings.vlm_model, [system, {"role": "user", "content": _prompt_en(len(images), modality, region, contrast, clinical), "images": encoded}])
    model_used = settings.vlm_model
    if is_degenerate(report_en) or not has_sections(report_en, SECTION_EN):
        model_used = settings.vlm_fallback_model
        system_id = {"role": "system", "content": "Anda adalah dokter spesialis radiologi. Jawab dalam Bahasa Indonesia."}
        report_id = _chat(model_used, [system_id, {"role": "user", "content": _prompt_id(len(images), modality, region, contrast, clinical), "images": encoded}])
        report_en = ""
        if is_degenerate(report_id) or not has_sections(report_id, SECTION_ID):
            raise VLMError("Model AI umum tidak menghasilkan laporan yang valid untuk citra ini.")
    else:
        report_id, translator = translate_report(report_en)
        if translator:
            model_used = f"{model_used} + terjemahan {translator}"
        else:
            report_id = report_en
    found = parse_sections(report_id, SECTION_ID)
    if not found:
        english = parse_sections(report_id, SECTION_EN)
        found = {id_key: english.get(en_key, "") for id_key, en_key in zip(SECTION_ID, SECTION_EN, strict=True)}
    impression = found.get("KESAN") or report_id.split("\n")[0]
    return {
        "summary": report_id,
        "summary_en": report_en,
        "model": model_used,
        "sections": {"temuan": found.get("TEMUAN", ""), "kesan": found.get("KESAN", ""), "rekomendasi": found.get("REKOMENDASI", "")},
        "label": re.split(r"(?<=[.!?])\s", impression.strip(), maxsplit=1)[0][:160],
    }


def cache_key(images: list[np.ndarray], modality: str, region: str, contrast: bool, clinical: str) -> str:
    """Kunci cache draf: isi citra + metadata + model + versi prompt. Permintaan identik → kunci sama."""
    settings = get_settings()
    digest = hashlib.sha256()
    for part in (PROMPT_VERSION, settings.vlm_model, settings.vlm_fallback_model, ",".join(settings.translate_models),
                 modality, region, str(bool(contrast)), clinical.strip()):
        digest.update(part.encode() + b"\x00")
    for image in images:
        array = np.ascontiguousarray(image)
        digest.update(f"{array.shape}{array.dtype}".encode())
        digest.update(array.tobytes())
    return digest.hexdigest()


def available() -> bool:
    settings = get_settings()
    try:
        response = httpx.get(f"{settings.ollama_url}/api/tags", timeout=5)
        names = {item.get("name", "") for item in response.json().get("models", [])}
        return settings.vlm_model in names or f"{settings.vlm_model}:latest" in names
    except Exception:
        return False
