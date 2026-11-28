"""Model AI spesialis ECO-RADIOLOGY (hasil notebook paper 09): prediksi per slice, Grad-CAM, kotak & area sorotan model."""
from __future__ import annotations

import json
import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import torch

from .. import labels
from ..config import BASE_DIR
from . import archs

SPECIALIST_DIR = BASE_DIR / "models" / "specialist"
MEAN = torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1)
STD = torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1)
MAX_SLICES = 256
SCREEN_TOPK = 12  # volume besar: model pertama menyaring semua slice, ensemble penuh + TTA hanya pada slice paling mencurigakan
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
    """Satu tugas klinis. Paket dapat berisi satu model (`state_dict`) atau ensemble (`members` / `meta.member_files`)."""

    def __init__(self, task: str):
        pack = torch.load(SPECIALIST_DIR / f"{task}.pt", map_location="cpu", weights_only=False)
        self.meta = pack["meta"]
        self.task, self.arch, self.classes = task, self.meta["arch"], self.meta["classes"]
        states = list(pack.get("members") or ([pack["state_dict"]] if "state_dict" in pack else []))
        for name in self.meta.get("member_files", []):
            states.append(torch.load(SPECIALIST_DIR / name, map_location="cpu", weights_only=False)["state_dict"])
        self.models = []
        member_archs = self.meta.get("member_archs") or [self.arch] * len(states)
        for arch, state in zip(member_archs, states, strict=True):
            model = archs.build(arch, len(self.classes))
            archs.load_state(model, arch, state)
            self.models.append(model.eval())
        self.model = self.models[0]
        # Grad-CAM memakai anggota pertama yang punya lapisan konvolusi target (ViT tidak)
        self.cam_member = next(((m, a) for m, a in zip(self.models, member_archs) if archs.cam_layer(m, a) is not None), (None, None))
        self.tta = bool(self.meta.get("tta"))
        self.normal_idx = [self.classes.index(c) for c in self.meta.get("normal", []) if c in self.classes]

    @property
    def heavy(self) -> bool:
        return len(self.models) > 1 or self.tta

    @staticmethod
    def _tensor(images: list[np.ndarray]) -> torch.Tensor:
        batch = np.stack([cv2.resize(img, (256, 256), interpolation=cv2.INTER_AREA) for img in images])
        x = archs.resize_input(torch.from_numpy(batch).permute(0, 3, 1, 2))
        return (x - MEAN) / STD

    @torch.no_grad()
    def predict(self, images: list[np.ndarray], batch: int = 16, full: bool = True) -> np.ndarray:
        """full=True: rata-rata probabilitas seluruh anggota ensemble (+ flip horizontal bila TTA aktif)."""
        models = self.models if full else self.models[:1]
        out = []
        for start in range(0, len(images), batch):
            x = self._tensor(images[start:start + batch])
            views = [x, torch.flip(x, dims=[3])] if (full and self.tta) else [x]
            probs = [torch.softmax(m(v), 1) for m in models for v in views]
            out.append(torch.stack(probs).mean(0).numpy())
        return np.concatenate(out)

    def gradcam(self, image: np.ndarray, target: int) -> np.ndarray | None:
        model, arch = self.cam_member
        if model is None:
            return None
        layer = archs.cam_layer(model, arch)
        cap: dict = {}

        def hook(_m, _i, o):
            cap["a"] = o
            o.register_hook(lambda g: cap.__setitem__("g", g))

        handle = layer.register_forward_hook(hook)
        try:
            x = self._tensor([image]).requires_grad_(True)
            model.zero_grad(set_to_none=True)
            model(x)[0, target].backward()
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
    """Area sorotan Grad-CAM pada potongan aksial (konvensi radiologis: sisi kiri gambar = sisi kanan pasien; atas = anterior).

    Bukan lokasi lesi: pada uji masker tumor (notebook paper 08) puncak Grad-CAM berada di dalam lesi paling banyak pada 37,4% slice.
    """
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

    def suspicion_of(p: np.ndarray) -> np.ndarray:
        return 1.0 - p[:, spec.normal_idx].sum(1) if spec.normal_idx else p.max(1)

    if spec.heavy and len(images) > SCREEN_TOPK:
        probs = spec.predict(images, full=False)
        top = np.argsort(-suspicion_of(probs))[:SCREEN_TOPK]
        probs[top] = spec.predict([images[int(i)] for i in top])
    else:
        probs = spec.predict(images)
    suspicion = suspicion_of(probs)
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
    info = labels.disease(cls)
    names = {c: labels.disease(c)["name"] for c in spec.classes}
    per_class = next((row for row in meta.get("per_class", []) if row.get("class") == cls), None)
    return {
        "task": task, "title": meta["title"], "class": cls, "display": names[cls],
        "short": meta["short"].get(cls, cls), "normal": is_normal, "confidence": float(p[pred]), "display_map": names,
        "disease": {k: info[k] for k in ("name", "icd10", "organ", "about", "advice") if k in info} | {"urgent": bool(info.get("urgent"))},
        "class_metrics": {k: per_class[k] for k in ("sensitivity", "precision", "specificity", "support") if k in per_class} if per_class else {},
        "probabilities": {c: round(float(v), 4) for c, v in zip(spec.classes, p, strict=True)},
        "slice": indices[best], "slices_analyzed": len(images), "slices_abnormal": abnormal,
        "suspicion": [round(float(v), 4) for v in suspicion], "slice_indices": indices,
        "top_slices": [{"index": indices[int(i)], "suspicion": round(float(suspicion[int(i)]), 4)} for i in order],
        "box": box, "location": describe_location(task, box) if not is_normal else "-",
        "model": meta["arch_label"], "dataset": meta["dataset"], "source": meta["source"], "system": meta.get("system_label", ""),
        "metrics": meta.get("test_mean_sd_3seeds", {}), "system_metrics": meta.get("test_system", {}), "study_metrics": meta.get("test_study_level", {}), "n_test": meta.get("n_test"), "cam": cam,
    }


def catalog() -> list[dict]:
    """Ringkasan model untuk ditampilkan di UI (metrik test nyata dari notebook 05/09)."""
    rows = []
    for task, meta in registry().items():
        m = meta.get("test_mean_sd_3seeds", {})
        system = meta.get("test_system", {})
        sens = {row.get("class"): row.get("sensitivity") for row in meta.get("per_class", [])}
        rows.append({"task": task, "title": meta["title"], "model": meta["arch_label"], "dataset": meta["dataset"],
                     "system": meta.get("system_label", ""),
                     "f1": system.get("f1_macro", m.get("f1_macro", {}).get("mean")), "f1_sd": None if system else m.get("f1_macro", {}).get("sd"),
                     "acc": system.get("accuracy", m.get("accuracy", {}).get("mean")),
                     "auc": system.get("auc_macro", m.get("auc_macro", {}).get("mean")),
                     "acc_study": meta.get("test_study_level", {}).get("accuracy"),
                     "classes": [labels.disease(c)["name"] for c in meta["classes"]],
                     "diseases": [{"name": labels.disease(c)["name"], "icd10": labels.disease(c)["icd10"], "sensitivity": sens.get(c)}
                                  for c in meta["classes"] if not labels.disease(c)["normal"]]})
    return rows


def model_paths() -> list[Path]:
    return sorted(SPECIALIST_DIR.glob("*.pt"))
