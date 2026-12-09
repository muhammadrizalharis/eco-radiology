#!/usr/bin/env python3
"""Pemantauan ECO-RADIOLOGY: dijalankan timer systemd pengguna tiap 5 menit (scripts/pasang_pantau.sh).

Memeriksa: /healthz publik (lewat setiap alamat IP domain) dan lokal, detak worker, umur antrean job, ruang disk, umur cadangan
terakhir, Ollama, dan percobaan masuk Super Admin yang gagal (login_admin) serta akun yang terkunci karena sandi salah berulang
(akun_dikunci); keduanya langsung diberitahukan tanpa menunggu putaran berikutnya. Bila hanya sebagian alamat IP situs yang tidak
terjangkau dari server (mis. satu alamat edge Cloudflare), yang dilaporkan jalur_edge, bukan situs_publik.
Notifikasi hanya dikirim saat status berubah (OK → masalah setelah PANTAU_GAGAL_BERTURUT kali berturut-turut, dan masalah → OK),
lewat email (SMTP_* + ALERT_EMAIL_TO) dan/atau Telegram (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID). Tanpa keduanya, perubahan tetap
dicatat di journal, di $STATE/pantau.log, dan di audit log (tampil pada kotak "Status layanan" dasbor Super Admin).
Bila PANTAU_HEARTBEAT_URL diisi (mis. URL ping healthchecks.io), alamat itu dipanggil setiap putaran yang semua pemeriksaan utamanya
OK (dead man's switch): bila server mati total sehingga skrip ini tidak berjalan, layanan luar itulah yang mengirim peringatan.

    python3 scripts/pantau.py            satu putaran pemeriksaan
    python3 scripts/pantau.py --status   cetak hasil pemeriksaan tanpa mengirim notifikasi
    python3 scripts/pantau.py --uji      kirim notifikasi uji ke semua saluran yang diatur

Hanya memakai pustaka standar Python (berjalan di host, di luar kontainer). Pengaturan dibaca dari lingkungan, lalu dari .env.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import shlex
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key] = value
    return values


class Config:
    def __init__(self, env: dict[str, str] | None = None, env_file: Path | None = None):
        self.file = read_env_file(env_file or ROOT / ".env")
        self.env = dict(os.environ if env is None else env)

    def get(self, name: str, default: str = "") -> str:
        value = self.env.get(name)
        if value is None or value == "":
            value = self.file.get(name, "")
        return value if value != "" else default

    def number(self, name: str, default: float) -> float:
        try:
            return float(self.get(name, str(default)))
        except ValueError:
            return default


class Check:
    def __init__(self, name: str, ok: bool, detail: str, threshold: int | None = None, essential: bool = True):
        self.name, self.ok, self.detail = name, ok, detail
        self.threshold = threshold   # None = PANTAU_GAGAL_BERTURUT
        self.essential = essential   # False = peringatan saja; tidak menahan heartbeat

    def as_dict(self) -> dict:
        return {"ok": self.ok, "detail": self.detail}


def http_get(url: str, timeout: float = 10) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"User-Agent": "eco-radiology-pantau"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(65536)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(65536)


def judge_healthz(name: str, status: int, body: bytes) -> Check:
    try:
        data = json.loads(body)
    except ValueError:
        data = {}
    if status != 200 or not data.get("db") or not data.get("storage"):
        return Check(name, False, f"HTTP {status}, db={data.get('db')}, storage={data.get('storage')}, worker={data.get('worker')}")
    return Check(name, True, f"HTTP 200, db & storage baik{', penyimpanan terenkripsi' if data.get('penyimpanan_terenkripsi') else ''}")


def check_healthz(name: str, base: str) -> Check:
    url = base.rstrip("/") + "/healthz"
    try:
        status, body = http_get(url)
    except Exception as exc:
        return Check(name, False, f"tidak terjangkau ({exc.__class__.__name__}: {exc})")
    return judge_healthz(name, status, body)


def routable_addresses(host: str, port: int) -> list[str]:
    """Alamat IP domain yang punya rute dari server ini (mis. alamat IPv6 dilewati bila server tanpa rute IPv6)."""
    addresses = []
    for family, _, _, _, sockaddr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        ip = sockaddr[0]
        if ip in addresses:
            continue
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as probe:   # connect UDP hanya mencari rute, tanpa mengirim paket
                probe.connect(sockaddr)
        except OSError:
            continue
        addresses.append(ip)
    return addresses


def http_get_via(url: str, ip: str, timeout: float = 10) -> tuple[int, bytes]:
    """GET ke `url` lewat alamat IP tertentu, dengan nama host asli untuk SNI, sertifikat, dan header Host."""
    parts = urllib.parse.urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    sock = socket.create_connection((ip, port), timeout)
    connection = http.client.HTTPConnection(parts.hostname, port, timeout=timeout)
    try:
        connection.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parts.hostname) \
            if parts.scheme == "https" else sock
        connection.request("GET", (parts.path or "/") + (f"?{parts.query}" if parts.query else ""),
                           headers={"User-Agent": "eco-radiology-pantau"})
        response = connection.getresponse()
        return response.status, response.read(65536)
    finally:
        connection.close()
        sock.close()


def check_public(base: str) -> list[Check]:
    """/healthz publik diperiksa lewat setiap alamat IP domain (mis. dua alamat edge Cloudflare).

    situs_publik bermasalah hanya bila tidak ada alamat yang menjawab, atau bila jawabannya sendiri buruk. Bila hanya sebagian
    alamat yang tidak terjangkau dari server ini, situs tetap dianggap baik dan jalur_edge yang melaporkannya: biasanya itu
    gangguan jaringan antara server dan alamat tersebut, sedangkan pengunjung dari jaringan lain tidak terdampak."""
    url = base.rstrip("/") + "/healthz"
    parts = urllib.parse.urlsplit(url)
    try:
        addresses = routable_addresses(parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80))
    except OSError as exc:
        return [Check("situs_publik", False, f"nama domain tidak dapat dicari ({exc.__class__.__name__}: {exc})")]
    if not addresses:
        return [Check("situs_publik", False, "tidak ada alamat IP domain yang punya rute dari server ini")]
    answers, failures = [], []
    for ip in addresses:
        try:
            answers.append((ip, judge_healthz("situs_publik", *http_get_via(url, ip))))
        except Exception as exc:
            failures.append(f"{ip} ({exc.__class__.__name__}: {exc})")
    if not answers:
        return [Check("situs_publik", False, f"tidak terjangkau lewat {len(addresses)} alamat: {'; '.join(failures)}"),
                Check("jalur_edge", False, f"{len(failures)} dari {len(addresses)} alamat tidak terjangkau (lihat situs_publik)",
                      essential=False)]
    ip, site = next(((ip, c) for ip, c in answers if c.ok), answers[0])
    site.detail += f" (lewat {len(answers)} dari {len(addresses)} alamat)"
    if failures:
        edge = Check("jalur_edge", False, f"server tidak terhubung ke {len(failures)} dari {len(addresses)} alamat situs: "
                     f"{'; '.join(failures)}. Situs tetap terjangkau lewat {ip}; pengunjung dari jaringan lain biasanya tidak "
                     "terdampak. Bila berlanjut, minta pengelola jaringan memeriksa koneksi ke alamat itu.", essential=False)
    else:
        edge = Check("jalur_edge", True, f"semua {len(addresses)} alamat terjangkau", essential=False)
    return [site, edge]


def psql(config: Config, sql: str, variables: dict[str, str] | None = None) -> str:
    command = shlex.split(config.get("PANTAU_DB_EXEC", config.get("CADANGAN_DB_EXEC", "docker compose exec -T db")))
    command += ["psql", "-U", "eco", "-d", "eco", "-At", "-q", "-v", "ON_ERROR_STOP=1"]
    for key, value in (variables or {}).items():
        command += ["-v", f"{key}={value}"]
    result = subprocess.run(command, input=sql, capture_output=True, text=True, timeout=30, cwd=ROOT)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip()[:300] or f"psql keluar dengan kode {result.returncode}")
    return result.stdout.strip()


def check_workers(config: Config) -> Check:
    need = int(config.number("PANTAU_JUMLAH_WORKER", config.number("WORKER_REPLICAS", 3)))
    fresh = int(config.number("PANTAU_DETAK_MAKS_DETIK", 180))
    try:
        alive = int(psql(config, f"SELECT count(*) FROM worker_heartbeats WHERE seen_at > now() - interval '{fresh} seconds';") or 0)
    except Exception as exc:
        return Check("worker", False, f"detak worker tidak dapat dibaca: {exc}")
    return Check("worker", alive >= need, f"{alive} worker hidup (minimal {need}, detak ≤ {fresh} detik)")


def check_queue(config: Config) -> Check:
    limit = config.number("PANTAU_ANTREAN_MAKS_MENIT", 30)
    try:
        row = psql(config, "SELECT count(*), coalesce(floor(extract(epoch FROM now() - min(created_at))), 0) "
                           "FROM jobs WHERE status = 'pending';")
        count, age = (int(float(x)) for x in row.split("|"))
    except Exception as exc:
        return Check("antrean", False, f"antrean tidak dapat dibaca: {exc}")
    minutes = age / 60
    return Check("antrean", count == 0 or minutes <= limit,
                 f"{count} job menunggu" + (f", tertua {minutes:.0f} menit (batas {limit:.0f})" if count else ""))


def check_disk(config: Config) -> Check:
    """Masalah bila ruang kosong di bawah PANTAU_DISK_MIN_PERSEN (bawaan 5%) atau di bawah PANTAU_DISK_MIN_GB (bawaan 20 GB)."""
    min_percent = config.number("PANTAU_DISK_MIN_PERSEN", 5)
    min_gb = config.number("PANTAU_DISK_MIN_GB", 20)
    paths = [p for p in config.get("PANTAU_DISK_PATHS", f"{ROOT}:/").split(":") if p]
    ok, parts = True, []
    for path in dict.fromkeys(paths):
        try:
            usage = shutil.disk_usage(path)
        except OSError as exc:
            parts.append(f"{path}: {exc.strerror}")
            ok = False
            continue
        free, free_gb = usage.free / usage.total * 100, usage.free / 1e9
        ok = ok and free >= min_percent and free_gb >= min_gb
        parts.append(f"{path}: {free:.0f}% ({free_gb:.0f} GB) kosong")
    return Check("disk", ok, "; ".join(parts) + f" (minimal {min_percent:.0f}% dan {min_gb:.0f} GB)")


def check_backup(config: Config, state: Path) -> Check | None:
    limit = config.number("PANTAU_CADANGAN_MAKS_JAM", 48)
    if limit <= 0:
        return None
    last = None
    try:
        value = psql(config, "SELECT coalesce(floor(extract(epoch FROM max(created_at))), 0) FROM audit_logs WHERE action = 'cadangan';")
        last = float(value) or None
    except Exception:
        pass
    marker = state / "cadangan-terakhir.txt"
    if marker.exists():
        last = max(last or 0, marker.stat().st_mtime)
    if not last:
        return Check("cadangan", False, "belum pernah ada cadangan yang berhasil")
    hours = (time.time() - last) / 3600
    when = datetime.fromtimestamp(last).strftime("%Y-%m-%d %H:%M")
    return Check("cadangan", hours <= limit, f"cadangan terakhir {when} ({hours:.0f} jam lalu, batas {limit:.0f} jam)")


def check_ollama(config: Config) -> Check | None:
    if config.get("VLM_ENABLED", "true").lower() in {"0", "false", "no", "tidak", "off"}:
        return None
    urls = [config.get("OLLAMA_URL", "http://127.0.0.1:11436")]
    urls += [u.strip() for u in config.get("OLLAMA_FALLBACK_URLS").split(",") if u.strip()]
    up, down = [], []
    for url in dict.fromkeys(u.rstrip("/") for u in urls):
        try:
            status, _ = http_get(url + "/api/tags", timeout=5)
            (up if status == 200 else down).append(url)
        except Exception:
            down.append(url)
    ports = ", ".join(f":{urllib.parse.urlsplit(u).port or u}" for u in down)
    detail = f"{len(up)}/{len(up) + len(down)} instance menjawab" + (f" (mati: {ports})" if down else "")
    return Check("ollama", bool(up), detail)


def check_admin_logins(config: Config) -> Check | None:
    """Masalah bila ada ≥ PANTAU_LOGIN_ADMIN_MAKS percobaan gagal di pintu masuk Super Admin dalam PANTAU_LOGIN_ADMIN_MENIT terakhir."""
    limit = int(config.number("PANTAU_LOGIN_ADMIN_MAKS", 5))
    minutes = int(config.number("PANTAU_LOGIN_ADMIN_MENIT", 30))
    if limit <= 0:
        return None
    try:
        count = int(psql(config, f"SELECT count(*) FROM audit_logs WHERE action = 'login_admin_gagal' "
                                 f"AND created_at > now() - interval '{minutes} minutes';") or 0)
    except Exception as exc:
        return Check("login_admin", True, f"catatan masuk Super Admin tidak dapat dibaca: {exc}")
    return Check("login_admin", count < limit,
                 f"{count} percobaan masuk Super Admin gagal dalam {minutes} menit terakhir (batas {limit}); "
                 "lihat Audit log, aksi login_admin_gagal", threshold=1)


def check_account_locks(config: Config) -> Check | None:
    """Masalah bila ada akun yang terkunci karena percobaan sandi salah (audit login_akun_dikunci) dalam PANTAU_AKUN_DIKUNCI_MENIT terakhir."""
    minutes = int(config.number("PANTAU_AKUN_DIKUNCI_MENIT", 60))
    if minutes <= 0:
        return None
    try:
        count = int(psql(config, f"SELECT count(*) FROM audit_logs WHERE action = 'login_akun_dikunci' "
                                 f"AND created_at > now() - interval '{minutes} minutes';") or 0)
    except Exception as exc:
        return Check("akun_dikunci", True, f"catatan penguncian akun tidak dapat dibaca: {exc}")
    return Check("akun_dikunci", count == 0,
                 f"{count} penguncian akun karena sandi salah berulang dalam {minutes} menit terakhir; "
                 "lihat Audit log, aksi login_akun_dikunci", threshold=1)


def ping_heartbeat(config: Config, checks: list[Check]) -> str | None:
    """Panggil PANTAU_HEARTBEAT_URL bila semua pemeriksaan utama OK (peringatan seperti jalur_edge tidak dihitung).
    Alamatnya tidak pernah ditampilkan (bisa berisi token)."""
    url = config.get("PANTAU_HEARTBEAT_URL")
    if not url:
        return None
    if not all(c.ok for c in checks if c.essential):
        return "heartbeat tidak dikirim (ada masalah)"
    try:
        status, _ = http_get(url, timeout=10)
    except Exception as exc:
        return f"heartbeat GAGAL ({exc.__class__.__name__})"
    return "heartbeat terkirim" if 200 <= status < 300 else f"heartbeat GAGAL (HTTP {status})"


def run_checks(config: Config, state: Path) -> list[Check]:
    checks: list[Check] = []
    public = config.get("PANTAU_URL_PUBLIK", config.get("PUBLIC_BASE_URL"))
    if public and public != "-":
        checks += check_public(public)
    local = config.get("PANTAU_URL_APP", f"http://127.0.0.1:{config.get('APP_PORT', '8096')}")
    if local != "-":
        checks.append(check_healthz("aplikasi", local))
    checks += [check_workers(config), check_queue(config), check_disk(config)]
    checks += [c for c in (check_backup(config, state), check_ollama(config), check_admin_logins(config),
                                    check_account_locks(config)) if c is not None]
    return checks


def evaluate(checks: list[Check], previous: dict, threshold: int) -> tuple[dict, list[str], list[str]]:
    """Gabungkan hasil dengan status sebelumnya. Hasil: (status baru, daftar masalah baru, daftar yang pulih)."""
    current, problems, recovered = {}, [], []
    for check in checks:
        before = previous.get(check.name, {})
        fails = 0 if check.ok else int(before.get("fails", 0)) + 1
        alerted = bool(before.get("alerted"))
        if not check.ok and not alerted and fails >= (check.threshold or threshold):
            problems.append(f"{check.name}: {check.detail}")
            alerted = True
        elif check.ok and alerted:
            recovered.append(f"{check.name}: {check.detail}")
            alerted = False
        current[check.name] = {"ok": check.ok, "fails": fails, "alerted": alerted, "detail": check.detail}
    for name, before in previous.items():   # pemeriksaan yang dimatikan: anggap pulih bila sebelumnya bermasalah
        if name not in current and before.get("alerted"):
            recovered.append(f"{name}: tidak lagi diperiksa")
    return current, problems, recovered


def compose_message(problems: list[str], recovered: list[str]) -> tuple[str, str]:
    host = socket.gethostname()
    if problems:
        subject = f"[ECO-RADIOLOGY] MASALAH: {', '.join(p.split(':')[0] for p in problems)}"
    else:
        subject = f"[ECO-RADIOLOGY] PULIH: {', '.join(p.split(':')[0] for p in recovered)}"
    lines = [f"Pemantauan ECO-RADIOLOGY di {host}, {datetime.now():%Y-%m-%d %H:%M}"]
    if problems:
        lines += ["", "Masalah:"] + [f"- {p}" for p in problems]
    if recovered:
        lines += ["", "Pulih:"] + [f"- {p}" for p in recovered]
    return subject, "\n".join(lines)


def send_email(config: Config, subject: str, body: str) -> str | None:
    to = [a.strip() for a in config.get("ALERT_EMAIL_TO").split(",") if a.strip()]
    host = config.get("SMTP_HOST")
    if not to or not host:
        return None
    port = int(config.number("SMTP_PORT", 587))
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, config.get("SMTP_FROM", config.get("SMTP_USER")), ", ".join(to)
    message.set_content(body)
    context = ssl.create_default_context()
    if port == 465:
        client = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
    else:
        client = smtplib.SMTP(host, port, timeout=30)
    with client:
        if port != 465 and config.get("SMTP_STARTTLS", "true").lower() not in {"0", "false", "no", "tidak", "off"}:
            client.starttls(context=context)
        if config.get("SMTP_USER"):
            client.login(config.get("SMTP_USER"), config.get("SMTP_PASSWORD"))
        client.send_message(message)
    return f"email ke {len(to)} penerima"


def send_telegram(config: Config, subject: str, body: str) -> str | None:
    token, chat = config.get("TELEGRAM_BOT_TOKEN"), config.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return None
    data = urllib.parse.urlencode({"chat_id": chat, "text": f"{subject}\n\n{body}"[:4000]}).encode()
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from None   # jangan tampilkan URL (berisi token)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"tidak terhubung ({exc.reason})") from None
    return "Telegram"


def notify(config: Config, subject: str, body: str) -> list[str]:
    results = []
    for sender in (send_email, send_telegram):
        try:
            sent = sender(config, subject, body)
            if sent:
                results.append(f"terkirim: {sent}")
        except Exception as exc:
            results.append(f"GAGAL {sender.__name__.removeprefix('send_')}: {exc}")
    return results or ["tidak ada saluran notifikasi yang diatur (ALERT_EMAIL_TO+SMTP_* atau TELEGRAM_*)"]


def log_line(state: Path, text: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {text}", flush=True)
    with (state / "pantau.log").open("a") as handle:
        handle.write(f"[{stamp}] {text}\n")


def record_audit(config: Config, detail: str) -> None:
    psql(config, "INSERT INTO audit_logs (id, created_at, action, detail, ip) VALUES (gen_random_uuid(), now(), 'pemantauan', "
                 ":'detail', '');\n", {"detail": detail[:1900]})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pemantauan ECO-RADIOLOGY")
    parser.add_argument("--status", action="store_true", help="cetak hasil pemeriksaan tanpa notifikasi dan tanpa mengubah status")
    parser.add_argument("--uji", action="store_true", help="kirim notifikasi uji")
    parser.add_argument("--url-publik", help="alamat publik situs (menimpa PANTAU_URL_PUBLIK/PUBLIC_BASE_URL)")
    args = parser.parse_args(argv)
    config = Config()
    if args.url_publik:
        config.env["PANTAU_URL_PUBLIK"] = args.url_publik
    state = Path(config.get("CADANGAN_STATE_DIR", str(Path.home() / ".local" / "state" / "eco-radiology")))
    state.mkdir(parents=True, exist_ok=True)
    if args.uji:
        results = notify(config, "[ECO-RADIOLOGY] Uji notifikasi", "Ini notifikasi uji dari scripts/pantau.py.")
        print("\n".join(results))
        return 0 if all(not r.startswith("GAGAL") and r.startswith("terkirim") for r in results) else 1
    checks = run_checks(config, state)
    if args.status:
        for check in checks:
            print(f"{'OK     ' if check.ok else 'MASALAH'} {check.name}: {check.detail}")
        return 0 if all(c.ok for c in checks) else 1
    status_file = state / "pantau-status.json"
    try:
        previous = json.loads(status_file.read_text()).get("checks", {})
    except (OSError, ValueError):
        previous = {}
    current, problems, recovered = evaluate(checks, previous, max(1, int(config.number("PANTAU_GAGAL_BERTURUT", 2))))
    temp = status_file.with_suffix(".sementara")
    temp.write_text(json.dumps({"waktu": datetime.now().isoformat(timespec="seconds"), "checks": current}, indent=1))
    temp.replace(status_file)
    bad = [c for c in checks if not c.ok]
    if problems or recovered:
        subject, body = compose_message(problems, recovered)
        log_line(state, subject)
        for result in notify(config, subject, body):
            log_line(state, result)
        try:
            record_audit(config, body.split("\n", 1)[1].strip().replace("\n", " "))
        except Exception as exc:
            log_line(state, f"catatan audit tidak tertulis: {exc}")
    else:
        print("; ".join(f"{c.name}: {'OK' if c.ok else 'MASALAH'}" for c in checks))
    if bad:
        print("masalah berlangsung: " + "; ".join(f"{c.name}: {c.detail}" for c in bad))
    beat = ping_heartbeat(config, checks)
    if beat and "GAGAL" in beat:
        log_line(state, beat)
    elif beat:
        print(beat)
    return 0


if __name__ == "__main__":
    sys.exit(main())
