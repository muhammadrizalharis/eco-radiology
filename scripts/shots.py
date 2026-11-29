"""Ambil screenshot halaman ECO-RADIOLOGY (headless) untuk dibandingkan dengan desain.

python scripts/shots.py [--base URL] [--email E --password P] path1 path2 ...
"""
import argparse
import asyncio
import os
from pathlib import Path

from playwright.async_api import async_playwright


async def main(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = await browser.new_context(viewport={"width": args.width, "height": args.height}, device_scale_factor=1)
        page = await ctx.new_page()
        if args.email:
            await page.goto(f"{args.base}{args.login}")
            await page.fill("input[name=email]", args.email)
            await page.fill("input[name=password]", args.password)
            await page.click("button[type=submit]")
            await page.wait_for_load_state("networkidle")
        for i, path in enumerate(args.paths):
            await page.goto(f"{args.base}{path}")
            await page.wait_for_load_state("networkidle")
            await page.wait_for_timeout(600)
            name = out / f"{i:02d}_{path.strip('/').replace('/', '_').replace('?', '_').replace('&', '_').replace('=', '-') or 'root'}.png"
            await page.screenshot(path=str(name), full_page=args.full)
            print(name)
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=os.environ.get("ECO_BASE", "http://127.0.0.1:8096"))
    parser.add_argument("--email")
    parser.add_argument("--password")
    parser.add_argument("--login", default="/welcome", help="halaman login: /welcome (akun RS) atau nilai ADMIN_LOGIN_PATH (Super Admin)")
    parser.add_argument("--out", default="/tmp/eco_shots")
    parser.add_argument("--width", type=int, default=1600)
    parser.add_argument("--height", type=int, default=1070)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("paths", nargs="+")
    asyncio.run(main(parser.parse_args()))
