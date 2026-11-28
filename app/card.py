"""Kartu pasien sebagai gambar PNG (untuk dikirim lewat WhatsApp / disimpan di HP)."""
from __future__ import annotations

import io
import re
import textwrap
from functools import lru_cache
from pathlib import Path

import barcode
import qrcode
from PIL import Image, ImageDraw, ImageFont

ICON = Path(__file__).resolve().parent / "static" / "icons" / "icon-192.png"
FONT_DIRS = [Path("/usr/share/fonts/truetype/dejavu"), Path(barcode.__file__).resolve().parent / "fonts"]
TEAL_DARK, TEAL, INK, MUTED = (10, 75, 85), (15, 124, 128), (15, 42, 55), (107, 129, 139)
W, H, GAP = 1012, 638, 36  # 85,6 × 54 mm pada ±300 dpi


@lru_cache(maxsize=16)
def font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    names = ["DejaVuSansMono-Bold.ttf", "DejaVuSansMono.ttf"] if mono else (["DejaVuSans-Bold.ttf"] if bold else ["DejaVuSans.ttf"])
    for folder in FONT_DIRS:
        for name in names:
            if (folder / name).exists():
                return ImageFont.truetype(str(folder / name), size)
    return ImageFont.load_default(size)


def _rounded(size: tuple[int, int], radius: int) -> Image.Image:
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius, fill=255)
    return mask


def _wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    avg = max(1, int(draw.textlength("abcdefghij", font=fnt) / 10))
    lines = []
    for para in text.split("\n"):
        lines += textwrap.wrap(para, width=max(8, width // avg)) or [""]
    return lines


def _front(name: str, meta: list[str], hospital: str, eco_code: str, url: str) -> Image.Image:
    card = Image.new("RGB", (W, H), TEAL_DARK)
    grad = ImageDraw.Draw(card)
    for x in range(W):
        t = x / W
        grad.line([(x, 0), (x, H)], fill=tuple(int(a + (b - a) * t) for a, b in zip(TEAL_DARK, TEAL, strict=True)))
    draw = ImageDraw.Draw(card)
    panel = 360
    draw.rectangle((W - panel, 0, W, H), fill="white")
    qr = qrcode.QRCode(box_size=10, border=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0b4f57", back_color="white").convert("RGB").resize((300, 300), Image.NEAREST)
    card.paste(img, (W - panel + 30, 120))
    for i, line in enumerate(_wrap(draw, "Pindai untuk melihat hasil CT/MRI", font(24), panel - 40)):
        draw.text((W - panel / 2, 440 + i * 30), line, font=font(24), fill=TEAL_DARK, anchor="ma")
    if ICON.exists():
        icon = Image.open(ICON).convert("RGBA").resize((84, 84))
        card.paste(icon, (44, 40), icon)
    draw.text((142, 46), "ECO-RADIOLOGY", font=font(40, bold=True), fill="white")
    draw.text((142, 96), "Kartu Rekam Pencitraan", font=font(24), fill=(214, 240, 238))
    y = 170
    for line in _wrap(draw, name, font(46, bold=True), W - panel - 90)[:2]:
        draw.text((44, y), line, font=font(46, bold=True), fill="white")
        y += 56
    for line in meta + _wrap(draw, hospital, font(28), W - panel - 90)[:2]:
        draw.text((44, y + 10), line, font=font(28), fill=(228, 245, 244))
        y += 38
    code_font = font(44, mono=True)
    box = draw.textbbox((0, 0), eco_code, font=code_font)
    bw, bh = box[2] - box[0] + 40, box[3] - box[1] + 30
    draw.rounded_rectangle((44, H - 60 - bh, 44 + bw, H - 60), 18, fill=(28, 104, 110), outline=(160, 220, 216), width=2)
    draw.text((64, H - 60 - bh + 15 - box[1]), eco_code, font=code_font, fill="white")
    return card


def _back(eco_code: str) -> Image.Image:
    card = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(card)
    draw.text((50, 40), "Tunjukkan kartu ini saat berobat / dirujuk", font=font(34, bold=True), fill=TEAL_DARK)
    modules = barcode.get("code128", eco_code).build()[0]
    unit = max(2, (W - 120) // len(modules))
    x0 = (W - unit * len(modules)) // 2
    for i, bit in enumerate(modules):
        if bit == "1":
            draw.rectangle((x0 + i * unit, 108, x0 + (i + 1) * unit - 1, 238), fill="black")
    draw.text((W / 2, 250), eco_code, font=font(34, mono=True), fill=INK, anchor="ma")
    y = 320
    for text, fnt, color in (
        ("RS tujuan: pindai QR atau barcode di menu Pindai QR Pasien ECO-RADIOLOGY untuk membuka citra CT/MRI, hasil AI, dan diagnosa dokter.", font(27), INK),
        ("Pasien: pindai QR dengan kamera HP lalu verifikasi tanggal lahir.", font(27), INK),
        ("Jaga kerahasiaan kartu. Kartu hilang? Minta RS mengganti barcode.", font(25), MUTED),
    ):
        for line in _wrap(draw, text, fnt, W - 100):
            draw.text((50, y), line, font=fnt, fill=color)
            y += 36
        y += 12
    return card


def card_png(*, name: str, patient_no: str, birth: str, sex: str, hospital: str, eco_code: str, url: str) -> bytes:
    """Sisi depan dan belakang kartu (bersudut membulat) ditumpuk vertikal pada latar terang."""
    meta = [f"ID {patient_no} · {birth} · {sex}"]
    sheet = Image.new("RGB", (W + 2 * GAP, 2 * H + 3 * GAP), (238, 246, 246))
    for i, side in enumerate((_front(name, meta, hospital, eco_code, url), _back(eco_code))):
        sheet.paste(side, (GAP, GAP + i * (H + GAP)), _rounded((W, H), 40))
    out = io.BytesIO()
    sheet.save(out, format="PNG", optimize=True)
    return out.getvalue()


def wa_number(phone: str | None) -> str | None:
    """Nomor WhatsApp format internasional tanpa '+', mis. 0812… → 62812…; None bila tidak valid."""
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("0"):
        digits = "62" + digits[1:]
    elif digits.startswith("8"):
        digits = "62" + digits
    return digits if 10 <= len(digits) <= 15 else None
