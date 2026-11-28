"""Membuat logo SVG & ikon PWA ECO-RADIOLOGY. Jalankan: python scripts/make_icons.py"""
from pathlib import Path

import cairosvg

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def logo(stroke: str, accent: str, node: str) -> str:
    # Salib medis yang lengan kanannya berupa otak + jalur sirkuit (mengikuti mockup ECO-RADIOLOGY).
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 110" fill="none">
  <defs><linearGradient id="lg" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="{stroke}"/><stop offset="1" stop-color="{accent}"/></linearGradient></defs>
  <g stroke="url(#lg)" stroke-linecap="round" stroke-linejoin="round">
    <path stroke-width="5.5" d="M70 30V10a6 6 0 0 0-6-6H40a6 6 0 0 0-6 6v28H12a6 6 0 0 0-6 6v22a6 6 0 0 0 6 6h22v28a6 6 0 0 0 6 6h24a6 6 0 0 0 6-6V80"/>
    <path stroke-width="5" d="M70 30c4-7 16-7 18 2 2 7-3 12-9 12M70 80c4 7 16 7 18-2 2-7-3-12-9-12"/>
    <path stroke-width="4" d="M57 35q22 20 0 40M73 38q-22 17 0 34"/>
    <path stroke-width="3.4" d="M74 50h13l7-7M74 55h29.5M74 60h13l7 7"/>
  </g>
  <g stroke="{node}" stroke-width="3.2"><circle cx="98" cy="39.5" r="4.3"/><circle cx="108" cy="55" r="4.3"/><circle cx="98" cy="70.5" r="4.3"/></g>
</svg>"""


def app_icon(size_pad: int) -> str:
    inner = logo("#ffffff", "#c7fff8", "#ffffff").split(">", 1)[1].rsplit("</svg>", 1)[0]
    scale = (512 - 2 * size_pad) / 120
    offset_y = (512 - 110 * scale) / 2
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0f7c80"/><stop offset="1" stop-color="#014656"/></linearGradient></defs>
  <rect width="512" height="512" rx="{0 if size_pad > 90 else 110}" fill="url(#bg)"/>
  <g transform="translate({size_pad} {offset_y:.1f}) scale({scale:.4f})" fill="none">{inner}</g>
</svg>"""


def main() -> None:
    icons = STATIC / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    (icons / "logo-light.svg").write_text(logo("#1fc8c3", "#5ee6dc", "#5ee6dc"))
    (icons / "logo-dark.svg").write_text(logo("#0f766e", "#0e7490", "#0f8f8a"))
    standard, maskable = app_icon(70), app_icon(120)
    (icons / "app-icon.svg").write_text(standard)
    for size in (192, 512):
        cairosvg.svg2png(bytestring=standard.encode(), write_to=str(icons / f"icon-{size}.png"), output_width=size, output_height=size)
        cairosvg.svg2png(bytestring=maskable.encode(), write_to=str(icons / f"maskable-{size}.png"), output_width=size, output_height=size)
    cairosvg.svg2png(bytestring=standard.encode(), write_to=str(icons / "apple-touch-icon.png"), output_width=180, output_height=180)
    cairosvg.svg2png(bytestring=standard.encode(), write_to=str(icons / "favicon-32.png"), output_width=32, output_height=32)


if __name__ == "__main__":
    main()
