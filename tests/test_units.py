import io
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


def test_convert_dicom_nifti_zip_image(tmp_path):
    tmp = tmp_path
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


def test_zip_slip_is_neutralised(tmp_path):
    tmp = tmp_path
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
    monkeypatch.setattr(vlm, "_failed_at", {})
    assert vlm._chat("medgemma1.5:4b", [{"role": "user", "content": "x"}]) == "KESAN: normal"
    assert calls == ["http://primary/api/chat", "http://cadangan/api/chat"]


def _vlm_with(monkeypatch, behaviour, **changes):
    """Pasang pengaturan dan httpx.post tiruan; behaviour(url, timeout) mengembalikan teks atau melempar galat httpx."""
    import dataclasses

    import httpx

    from app.ai import vlm
    from app.config import get_settings

    settings = dataclasses.replace(get_settings(), **({"ollama_url": "http://utama", "ollama_fallback_urls": ("http://cadangan",),
                                                       "vlm_timeout": 300, "vlm_quick_timeout": 60} | changes))
    calls, clock = [], [1000.0]

    def fake_post(url, json, timeout):
        base = url.removesuffix("/api/chat")
        calls.append((base, timeout))
        result = behaviour(base, timeout)
        if isinstance(result, int):
            return httpx.Response(result, json={"error": "model tidak ditemukan"}, request=httpx.Request("POST", url))
        return httpx.Response(200, json={"message": {"content": result}}, request=httpx.Request("POST", url))

    monkeypatch.setattr(vlm, "get_settings", lambda: settings)
    monkeypatch.setattr(vlm.httpx, "post", fake_post)
    monkeypatch.setattr(vlm, "_failed_at", {})
    monkeypatch.setattr(vlm.time, "monotonic", lambda: clock[0])
    ask = lambda: vlm._chat("medgemma1.5:4b", [{"role": "user", "content": "x"}])
    return vlm, calls, clock, ask


def test_vlm_skips_an_instance_that_just_timed_out(monkeypatch):
    import httpx

    busy = [True]

    def behaviour(url, timeout):
        if url == "http://utama" and busy[0]:
            raise httpx.ReadTimeout("timed out")
        return "KESAN: normal"

    vlm, calls, clock, ask = _vlm_with(monkeypatch, behaviour)
    assert ask() == "KESAN: normal"
    assert calls == [("http://utama", 60), ("http://cadangan", 60)]          # batas waktu pendek, lalu pindah ke cadangan
    calls.clear(); clock[0] += 30
    assert ask() == "KESAN: normal"
    assert calls == [("http://cadangan", 60)]                                # instance yang baru gagal tidak ditunggu lagi
    calls.clear(); clock[0] += vlm.COOLDOWN_SECONDS
    assert ask() == "KESAN: normal"
    assert calls == [("http://utama", 60), ("http://cadangan", 60)]          # setelah masa jeda, instance utama dicoba lagi
    calls.clear(); clock[0] += vlm.COOLDOWN_SECONDS + 1; busy[0] = False
    assert ask() == "KESAN: normal" and ask() == "KESAN: normal"
    assert calls == [("http://utama", 60), ("http://utama", 60)]             # instance utama pulih dan kembali jadi pilihan pertama


def test_vlm_gives_full_timeout_when_every_instance_is_slow(monkeypatch):
    import httpx

    def behaviour(url, timeout):
        if timeout < 300:
            raise httpx.ReadTimeout("timed out")
        return "KESAN: normal"

    _, calls, _, ask = _vlm_with(monkeypatch, behaviour)
    assert ask() == "KESAN: normal"
    assert calls == [("http://utama", 60), ("http://cadangan", 60), ("http://utama", 300)]


def test_vlm_single_instance_uses_full_timeout_and_http_errors_do_not_rest_an_instance(monkeypatch):
    _, calls, _, ask = _vlm_with(monkeypatch, lambda url, timeout: "KESAN: normal", ollama_fallback_urls=())
    assert ask() == "KESAN: normal"
    assert calls == [("http://utama", 300)]                                  # tanpa cadangan tidak ada putaran pendek
    _, calls, _, ask = _vlm_with(monkeypatch, lambda url, timeout: "KESAN: normal", vlm_quick_timeout=0)
    assert ask() == "KESAN: normal"
    assert calls == [("http://utama", 300)]                                  # VLM_QUICK_TIMEOUT=0 mematikan putaran pendek
    # Model tidak terpasang di instance utama (HTTP 404): instance itu tetap dicoba lebih dulu pada permintaan berikutnya
    _, calls, _, ask = _vlm_with(monkeypatch, lambda url, timeout: 404 if url == "http://utama" else "KESAN: normal")
    assert ask() == "KESAN: normal" and ask() == "KESAN: normal"
    assert calls == [("http://utama", 60), ("http://cadangan", 60)] * 2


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


def test_screen_photo_detection_crop_and_exif(tmp_path):
    import cv2
    from PIL import Image

    from app.imaging import convert_files, load_image
    from app.photo import crop_screen_photo, is_screen_photo

    # Foto sintetis: dinding berwarna, monitor gelap, tubuh abu-abu elips di luar pusat
    photo = np.zeros((1600, 1200, 3), np.uint8); photo[:] = (150, 120, 90)
    cv2.rectangle(photo, (100, 300), (1100, 1400), (8, 8, 12), -1)
    cv2.ellipse(photo, (520, 900), (300, 220), 0, 0, 360, (128, 128, 128), -1)
    assert is_screen_photo(photo)
    crop, info = crop_screen_photo(photo)
    assert info["ok"] and crop.shape[0] == crop.shape[1]
    assert abs(crop.shape[0] - 600 / 0.80) < 40  # sisi tubuh 600 px → 80% sisi keluaran
    assert np.array_equal(crop[..., 0], crop[..., 1])  # abu-abu 3 kanal
    gray_ct = np.stack([cv2.resize(photo[..., 0], (512, 512))] * 3, -1)
    assert not is_screen_photo(gray_ct)

    # Orientasi EXIF (6 = putar 90°) diterapkan saat memuat foto HP
    path = tmp_path / "hp.jpg"
    exif = Image.Exif(); exif[0x0112] = 6
    Image.fromarray(np.zeros((300, 400, 3), np.uint8)).save(path, exif=exif)
    assert load_image(path).shape[:2] == (400, 300)

    # Foto yang hanya berisi label identitas (persegi panjang pipih terang) → tidak dianggap tubuh
    label_only = np.zeros((1600, 1200, 3), np.uint8); label_only[:] = (150, 120, 90)
    cv2.rectangle(label_only, (100, 300), (1100, 1400), (8, 8, 12), -1)
    cv2.rectangle(label_only, (250, 800), (950, 900), (170, 170, 170), -1)
    assert crop_screen_photo(label_only)[1]["ok"] is False

    Image.fromarray(photo).save(tmp_path / "layar.jpg", quality=95)
    result = convert_files([tmp_path / "layar.jpg"], "CT", "ginjal", tmp_path)
    assert result.meta.get("photo_cropped") == 1 and len(result.slices) == 1


def test_kidney_models_disagreement_note():
    from types import SimpleNamespace as NS

    from app import labels

    def res(task, cls, status="selesai"):
        return NS(engine=f"spec:{task}", status=status, details={"class": cls, "title": task, "display": cls})

    assert labels.consistency_note([res("kidney_ct4", "Stone"), res("kidney_stone_ct", "Stone")]) is None
    assert labels.consistency_note([res("kidney_ct4", "Cyst"), res("kidney_stone_ct", "Non-Stone")]) is None
    note = labels.consistency_note([res("kidney_ct4", "Normal"), res("kidney_stone_ct", "Stone")])
    assert note and "berbeda" in note and "ditelaah dokter" in note
    assert labels.consistency_note([res("kidney_ct4", "Stone"), res("kidney_stone_ct", "Non-Stone")])
    assert labels.consistency_note([res("kidney_ct4", "Stone"), res("kidney_stone_ct", "Non-Stone", status="proses")]) is None
    assert labels.consistency_note([res("stroke_ct", "Normal")]) is None


def test_forwarded_https_redirects_plain_http_and_marks_cookies_secure():
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    from app.security import ForwardedHTTPS

    def page(_request):
        response = PlainTextResponse("ok")
        response.set_cookie("eco_session", "nilai", httponly=True, samesite="lax")
        return response

    inner = Starlette(routes=[Route("/halaman", page, methods=["GET", "POST"])])
    client = TestClient(ForwardedHTTPS(inner, base_url="https://contoh.test/"))

    plain = client.get("/halaman?a=1&b=2", headers={"x-forwarded-proto": "http"}, follow_redirects=False)
    assert plain.status_code == 308 and plain.headers["location"] == "https://contoh.test/halaman?a=1&b=2"
    assert "set-cookie" not in plain.headers
    posted = client.post("/halaman", headers={"x-forwarded-proto": "http"}, follow_redirects=False)
    assert posted.status_code == 308 and posted.headers["location"] == "https://contoh.test/halaman"

    secure = client.get("/halaman", headers={"x-forwarded-proto": "https"})
    assert secure.status_code == 200 and secure.text == "ok"
    assert secure.headers["set-cookie"].lower().endswith("; secure") and "httponly" in secure.headers["set-cookie"].lower()
    assert secure.headers["strict-transport-security"] == "max-age=31536000"

    direct = client.get("/halaman")  # akses langsung tanpa proxy: tidak diubah
    assert direct.status_code == 200 and "secure" not in direct.headers["set-cookie"].lower()
    assert "strict-transport-security" not in direct.headers

    inactive = TestClient(ForwardedHTTPS(inner, base_url="http://lokal.test"))  # alamat publik bukan HTTPS: tidak aktif
    assert inactive.get("/halaman", headers={"x-forwarded-proto": "http"}, follow_redirects=False).status_code == 200


def test_android_page_download_and_asset_links(make_client, tmp_path, monkeypatch):
    import json

    from app.routes import mobile

    client = make_client()
    monkeypatch.setattr(mobile, "DOWNLOAD_DIR", tmp_path)
    # Belum ada APK: halaman tetap terbuka, unduhan dan asset links tidak ada, tautan di halaman masuk tidak tampil
    page = client.get("/android")
    assert page.status_code == 200 and "belum tersedia" in page.text
    assert client.get("/unduh/eco-radiology.apk").status_code == 404
    assert client.get("/.well-known/assetlinks.json").status_code == 404
    assert "/android" not in client.get("/welcome").text

    (tmp_path / "eco-radiology.apk").write_bytes(b"PK\x03\x04 apk uji")
    (tmp_path / "android.json").write_text(json.dumps({"package": "id.contoh.ecoradiology", "version_name": "1.2.3",
                                                       "cert_sha256": "AA:BB:CC"}))
    page = client.get("/android")
    assert page.status_code == 200 and "versi 1.2.3" in page.text and "/unduh/eco-radiology.apk" in page.text
    apk = client.get("/unduh/eco-radiology.apk")
    assert apk.status_code == 200 and apk.content == b"PK\x03\x04 apk uji"
    assert apk.headers["content-type"] == "application/vnd.android.package-archive"
    links = client.get("/.well-known/assetlinks.json")
    assert links.status_code == 200 and links.headers["content-type"].startswith("application/json")
    assert links.json() == [{"relation": ["delegate_permission/common.handle_all_urls"],
                             "target": {"namespace": "android_app", "package_name": "id.contoh.ecoradiology",
                                        "sha256_cert_fingerprints": ["AA:BB:CC"]}}]
    assert 'href="/android"' in client.get("/welcome").text


def test_public_https_deployment_requires_own_secret_key(monkeypatch):
    import pytest

    from app import config, main

    def settings_with(**changes):
        base = config.get_settings()
        return type(base)(**{**base.__dict__, **changes})

    monkeypatch.setattr(main, "get_settings", lambda: settings_with(public_base_url="https://contoh.test", secret_key=config.DEFAULT_SECRET_KEY))
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        main.create_app()
    monkeypatch.setattr(main, "get_settings", lambda: settings_with(public_base_url="https://contoh.test", secret_key="x" * 40))
    assert main.create_app() is not None


def test_content_security_policy_blocks_inline_scripts(make_client):
    import re

    client = make_client()
    policy = client.get("/welcome").headers["content-security-policy"]
    assert "script-src 'self'" in policy and "object-src 'none'" in policy and "frame-ancestors 'self'" in policy
    assert "style-src 'self';" in policy and "unsafe-inline" not in policy and "unsafe-eval" not in policy
    # Kebijakan itu hanya aman bila tidak ada skrip atau handler sebaris di templat dan di HTML yang dibuat skrip
    root = Path(__file__).resolve().parent.parent / "app"
    for path in [*root.glob("templates/*.html"), *root.glob("static/js/*.js")]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text), f"skrip sebaris di {path.name}"
        assert not re.search(r"\son(click|change|submit|input|load|error|keyup|keydown|focus|blur)\s*=", text), f"handler sebaris di {path.name}"
        assert "javascript:" not in text, f"URL javascript: di {path.name}"
        # gaya sebaris juga dilarang (style-src tanpa 'unsafe-inline'); gaya lewat el.style di JS (CSSOM) tetap boleh
        assert not re.search(r"<[a-zA-Z][^<>]*\sstyle\s*=|<style[\s>]", text), f"gaya sebaris di {path.name}"
    assert "style=" not in (root / "static" / "icons" / "sprite.svg").read_text(encoding="utf-8")


def test_content_security_policy_extra_sources_must_be_https_origins():
    import pytest

    from app.main import content_security_policy

    base = content_security_policy()
    assert "script-src 'self';" in base and "connect-src 'self';" in base
    policy = content_security_policy(("https://static.contoh-analitik.id",), ("https://contoh-analitik.id",))
    assert "script-src 'self' https://static.contoh-analitik.id;" in policy and "connect-src 'self' https://contoh-analitik.id;" in policy
    for unsafe in ("'unsafe-inline'", "'unsafe-eval'", "*", "http://contoh.id", "https://*.contoh.id", "data:", "https://contoh.id/jalur"):
        with pytest.raises(RuntimeError, match="asal HTTPS"):
            content_security_policy((unsafe,))
        with pytest.raises(RuntimeError, match="asal HTTPS"):
            content_security_policy((), (unsafe,))


def _camera_jpeg(path, pixels):
    """JPEG dengan data pemotretan pada EXIF (seperti berkas dari kamera HP)."""
    from PIL import Image

    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "merek-uji", "model-uji"
    exif.get_ifd(0x8769).update({0x829A: 1 / 60, 0x829D: 1.8, 0x8827: 200, 0x920A: 5.4})
    Image.fromarray(pixels).save(path, exif=exif, quality=95)
    return path


def test_camera_photos_are_recognised_without_changing_the_pixels(tmp_path):
    from types import SimpleNamespace as NS

    from PIL import Image

    from app import labels
    from app.imaging import convert_files, read_image
    from app.photo import CAMERA_NAME, has_camera_exif

    gray = np.zeros((600, 600), np.uint8)
    gray[150:450, 150:450] = 140                                  # mirip potongan CT hasil ekspor: abu-abu, tanpa EXIF
    exported = tmp_path / "ekspor.png"
    Image.fromarray(gray).save(exported)
    camera = _camera_jpeg(tmp_path / "20250602_150001.jpg", np.stack([gray] * 3, -1))
    with Image.open(exported) as a, Image.open(camera) as b:
        assert not has_camera_exif(a) and has_camera_exif(b)
    # Software penyunting atau orientasi saja bukan tanda kamera
    edited = tmp_path / "sunting.jpg"
    exif = Image.Exif(); exif[0x0131], exif[0x0112] = "penyunting gambar", 1
    Image.fromarray(gray).save(edited, exif=exif)
    assert read_image(edited)[1] is False
    assert CAMERA_NAME.search("00003_kamera-1764490000000.jpg") and CAMERA_NAME.search("kamera-17.jpeg")
    assert not CAMERA_NAME.search("kamera-ct.jpg") and not CAMERA_NAME.search("bukan_kamera.jpg")

    plain = convert_files([exported], "CT", "kepala", tmp_path)
    assert "camera_photos" not in plain.meta and "photo_cropped" not in plain.meta
    photo = convert_files([camera], "CT", "kepala", tmp_path)
    assert photo.meta["camera_photos"] == 1 and "photo_cropped" not in photo.meta          # dikenali dari EXIF, bukan dari warna
    # Pra-pemrosesan tidak berubah: piksel foto ber-EXIF sama dengan bila berkas dibaca tanpa pengenalan kamera
    assert np.array_equal(photo.slices[0].pixels, read_image(camera)[0])
    named = tmp_path / "00000_kamera-1764490000000.jpg"
    Image.fromarray(gray).save(named)
    mixed = convert_files([exported, camera, named], "CT", "kepala", tmp_path)
    assert mixed.meta["camera_photos"] == 2 and mixed.meta["original_slices"] == 3

    note = labels.photo_note(NS(meta=photo.meta, num_slices=1))
    assert note.startswith("Model divalidasi pada citra hasil ekspor, bukan foto") and "53,7%" in note and "Hasil normal tidak menyingkirkan kelainan" in note
    assert labels.photo_note(NS(meta=mixed.meta, num_slices=3)).startswith("2 dari 3 citra berupa foto kamera. Model divalidasi")
    assert labels.photo_note(NS(meta=plain.meta, num_slices=1)) is None and labels.photo_note(NS(meta=None, num_slices=0)) is None
    # Pemeriksaan yang diproses sebelum pengenalan EXIF ada: foto layar yang dipotong tetap diberi peringatan
    assert labels.photo_note(NS(meta={"photo_cropped": 1, "original_slices": 1}, num_slices=1)) is not None


def test_rate_limiter_is_shared_between_processes_and_survives_restart(make_client):
    """Dua objek pembatas mewakili dua proses aplikasi: hitungannya harus sama karena disimpan di basis data."""
    import time

    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import RateHit
    from app.security import RateLimiter

    make_client()                                             # memastikan tabel sudah dibuat
    first, second = RateLimiter("uji", limit=3, window_seconds=600), RateLimiter("uji", limit=3, window_seconds=600)
    other_bucket = RateLimiter("uji_lain", limit=3, window_seconds=600)
    key = "203.0.113.7|seseorang@contoh.test"
    first.reset(key)
    assert not first.blocked(key) and not second.blocked(key)
    first.hit(key); second.hit(key)
    assert not second.blocked(key)
    first.hit(key)
    assert first.blocked(key) and second.blocked(key)         # proses kedua melihat percobaan yang dicatat proses pertama
    assert RateLimiter("uji", limit=3, window_seconds=600).blocked(key)          # setelah "dinyalakan ulang" tetap terblokir
    assert not first.blocked("203.0.113.8|seseorang@contoh.test") and not other_bucket.blocked(key)
    with SessionLocal() as db:
        stored = db.scalars(select(RateHit.key_hash).where(RateHit.bucket == "uji")).all()
        assert len(stored) == 3 and all(len(h) == 64 and "contoh" not in h and "203" not in h[:3] for h in stored)   # kunci hanya berupa hash
    # Percobaan di luar jendela waktu tidak dihitung, dan catatan lama dibersihkan saat ada percobaan baru
    with SessionLocal() as db:
        for hit in db.scalars(select(RateHit).where(RateHit.bucket == "uji")).all():
            hit.at = time.time() - 700
        db.commit()
    assert not first.blocked(key)
    with SessionLocal() as db:
        for hit in db.scalars(select(RateHit).where(RateHit.bucket == "uji")).all():
            hit.at = time.time() - 4000
        db.commit()
    first.hit(key)
    with SessionLocal() as db:
        assert len(db.scalars(select(RateHit.id).where(RateHit.bucket == "uji")).all()) == 1
    second.reset(key)
    assert not first.blocked(key)


def test_login_attempts_are_limited(make_client):
    from conftest import csrf_of
    from sqlalchemy import delete

    from app.db import SessionLocal
    from app.models import RateHit

    client = make_client()
    with SessionLocal() as db:
        db.execute(delete(RateHit)); db.commit()
    page = client.get("/welcome")
    form = {"csrf_token": csrf_of(page.text), "email": "tidak-ada@contoh.test", "password": "salah-sekali"}
    codes = [client.post("/welcome", data=form, follow_redirects=False).status_code for _ in range(9)]
    assert codes == [401] * 8 + [429]
    # Email lain dari alamat yang sama tidak ikut terblokir
    assert client.post("/welcome", data={**form, "email": "lain@contoh.test"}, follow_redirects=False).status_code == 401
    with SessionLocal() as db:
        db.execute(delete(RateHit)); db.commit()
    assert client.post("/welcome", data=form, follow_redirects=False).status_code == 401
