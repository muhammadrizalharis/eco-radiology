"""Konversi berkas CT/MRI (DICOM, NIfTI, ZIP, JPG/PNG) menjadi slice preview 8-bit untuk viewer & AI."""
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
class Slice:
    pixels: np.ndarray
    series: int


@dataclass
class ConversionResult:
    slices: list[Slice] = field(default_factory=list)
    series: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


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


def _dicom_frames(ds, modality: str, region: str) -> list[np.ndarray]:
    from pydicom.pixels import apply_modality_lut

    array = ds.pixel_array
    samples = int(getattr(ds, "SamplesPerPixel", 1) or 1)
    frames_count = int(getattr(ds, "NumberOfFrames", 1) or 1)
    if samples == 3:
        frames = array if frames_count > 1 else array[None]
        return [np.ascontiguousarray(f.astype(np.uint8) if f.dtype != np.uint8 else f) for f in frames]
    frames = array if frames_count > 1 and array.ndim == 3 else array[None]
    output = []
    for frame in frames:
        values = apply_modality_lut(frame, ds).astype(np.float32)
        if modality == "CT" or str(getattr(ds, "Modality", "")).upper() == "CT":
            width, level = ct_window(region)
            pixels = window_to_uint8(values, width, level)
        else:
            pixels = percentile_to_uint8(values)
        if str(getattr(ds, "PhotometricInterpretation", "")).upper() == "MONOCHROME1":
            pixels = 255 - pixels
        output.append(pixels)
    return output


def convert_dicoms(paths: list[Path], modality: str, region: str, result: ConversionResult) -> list[tuple[str, list[np.ndarray]]]:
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
        frames: list[np.ndarray] = []
        for ds in datasets:
            try:
                frames.extend(_dicom_frames(ds, modality, region))
            except Exception as exc:
                result.skipped.append(f"{getattr(ds, 'filename', 'dicom')}: {exc}")
        if frames:
            converted.append((descriptions.get(uid) or f"Seri DICOM ({len(frames)} slice)", frames))
    return converted


# ---------- NIfTI ----------

def convert_nifti(path: Path, modality: str, region: str) -> list[np.ndarray]:
    import nibabel as nib

    image = nib.as_closest_canonical(nib.load(str(path)))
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
        if is_ct:
            width, level = ct_window(region)
            frames.append(window_to_uint8(axial, width, level))
        else:
            frames.append(percentile_to_uint8(axial, bounds=bounds))
    return frames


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


def convert_files(paths: list[Path], modality: str, region: str, workdir: Path, max_slices: int = 600) -> ConversionResult:
    result = ConversionResult()
    queue = list(paths)
    dicoms: list[Path] = []
    groups: list[tuple[str, list[np.ndarray]]] = []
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
                groups.append((f"NIfTI {path.name}", convert_nifti(path, modality, region)))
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
                groups.append((path.name, [frame]))
            elif kind == "other" and len(head) >= 132 and head[128:132] == b"DICM":
                dicoms.append(path)
        except Exception as exc:
            result.skipped.append(f"{path.name}: {exc}")
    if dicoms:
        groups = convert_dicoms(dicoms, modality, region, result) + groups

    # Gambar tunggal berurutan digabung menjadi satu seri agar viewer rapi.
    merged: list[tuple[str, list[np.ndarray]]] = []
    singles: list[np.ndarray] = []
    for name, frames in groups:
        if len(frames) == 1 and not name.startswith(("Seri", "NIfTI")):
            singles.extend(frames)
        else:
            merged.append((name, frames))
    if singles:
        merged.append(("Gambar unggahan", singles))

    total = sum(len(frames) for _, frames in merged)
    keep = set(_sample_indices(total, max_slices))
    position = 0
    for series_index, (name, frames) in enumerate(merged):
        start = len(result.slices)
        for frame in frames:
            if position in keep:
                result.slices.append(Slice(_limit_size(frame), series_index))
            position += 1
        result.series.append({"name": name, "start": start, "count": len(result.slices) - start, "original": len(frames)})
    result.meta["sampled"] = total > max_slices
    result.meta["original_slices"] = total
    return result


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
