"""Pembuatan & pembacaan kode pasien (QR + barcode Code128) dan nomor dokumen."""
from __future__ import annotations

import io
import re
import secrets
from datetime import date

import barcode
import qrcode
from barcode.writer import SVGWriter
from qrcode.image.svg import SvgPathImage

# Tanpa 0/O/1/I agar tidak tertukar saat dibaca manual.
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
ECO_RE = re.compile(r"ECO-?([2-9A-HJ-NP-Z]{4})-?([2-9A-HJ-NP-Z]{4})")
REFERRAL_RE = re.compile(r"RJK-?([2-9A-HJ-NP-Z]{6})")
TOKEN_URL_RE = re.compile(r"/p/([A-Za-z0-9_-]{16,64})")


def _random(n: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def new_eco_code() -> str:
    return f"ECO-{_random(4)}-{_random(4)}"


def new_qr_token() -> str:
    return secrets.token_urlsafe(18)


def new_referral_code() -> str:
    return f"RJK-{_random(6)}"


def new_accession(today: date | None = None) -> str:
    today = today or date.today()
    return f"STU-{today:%Y%m%d}-{_random(5)}"


def format_patient_no(year: int, seq: int) -> str:
    return f"P-{year}-{seq:04d}"


def parse_scan(text: str) -> tuple[str, str] | None:
    """Kenali isi hasil scan / ketikan: ('token', x) | ('eco', x) | ('referral', x)."""
    raw = (text or "").strip()
    if not raw:
        return None
    match = TOKEN_URL_RE.search(raw)
    if match:
        return "token", match.group(1)
    compact = re.sub(r"[\s_]", "", raw.upper())
    match = ECO_RE.fullmatch(compact) or ECO_RE.search(compact)
    if match:
        return "eco", f"ECO-{match.group(1)}-{match.group(2)}"
    match = REFERRAL_RE.search(compact)
    if match:
        return "referral", f"RJK-{match.group(1)}"
    return None


def qr_svg(data: str, box_size: int = 10) -> str:
    image = qrcode.make(data, image_factory=SvgPathImage, box_size=box_size, border=2,
                        error_correction=qrcode.constants.ERROR_CORRECT_M)
    buffer = io.BytesIO()
    image.save(buffer)
    svg = buffer.getvalue().decode()
    return svg[svg.find("<svg"):]


def qr_png(data: str, box_size: int = 10) -> bytes:
    qr = qrcode.QRCode(box_size=box_size, border=3, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(data)
    qr.make(fit=True)
    image = qr.make_image(fill_color="#0b4f57", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def code128_svg(data: str) -> str:
    code = barcode.get("code128", data, writer=SVGWriter())
    buffer = io.BytesIO()
    code.write(buffer, options={"module_height": 12.0, "module_width": 0.28, "font_size": 8,
                                "text_distance": 4.0, "quiet_zone": 2.0})
    svg = buffer.getvalue().decode()
    svg = svg[svg.find("<svg"):]
    # python-barcode tidak memberi viewBox; tanpa itu SVG terpotong (bukan diskalakan) bila tingginya diatur CSS
    size = re.search(r'width="([\d.]+)mm" height="([\d.]+)mm"', svg)
    if size:
        w, h = (float(v) * 96 / 25.4 for v in size.groups())
        svg = svg.replace("<svg ", f'<svg viewBox="0 0 {w:.2f} {h:.2f}" preserveAspectRatio="xMidYMid meet" ', 1)
    # Atribut style diubah menjadi atribut presentasi SVG (fill, font-size, …) karena CSP melarang gaya sebaris
    return re.sub(r'style="([^"]*)"', _style_to_attrs, svg)


def _style_to_attrs(match: re.Match) -> str:
    pairs = (part.split(":", 1) for part in match.group(1).split(";") if ":" in part)
    return " ".join(f'{name.strip()}="{value.strip()}"' for name, value in pairs)
