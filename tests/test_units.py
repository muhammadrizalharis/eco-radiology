import io
import tempfile
import zipfile
from pathlib import Path

import nibabel as nib
import numpy as np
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


def test_specialist_analyze_and_location():
    from app.ai import specialist
    from app.imaging import load_image, to_rgb

    image = to_rgb(load_image(SAMPLES / "ct-ginjal-stone.jpg"))
    out = specialist.analyze("kidney_stone_ct", [image, image], [0, 7])
    assert out["class"] in ("Non-Stone", "Stone") and 0 <= out["confidence"] <= 1
    assert out["slice"] in (0, 7) and out["cam"] is not None and out["cam"].shape == image.shape[:2]
    assert abs(sum(out["probabilities"].values()) - 1) < 1e-3
    assert specialist.describe_location("stroke_ct", {"cx": 0.3, "cy": 0.2}) == "Hemisfer kanan, bagian anterior (frontal)"
    assert specialist.describe_location("kidney_ct4", {"cx": 0.7, "cy": 0.7}) == "Ginjal kiri"
    assert specialist.sample_indices(1000, 10)[-1] == 999
    assert specialist.catalog()[0]["title"] == "Deteksi Batu Ginjal (CT)"
    entry = specialist.catalog()[0]
    assert entry["acc"] == 0.93 and entry["diseases"] == [{"name": "Batu Ginjal (Nefrolitiasis)", "icd10": "N20.0", "sensitivity": 0.9}]
    spec = specialist.get("kidney_stone_ct")
    assert len(spec.models) == 2 and spec.tta and spec.heavy
    assert out["display_map"] == {"Non-Stone": "Tidak tampak batu ginjal", "Stone": "Batu Ginjal (Nefrolitiasis)"}
    assert out["class_metrics"]["sensitivity"] == 0.9 and out["system_metrics"]["accuracy"] == 0.93
    if out["class"] == "Stone":
        assert out["disease"]["icd10"] == "N20.0" and out["disease"]["about"]
    # Volume besar: penyaringan model pertama lalu ensemble+TTA pada slice teratas
    many = specialist.analyze("kidney_stone_ct", [image] * (specialist.SCREEN_TOPK + 3), list(range(specialist.SCREEN_TOPK + 3)))
    assert many["slices_analyzed"] == specialist.SCREEN_TOPK + 3
    import numpy as _np
    full = spec.predict([image])[0]
    assert _np.allclose(list(many["probabilities"].values()), full, atol=1e-4)
    from app import labels
    assert labels.disease("Ischemic")["icd10"] == "I63.9" and labels.disease("No tumor")["normal"]


def test_png_roundtrip():
    from app.imaging import to_png

    data = to_png(np.zeros((4, 4), dtype=np.uint8))
    assert io.BytesIO(data).read(4) == b"\x89PNG"


def test_vlm_falls_back_to_next_ollama(monkeypatch):
    import httpx

    from app.ai import vlm
    from app.config import get_settings

    import dataclasses

    settings = dataclasses.replace(get_settings(), ollama_url="http://primary", ollama_fallback_urls=("http://cadangan",))
    monkeypatch.setattr(vlm, "get_settings", lambda: settings)
    calls = []

    def fake_post(url, json, timeout):
        calls.append(url)
        if url.startswith("http://primary"):
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, json={"message": {"content": "KESAN: normal"}}, request=httpx.Request("POST", url))

    monkeypatch.setattr(vlm.httpx, "post", fake_post)
    assert vlm._chat("medgemma1.5:4b", [{"role": "user", "content": "x"}]) == "KESAN: normal"
    assert calls == ["http://primary/api/chat", "http://cadangan/api/chat"]


def test_whatsapp_number_card_png_and_barcode_viewbox():
    from PIL import Image

    from app import codes
    from app.card import card_png, wa_number

    assert wa_number("0812-3456-7890") == "6281234567890" and wa_number("+62 812 3456 7890") == "6281234567890"
    assert wa_number("81234567890") == "6281234567890" and wa_number("12") is None and wa_number(None) is None
    data = card_png(name="Pasien Uji Kartu", patient_no="P-2026-0099", birth="01-01-1990", sex="P", hospital="RS Uji",
                    eco_code="ECO-ABCD-EFGH", url="http://testserver/p/token")
    image = Image.open(io.BytesIO(data))
    assert image.format == "PNG" and image.size[0] > 1000 and image.size[1] > 1300
    svg = codes.code128_svg("ECO-ABCD-EFGH")
    assert 'viewBox="0 0 ' in svg and "ECO-ABCD-EFGH" in svg
