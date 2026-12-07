"""Uji asap di browser sungguhan (Chromium lewat Playwright) terhadap instans lokal berisi data demo.

Setiap halaman utama dibuka untuk setiap peran, di layar desktop (1440 px) dan HP (390 px). Uji gagal bila ada:
- pelanggaran Content-Security-Policy (skrip/gaya sebaris yang diblokir browser),
- galat JavaScript,
- halaman yang menjawab 4xx/5xx,
- halaman yang lebih lebar dari layar HP (harus digeser ke samping).

Instans dijalankan dengan SEED_DEMO=true dan SQLite; berkas basis data dibaca untuk mengambil ID contoh dan
melepas kunci satu-sesi antarlogin. Contoh (lihat juga .github/workflows/uji.yml):

    python scripts/uji_browser.py --base http://127.0.0.1:8000 --db /tmp/eco/demo.db
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys

from playwright.sync_api import sync_playwright

WATCH = """window.__csp = [];
document.addEventListener('securitypolicyviolation', e => window.__csp.push(
  e.violatedDirective + ' ' + (e.blockedURI || 'inline') + ' ' + (e.sourceFile || '') + ':' + e.lineNumber));
window.print = () => {};"""
OVERFLOW = """(() => {
  const width = document.documentElement.clientWidth, full = document.documentElement.scrollWidth;
  if (full <= width + 1) return null;
  const wide = [...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > width + 1);
  return full + ' px; ' + wide.slice(-3).map(e => e.tagName.toLowerCase() + '.' + String(e.className).replace(/ +/g, '.')).join(', ');
})()"""
VIEWPORTS = {"desktop": (1440, 900), "HP": (390, 844)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--db", required=True, help="berkas SQLite instans yang diuji")
    parser.add_argument("--admin-path", default="/" + os.environ.get("ADMIN_LOGIN_PATH", "masuk-admin").strip("/"))
    parser.add_argument("--chrome", default=os.environ.get("CHROME_PATH"), help="pakai Chrome terpasang, bukan Chromium Playwright")
    args = parser.parse_args()
    demo_password = os.environ["DEMO_PASSWORD"]
    super_email, super_password = os.environ["SUPERADMIN_EMAIL"], os.environ["SUPERADMIN_PASSWORD"]

    db = sqlite3.connect(args.db)
    token, birth = db.execute("select qr_token, birth_date from patients order by created_at limit 1").fetchone()
    pid = db.execute("select id from patients order by created_at limit 1").fetchone()[0]
    sid = db.execute("select id from studies order by created_at limit 1").fetchone()[0]
    hid = db.execute("select id from hospitals order by created_at limit 1").fetchone()[0]
    slug = db.execute("select slug from articles order by created_at limit 1").fetchone()[0]
    pages = {
        None: ["/welcome", "/daftar", "/android", "/kebijakan-privasi", args.admin_path, "/lupa-sandi", f"/p/{token}"],
        "dokter@rsud-demo.id": [
            "/dasbor", "/diagnosa", f"/diagnosa?pasien={pid}", f"/diagnosa/{sid}", "/pemeriksaan", f"/pemeriksaan/{sid}/laporan", "/pasien",
            f"/pasien?id={pid}&tab=qr", f"/pasien?id={pid}&tab=riwayat", "/pasien/baru", f"/pasien/{pid}/ubah", f"/pasien/{pid}/rujuk",
            f"/pasien/{pid}/kartu", "/rujukan", "/rujukan?tab=keluar", "/pindai", "/berita", f"/berita/{slug}", "/rumah-sakit",
            "/cari?q=demo", "/pengaturan", "/pengaturan?tab=rs"],
        "admin@rsud-demo.id": ["/pengaturan?tab=pengguna", "/berita/tulis", f"/berita/{slug}/ubah"],
        super_email: ["/admin", "/admin?uji=1", f"/admin/rs/{hid}", "/pengaturan/audit", "/dasbor"],
    }
    problems: list[str] = []
    visited = 0

    def release_sessions() -> None:
        # Satu akun hanya boleh aktif di satu perangkat; setiap konteks browser baru dianggap perangkat lain.
        db.execute("update users set session_token = NULL, session_seen_at = NULL, session_device = ''")
        db.execute("delete from rate_hits")
        db.commit()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chrome or None, args=["--no-sandbox"])
        for view, (width, height) in VIEWPORTS.items():
            for email, paths in pages.items():
                context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=view == "HP",
                                              has_touch=view == "HP", timezone_id="Asia/Makassar")
                context.add_init_script(WATCH)
                page = context.new_page()
                where = {"path": ""}
                page.on("pageerror", lambda e: problems.append(f"[{view}] {where['path']}: galat JS {str(e)[:200]}"))
                page.on("console", lambda m: problems.append(f"[{view}] {where['path']}: {m.text[:200]}")
                        if m.type == "error" and ("Content Security Policy" in m.text or "Refused" in m.text) else None)
                if email:
                    release_sessions()
                    is_super = email == super_email
                    where["path"] = f"{args.admin_path if is_super else '/welcome'} (masuk sebagai {email})"
                    page.goto(args.base + (args.admin_path if is_super else "/welcome"))
                    page.fill("input[name=email]", email)
                    page.fill("input[name=password]", super_password if is_super else demo_password)
                    page.click("button[type=submit]")
                    page.wait_for_load_state("networkidle")
                    if "/dasbor" not in page.url and "/admin" not in page.url:
                        problems.append(f"[{view}] gagal masuk sebagai {email}: {page.url}")
                        context.close()
                        continue
                for path in paths:
                    where["path"] = path
                    response = page.goto(args.base + path)
                    page.wait_for_load_state("networkidle")
                    visited += 1
                    if response is None or response.status >= 400:
                        problems.append(f"[{view}] {path}: HTTP {response.status if response else '-'}")
                    if path.startswith("/p/") and page.query_selector("input[name=birth_date]"):
                        page.fill("input[name=birth_date]", str(birth))
                        page.click("button[type=submit]")
                        page.wait_for_load_state("networkidle")
                        where["path"] = path + " (setelah verifikasi tanggal lahir)"
                        if "/rekam" not in page.url and "pemeriksaan" not in page.content():
                            problems.append(f"[{view}] portal pasien tidak terbuka setelah verifikasi: {page.url}")
                    for item in page.evaluate("window.__csp || []"):
                        problems.append(f"[{view}] {where['path']}: CSP {item}")
                    if view == "HP" and (wide := page.evaluate(OVERFLOW)):
                        problems.append(f"[{view}] {where['path']}: lebih lebar dari layar ({wide})")
                context.close()
        browser.close()
    db.close()
    print(f"{visited} halaman diperiksa (desktop dan HP).")
    for problem in problems:
        print("MASALAH", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
