"""Paket model spesialis uji (batu ginjal CT) berbobot acak, agar alur web teruji tanpa hasil pelatihan sungguhan.

Dipakai tests/conftest.py dan uji alur di browser (CI). Angka kinerja di `meta` hanyalah isian tetap untuk uji tampilan,
bukan hasil pengukuran. Contoh:

    python scripts/model_uji.py models/specialist
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def build_pack(folder: Path) -> Path:
    import torch

    from app.ai import archs

    folder = Path(folder)
    registry = folder / "registry.json"
    if registry.exists() and any(m.get("source") != "uji" for m in json.loads(registry.read_text()).values()):
        raise SystemExit(f"{folder} berisi model sungguhan; paket uji tidak ditulis di sana (pakai salinan kode atau folder lain).")
    folder.mkdir(parents=True, exist_ok=True)
    classes = ["Non-Stone", "Stone"]
    torch.manual_seed(0)
    members = [archs.build("effnet_b3", len(classes)).state_dict() for _ in range(2)]
    per_class = [{"class": c, "support": 5, "precision": 0.95, "sensitivity": 0.9, "specificity": 0.96, "f1": 0.92, "auc": 0.98} for c in classes]
    meta = {"task": "kidney_stone_ct", "title": "Deteksi Batu Ginjal (CT)", "arch": "effnet_b3", "arch_label": "EfficientNet-B3",
            "classes": classes, "display": {"Non-Stone": "Tidak tampak batu ginjal", "Stone": "Batu Ginjal (Nefrolitiasis)"},
            "short": {"Stone": "Batu"}, "normal": ["Non-Stone"], "dataset": "D1 Kidney stone CT", "source": "uji",
            "n_test": 10, "test_mean_sd_3seeds": {k: {"mean": 0.9, "sd": 0.01} for k in ("accuracy", "f1_macro", "auc_macro")},
            "tta": True, "system_label": "ensemble 2 seed + TTA", "members_seeds": [42, 43], "per_class": per_class,
            "test_system": {"accuracy": 0.93, "f1_macro": 0.92, "auc_macro": 0.98}, "test_study_level": {"accuracy": 0.97},
            "member_files": ["kidney_stone_ct__seed43.pt"]}
    torch.save({"members": members[:1], "meta": meta}, folder / "kidney_stone_ct.pt")
    torch.save({"state_dict": members[1]}, folder / "kidney_stone_ct__seed43.pt")
    (folder / "registry.json").write_text(json.dumps({"kidney_stone_ct": meta}))
    return folder


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    print("Paket model uji dibuat di", build_pack(Path(sys.argv[1] if len(sys.argv) > 1 else "models/specialist")))
