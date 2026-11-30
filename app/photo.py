"""Foto layar CT/MRI dari kamera HP: deteksi foto dan potong otomatis ke area pemindaian.

Modul ini dipakai oleh web dan oleh notebook paper 06b (validasi eksternal foto HP), sehingga prosesnya identik.
"""
from __future__ import annotations

import re

import cv2
import numpy as np

# Data pemotretan pada EXIF (waktu pajan, bukaan, ISO, panjang fokus) hanya ditulis kamera; citra hasil ekspor CT/MRI tidak memilikinya.
CAMERA_EXIF_TAGS = (0x829A, 0x829D, 0x8827, 0x920A)
EXIF_IFD = 0x8769
CAMERA_NAME = re.compile(r"(^|_)kamera-\d+\.jpe?g$", re.IGNORECASE)   # berkas dari tombol "Ambil Foto" di halaman unggah
PHOTO_MIN_SIDE = 1000      # foto kamera HP/webcam ≥ 1000 px; ekspor CT/MRI umumnya ≤ 1024 px
PHOTO_CHROMA = 0.08        # fraksi piksel berwarna; ekspor CT/MRI ≤ 0,062 (7 dataset), foto layar ≥ 0,09
TARGET_FRACTION = 0.80     # sisi kotak tubuh/kepala ÷ sisi citra keluaran (≈ median data latih 0,75–0,88)


def chroma_fraction(rgb: np.ndarray) -> float:
    small = cv2.resize(rgb, (256, 256), interpolation=cv2.INTER_AREA).astype(np.int16)
    chroma = np.abs(small[..., 0] - small[..., 1]) + np.abs(small[..., 1] - small[..., 2])
    return float((chroma > 18).mean())


def has_camera_exif(image) -> bool:
    """Citra (PIL) membawa data pemotretan kamera. Foto yang dikirim lewat aplikasi pesan biasanya kehilangan data ini."""
    try:
        exif = image.getexif()
        details = exif.get_ifd(EXIF_IFD) if exif else {}
    except Exception:
        return False
    return any(details.get(tag) is not None for tag in CAMERA_EXIF_TAGS)


def is_screen_photo(rgb: np.ndarray) -> bool:
    """Foto kamera berwarna beresolusi tinggi (bukan ekspor CT/MRI abu-abu)."""
    return rgb.ndim == 3 and max(rgb.shape[:2]) >= PHOTO_MIN_SIDE and chroma_fraction(rgb) >= PHOTO_CHROMA


def _largest(mask: np.ndarray):
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if count <= 1:
        return None
    return stats[1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))]


def _body_component(mask: np.ndarray, min_area: float):
    """Tubuh/kepala pada CT dikelilingi latar hitam, jadi utamakan komponen terang terbesar yang tidak menyentuh tepi
    (dinding/lampu ruangan pada foto menyentuh tepi). Bila tidak ada, pakai komponen terbesar."""
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if count <= 1:
        return None
    h, w = mask.shape
    # tubuh/kepala berbentuk membulat: tolak persegi panjang pipih (label nama/identitas pasien, bilah menu)
    cand = [s for s in stats[1:] if s[cv2.CC_STAT_AREA] >= min_area and 0.35 <= s[2] / max(s[3], 1) <= 2.8
            and s[cv2.CC_STAT_AREA] / max(s[2] * s[3], 1) <= 0.92]
    inner = [s for s in cand if s[0] > 1 and s[1] > 1 and s[0] + s[2] < w - 1 and s[1] + s[3] < h - 1]
    pool = inner or cand
    return max(pool, key=lambda s: s[cv2.CC_STAT_AREA]) if pool else None


def crop_screen_photo(rgb: np.ndarray, target: float = TARGET_FRACTION) -> tuple[np.ndarray, dict]:
    """Potong ke area tubuh/kepala (persegi, skala setara data latih), lalu ubah ke abu-abu 3 kanal."""
    h0, w0 = rgb.shape[:2]
    scale = 800 / max(h0, w0)
    small = cv2.resize(rgb, (int(round(w0 * scale)), int(round(h0 * scale))), interpolation=cv2.INTER_AREA)
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), (0, 0), 2)
    # 1) layar viewer: komponen gelap terbesar
    screen = _largest(cv2.morphologyEx((gray < 45).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8)))
    x0, y0, x1, y1 = (0, 0, gray.shape[1], gray.shape[0]) if screen is None else (
        screen[0], screen[1], screen[0] + screen[2], screen[1] + screen[3])
    roi = gray[y0:y1, x0:x1]
    # 2) tubuh/kepala: komponen terang terbesar di dalam layar (opening memutus garis/teks tipis)
    thr = max(40.0, cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[0] * 0.55)
    body = cv2.morphologyEx((roi > thr).astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    body = cv2.morphologyEx(body, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    stats = _body_component(body, 0.02 * roi.size)
    if stats is None:
        side, cx, cy, ok = float(min(h0, w0)), w0 / 2, h0 / 2, False
    else:
        bx, by, bw, bh = (int(v) for v in stats[:4])
        cx, cy = (x0 + bx + bw / 2) / scale, (y0 + by + bh / 2) / scale
        side, ok = max(bw, bh) / scale / target, True
    half = side / 2
    matrix = np.float32([[1, 0, half - cx], [0, 1, half - cy]])
    out = cv2.warpAffine(rgb, matrix, (int(round(side)), int(round(side))), flags=cv2.INTER_AREA,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    gray_out = cv2.cvtColor(out, cv2.COLOR_RGB2GRAY)
    return np.stack([gray_out] * 3, axis=-1), {"ok": ok, "side_px": int(round(side))}


def prepare_photo(rgb: np.ndarray) -> tuple[np.ndarray, bool, bool]:
    """Bila foto layar: potong + abu-abu. Mengembalikan (citra, foto_layar?, area_pemindaian_ditemukan?)."""
    if is_screen_photo(rgb):
        image, info = crop_screen_photo(rgb)
        return image, True, info["ok"]
    return rgb, False, True
