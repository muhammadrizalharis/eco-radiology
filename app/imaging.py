"""Konversi berkas CT/MRI (DICOM, NIfTI, ZIP, JPG/PNG) menjadi slice preview 8-bit untuk viewer & AI.

Untuk DICOM dan NIfTI, nilai asli tiap piksel (HU untuk CT, sesudah RescaleSlope/Intercept) juga disimpan
sebagai PNG 16-bit agar penampil dapat mengatur window/level, mengukur, dan membaca nilai piksel.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .photo import CAMERA_NAME, has_camera_exif, prepare_photo

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
MAX_ZIP_MEMBERS = 5000
MAX_ZIP_TOTAL = 4 * 1024**3
MAX_SIDE = 1024

# (window width, window level) CT dalam HU per region.
CT_WINDOWS = {
    "kepala": (80, 40),
    "thorax": (1500, -600),
    "tulang_belakang": (1800, 400),
    "muskuloskeletal": (1800, 400),
}
CT_DEFAULT_WINDOW = (400, 40)

SAFE_DICOM_TAGS = [
    "Modality", "StudyDescription", "SeriesDescription", "BodyPartExamined", "Manufacturer",
    "ManufacturerModelName", "SliceThickness", "KVP", "ContrastBolusAgent", "MagneticFieldStrength",
    "SequenceName", "ProtocolName",
]


@dataclass
class Frame:
    pixels: np.ndarray                 # preview 8-bit (dipakai AI, thumbnail, dan penampil versi lama)
    raw: np.ndarray | None = None      # nilai asli; int16 bila bulat (HU), selain itu float32
    info: dict = field(default_factory=dict)  # ps (mm baris, kolom), th, loc, wc, ww, inv


@dataclass
class Slice:
    pixels: np.ndarray
    series: int
    raw: np.ndarray | None = None
    info: dict = field(default_factory=dict)


@dataclass
class ConversionResult:
    slices: list[Slice] = field(default_factory=list)
    series: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    viewer_series: list[dict] = field(default_factory=list)


def detect_kind(name: str, head: bytes) -> str:
    lower = name.lower()
    if lower.endswith(".nii") or lower.endswith(".nii.gz"):
        return "nifti"
    if lower.endswith(".zip") or head[:4] == b"PK\x03\x04":
        return "zip"
    if lower.endswith(".pdf") or head[:4] == b"%PDF":
        return "pdf"
    if len(head) >= 132 and head[128:132] == b"DICM":
        return "dicom"
    if lower.endswith(".dcm") or lower.endswith(".dicom") or lower.endswith(".ima"):
        return "dicom"
    if Path(lower).suffix in IMAGE_EXT:
        return "image"
    return "other"


def window_to_uint8(data: np.ndarray, width: float, level: float) -> np.ndarray:
    low, high = level - width / 2, level + width / 2
    scaled = (np.clip(data.astype(np.float32), low, high) - low) / max(high - low, 1e-6)
    return (scaled * 255).round().astype(np.uint8)


def percentile_to_uint8(data: np.ndarray, low_q: float = 0.5, high_q: float = 99.5,
                        bounds: tuple[float, float] | None = None) -> np.ndarray:
    data = data.astype(np.float32)
    if bounds is None:
        finite = data[np.isfinite(data)]
        if finite.size == 0:
            return np.zeros(data.shape, dtype=np.uint8)
        bounds = (float(np.percentile(finite, low_q)), float(np.percentile(finite, high_q)))
    low, high = bounds
    if high <= low:
        high = low + 1.0
    return ((np.clip(data, low, high) - low) / (high - low) * 255).round().astype(np.uint8)


def _limit_size(pixels: np.ndarray) -> np.ndarray:
    height, width = pixels.shape[:2]
    if max(height, width) <= MAX_SIDE:
        return pixels
    scale = MAX_SIDE / max(height, width)
    image = Image.fromarray(pixels)
    image = image.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.BILINEAR)
    return np.asarray(image)


def _limit_raw(raw: np.ndarray, shape: tuple[int, ...], info: dict) -> np.ndarray:
    """Samakan ukuran data asli dengan preview 8-bit; jarak piksel ikut disesuaikan."""
    height, width = shape[:2]
    if raw.shape[:2] == (height, width):
        return raw
    if info.get("ps"):
        info["ps"] = [info["ps"][0] * raw.shape[0] / height, info["ps"][1] * raw.shape[1] / width]
    resized = np.asarray(Image.fromarray(raw.astype(np.float32)).resize((width, height), Image.BILINEAR))
    return resized.round().astype(np.int16) if raw.dtype == np.int16 else resized.astype(np.float32)


def as_raw(values: np.ndarray) -> np.ndarray:
    """Simpan hemat: int16 bila semua nilai bulat dan muat (HU CT), selain itu float32."""
    values = np.asarray(values)
    finite = np.isfinite(values)
    if not finite.all():
        values = np.where(finite, values, 0)
    if values.size and values.min() >= -32768 and values.max() <= 32767 and np.array_equal(values, np.round(values)):
        return values.astype(np.int16)
    return values.astype(np.float32)


def hf_mapping(raws: list[np.ndarray]) -> dict:
    """Pemetaan nilai asli → PNG 16-bit tak bertanda: nilai = simpanan × slope + intercept."""
    if all(r.dtype == np.int16 for r in raws):
        return {"slope": 1.0, "intercept": -32768.0}
    low = min(float(r.min()) for r in raws)
    high = max(float(r.max()) for r in raws)
    return {"slope": (high - low) / 65535 if high > low else 1.0, "intercept": low}


def auto_window(raws: list[np.ndarray]) -> list[float]:
    """Window bawaan [level, width] dari persentil 0,5–99,5 seri."""
    step = max(1, len(raws) // 32)
    sample = np.concatenate([r[::4, ::4].ravel() for r in raws[::step]]).astype(np.float32)
    low, high = (float(v) for v in np.percentile(sample, [0.5, 99.5])) if sample.size else (0.0, 1.0)
    if high <= low:
        high = low + 1.0
    return [round((low + high) / 2, 3), round(high - low, 3)]


def to_png16(raw: np.ndarray, mapping: dict) -> bytes:
    stored = np.clip(np.round((raw.astype(np.float64) - mapping["intercept"]) / mapping["slope"]), 0, 65535).astype(np.uint16)
    buffer = io.BytesIO()
    Image.fromarray(stored).save(buffer, format="PNG", compress_level=6)
    return buffer.getvalue()


def _sample_indices(count: int, limit: int) -> list[int]:
    if count <= limit:
        return list(range(count))
    return sorted({int(round(x)) for x in np.linspace(0, count - 1, limit)})


def ct_window(region: str) -> tuple[int, int]:
    return CT_WINDOWS.get(region, CT_DEFAULT_WINDOW)


# ---------- gambar biasa ----------

def read_image(path: Path) -> tuple[np.ndarray, bool]:
    """Mengembalikan (piksel, berasal_dari_kamera?). Asal kamera dikenali dari data pemotretan pada EXIF."""
    with Image.open(path) as opened:
        opened.load()
        camera = has_camera_exif(opened)
        image = ImageOps.exif_transpose(opened)  # foto HP potret: putar sesuai orientasi EXIF
        if image.mode in {"I;16", "I;16B", "I", "F"}:
            return percentile_to_uint8(np.asarray(image)), camera
        rgb = np.asarray(image.convert("RGB"))
    if np.array_equal(rgb[..., 0], rgb[..., 1]) and np.array_equal(rgb[..., 1], rgb[..., 2]):
        return rgb[..., 0].copy(), camera
    return rgb, camera


def load_image(path: Path) -> np.ndarray:
    return read_image(path)[0]


# ---------- DICOM ----------

def _dicom_sort_key(ds) -> tuple:
    try:
        position = [float(v) for v in ds.ImagePositionPatient]
        orientation = [float(v) for v in ds.ImageOrientationPatient]
        normal = np.cross(orientation[:3], orientation[3:])
        return (0, float(np.dot(normal, position)))
    except Exception:
        return (1, float(getattr(ds, "InstanceNumber", 0) or 0))


def _first_float(value) -> float | None:
    try:
        if value is None or value == "":
            return None
        if not isinstance(value, (str, bytes)) and hasattr(value, "__len__"):
            value = value[0]
        number = float(value)
        return number if np.isfinite(number) else None
    except Exception:
        return None


def _dicom_info(ds) -> dict:
    """Data teknis non-identitas per slice untuk penampil."""
    info: dict = {}
    spacing = getattr(ds, "PixelSpacing", None) or getattr(ds, "ImagerPixelSpacing", None)
    try:
        row, col = float(spacing[0]), float(spacing[1])
        if row > 0 and col > 0:
            info["ps"] = [row, col]
    except Exception:
        pass
    for key, tag in (("th", "SliceThickness"), ("wc", "WindowCenter"), ("ww", "WindowWidth")):
        value = _first_float(getattr(ds, tag, None))
        if value is not None:
            info[key] = round(value, 3)
    location = _first_float(getattr(ds, "SliceLocation", None))
    if location is None:
        key = _dicom_sort_key(ds)
        location = key[1] if key[0] == 0 else None
    if location is not None:
        info["loc"] = round(location, 3)
    if str(getattr(ds, "PhotometricInterpretation", "")).upper() == "MONOCHROME1":
        info["inv"] = True
    return info


def _dicom_frames(ds, modality: str, region: str, keep_raw: bool = True) -> list[Frame]:
    from pydicom.pixels import apply_modality_lut

    array = ds.pixel_array
    samples = int(getattr(ds, "SamplesPerPixel", 1) or 1)
    frames_count = int(getattr(ds, "NumberOfFrames", 1) or 1)
    info = _dicom_info(ds)
    if samples == 3:
        frames = array if frames_count > 1 else array[None]
        return [Frame(np.ascontiguousarray(f.astype(np.uint8) if f.dtype != np.uint8 else f), None, dict(info)) for f in frames]
    frames = array if frames_count > 1 and array.ndim == 3 else array[None]
    output = []
    for frame in frames:
        values = apply_modality_lut(frame, ds).astype(np.float32)
        if modality == "CT" or str(getattr(ds, "Modality", "")).upper() == "CT":
            width, level = ct_window(region)
            pixels = window_to_uint8(values, width, level)
        else:
            pixels = percentile_to_uint8(values)
        if info.get("inv"):
            pixels = 255 - pixels
        output.append(Frame(pixels, as_raw(values) if keep_raw else None, dict(info)))
    return output


def convert_dicoms(paths: list[Path], modality: str, region: str, result: ConversionResult,
                   keep_raw: bool = True) -> list[tuple[str, list[Frame], dict]]:
    import pydicom

    series: dict[str, list] = {}
    descriptions: dict[str, str] = {}
    for path in paths:
        try:
            ds = pydicom.dcmread(path, force=True)
        except Exception:
            result.skipped.append(path.name)
            continue
        if "PixelData" not in ds:
            continue
        uid = str(getattr(ds, "SeriesInstanceUID", "") or "tanpa-seri")
        series.setdefault(uid, []).append(ds)
        descriptions.setdefault(uid, str(getattr(ds, "SeriesDescription", "") or ""))
        if not result.meta.get("dicom"):
            result.meta["dicom"] = {tag: str(getattr(ds, tag)) for tag in SAFE_DICOM_TAGS if getattr(ds, tag, None) not in (None, "")}
    converted = []
    for uid, datasets in sorted(series.items(), key=lambda item: -len(item[1])):
        datasets.sort(key=_dicom_sort_key)
        frames: list[Frame] = []
        series_modality = str(getattr(datasets[0], "Modality", "") or modality).upper()
        for ds in datasets:
            try:
                frames.extend(_dicom_frames(ds, modality, region, keep_raw))
            except Exception as exc:
                result.skipped.append(f"{getattr(ds, 'filename', 'dicom')}: {exc}")
            # data piksel sudah dikonversi; lepaskan agar memori worker tidak berlipat
            for tag in ("PixelData", "FloatPixelData", "DoubleFloatPixelData"):
                if tag in ds:
                    del ds[tag]
            if getattr(ds, "_pixel_array", None) is not None:
                ds._pixel_array = None
        if frames:
            is_ct = series_modality == "CT" or (modality == "CT" and series_modality in {"", "OT"})
            extra = {"modality": series_modality, "unit": "HU" if is_ct else "", "desc": descriptions.get(uid, "")}
            if is_ct:
                width, level = ct_window(region)
                extra["wl0"] = [level, width]
            converted.append((descriptions.get(uid) or f"Seri DICOM ({len(frames)} slice)", frames, extra))
    return converted


# ---------- NIfTI ----------

def convert_nifti(path: Path, modality: str, region: str, keep_raw: bool = True) -> tuple[list[Frame], dict]:
    import nibabel as nib

    image = nib.as_closest_canonical(nib.load(str(path)))
    zooms = [float(z) for z in image.header.get_zooms()[:3]] + [0.0, 0.0, 0.0]
    data = np.asanyarray(image.dataobj)
    if data.ndim == 4:
        data = data[..., 0]
    if data.ndim == 2:
        data = data[..., None]
    data = data.astype(np.float32)
    is_ct = modality == "CT" and float(np.nanmin(data)) < -500
    bounds = None
    if not is_ct:
        finite = data[np.isfinite(data)]
        bounds = (float(np.percentile(finite, 0.5)), float(np.percentile(finite, 99.5))) if finite.size else (0.0, 1.0)
    frames = []
    for index in range(data.shape[2]):
        # RAS+ → tampilan radiologis: anterior di atas, kanan pasien di kiri layar.
        axial = data[:, :, index].T[::-1, ::-1]
        info: dict = {}
        if zooms[0] > 0 and zooms[1] > 0:
            info["ps"] = [zooms[1], zooms[0]]
        if zooms[2] > 0:
            info["th"] = round(zooms[2], 3)
        info["loc"] = round(float(image.affine[2] @ np.array([0, 0, index, 1])), 3)
        if is_ct:
            width, level = ct_window(region)
            pixels = window_to_uint8(axial, width, level)
        else:
            pixels = percentile_to_uint8(axial, bounds=bounds)
        frames.append(Frame(pixels, as_raw(np.ascontiguousarray(axial)) if keep_raw else None, info))
    extra = {"modality": modality, "unit": "HU" if is_ct else ""}
    if is_ct:
        width, level = ct_window(region)
        extra["wl0"] = [level, width]
    elif bounds:
        extra["wl0"] = [round((bounds[0] + bounds[1]) / 2, 3), round(max(bounds[1] - bounds[0], 1e-3), 3)]
    return frames, extra


# ---------- ZIP ----------

def extract_zip(path: Path, target: Path) -> list[Path]:
    extracted = []
    total = 0
    with zipfile.ZipFile(path) as archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        if len(members) > MAX_ZIP_MEMBERS:
            raise ValueError(f"ZIP berisi lebih dari {MAX_ZIP_MEMBERS} berkas")
        for index, member in enumerate(members):
            name = Path(member.filename).name
            if not name or name.startswith(".") or "__MACOSX" in member.filename:
                continue
            total += member.file_size
            if total > MAX_ZIP_TOTAL:
                raise ValueError("Isi ZIP terlalu besar")
            out = target / f"{index:05d}_{name}"
            with archive.open(member) as source, out.open("wb") as sink:
                while chunk := source.read(1 << 20):
                    sink.write(chunk)
            extracted.append(out)
    return extracted


def convert_files(paths: list[Path], modality: str, region: str, workdir: Path, max_slices: int = 600,
                  keep_raw: bool = True) -> ConversionResult:
    result = ConversionResult()
    queue = list(paths)
    dicoms: list[Path] = []
    groups: list[tuple[str, list[Frame], dict]] = []
    while queue:
        path = queue.pop(0)
        with path.open("rb") as handle:
            head = handle.read(132)
        kind = detect_kind(path.name, head)
        try:
            if kind == "zip":
                folder = workdir / f"zip_{len(queue)}_{path.stem}"
                folder.mkdir(parents=True, exist_ok=True)
                queue.extend(extract_zip(path, folder))
            elif kind == "dicom":
                dicoms.append(path)
            elif kind == "nifti":
                frames, extra = convert_nifti(path, modality, region, keep_raw)
                groups.append((f"NIfTI {path.name}", frames, extra))
            elif kind == "image":
                pixels, camera = read_image(path)
                frame, cropped, found = prepare_photo(pixels)
                if cropped:
                    result.meta["photo_cropped"] = result.meta.get("photo_cropped", 0) + 1
                if not found:
                    result.meta["photo_no_scan"] = result.meta.get("photo_no_scan", 0) + 1
                # Foto kamera: data pemotretan pada EXIF, berkas dari tombol kamera, atau foto layar berwarna yang dikenali di atas.
                # Hanya dicatat untuk peringatan di antarmuka; pra-pemrosesan citra tidak berubah.
                if camera or cropped or CAMERA_NAME.search(path.name):
                    result.meta["camera_photos"] = result.meta.get("camera_photos", 0) + 1
                groups.append((path.name, [Frame(frame)], {}))
            elif kind == "other" and len(head) >= 132 and head[128:132] == b"DICM":
                dicoms.append(path)
        except Exception as exc:
            result.skipped.append(f"{path.name}: {exc}")
    if dicoms:
        groups = convert_dicoms(dicoms, modality, region, result, keep_raw) + groups

    # Gambar tunggal berurutan digabung menjadi satu seri agar viewer rapi.
    merged: list[tuple[str, list[Frame], dict]] = []
    singles: list[Frame] = []
    for name, frames, extra in groups:
        if len(frames) == 1 and not name.startswith(("Seri", "NIfTI")) and frames[0].raw is None:
            singles.extend(frames)
        else:
            merged.append((name, frames, extra))
    if singles:
        merged.append(("Gambar unggahan", singles, {}))

    total = sum(len(frames) for _, frames, _ in merged)
    keep = set(_sample_indices(total, max_slices))
    position = 0
    for series_index, (name, frames, extra) in enumerate(merged):
        start = len(result.slices)
        for frame in frames:
            if position in keep:
                pixels = _limit_size(frame.pixels)
                raw = _limit_raw(frame.raw, pixels.shape, frame.info) if frame.raw is not None else None
                result.slices.append(Slice(pixels, series_index, raw, frame.info))
            position += 1
        result.series.append({"name": name, "start": start, "count": len(result.slices) - start, "original": len(frames)})
        kept = result.slices[start:]
        entry = {"name": name, "start": start, "count": len(kept), "modality": extra.get("modality") or modality,
                 "unit": extra.get("unit", ""), "desc": extra.get("desc", ""), "wl0": extra.get("wl0"), "hf": None}
        raws = [s.raw for s in kept if s.raw is not None]
        if raws and len(raws) == len(kept):
            entry["hf"] = hf_mapping(raws)
            if not entry["wl0"]:
                entry["wl0"] = auto_window(raws)
        else:
            for item in kept:
                item.raw = None
        result.viewer_series.append(entry)
    result.meta["sampled"] = total > max_slices
    result.meta["original_slices"] = total
    return result


def _tidy(value):
    """Bulatkan angka float32 (mis. 0.6000000238) agar viewer.json ringkas dan rapi."""
    if isinstance(value, (list, tuple)):
        return [_tidy(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return round(float(value), 5)
    return value


def viewer_info(result: ConversionResult) -> dict:
    """Isi viewer.json: data teknis seri dan slice (tanpa identitas pasien)."""
    slices = []
    for item in result.slices:
        entry = {"s": item.series}
        for key, value in item.info.items():
            if key in {"ps", "th", "loc", "wc", "ww", "inv"}:
                entry[key] = _tidy(value)
        entry["hf"] = item.raw is not None
        slices.append(entry)
    return {"version": 1, "series": result.viewer_series, "slices": slices}


def to_png(pixels: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(pixels).save(buffer, format="PNG", optimize=False, compress_level=6)
    return buffer.getvalue()


def to_thumbnail(pixels: np.ndarray, size: int = 320) -> bytes:
    image = Image.fromarray(pixels).convert("RGB")
    image.thumbnail((size, size))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def to_rgb(pixels: np.ndarray) -> np.ndarray:
    if pixels.ndim == 2:
        return np.stack([pixels] * 3, axis=-1)
    return pixels[..., :3]
