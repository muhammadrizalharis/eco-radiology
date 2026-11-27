"""Sampul artikel bawaan (SVG) bertema radiologi per kategori."""
from __future__ import annotations

from markupsafe import escape

PALETTE = {
    "tumor_otak": ("#0b3a4a", "#1aa6a6", "#ff6b4a"),
    "stroke": ("#10283d", "#2bb3c0", "#ffb020"),
    "kanker_paru": ("#0c2f3f", "#4fd1c5", "#f56565"),
    "tulang_belakang": ("#13283a", "#63b3ed", "#f6ad55"),
    "jantung": ("#2a1420", "#e05667", "#ffd166"),
    "pneumonia": ("#0d2b36", "#38b2ac", "#90cdf4"),
    "batu_ginjal": ("#0e2a33", "#2ec4b6", "#ffe066"),
    "lainnya": ("#0f3340", "#22a39f", "#a0e9e2"),
}


def _organ(category: str, accent: str, glow: str) -> str:
    if category in {"tumor_otak", "stroke"}:
        return (f'<ellipse cx="300" cy="190" rx="120" ry="140" fill="none" stroke="{accent}" stroke-width="6" opacity=".9"/>'
                f'<path d="M300 60 C270 120 330 160 300 220 C270 280 330 300 300 330" stroke="{accent}" stroke-width="4" fill="none" opacity=".6"/>'
                f'<path d="M220 150 q40 -30 70 0 M320 140 q40 -30 70 10 M210 230 q50 20 80 -10 M320 240 q40 30 80 -5" stroke="{accent}" stroke-width="4" fill="none" opacity=".7"/>'
                f'<circle cx="355" cy="170" r="30" fill="{glow}" opacity=".85"/><circle cx="355" cy="170" r="55" fill="{glow}" opacity=".25"/>')
    if category in {"kanker_paru", "pneumonia"}:
        return (f'<path d="M290 70 v90 M290 160 q-20 30 -60 40 M290 160 q20 30 60 40" stroke="{accent}" stroke-width="6" fill="none"/>'
                f'<path d="M270 120 C180 110 150 220 170 300 C200 330 260 320 275 280 Z" fill="none" stroke="{accent}" stroke-width="6"/>'
                f'<path d="M310 120 C400 110 430 220 410 300 C380 330 320 320 305 280 Z" fill="none" stroke="{accent}" stroke-width="6"/>'
                f'<circle cx="365" cy="220" r="22" fill="{glow}" opacity=".85"/><circle cx="365" cy="220" r="44" fill="{glow}" opacity=".25"/>')
    if category == "tulang_belakang":
        blocks = "".join(f'<rect x="270" y="{50 + i * 42}" width="60" height="32" rx="8" fill="none" stroke="{accent}" stroke-width="5"/>' for i in range(7))
        return blocks + f'<rect x="268" y="176" width="64" height="36" rx="8" fill="{glow}" opacity=".7"/>'
    if category == "jantung":
        return (f'<path d="M300 320 C140 220 170 90 260 100 C285 103 297 120 300 135 C303 120 315 103 340 100 C430 90 460 220 300 320 Z" '
                f'fill="none" stroke="{accent}" stroke-width="7"/>'
                f'<path d="M180 210 h60 l20 -40 l25 80 l20 -40 h95" stroke="{glow}" stroke-width="6" fill="none"/>')
    if category == "batu_ginjal":
        return (f'<path d="M230 100 C160 110 160 280 230 300 C270 310 265 250 250 230 C235 205 240 175 255 160 C270 140 270 100 230 100 Z" fill="none" stroke="{accent}" stroke-width="6"/>'
                f'<path d="M370 100 C440 110 440 280 370 300 C330 310 335 250 350 230 C365 205 360 175 345 160 C330 140 330 100 370 100 Z" fill="none" stroke="{accent}" stroke-width="6"/>'
                f'<circle cx="380" cy="200" r="12" fill="{glow}"/><circle cx="380" cy="200" r="30" fill="{glow}" opacity=".3"/>')
    return (f'<circle cx="300" cy="190" r="120" fill="none" stroke="{accent}" stroke-width="6"/>'
            f'<path d="M300 120 v140 M230 190 h140" stroke="{accent}" stroke-width="10" stroke-linecap="round"/>')


def cover_svg(category: str, label: str) -> str:
    bg, accent, glow = PALETTE.get(category, PALETTE["lainnya"])
    rings = "".join(f'<circle cx="300" cy="190" r="{r}" fill="none" stroke="{accent}" stroke-opacity=".12" stroke-width="2"/>'
                    for r in (150, 185, 220, 255))
    grid = "".join(f'<line x1="{x}" y1="0" x2="{x}" y2="380" stroke="#ffffff" stroke-opacity=".04"/>' for x in range(0, 600, 30))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 380" role="img" aria-label="{escape(label)}">'
        f'<defs><radialGradient id="g" cx="50%" cy="45%" r="70%"><stop offset="0" stop-color="{accent}" stop-opacity=".35"/>'
        f'<stop offset="1" stop-color="{bg}" stop-opacity="1"/></radialGradient></defs>'
        f'<rect width="600" height="380" fill="{bg}"/><rect width="600" height="380" fill="url(#g)"/>{grid}{rings}'
        f'{_organ(category, accent, glow)}</svg>'
    )
