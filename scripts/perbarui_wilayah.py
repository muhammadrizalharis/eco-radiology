"""Memperbarui daftar provinsi dan kabupaten/kota (app/static/data/wilayah.json) dari Badan Pusat Statistik.

Sumber: API kode wilayah BPS (https://sig.bps.go.id/kode-relasi). Kode yang disimpan adalah kode BPS karena
Kode Rumah Sakit Kemenkes memakai kodefikasi BPS pada empat digit awalnya.

Pemakaian: python scripts/perbarui_wilayah.py [periode_bps] [periode_kemendagri]   (bawaan: 2025_1 2025)
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

API = "https://sig.bps.go.id/api/v1/kode-relasi"
TARGET = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "wilayah.json"
UPPER = {"DKI", "DI"}
LOWER = {"DAN"}
EXPAND = {"KAB": "Kabupaten", "KAB.": "Kabupaten", "KEP.": "Kepulauan"}
# Ejaan resmi yang berbeda dari keluaran API
SPELLING = {"Kabupaten Tojo Una Una": "Kabupaten Tojo Una-Una", "Kota Bau Bau": "Kota Baubau", "Kabupaten Fak Fak": "Kabupaten Fakfak"}


def fetch(url: str):
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=40) as response:
                return json.loads(response.read().decode("utf-8"))
        except OSError:
            if attempt == 3:
                raise
            time.sleep(3)


def proper(name: str) -> str:
    words = []
    for token in name.split():
        if token in UPPER:
            words.append(token)
        elif token in LOWER:
            words.append(token.lower())
        elif token in EXPAND:
            words.append(EXPAND[token])
        else:
            words.append("-".join(part.capitalize() for part in token.split("-")))
    result = " ".join(words)
    return SPELLING.get(result, result)


def main() -> None:
    bps_period = sys.argv[1] if len(sys.argv) > 1 else "2025_1"
    pum_period = sys.argv[2] if len(sys.argv) > 2 else "2025"
    query = f"?periode_bps={bps_period}&periode_pum={pum_period}"
    provinces = []
    for province in fetch(f"{API}/provinces{query}"):
        regencies = fetch(f"{API}/regencies/{province['kode_bps']}{query}")
        provinces.append({"kode": province["kode_bps"], "nama": proper(province["nama_pum"]),
                          "kabkota": [{"kode": r["kode_bps"], "nama": proper(r["nama_pum"])} for r in sorted(regencies, key=lambda r: r["kode_bps"])]})
        time.sleep(0.4)
    provinces.sort(key=lambda p: p["kode"])
    total = sum(len(p["kabkota"]) for p in provinces)
    data = {"sumber": f"Badan Pusat Statistik, kode wilayah periode {bps_period} (https://sig.bps.go.id/kode-relasi)", "provinsi": provinces}
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(provinces)} provinsi, {total} kabupaten/kota → {TARGET}")


if __name__ == "__main__":
    main()
