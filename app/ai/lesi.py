"""Bantu deteksi lesi: detektor YOLO11s (ONNX, CPU) per dataset, tanpa Ultralytics/torch saat inferensi.

Pra-pemrosesan meniru konversi data latih (lesi_kerja/scripts): window CT per dataset atau normalisasi persentil MRI,
letterbox ke 512 × 512 dengan padding hitam di tengah. Keluaran ONNX adalah kepala YOLO mentah (1, 4 + nc, 5376):
cx, cy, w, h dalam piksel input dan skor kelas (sudah sigmoid). Dekode dan NMS di bawah ini sama dengan
ultralytics.utils.nms.non_max_suppression (satu label per kotak, NMS per kelas, max_det 300).

Hasilnya alat bantu deteksi, bukan diagnosis: kinerja uji (mAP50) sangat bervariasi antardetektor, lihat docs/KETERBATASAN.md.
"""
from __future__ import annotations

import json
import logging
import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from ..config import get_settings

log = logging.getLogger("eco.lesi")
IMGSZ = 512
MAX_WH = 7680  # offset kelas pada NMS per kelas (Ultralytics)
MAX_NMS = 30000
MAX_DET = 300
TOP_K = 12  # jumlah kotak teratas yang disimpan per pemeriksaan

# render: "brain_rgb" (3 window CT kepala), "mri" (persentil 0,5–99,5 piksel > 0), atau (WL, WW) untuk window CT abu-abu.
# ap50: AP50 per kelas pada split uji (Ultralytics val, conf 0,001, IoU 0,7) dari model yang dipasang.
# gate: model klasifikasi yang memicu detektor ini; None = kelas abnormal apa pun, set = hanya kelas itu.
DETECTORS: dict[str, dict] = {
    "bhsd": {
        "title": "Perdarahan intrakranial", "dataset": "BHSD (CT kepala)", "render": "brain_rgb",
        "classes": ["epidural", "intraparenchymal", "intraventricular", "subarachnoid", "subdural"],
        "names": {"epidural": "Perdarahan epidural", "intraparenchymal": "Perdarahan intraparenkim",
                  "intraventricular": "Perdarahan intraventrikular", "subarachnoid": "Perdarahan subaraknoid",
                  "subdural": "Perdarahan subdural"},
        "short": {"epidural": "Epidural", "intraparenchymal": "Intraparenkim", "intraventricular": "Intraventrikular",
                  "subarachnoid": "Subaraknoid", "subdural": "Subdural"},
        "ap50": {"epidural": 0.166, "intraparenchymal": 0.589, "intraventricular": 0.462, "subarachnoid": 0.157, "subdural": 0.343},
        "map50": 0.3435, "gate": {"stroke_ct": None},
    },
    "aisd": {
        "title": "Infark iskemik akut", "dataset": "AISD (CT kepala)", "render": (40, 80),
        "classes": ["infarct"], "names": {"infarct": "Infark iskemik akut"}, "short": {"infarct": "Infark"},
        "ap50": {"infarct": 0.346}, "map50": 0.3463, "gate": {"stroke_ct": None},
    },
    "d6": {
        "title": "Tumor otak", "dataset": "Figshare brain tumor (MRI T1 kontras)", "render": "mri",
        "classes": ["meningioma", "glioma", "pituitary"],
        "names": {"meningioma": "Meningioma", "glioma": "Glioma", "pituitary": "Tumor hipofisis"},
        "short": {"meningioma": "Meningioma", "glioma": "Glioma", "pituitary": "Hipofisis"},
        "ap50": {"meningioma": 0.967, "glioma": 0.737, "pituitary": 0.935}, "map50": 0.8795, "gate": {"brain_tumor_mri": None},
    },
    "lidc": {
        "title": "Nodul paru", "dataset": "LIDC-IDRI (CT thorax)", "render": (-600, 1500),
        "classes": ["nodule"], "names": {"nodule": "Nodul paru"}, "short": {"nodule": "Nodul"},
        "ap50": {"nodule": 0.705}, "map50": 0.7045, "gate": {"lung_cancer_ct": None},
    },
    "covid": {
        "title": "Lesi pneumonia COVID-19", "dataset": "COVID-19-CT-Seg (CT thorax)", "render": (-600, 1500),
        "classes": ["covid_infection"], "names": {"covid_infection": "Lesi pneumonia COVID-19"},
        "short": {"covid_infection": "COVID-19"}, "ap50": {"covid_infection": 0.599}, "map50": 0.5992, "gate": {"covid_ct": None},
    },
    "kits23": {
        "title": "Tumor dan kista ginjal", "dataset": "KiTS23 (CT abdomen)", "render": (40, 400),
        "classes": ["tumor", "cyst"], "names": {"tumor": "Tumor ginjal", "cyst": "Kista ginjal"},
        "short": {"tumor": "Tumor", "cyst": "Kista"}, "ap50": {"tumor": 0.672, "cyst": 0.230}, "map50": 0.4507,
        "gate": {"kidney_ct4": {"Tumor", "Cyst"}},
    },
    "kssd": {
        "title": "Batu ginjal", "dataset": "KSSD2025 (CT abdomen)", "render": (40, 400),
        "classes": ["stone"], "names": {"stone": "Batu ginjal"}, "short": {"stone": "Batu"},
        "ap50": {"stone": 0.952}, "map50": 0.9517, "gate": {"kidney_stone_ct": None, "kidney_ct4": {"Stone"}},
    },
}

# (modalitas, region) → detektor; wilayah lain tetap memakai kotak sorotan Grad-CAM.
ROUTES: dict[tuple[str, str], list[str]] = {
    ("CT", "kepala"): ["bhsd", "aisd"],
    ("MRI", "kepala"): ["d6"],
    ("CT", "thorax"): ["lidc", "covid"],
    ("CT", "ginjal"): ["kits23", "kssd"],
    ("CT", "abdomen"): ["kits23", "kssd"],
}

# Window pratinjau 8-bit per region (app.imaging.CT_WINDOWS) — dipakai untuk memperkirakan HU bila data asli tidak ada.
_PREVIEW_WINDOW = {"kepala": (40, 80), "thorax": (-600, 1500)}
_DEFAULT_PREVIEW_WINDOW = (40, 400)


def model_dir() -> Path:
    return get_settings().lesi_dir


@lru_cache
def model_info() -> dict:
    try:
        return json.loads((model_dir() / "model_info.json").read_text()).get("datasets", {})
    except Exception:
        return {}


def available(name: str) -> bool:
    if name not in DETECTORS or not (model_dir() / f"{name}.onnx").is_file():
        return False
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def route(modality: str, region: str) -> list[str]:
    return list(ROUTES.get((modality, region), []))


def planned(modality: str, region: str) -> list[str]:
    """Detektor yang berlaku dan terpasang untuk satu pemeriksaan."""
    if not get_settings().lesi_enabled:
        return []
    return [d for d in route(modality, region) if available(d)]


def gate(name: str, spec: dict[str, dict]) -> tuple[bool, str]:
    """Putuskan apakah detektor dijalankan berdasarkan hasil model klasifikasi (spec: task → details).

    Detektor berjalan bila salah satu model pemicunya menemukan kelas abnormal yang relevan, atau bila tidak ada model
    pemicu yang selesai (detektor menjadi satu-satunya bantuan lokalisasi). LESI_GATE=false menjalankan selalu.
    """
    triggers = DETECTORS[name]["gate"]
    done = {t: spec[t] for t in triggers if spec.get(t)}
    if not get_settings().lesi_gate or not done:
        return True, ""
    for task, details in done.items():
        wanted = triggers[task]
        if not details.get("normal") and (wanted is None or details.get("class") in wanted):
            return True, ""
    titles = ", ".join(d.get("title", t) for t, d in done.items())
    return False, f"model klasifikasi ({titles}) tidak menemukan kelainan yang relevan"


# ---------- pra-pemrosesan ----------

def window(a: np.ndarray, wl: float, ww: float) -> np.ndarray:
    lo, hi = wl - ww / 2.0, wl + ww / 2.0
    return (np.clip((a.astype(np.float32) - lo) / (hi - lo), 0, 1) * 255).round().astype(np.uint8)


def brain_rgb(hu: np.ndarray) -> np.ndarray:
    """Tiga window CT kepala seperti data latih BHSD: otak 40/80, stroke 32/8, subdural 80/200."""
    return np.dstack([window(hu, 40, 80), window(hu, 32, 8), window(hu, 80, 200)])


def mri_norm(a: np.ndarray, lo_p: float = 0.5, hi_p: float = 99.5) -> np.ndarray:
    a = a.astype(np.float32)
    nz = a[a > 0]
    if nz.size < 100:
        nz = a.ravel()
    lo, hi = np.percentile(nz, [lo_p, hi_p])
    if hi <= lo:
        hi = lo + 1
    return (np.clip((a - lo) / (hi - lo), 0, 1) * 255).round().astype(np.uint8)


def _gray(preview: np.ndarray) -> np.ndarray:
    if preview.ndim == 2:
        return preview
    if np.array_equal(preview[..., 0], preview[..., 1]) and np.array_equal(preview[..., 1], preview[..., 2]):
        return preview[..., 0]
    return cv2.cvtColor(np.ascontiguousarray(preview[..., :3]), cv2.COLOR_RGB2GRAY)


def render(name: str, preview: np.ndarray, raw: np.ndarray | None = None, region: str = "") -> tuple[np.ndarray, bool]:
    """Citra masukan detektor (H × W × 3 uint8, urutan kanal RGB) dan tanda apakah memakai perkiraan dari pratinjau 8-bit.

    raw = nilai asli slice (HU untuk CT, intensitas MRI) bila tersedia (DICOM/NIfTI); selain itu dipakai pratinjau 8-bit,
    yang untuk CT sudah ber-window sesuai region (kepala 40/80, thorax −600/1500, lainnya 40/400).
    """
    mode = DETECTORS[name]["render"]
    approx = False
    if mode == "brain_rgb":
        if raw is not None:
            image = brain_rgb(raw)
        else:
            # perkiraan HU dari pratinjau ber-window kepala 40/80 (kanal 80/200 terpotong di atas 80 HU);
            # citra berwarna (mis. PNG format BHSD) memakai kanal merah yang memang window 40/80
            wl, ww = _PREVIEW_WINDOW["kepala"]
            gray = preview[..., 0] if preview.ndim == 3 else preview
            hu = gray.astype(np.float32) / 255.0 * ww + (wl - ww / 2.0)
            image, approx = brain_rgb(hu), True
        return image, approx
    if mode == "mri":
        gray = mri_norm(raw if raw is not None else _gray(preview))
    elif raw is not None:
        gray = window(raw, *mode)
    else:
        # tanpa nilai asli tidak bisa di-window ulang: pratinjau dipakai apa adanya
        gray = _gray(preview)
        approx = _PREVIEW_WINDOW.get(region, _DEFAULT_PREVIEW_WINDOW) != tuple(mode)
    return np.repeat(gray[..., None], 3, axis=2), approx


def letterbox(img: np.ndarray, size: int = IMGSZ) -> tuple[np.ndarray, float, int, int]:
    """Sama dengan lesi_common.letterbox: sisi terpanjang → size, padding 0 di tengah. Kembalikan (citra, skala, padx, pady)."""
    h, w = img.shape[:2]
    s = size / max(h, w)
    nh, nw = max(1, round(h * s)), max(1, round(w * s))
    interp = cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR
    resized = cv2.resize(img, (nw, nh), interpolation=interp)
    out = np.zeros((size, size) + img.shape[2:], dtype=img.dtype)
    py, px = (size - nh) // 2, (size - nw) // 2
    out[py:py + nh, px:px + nw] = resized.reshape((nh, nw) + img.shape[2:])
    return out, s, px, py


def to_tensor(img: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(img.transpose(2, 0, 1)[None].astype(np.float32) / 255.0)


# ---------- dekode + NMS (setara Ultralytics) ----------

def nms(boxes: np.ndarray, scores: np.ndarray, iou: float) -> np.ndarray:
    """NMS serakah seperti torchvision.ops.nms: urut skor menurun, buang kotak dengan IoU > iou."""
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = np.argsort(-scores, kind="stable")
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        rest = order[1:]
        w = np.clip(np.minimum(x2[i], x2[rest]) - np.maximum(x1[i], x1[rest]), 0, None)
        h = np.clip(np.minimum(y2[i], y2[rest]) - np.maximum(y1[i], y1[rest]), 0, None)
        inter = w * h
        union = areas[i] + areas[rest] - inter
        ratio = np.divide(inter, union, out=np.zeros_like(inter), where=union > 0)
        order = rest[ratio <= iou]
    return np.asarray(keep, dtype=np.int64)


def decode(output: np.ndarray, conf: float = 0.25, iou: float = 0.7, max_det: int = MAX_DET) -> np.ndarray:
    """Keluaran mentah (1, 4 + nc, N) → array (k, 6): x1, y1, x2, y2, skor, kelas dalam koordinat input 512."""
    pred = np.asarray(output, dtype=np.float32)
    pred = pred[0] if pred.ndim == 3 else pred
    pred = pred.T  # (N, 4 + nc)
    scores_all = pred[:, 4:]
    if scores_all.shape[1] == 0:
        return np.zeros((0, 6), np.float32)
    cls = scores_all.argmax(1)
    score = scores_all[np.arange(len(pred)), cls]
    keep = score > conf
    pred, score, cls = pred[keep], score[keep], cls[keep]
    if not len(pred):
        return np.zeros((0, 6), np.float32)
    cx, cy, w, h = pred[:, 0], pred[:, 1], pred[:, 2], pred[:, 3]
    boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], 1)
    order = np.argsort(-score, kind="stable")[:MAX_NMS]
    boxes, score, cls = boxes[order], score[order], cls[order]
    picked = nms(boxes + cls[:, None].astype(np.float32) * MAX_WH, score, iou)[:max_det]
    return np.concatenate([boxes[picked], score[picked, None], cls[picked, None].astype(np.float32)], 1)


def unletterbox(det: np.ndarray, scale: float, px: int, py: int, shape: tuple[int, int]) -> np.ndarray:
    """Kotak di ruang 512 → piksel citra asal (dibatasi ke tepi citra)."""
    out = det.copy()
    h, w = shape
    out[:, [0, 2]] = ((out[:, [0, 2]] - px) / scale).clip(0, w)
    out[:, [1, 3]] = ((out[:, [1, 3]] - py) / scale).clip(0, h)
    return out


# ---------- sesi ONNX Runtime ----------

_lock = threading.Lock()


@lru_cache(maxsize=None)
def session(name: str):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, get_settings().lesi_threads)
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    # utas menganggur tidak berputar memakan CPU (server dipakai bersama)
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(str(model_dir() / f"{name}.onnx"), options, providers=["CPUExecutionProvider"])


def infer(name: str, image: np.ndarray, conf: float, iou: float) -> np.ndarray:
    """Satu citra (H × W × 3 uint8 RGB) → deteksi (k, 6) dalam piksel citra."""
    boxed, scale, px, py = letterbox(image)
    sess = session(name)
    with _lock:
        output = sess.run(None, {sess.get_inputs()[0].name: to_tensor(boxed)})[0]
    return unletterbox(decode(output, conf, iou), scale, px, py, image.shape[:2])


def pick_slices(count: int, limit: int, focus: list[int] | None = None) -> list[int]:
    """Slice yang diperiksa: semua bila ≤ limit, selain itu merata + slice tercurigai model klasifikasi (± 1)."""
    if count <= 0:
        return []
    limit = max(1, limit)
    if count <= limit:
        return list(range(count))
    chosen = {int(round(v)) for v in np.linspace(0, count - 1, limit)}
    for index in focus or []:
        for k in (index - 1, index, index + 1):
            if 0 <= k < count:
                chosen.add(k)
    return sorted(chosen)


def detect(names: list[str], indices: list[int], load, region: str = "", conf: float | None = None,
           iou: float | None = None, top_k: int = TOP_K) -> dict:
    """Jalankan detektor pada slice terpilih. load(i) → (pratinjau RGB uint8, nilai asli float32 atau None).

    Mengembalikan ringkasan siap disimpan: deteksi teratas (koordinat ternormalisasi 0–1), ringkasan per kelas, dan model.
    """
    settings = get_settings()
    conf = settings.lesi_conf if conf is None else conf
    iou = settings.lesi_iou if iou is None else iou
    found: list[dict] = []
    approx = set()
    for index in indices:
        preview, raw = load(index)
        h, w = preview.shape[:2]
        for name in names:
            image, rough = render(name, preview, raw, region)
            if rough:
                approx.add(name)
            spec = DETECTORS[name]
            for x1, y1, x2, y2, score, c in infer(name, image, conf, iou):
                cls = spec["classes"][int(c)]
                found.append({"i": int(index), "det": name, "cls": cls, "label": spec["names"][cls], "short": spec["short"][cls],
                              "conf": round(float(score), 4), "x": round(float(x1) / w, 4), "y": round(float(y1) / h, 4),
                              "w": round(float(x2 - x1) / w, 4), "h": round(float(y2 - y1) / h, 4)})
    found.sort(key=lambda d: -d["conf"])
    classes: dict[str, dict] = {}
    for item in found:
        key = f"{item['det']}:{item['cls']}"
        entry = classes.setdefault(key, {"det": item["det"], "cls": item["cls"], "label": item["label"], "conf": item["conf"],
                                         "slice": item["i"], "slices": set()})
        entry["slices"].add(item["i"])
    summary = [dict(v, slices=len(v["slices"]), ap50=DETECTORS[v["det"]]["ap50"].get(v["cls"])) for v in classes.values()]
    info = model_info()
    models = [{"name": n, "title": DETECTORS[n]["title"], "dataset": DETECTORS[n]["dataset"],
               "map50": info.get(n, {}).get("test_map50", DETECTORS[n]["map50"]),
               "ap50": DETECTORS[n]["ap50"]} for n in names]
    return {"detections": found[:top_k], "total": len(found), "classes": summary, "models": models,
            "slices_analyzed": len(indices), "slice_indices": list(indices), "conf": conf, "iou": iou,
            "approx": sorted(approx), "engine": "YOLO11s (ONNX Runtime, CPU)"}
