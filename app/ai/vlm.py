"""AI radiologi umum (semua CT/MRI) memakai MedGemma lewat Ollama. Hasilnya draf, wajib diverifikasi dokter."""
from __future__ import annotations

import base64
import io
import logging
import re
import time
from collections import Counter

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


class VLMError(RuntimeError):
    pass


def _instances() -> list[str]:
    """Urutan instance Ollama yang dicoba. Instance yang baru saja tidak menjawab dicoba paling akhir sampai masa jedanya habis,
    agar permintaan berikutnya tidak menunggu lagi di instance yang sedang penuh."""
    settings = get_settings()
    now = time.monotonic()
    urls = list(dict.fromkeys((settings.ollama_url, *settings.ollama_fallback_urls)))
    resting = [u for u in urls if u in _failed_at and now - _failed_at[u] < COOLDOWN_SECONDS]
    return [u for u in urls if u not in resting] + sorted(resting, key=_failed_at.__getitem__)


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
    for timeout in timeouts:
        for url in _instances():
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
                return clean_output(response.json().get("message", {}).get("content", ""))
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


def available() -> bool:
    settings = get_settings()
    try:
        response = httpx.get(f"{settings.ollama_url}/api/tags", timeout=5)
        names = {item.get("name", "") for item in response.json().get("models", [])}
        return settings.vlm_model in names or f"{settings.vlm_model}:latest" in names
    except Exception:
        return False
