"""Label, ringkasan, dan pesan hasil analisis dalam bahasa antarmuka.

Teks Indonesia disimpan worker saat analisis (`AIResult.label/summary/error`) dan dipakai apa adanya. Untuk bahasa Inggris teks
disusun ulang dari `details` (model spesialis dan detektor lesi) atau diambil dari teks asli model (`summary_en`, MedGemma), sehingga
hasil lama pun tampil dalam bahasa Inggris tanpa analisis ulang.
"""
from __future__ import annotations

import re

from . import i18n


def _study_slices(result) -> int:
    study = getattr(result, "study", None)
    return int(getattr(study, "num_slices", 0) or 0)


def _english_sections(result) -> dict[str, str]:
    from .ai.vlm import SECTION_EN, parse_sections

    if not getattr(result, "summary_en", ""):
        return {}
    found = parse_sections(result.summary_en, SECTION_EN)
    return {key: found.get(head, "") for key, head in zip(("temuan", "kesan", "rekomendasi"), SECTION_EN, strict=True)} if found else {}


def draft_sections(result, lang: str) -> dict[str, str]:
    """Bagian draf laporan MedGemma (temuan/kesan/rekomendasi)."""
    if result is None:
        return {}
    sections = dict((result.details or {}).get("sections", {}))
    if lang == "en":
        sections = _english_sections(result) or sections
    return sections


def label(result, lang: str) -> str:
    if result is None:
        return ""
    if lang != "en":
        return result.label
    d = result.details or {}
    if result.engine.startswith("spec:") and d.get("display"):
        display = i18n.tr(d["display"])
        return f"No abnormality detected — {display}" if d.get("normal") else display
    if result.engine == "medgemma":
        impression = _english_sections(result).get("kesan", "")
        if impression:
            return re.split(r"(?<=[.!?])\s", impression.strip(), maxsplit=1)[0][:160]
    if result.engine == "lesi" and "detections" in d and result.status == "selesai":
        top = d["detections"][0] if d["detections"] else None
        if top is None:
            return "Detection aid: no lesion boxes"
        return f"Detection aid: {i18n.tr(top['label'])} {top['conf']:.0%}" + (
            f" (slice {top['i'] + 1})" if _study_slices(result) > 1 else "")
    return i18n.tr(result.label)


def summary(result, lang: str) -> str:
    if result is None:
        return ""
    if lang != "en":
        return result.summary
    d = result.details or {}
    if result.engine == "medgemma":
        return result.summary_en or result.summary
    if result.engine.startswith("spec:") and d.get("display") and "confidence" in d:
        title, display = i18n.tr(d.get("title", "")), i18n.tr(d["display"])
        if d.get("normal"):
            return (f"{title}: no abnormal pattern found in {d.get('slices_analyzed', 0)} analysed slices "
                    f"(class '{display}', confidence {d['confidence']:.1%}).")
        icd = (d.get("disease") or {}).get("icd10")
        return (f"{title}: indicates {display}{f' (ICD-10 {icd})' if icd else ''} with confidence {d['confidence']:.1%} "
                f"on slice {int(d.get('slice', 0)) + 1}; {d.get('slices_abnormal', 0)} of {d.get('slices_analyzed', 0)} slices show "
                f"an abnormal pattern. Model highlighted area: {i18n.tr(d.get('location', '-'))}.")
    if result.engine == "lesi" and "detections" in d and "conf" in d:
        slices = _study_slices(result)
        scope = f"{d.get('slices_analyzed', 0)} of {slices} slices" if slices > 1 else "this image"
        if d["detections"]:
            parts = [f"{i18n.tr(c['label'])} (max {c['conf']:.0%}" + (f", {c['slices']} slices" if slices > 1 else "") + ")"
                     for c in sorted(d.get("classes", []), key=lambda c: -c["conf"])]
            text = (f"The lesion detector marked {d.get('total', 0)} boxes with confidence ≥ {d['conf']:.0%} in {scope}: "
                    f"{'; '.join(parts)}. Boxes are a detection aid, not a diagnosis — check the image directly.")
        else:
            text = (f"The lesion detector marked no boxes with confidence ≥ {d['conf']:.0%} in {scope}. "
                    "The absence of boxes does not rule out an abnormality.")
        if d.get("skipped"):
            text += f" Not run: {_detector_titles(d['skipped'])} (the classification model found no relevant abnormality)."
        return text
    return i18n.tr(result.summary)


def _detector_titles(names) -> str:
    from .ai import lesi

    return ", ".join(i18n.tr(lesi.DETECTORS[n]["title"]) if n in lesi.DETECTORS else str(n) for n in names)


def error(result, lang: str) -> str:
    if result is None or not result.error:
        return ""
    if lang != "en":
        return result.error
    d = result.details or {}
    if result.engine == "lesi" and d.get("skipped") and result.status == "dilewati":
        return (f"Lesion detectors ({_detector_titles(d['skipped'])}) were not run because the classification model found no "
                "relevant abnormality.")
    return i18n.tr(result.error)
