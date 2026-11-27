"""Ekspor bobot model batu ginjal (C_full, seed 46) dari folder riset KK Desi ke models/.

Jalankan dengan venv riset DESI-ANGGREANI:
  ~/DATA_ICAL/journals/DESI-ANGGREANI/.venv/bin/python scripts/export_kidney_model.py
"""
import json
import sys
from pathlib import Path

import torch

RESEARCH = Path.home() / "DATA_ICAL/journals/DESI-ANGGREANI"
SOURCE = "revision/runs/seed_46/C_full"
TARGET = Path(__file__).resolve().parent.parent / "models" / "kidney_stone_cae_seed46.pt"


def main() -> None:
    sys.path.insert(0, str(RESEARCH))
    from notebook_components import CNNAutoencoder

    checkpoint = torch.load(RESEARCH / SOURCE / "best.pth", map_location="cpu", weights_only=True)
    model = CNNAutoencoder(pretrained=False)
    model.load_state_dict(checkpoint["model_state_dict"], strict=True)
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    torch.save({
        "state_dict": checkpoint["model_state_dict"], "arch": "CNNAutoencoder(efficientnet_b3, latent=256)",
        "classes": ["Non-Stone", "Stone"], "img_size": 224, "mean": [0.485, 0.456, 0.406], "std": [0.229, 0.224, 0.225],
        "source": f"{SOURCE}/best.pth", "epoch": checkpoint.get("epoch"),
        "test_metrics": json.loads((RESEARCH / SOURCE / "metrics.json").read_text()),
    }, TARGET)
    print(f"Tersimpan: {TARGET}")


if __name__ == "__main__":
    main()
