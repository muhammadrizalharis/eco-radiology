import io
import tempfile
import zipfile
from pathlib import Path

import nibabel as nib
import numpy as np
import pytest
from pydicom.data import get_testdata_file

from app import codes
from app.ai.vlm import clean_output, is_degenerate, parse_sections
from app.imaging import convert_files, detect_kind, window_to_uint8

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def test_eco_code_format_and_parse():
    code = codes.new_eco_code()
    assert len(code) == 13 and code.startswith("ECO-")
    assert codes.parse_scan(code) == ("eco", code)
    assert codes.parse_scan(code.replace("-", "").lower()) == ("eco", code)
    assert codes.parse_scan("http://server.local:8096/p/abcdefghijklmnopqrstuvwx") == ("token", "abcdefghijklmnopqrstuvwx")
    assert codes.parse_scan("rjk-abcdef".upper().replace("O", "P"))[0] == "referral"
    assert codes.parse_scan("halo") is None


def test_qr_and_barcode_svg():
    assert codes.qr_svg("http://x/p/token").startswith("<svg")
    assert codes.code128_svg("ECO-ABCD-EFGH").startswith("<svg")
    assert codes.qr_png("x")[:8] == b"\x89PNG\r\n\x1a\n"


def test_window():
    out = window_to_uint8(np.array([-1000, 40, 1000]), 400, 40)
    assert out.tolist() == [0, 128, 255]


def test_convert_dicom_nifti_zip_image():
    tmp = Path(tempfile.mkdtemp())
    ct = Path(get_testdata_file("CT_small.dcm"))
    assert detect_kind(ct.name, ct.read_bytes()[:132]) == "dicom"
    result = convert_files([ct], "CT", "ginjal", tmp)
    assert len(result.slices) == 1 and result.meta["dicom"]["Modality"] == "CT"

    volume = np.random.default_rng(0).integers(-1000, 1000, (32, 40, 12)).astype(np.int16)
    nib.save(nib.Nifti1Image(volume, np.eye(4)), tmp / "vol.nii.gz")
    result = convert_files([tmp / "vol.nii.gz"], "CT", "abdomen", tmp)
    assert len(result.slices) == 12 and result.slices[0].pixels.shape == (40, 32)

    archive = tmp / "study.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.write(ct, "seri/1.dcm")
        handle.write(SAMPLES / "ct-ginjal-stone.jpg", "foto/a.jpg")
    result = convert_files([archive], "CT", "ginjal", tmp)
    assert len(result.slices) == 2 and len(result.series) == 2

    result = convert_files([tmp / "vol.nii.gz"], "CT", "abdomen", tmp, max_slices=5)
    assert len(result.slices) == 5 and result.meta["sampled"]


def test_zip_slip_is_neutralised():
    tmp = Path(tempfile.mkdtemp())
    archive = tmp / "evil.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("../../etc/evil.png", b"not an image")
    out = tmp / "out"
    out.mkdir()
    convert_files([archive], "CT", "ginjal", out)
    assert not (tmp.parent / "etc").exists()


def test_vlm_output_cleaning():
    raw = "<unused94>thought\nreasoning here<unused95>FINDINGS: ok\nIMPRESSION: normal"
    assert clean_output(raw) == "FINDINGS: ok\nIMPRESSION: normal"
    assert is_degenerate('{"box_2d": [1,2,3,4]}\n' * 5)
    assert not is_degenerate("TEMUAN: Ginjal normal.\nKESAN: Tidak ada kelainan.")
    sections = parse_sections("TEMUAN: a\nKESAN: b\nREKOMENDASI: c", ("TEMUAN", "KESAN", "REKOMENDASI"))
    assert sections == {"TEMUAN": "a", "KESAN": "b", "REKOMENDASI": "c"}


@pytest.mark.skipif(not (Path(__file__).resolve().parent.parent / "models" / "kidney_stone_cae_seed46.pt").exists(),
                    reason="bobot model tidak tersedia")
def test_kidney_model_predicts_samples():
    from app.ai.kidney import KidneyStoneModel, heat_box, side_label
    from app.imaging import load_image, to_rgb

    model = KidneyStoneModel(Path(__file__).resolve().parent.parent / "models" / "kidney_stone_cae_seed46.pt")
    stone = to_rgb(load_image(SAMPLES / "ct-ginjal-stone.jpg"))
    normal = to_rgb(load_image(SAMPLES / "ct-ginjal-nonstone.jpg"))
    probs = model.predict([stone, normal])
    assert probs[0] > 0.9 and probs[1] < 0.1
    box = heat_box(model.gradcam(stone))
    assert box and side_label(box["cx"]).startswith("Ginjal kiri")


def test_png_roundtrip():
    from app.imaging import to_png

    data = to_png(np.zeros((4, 4), dtype=np.uint8))
    assert io.BytesIO(data).read(4) == b"\x89PNG"
