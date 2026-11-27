"""Membuat logo SVG & ikon PWA ECO-RADIOLOGY. Jalankan: python scripts/make_icons.py"""
from pathlib import Path

import cairosvg

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def logo(stroke: str, accent: str, node: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120" fill="none">
  <defs><linearGradient id="lg" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="{stroke}"/><stop offset="1" stop-color="{accent}"/></linearGradient></defs>
  <path d="M43 8h34v35h35v34H77v35H43V77H8V43h35z" stroke="url(#lg)" stroke-width="6.5" stroke-linejoin="round"/>
  <path d="M60 33c-9-5-20 1-19 11-8 3-9 15-2 20-3 9 6 18 16 15 2 2 3 3 5 3" stroke="url(#lg)" stroke-width="5" stroke-linecap="round"/>
  <path d="M60 33v49M50 47c4 0 6 3 6 6M47 63c4-1 8 1 9 5" stroke="url(#lg)" stroke-width="4" stroke-linecap="round"/>
  <path d="M60 43h11l6-6M60 58h21M60 73h11l6 6" stroke="url(#lg)" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="80" cy="34" r="4.2" fill="{node}"/><circle cx="85" cy="58" r="4.2" fill="{node}"/><circle cx="80" cy="82" r="4.2" fill="{node}"/>
</svg>"""


def app_icon(size_pad: int) -> str:
    inner = logo("#ffffff", "#c7fff8", "#ffffff").replace('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120" fill="none">', "").replace("</svg>", "")
    scale = (512 - 2 * size_pad) / 120
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0f7c80"/><stop offset="1" stop-color="#0a4a55"/></linearGradient></defs>
  <rect width="512" height="512" rx="{0 if size_pad > 90 else 110}" fill="url(#bg)"/>
  <g transform="translate({size_pad} {size_pad}) scale({scale})" fill="none">{inner}</g>
</svg>"""


def main() -> None:
    icons = STATIC / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    (icons / "logo-light.svg").write_text(logo("#5eead4", "#22d3ee", "#a5f3fc"))
    (icons / "logo-dark.svg").write_text(logo("#0f766e", "#0e7490", "#14b8a6"))
    standard, maskable = app_icon(70), app_icon(120)
    (icons / "app-icon.svg").write_text(standard)
    for size in (192, 512):
        cairosvg.svg2png(bytestring=standard.encode(), write_to=str(icons / f"icon-{size}.png"), output_width=size, output_height=size)
        cairosvg.svg2png(bytestring=maskable.encode(), write_to=str(icons / f"maskable-{size}.png"), output_width=size, output_height=size)
    cairosvg.svg2png(bytestring=standard.encode(), write_to=str(icons / "apple-touch-icon.png"), output_width=180, output_height=180)
    cairosvg.svg2png(bytestring=standard.encode(), write_to=str(icons / "favicon-32.png"), output_width=32, output_height=32)


if __name__ == "__main__":
    main()
