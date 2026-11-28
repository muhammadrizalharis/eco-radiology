"""Model AI spesialis ECO-RADIOLOGY (hasil notebook paper 09): prediksi per slice, Grad-CAM, kotak & lokasi deteksi."""
from __future__ import annotations

import json
import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import torch

from ..config import BASE_DIR
from . import archs

SPECIALIST_DIR = BASE_DIR / "models" / "specialist"
MEAN = torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1)
STD = torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1)
MAX_SLICES = 256
ORGAN = {"stroke_ct": "otak", "brain_tumor_mri": "otak", "lung_cancer_ct": "paru", "covid_ct": "paru",
         "kidney_ct4": "ginjal", "kidney_stone_ct": "ginjal"}
_lock = threading.Lock()


@lru_cache
def registry() -> dict:
    path = SPECIALIST_DIR / "registry.json"
    return json.loads(path.read_text()) if path.exists() else {}


def available(task: str) -> bool:
    return task in registry() and (SPECIALIST_DIR / f"{task}.pt").exists()


class Specialist:
    def __init__(self, task: str):
        pack = torch.load(SPECIALIST_DIR / f"{task}.pt", map_location="cpu", weights_only=False)
        self.meta = pack["meta"]
        self.task, self.arch, self.classes = task, self.meta["arch"], self.meta["classes"]
        self.model = archs.build(self.arch, len(self.classes))
        archs.load_state(self.model, self.arch, pack["state_dict"])
        self.model.eval()
        self.normal_idx = [self.classes.index(c) for c in self.meta.get("normal", []) if c in self.classes]

    @staticmethod
    def _tensor(images: list[np.ndarray]) -> torch.Tensor:
        batch = np.stack([cv2.resize(img, (256, 256), interpolation=cv2.INTER_AREA) for img in images])
        x = archs.resize_input(torch.from_numpy(batch).permute(0, 3, 1, 2))
        return (x - MEAN) / STD

    @torch.no_grad()
    def predict(self, images: list[np.ndarray], batch: int = 16) -> np.ndarray:
        out = []
        for start in range(0, len(images), batch):
            out.append(torch.softmax(self.model(self._tensor(images[start:start + batch])), 1).numpy())
        return np.concatenate(out)

    def gradcam(self, image: np.ndarray, target: int) -> np.ndarray | None:
        layer = archs.cam_layer(self.model, self.arch)
        if layer is None:
            return None
        cap: dict = {}

        def hook(_m, _i, o):
            cap["a"] = o
            o.register_hook(lambda g: cap.__setitem__("g", g))

        handle = layer.register_forward_hook(hook)
        try:
            x = self._tensor([image]).requires_grad_(True)
            self.model.zero_grad(set_to_none=True)
            self.model(x)[0, target].backward()
        finally:
            handle.remove()
        a, g = cap["a"][0].detach(), cap["g"][0].detach()
        cam = torch.relu((g.mean(dim=(1, 2))[:, None, None] * a).sum(0)).numpy()
        if cam.max() > 0:
            cam = cam / cam.max()
        h, w = image.shape[:2]
        return cv2.resize(cam.astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC).clip(0, 1)


@lru_cache(maxsize=8)
def get(task: str) -> Specialist:
    with _lock:
        return Specialist(task)


def heat_box(cam: np.ndarray, threshold: float = 0.8) -> dict | None:
    mask = (cam >= threshold * float(cam.max())).astype(np.uint8)
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count <= 1:
        return None
    peak = np.unravel_index(int(np.argmax(cam)), cam.shape)
    best = int(labels[peak]) or 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = (int(v) for v in stats[best, :4])
    H, W = cam.shape
    pw, ph = max(3, int(w * 0.08)), max(3, int(h * 0.08))
    x0, y0, x1, y1 = max(0, x - pw), max(0, y - ph), min(W, x + w + pw), min(H, y + h + ph)
    return {"x": x0 / W, "y": y0 / H, "w": (x1 - x0) / W, "h": (y1 - y0) / H,
            "cx": float(centroids[best][0]) / W, "cy": float(centroids[best][1]) / H}


def describe_location(task: str, box: dict | None) -> str:
    """Lokasi pada potongan aksial (konvensi radiologis: sisi kiri gambar = sisi kanan pasien; atas = anterior)."""
    if not box:
        return "-"
    cx, cy = box["cx"], box["cy"]
    side = "kanan" if cx < 0.45 else "kiri" if cx > 0.55 else None
    organ = ORGAN.get(task, "")
    if organ == "otak":
        ap = "anterior (frontal)" if cy < 0.4 else "posterior (oksipital)" if cy > 0.62 else "tengah (parietal/temporal)"
        return f"Hemisfer {side}, bagian {ap}" if side else f"Garis tengah, bagian {ap}"
    if organ == "paru":
        ap = "anterior" if cy < 0.45 else "posterior" if cy > 0.6 else "tengah"
        return f"Paru {side}, bagian {ap}" if side else f"Mediastinum / garis tengah, bagian {ap}"
    if organ == "ginjal":
        return f"Ginjal {side}" if side else "Area tengah (dekat garis tengah)"
    return "-"


def overlay_png(image: np.ndarray, cam: np.ndarray) -> bytes:
    rgb = image if image.ndim == 3 else np.stack([image] * 3, -1)
    heat = cv2.cvtColor(cv2.applyColorMap((cam * 255).astype(np.uint8), cv2.COLORMAP_JET), cv2.COLOR_BGR2RGB)
    blend = (rgb.astype(np.float32) * 0.55 + heat.astype(np.float32) * 0.45).clip(0, 255).astype(np.uint8)
    ok, data = cv2.imencode(".png", cv2.cvtColor(blend, cv2.COLOR_RGB2BGR))
    if not ok:
        raise RuntimeError("Gagal menyimpan heatmap")
    return data.tobytes()


def sample_indices(n: int, limit: int = MAX_SLICES) -> list[int]:
    if n <= limit:
        return list(range(n))
    return sorted({int(round(v)) for v in np.linspace(0, n - 1, limit)})


def analyze(task: str, images: list[np.ndarray], indices: list[int]) -> dict:
    """images[i] adalah slice ke-indices[i]. Kembalikan hasil level pemeriksaan + CAM slice terpilih."""
    spec = get(task)
    probs = spec.predict(images)
    if spec.normal_idx:
        suspicion = 1.0 - probs[:, spec.normal_idx].sum(1)
    else:
        suspicion = probs.max(1)
    best = int(np.argmax(suspicion))
    p = probs[best]
    pred = int(np.argmax(p))
    cls = spec.classes[pred]
    is_normal = pred in spec.normal_idx
    cam = spec.gradcam(images[best], pred)
    box = heat_box(cam) if (cam is not None and not is_normal) else None
    abnormal = int(sum(int(np.argmax(r)) not in spec.normal_idx for r in probs)) if spec.normal_idx else len(probs)
    order = np.argsort(-suspicion)[:5]
    meta = spec.meta
    return {
        "task": task, "title": meta["title"], "class": cls, "display": meta["display"].get(cls, cls),
        "short": meta["short"].get(cls, cls), "normal": is_normal, "confidence": float(p[pred]), "display_map": meta["display"],
        "probabilities": {c: round(float(v), 4) for c, v in zip(spec.classes, p, strict=True)},
        "slice": indices[best], "slices_analyzed": len(images), "slices_abnormal": abnormal,
        "suspicion": [round(float(v), 4) for v in suspicion], "slice_indices": indices,
        "top_slices": [{"index": indices[int(i)], "suspicion": round(float(suspicion[int(i)]), 4)} for i in order],
        "box": box, "location": describe_location(task, box) if not is_normal else "-",
        "model": meta["arch_label"], "dataset": meta["dataset"], "source": meta["source"],
        "metrics": meta.get("test_mean_sd_3seeds", {}), "n_test": meta.get("n_test"), "cam": cam,
    }


def catalog() -> list[dict]:
    """Ringkasan model untuk ditampilkan di UI (metrik test nyata dari notebook 05/09)."""
    rows = []
    for task, meta in registry().items():
        m = meta.get("test_mean_sd_3seeds", {})
        rows.append({"task": task, "title": meta["title"], "model": meta["arch_label"], "dataset": meta["dataset"],
                     "f1": m.get("f1_macro", {}).get("mean"), "f1_sd": m.get("f1_macro", {}).get("sd"),
                     "acc": m.get("accuracy", {}).get("mean"), "auc": m.get("auc_macro", {}).get("mean"),
                     "classes": [meta["display"].get(c, c) for c in meta["classes"]]})
    return rows


def model_paths() -> list[Path]:
    return sorted(SPECIALIST_DIR.glob("*.pt"))
