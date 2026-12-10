"""Antarmuka dua bahasa: Indonesia (bawaan, sumber templat) dan Inggris.

Templat ditulis dalam bahasa Indonesia dan tidak diubah. Untuk bahasa Inggris dipakai lingkungan Jinja kedua yang memuat templat
melalui `TranslatingLoader`: setiap potongan teks di antara tag HTML/Jinja, serta atribut placeholder/title/aria-label/alt/
data-confirm, diganti dengan padanannya di `bahasa/en.json` bila cocok persis (spasi dinormalkan). Semua keluaran `{{ ... }}`
dibungkus filter `tr`, sehingga teks dinamis (label status, nama penyakit, pesan) yang cocok persis ikut diterjemahkan; nilai lain
(nama pasien, isi diagnosa, HTML aman) tidak berubah. Halaman dalam `INDONESIAN_ONLY` sengaja tetap berbahasa Indonesia.

    python -m app.i18n            daftar teks yang belum punya padanan Inggris
"""
from __future__ import annotations

import json
import re
import sys
import types
from functools import lru_cache
from pathlib import Path

import jinja2
from markupsafe import Markup

LANGS = ("id", "en")
DEFAULT_LANG = "id"
COOKIE = "bahasa"
DIR = Path(__file__).resolve().parent / "bahasa"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
# Halaman Super Admin, berita, dan kebijakan privasi (teks hukum yang mengacu pada UU PDP) tetap berbahasa Indonesia.
INDONESIAN_ONLY = frozenset({"admin.html", "admin_hospital.html", "audit.html", "news.html", "news_detail.html", "news_form.html",
                             "privacy.html"})

TOKEN = re.compile(r"(\{#.*?#\}|\{%.*?%\}|\{\{.*?\}\}|<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->|<[^>]+>)", re.S)
DISPLAY_ATTRS = ("placeholder", "title", "aria-label", "alt", "data-confirm")
ATTR = re.compile(r'\b(placeholder|title|aria-label|alt|data-confirm)="([^"{}]+)"')
ANY_ATTR = re.compile(r'(?<![\w-])([A-Za-z_:][-\w:.]*)="([^"]*)"')
OUTPUT = re.compile(r"\{\{(-?)(.*?)(-?)\}\}", re.S)
LITERAL = re.compile(r"""(?<![\w.\]'"])(['"])((?:(?!\1).)*?[A-Za-z]{2,}(?:(?!\1).)*?)\1""")
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTHS_EN_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
                  "December"]


def norm(text: str) -> str:
    return " ".join(text.split())


def meaningful(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]{2,}", text)) and len(text.strip()) > 1


def _locations() -> dict[str, str]:
    """Padanan teks lokasi sorotan dari `ai.specialist.describe_location`."""
    out = {"Area tengah (dekat garis tengah)": "Central area (near the midline)"}
    sides = {"kanan": "Right", "kiri": "Left"}
    brain = {"anterior (frontal)": "anterior (frontal)", "posterior (oksipital)": "posterior (occipital)",
             "tengah (parietal/temporal)": "middle (parietal/temporal)"}
    lung = {"anterior": "anterior", "posterior": "posterior", "tengah": "middle"}
    for ap, ap_en in brain.items():
        out[f"Garis tengah, bagian {ap}"] = f"Midline, {ap_en} part"
        for side, side_en in sides.items():
            out[f"Hemisfer {side}, bagian {ap}"] = f"{side_en} hemisphere, {ap_en} part"
    for ap, ap_en in lung.items():
        out[f"Mediastinum / garis tengah, bagian {ap}"] = f"Mediastinum / midline, {ap_en} part"
        for side, side_en in sides.items():
            out[f"Paru {side}, bagian {ap}"] = f"{side_en} lung, {ap_en} part"
    for side, side_en in sides.items():
        out[f"Ginjal {side}"] = f"{side_en} kidney"
    return out


@lru_cache(maxsize=1)
def patterns() -> list[tuple[re.Pattern, str]]:
    """Pesan dinamis (notifikasi, flash): `_pola` = [regex, templat Inggris dengan {1}, {2}, ...]; isian ikut diterjemahkan."""
    data = json.loads((DIR / "en.json").read_text(encoding="utf-8"))
    return [(re.compile(rx), out) for rx, out in data.get("_pola", [])]


@lru_cache(maxsize=1)
def dictionary() -> dict[str, str]:
    data = json.loads((DIR / "en.json").read_text(encoding="utf-8"))
    out = {norm(k): v for k, v in data.items() if not k.startswith("_") and v}
    out.update(_locations())
    return out


def tr(value):
    """Filter Jinja: terjemahan teks yang cocok persis; nilai lain dikembalikan apa adanya."""
    if isinstance(value, Markup) or not isinstance(value, str) or not value:
        return value
    key = norm(value)
    found = dictionary().get(key)
    if found is None:
        for rx, out in patterns():
            match = rx.fullmatch(key)
            if match:
                for i, group in enumerate(match.groups(), 1):
                    out = out.replace(f"{{{i}}}", dictionary().get(norm(group or ""), group or ""))
                found = out
                break
    if found is None:
        return value
    return value[: len(value) - len(value.lstrip())] + found + value[len(value.rstrip()):]


def _swap(part: str, name: str = "") -> str:
    """Teks statis: kunci berkonteks "templat|teks" (bila ada) didahulukan atas kunci umum."""
    key = norm(part)
    found = dictionary().get(f"{name}|{key}") if name else None
    if found is None:
        found = dictionary().get(key) if key else None
    if found is None:
        return part
    return part[: len(part) - len(part.lstrip())] + found + part[len(part.rstrip()):]


def _wrap(match: re.Match) -> str:
    return "{{" + match.group(1) + " (" + match.group(2).strip() + ")|tr " + match.group(3) + "}}"


def _tag(part: str, name: str = "") -> str:
    """Atribut tampilan statis diterjemahkan; keluaran {{ }} hanya dibungkus `tr` di atribut tampilan. Atribut lain (value, href,
    name, data-*, class) tidak disentuh, sehingga nilai formulir yang dikirim tetap berbahasa Indonesia (kode/nilai tersimpan)."""
    part = ATTR.sub(lambda m: f'{m.group(1)}="{_swap(m.group(2), name)}"', part)
    return ANY_ATTR.sub(lambda m: f'{m.group(1)}="{OUTPUT.sub(_wrap, m.group(2)) if m.group(1) in DISPLAY_ATTRS else m.group(2)}"', part)


def translate_template(source: str, name: str) -> str:
    if name in INDONESIAN_ONLY:
        return source
    parts = TOKEN.split(source)
    for i, part in enumerate(parts):
        if i % 2 == 0:
            parts[i] = _swap(part, name)
        elif part.startswith("{{"):
            parts[i] = OUTPUT.sub(_wrap, part)
        elif part.startswith("<") and not part.startswith(("<script", "<style", "<!--")):
            parts[i] = _tag(part, name)
    return "".join(parts)


class TranslatingLoader(jinja2.FileSystemLoader):
    def get_source(self, environment, template):
        source, filename, uptodate = super().get_source(environment, template)
        return translate_template(source, template), filename, uptodate


def build_env(base: jinja2.Environment) -> jinja2.Environment:
    """Lingkungan Jinja berbahasa Inggris dengan global/filter yang sama seperti `base` (dipanggil saat dirender pertama kali,
    setelah semua modul rute mendaftarkan globalnya)."""
    env = jinja2.Environment(loader=TranslatingLoader(str(TEMPLATES_DIR)), autoescape=base.autoescape,
                             extensions=list(base.extensions))
    env.globals.update(base.globals)
    env.filters.update(base.filters)
    env.filters["tr"] = tr
    return env


def translate_labels(module) -> types.SimpleNamespace:
    """Salinan modul `labels` dengan teks tampilan diterjemahkan (kunci kode tetap)."""
    def walk(value):
        if isinstance(value, str):
            return tr(value)
        if isinstance(value, tuple):
            return tuple(walk(v) for v in value)
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        return value

    space = types.SimpleNamespace()
    for name in dir(module):
        if name.startswith("_"):
            continue
        value = getattr(module, name)
        if isinstance(value, (types.ModuleType, type)):
            continue
        setattr(space, name, value if callable(value) else walk(value))
    space.MONTHS_ID, space.MONTHS_ID_LONG = MONTHS_EN, MONTHS_EN_LONG
    return space


# ---------------------------------------------------------------- pengumpulan teks (uji dan CLI)
def _literals(block: str) -> list[str]:
    return [v for _, v in LITERAL.findall(block) if (" " in v.strip() or v[:1].isupper()) and not v.startswith(("/", "#"))]


def template_strings(names: list[str] | None = None) -> dict[str, set[str]]:
    """Teks yang perlu padanan Inggris: potongan teks, atribut, dan literal string di tag Jinja pada templat yang diterjemahkan."""
    found: dict[str, set[str]] = {}
    for path in sorted(TEMPLATES_DIR.glob("*.html")):
        if path.name in INDONESIAN_ONLY or (names and path.name not in names):
            continue
        for i, part in enumerate(TOKEN.split(path.read_text(encoding="utf-8"))):
            if i % 2 == 0:
                items = [part]
            elif part.startswith("<") and not part.startswith(("<script", "<style", "<!--")):
                items = [v for _, v in ATTR.findall(part)]
                items += [v for block in re.findall(r"\{\{.*?\}\}|\{%.*?%\}", part) for v in _literals(block)]
            elif part.startswith(("{{", "{%")) and not part.startswith("{#"):
                items = _literals(part)
            else:
                items = []
            for item in items:
                key = norm(item)
                if meaningful(key):
                    found.setdefault(key, set()).add(path.name)
    return found


@lru_cache(maxsize=1)
def ignored() -> frozenset[str]:
    """Literal di tag Jinja yang bukan teks tampilan (kelas CSS, kode, format) dan tidak perlu diterjemahkan."""
    data = json.loads((DIR / "en.json").read_text(encoding="utf-8"))
    return frozenset(norm(k) for k in data.get("_abaikan", []))


def missing(found: dict[str, set[str]]) -> dict[str, list[str]]:
    words, skip = dictionary(), ignored()
    return {k: sorted(v) for k, v in found.items() if k not in words and k not in skip}


def dynamic_strings() -> dict[str, set[str]]:
    """Teks tampilan dari kode: nilai di `labels`, judul/nama kelas detektor lesi, dan judul/tampilan registri model spesialis."""
    from . import labels
    from .ai import lesi

    found: dict[str, set[str]] = {}

    def add(value, source):
        if isinstance(value, str):
            if meaningful(value) and not value.startswith(("/", "#")) and not re.fullmatch(r"[a-z_]+", value):
                found.setdefault(norm(value), set()).add(source)
        elif isinstance(value, (list, tuple)):
            for v in value:
                add(v, source)
        elif isinstance(value, dict):
            for v in value.values():
                add(v, source)

    for name in dir(labels):
        if name.isupper() and name not in {"MONTHS_ID", "MONTHS_ID_LONG", "REGIONS_EN", "SPECIALIST_TASKS", "KIDNEY_REGIONS"}:
            add(getattr(labels, name), "labels.py")
    for spec in lesi.DETECTORS.values():
        add([spec.get("title", "")] + list(spec.get("names", {}).values()) + list(spec.get("short", {}).values()), "lesi.py")
    from . import documents, facility

    options = facility.form_options()
    for name, value in options.items():
        if name not in {"provinces", "regencies", "hospital"}:
            add(value, "facility.py")
    add(documents.KINDS, "documents.py")
    from . import privacy

    add([privacy.CONSENT_METHODS, privacy.CONSENT_GIVERS], "privacy.py")
    registry = Path(__file__).resolve().parent.parent / "models" / "specialist" / "registry.json"
    if registry.exists():
        for spec in json.loads(registry.read_text(encoding="utf-8")).values():
            add([spec.get("title", ""), spec.get("system_label", "")] + list((spec.get("display") or {}).values())
                + list((spec.get("short") or {}).values()), "registry.json")
    return found


if __name__ == "__main__":
    found = template_strings(sys.argv[1:] or None)
    if not sys.argv[1:]:
        for key, sources in dynamic_strings().items():
            found.setdefault(key, set()).update(sources)
    gaps = missing(found)
    json.dump(gaps, sys.stdout, ensure_ascii=False, indent=1)
    print(f"\n{len(gaps)} teks belum punya padanan", file=sys.stderr)
