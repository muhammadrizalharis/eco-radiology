"""Uji alur lengkap di browser sungguhan (Chromium lewat Playwright) terhadap instans lokal yang berjalan bersama worker.

Alur yang diuji, seluruhnya lewat antarmuka seperti pengguna sungguhan:
 1. dua fasilitas mendaftar dengan data lengkap dan dokumen wajib, lalu diaktifkan Super Admin;
 2. admin RS asal menambah akun dokter dan mendaftarkan pasien beserta persetujuannya;
 3. CT ginjal diunggah, worker menganalisis, hasil model spesialis tampil di halaman diagnosa;
 4. dokter menulis diagnosa; kartu pasien (QR) dan kode ECO tersedia;
 5. RS lain tidak bisa membuka pemeriksaan sampai memindai kode ECO pasien, lalu melihat citra dan diagnosanya;
 6. RS asal membuat rujukan ke RS tersebut, yang kemudian menerimanya;
 7. pasien membuka portal dari tautan QR di HP setelah memasukkan tanggal lahir;
 8. halaman diagnosa dibuka dalam bahasa Inggris.
Uji gagal bila satu langkah tidak tercapai, atau ada galat JavaScript, pelanggaran CSP, maupun jawaban 4xx/5xx.

Instans memakai SQLite (berkas dibaca untuk menunggu worker dan mengambil tautan QR). Contoh (lihat .github/workflows/uji.yml):

    python scripts/uji_alur_browser.py --base http://127.0.0.1:8000 --db /tmp/eco/demo.db
"""
from __future__ import annotations

import argparse
import os
import random
import sqlite3
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
WATCH = """window.__csp = [];
document.addEventListener('securitypolicyviolation', e => window.__csp.push(
  e.violatedDirective + ' ' + (e.blockedURI || 'inline') + ' ' + (e.sourceFile || '') + ':' + e.lineNumber));
window.print = () => {};"""
TINY_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
TINY_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class Flow:
    def __init__(self, args):
        self.args = args
        self.db = sqlite3.connect(args.db, timeout=30)
        self.problems: list[str] = []
        self.step = ""
        self.last: Page | None = None
        run = f"{random.randint(0, 99999):05d}"
        self.run = run
        self.files = Path(tempfile.mkdtemp(prefix="eco_alur_"))
        (self.files / "izin.pdf").write_bytes(TINY_PDF)
        (self.files / "akreditasi.png").write_bytes(TINY_PNG)

    def release(self, email: str = "") -> None:
        # satu akun hanya aktif di satu perangkat (akun yang akan masuk mungkin masih aktif dari uji sebelumnya) dan
        # percobaan masuk/pendaftaran dibatasi per alamat; uji memakai banyak konteks browser dari satu alamat
        if email:
            self.db.execute("update users set session_token = NULL, session_seen_at = NULL, session_device = '' where email = ?", (email,))
        self.db.execute("delete from rate_hits")
        self.db.commit()

    def page(self, browser, mobile: bool = False) -> Page:
        size = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900}
        context = browser.new_context(viewport=size, is_mobile=mobile, has_touch=mobile, timezone_id="Asia/Makassar")
        context.add_init_script(WATCH)
        page = context.new_page()
        page.set_default_timeout(30_000)
        page.on("dialog", lambda dialog: dialog.accept())
        page.on("pageerror", lambda e: self.problems.append(f"{self.step}: galat JS {str(e)[:200]}"))
        page.on("console", lambda m: self.problems.append(f"{self.step}: {m.text[:200]}")
                if m.type == "error" and ("Content Security Policy" in m.text or "Refused" in m.text) else None)
        page.on("response", lambda r: self.problems.append(f"{self.step}: HTTP {r.status} {r.url.replace(self.args.base, '')}")
                if r.status >= 400 and r.request.resource_type in ("document", "fetch", "xhr", "image", "script", "stylesheet") else None)
        return page

    def go(self, page: Page, path: str) -> None:
        self.last = page
        page.goto(self.args.base + path)
        page.wait_for_load_state("networkidle")
        self.check(page)

    def check(self, page: Page) -> None:
        for item in page.evaluate("window.__csp || []"):
            self.problems.append(f"{self.step}: CSP {item}")

    def submit(self, page: Page, button) -> None:
        self.last = page
        with page.expect_navigation():
            button.click()
        page.wait_for_load_state("networkidle")
        self.check(page)

    def login(self, page: Page, email: str, password: str, door: str = "/welcome") -> None:
        self.release(email)
        self.go(page, door)
        page.fill("input[name=email]", email)
        page.fill("input[name=password]", password)
        self.submit(page, page.locator("form button[type=submit]").first)
        if "/dasbor" not in page.url and "/admin" not in page.url:
            raise AssertionError(f"gagal masuk sebagai {email}: {page.url}")

    def register(self, page: Page, name: str, email: str, code: str) -> None:
        self.release()
        self.go(page, "/daftar")
        form = page.locator("form[action='/daftar']")
        form.locator("[name=name]").fill(name)
        form.locator("[name=kind]").select_option("Rumah Sakit")
        form.locator("[name=registry_code]").fill(code)
        form.locator("[name=service_type]").select_option("Rumah Sakit Umum")
        form.locator("[name=hospital_class]").select_option("C")
        form.locator("[name=ownership]").select_option("Pemerintah Kota")
        form.locator("[name=license_number]").fill(f"503/IZIN-RS/{code}/2026")
        form.locator("[name=accreditation_status]").select_option("terakreditasi")
        form.locator("[name=accreditation_body]").select_option("KARS")
        form.locator("[name=accreditation_level]").select_option("Paripurna")
        form.locator("[name=accreditation_number]").fill(f"KARS-SERT/{code}/I/2026")
        form.locator("[name=accreditation_valid_until]").fill(date(date.today().year + 2, 1, 31).isoformat())
        form.locator("[name=address]").fill("Jl. Uji Alur No. 1")
        form.locator("[name=province_code]").select_option("73")
        expect(form.locator("[name=regency_code] option[value='7371']")).to_have_count(1)
        form.locator("[name=regency_code]").select_option("7371")
        form.locator("[name=district]").fill("Tamalanrea")
        form.locator("[name=village]").fill("Tamalanrea Indah")
        form.locator("[name=postal_code]").fill("90245")
        form.locator("[name=phone]").fill("0411-000001")
        form.locator("[name=email]").fill(f"info.{code}@rs-uji.test")
        form.locator("[name=director_name]").fill("dr. Direktur Uji")
        form.locator("[name=pic_name]").fill(f"Admin {name}")
        form.locator("[name=pic_position]").fill("Kepala Instalasi Radiologi")
        form.locator("[name=pic_phone]").fill("081234567890")
        form.locator("[name=license_file]").set_input_files(str(self.files / "izin.pdf"))
        form.locator("[name=accreditation_file]").set_input_files(str(self.files / "akreditasi.png"))
        form.locator("[name=admin_email]").fill(email)
        form.locator("[name=password]").fill(self.args.password)
        form.locator("[name=password2]").fill(self.args.password)
        form.locator("[name=agree]").check()
        self.submit(page, form.locator("button[type=submit]"))
        # fasilitas baru menunggu verifikasi Super Admin (RS_AUTO_APPROVE=false); akun belum bisa dipakai
        if "/welcome" not in page.url or not page.get_by_text("Pendaftaran terkirim").count():
            errors = page.locator(".field-error, .err, .alert, .error").all_inner_texts()
            raise AssertionError(f"pendaftaran {name} ditolak: {page.url} {errors[:5]}")

    def activate(self, page: Page, name: str) -> None:
        self.go(page, "/admin")
        page.get_by_role("link", name=name).first.click()
        page.wait_for_load_state("networkidle")
        self.submit(page, page.locator("button[name=status][value=active]"))
        expect(page.get_by_text(f"{name} diaktifkan")).to_be_visible()

    def wait_for_worker(self, study_id: str, limit: float = 300) -> str:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            status = self.db.execute("select status from studies where id = ?", (study_id.replace("-", ""),)).fetchone() \
                or self.db.execute("select status from studies where id = ?", (study_id,)).fetchone()
            if status and status[0] not in ("unggah", "diproses", "analisis_ai"):
                return status[0]
            time.sleep(2)
        raise AssertionError(f"worker belum selesai menganalisis {study_id} dalam {limit:.0f} detik")

    def run_flow(self) -> None:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=self.args.chrome or None, args=["--no-sandbox"])
            try:
                self.steps(browser)
            except Exception as exc:  # langkah gagal: laporkan langkahnya, bukan hanya jejak Playwright
                self.problems.append(f"{self.step}: {type(exc).__name__}: {str(exc)[:600]}")
                if self.last is not None:
                    shot = Path(self.args.shots) / "uji-alur-gagal.png"
                    self.last.screenshot(path=str(shot), full_page=True)
                    self.problems.append(f"halaman terakhir {self.last.url} (tangkapan layar: {shot})")
            browser.close()

    def steps(self, browser) -> None:
        a = self.args
        run = self.run
        origin, target = f"RSUD Alur Asal {run}", f"RS Alur Tujuan {run}"
        admin_a, admin_b, doctor_a = f"admin.asal.{run}@uji.test", f"admin.tujuan.{run}@uji.test", f"dokter.asal.{run}@uji.test"
        born = date(1985, 3, 14)
        nik = f"737101{born:%d%m%y}{run[1:]}"

        self.step = "1. pendaftaran dua fasilitas"
        rs_a, rs_b = self.page(browser), self.page(browser)
        self.register(rs_a, origin, admin_a, f"73{run}")
        self.register(rs_b, target, admin_b, f"74{run}")

        self.step = "1. aktivasi oleh Super Admin"
        sa = self.page(browser)
        self.login(sa, a.super_email, a.super_password, a.admin_path)
        self.activate(sa, origin)
        self.activate(sa, target)
        sa.context.close()
        self.login(rs_a, admin_a, a.password)
        self.login(rs_b, admin_b, a.password)

        self.step = "2. admin RS asal menambah dokter"
        self.go(rs_a, "/pengaturan?tab=pengguna")
        form = rs_a.locator("form[action='/pengaturan/pengguna']")
        form.locator("[name=name]").fill("dr. Dokter Alur, Sp.Rad")
        form.locator("[name=email]").fill(doctor_a)
        form.locator("[name=role]").select_option("dokter")
        form.locator("[name=password]").fill(a.password)
        self.submit(rs_a, form.locator("button[type=submit]"))
        expect(rs_a.get_by_text(doctor_a).first).to_be_visible()

        self.step = "2. pasien baru dengan persetujuan"
        self.go(rs_a, "/pasien/baru")
        form = rs_a.locator("form[method=post]").filter(has=rs_a.locator("[name=birth_date]"))
        form.locator("[name=name]").fill(f"Pasien Alur {run}")
        form.locator("[name=nik]").fill(nik)
        form.locator("[name=birth_date]").fill(born.isoformat())
        form.locator("[name=sex]").select_option("L")
        form.locator("[name=consent]").check()
        form.locator("[name=consent_by]").select_option("pasien")
        form.locator("[name=consent_method]").select_option("tertulis")
        form.locator("[name=consent_obtained_by]").fill("Petugas Alur")
        self.submit(rs_a, form.locator("button[type=submit]"))
        assert "/pasien?id=" in rs_a.url, f"pasien tidak tersimpan: {rs_a.url}"
        patient_id = rs_a.url.split("id=", 1)[1].split("&", 1)[0]
        expect(rs_a.get_by_text("Belum dicatat")).to_have_count(0)

        self.step = "3. unggah CT dan analisis worker"
        self.go(rs_a, f"/diagnosa?pasien={patient_id}")
        expect(rs_a.locator("#patient_id")).to_have_value(patient_id)   # dibuka dari halaman pasien: pasien sudah terpilih
        rs_a.locator("#region").select_option("ginjal")
        rs_a.locator("#file-input").set_input_files(str(ROOT / "samples" / "ct-ginjal-stone.jpg"))
        with rs_a.expect_navigation(url=lambda u: "/diagnosa/" in u, timeout=120_000):
            rs_a.locator("#start-btn").click()
        study_id = rs_a.url.rstrip("/").rsplit("/", 1)[1].split("?", 1)[0]
        status = self.wait_for_worker(study_id)
        assert status == "menunggu_diagnosa", f"status pemeriksaan setelah analisis: {status}"
        self.go(rs_a, f"/diagnosa/{study_id}")
        expect(rs_a.get_by_text("Deteksi Batu Ginjal (CT)").first).to_be_visible()
        expect(rs_a.locator("[data-viewer] canvas").first).to_be_visible()

        self.step = "4. dokter menulis diagnosa"
        dr = self.page(browser)
        self.login(dr, doctor_a, a.password)
        self.go(dr, f"/diagnosa/{study_id}")
        form = dr.locator("#dx-form")
        form.locator("[name=diagnosis]").fill("Batu ginjal kiri (uji alur)")
        form.locator("[name=icd10]").fill("N20.0")
        form.locator("[name=ai_agreement]").select_option("setuju")
        form.locator("[name=impression]").fill("Nefrolitiasis sinistra, uji alur browser")
        self.submit(dr, form.locator("button[type=submit]"))
        expect(dr.get_by_text("Nefrolitiasis sinistra, uji alur browser").first).to_be_visible()
        dr.context.close()

        self.step = "4. kartu QR pasien"
        self.go(rs_a, f"/pasien?id={patient_id}&tab=qr")
        eco_code = rs_a.locator(".code").first.inner_text().strip()
        assert eco_code.startswith("ECO-"), f"kode ECO tidak tampil: {eco_code!r}"
        self.go(rs_a, f"/pasien/{patient_id}/kartu")
        card = rs_a.request.get(f"{a.base}/pasien/{patient_id}/kartu.png")
        assert card.ok and card.headers["content-type"] == "image/png", "gambar kartu QR tidak tersedia"

        self.step = "5. RS lain memindai kode ECO pasien"
        self.go(rs_b, "/dasbor")
        blocked = rs_b.request.get(f"{a.base}/diagnosa/{study_id}")
        assert blocked.status == 404, f"RS lain bisa membuka pemeriksaan sebelum memindai kartu (HTTP {blocked.status})"
        self.go(rs_b, "/pindai")
        form = rs_b.locator("form[method=post]").filter(has=rs_b.locator("[name=code]"))
        form.locator("[name=code]").fill(eco_code.replace("-", " ").lower())
        self.submit(rs_b, form.locator("button[type=submit]"))
        assert patient_id in rs_b.url, f"pemindaian tidak membuka pasien: {rs_b.url}"
        expect(rs_b.get_by_text(f"Pasien Alur {run}").first).to_be_visible()
        self.go(rs_b, f"/diagnosa/{study_id}")
        expect(rs_b.get_by_text("Nefrolitiasis sinistra, uji alur browser").first).to_be_visible()
        expect(rs_b.locator("[data-viewer] canvas").first).to_be_visible()

        self.step = "6. RS asal membuat rujukan"
        self.go(rs_a, f"/pasien/{patient_id}/rujuk")
        form = rs_a.locator("form[method=post]").filter(has=rs_a.locator("[name=to_hospital_id]"))
        form.locator("[name=to_hospital_id]").select_option(
            form.locator("[name=to_hospital_id] option", has_text=target).get_attribute("value"))
        form.locator("[name=urgency][value=segera]").check()
        form.locator("[name=reason]").fill("Perlu ureteroskopi (uji alur)")
        expect(form.locator(f"[name=study_ids][value='{study_id}']")).to_be_checked()
        self.submit(rs_a, form.locator("button[type=submit]"))
        assert "/rujukan/" in rs_a.url, f"rujukan tidak terbuat: {rs_a.url}"
        referral_path = rs_a.url.replace(a.base, "")

        self.step = "6. RS tujuan menerima rujukan"
        self.go(rs_b, "/rujukan?tab=masuk")
        expect(rs_b.get_by_text(f"Pasien Alur {run}").first).to_be_visible()
        self.go(rs_b, referral_path)
        self.submit(rs_b, rs_b.locator("button[name=action][value=diterima]"))
        expect(rs_b.locator(".badge, .pill, .status").filter(has_text="Diterima").first).to_be_visible()

        self.step = "7. portal pasien di HP"
        token = self.db.execute("select qr_token from patients where name = ?", (f"Pasien Alur {run}",)).fetchone()[0]
        hp = self.page(browser, mobile=True)
        self.go(hp, f"/p/{token}")
        hp.fill("input[name=birth_date]", born.isoformat())
        self.submit(hp, hp.locator("form button[type=submit]").first)
        expect(hp.get_by_text("Nefrolitiasis sinistra, uji alur browser").first).to_be_visible()
        hp.context.close()

        self.step = "8. antarmuka bahasa Inggris"
        self.go(rs_b, f"/diagnosa/{study_id}?lang=en")
        expect(rs_b.get_by_text("Physician Diagnosis").first).to_be_visible()
        self.go(rs_b, "/bahasa/id?next=/dasbor")

    def main(self) -> int:
        self.run_flow()
        self.db.close()
        for problem in self.problems:
            print("MASALAH", problem)
        if not self.problems:
            print(f"Alur lengkap lulus (uji {self.run}).")
        return 1 if self.problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--db", required=True, help="berkas SQLite instans yang diuji")
    parser.add_argument("--admin-path", default="/" + os.environ.get("ADMIN_LOGIN_PATH", "masuk-admin").strip("/"))
    parser.add_argument("--shots", default=tempfile.gettempdir(), help="folder tangkapan layar bila uji gagal")
    parser.add_argument("--chrome", default=os.environ.get("CHROME_PATH"), help="pakai Chrome terpasang, bukan Chromium Playwright")
    args = parser.parse_args()
    args.super_email, args.super_password = os.environ["SUPERADMIN_EMAIL"], os.environ["SUPERADMIN_PASSWORD"]
    args.password = "UjiAlur12345"
    return Flow(args).main()


if __name__ == "__main__":
    sys.exit(main())
