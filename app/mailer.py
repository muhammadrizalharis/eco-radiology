"""Pengiriman email lewat SMTP. Nonaktif sampai SMTP_HOST dan SMTP_FROM diisi."""
from __future__ import annotations

import logging
import smtplib
import ssl
import threading
from email.message import EmailMessage
from typing import Callable

from .config import get_settings

log = logging.getLogger("eco.mailer")


def configured() -> bool:
    settings = get_settings()
    return bool(settings.smtp_host and settings.smtp_from)


def _deliver(message: EmailMessage) -> None:
    settings = get_settings()
    try:
        if settings.smtp_port == 465:
            client: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20,
                                                   context=ssl.create_default_context())
        else:
            client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
        with client:
            if settings.smtp_starttls and settings.smtp_port != 465:
                client.starttls(context=ssl.create_default_context())
            if settings.smtp_user:
                client.login(settings.smtp_user, settings.smtp_password)
            client.send_message(message)
    except Exception as exc:  # jangan sampai kegagalan SMTP membocorkan apa pun ke pengguna
        log.warning("Gagal mengirim email: %s", exc.__class__.__name__)


# Domain khusus (RFC 2606/6761) yang tidak pernah punya kotak surat; dipakai akun uji dan contoh.
RESERVED_SUFFIXES = (".test", ".example", ".invalid", ".localhost", ".local")
RESERVED_DOMAINS = frozenset({"example.com", "example.net", "example.org"})


def deliverable(address: str) -> bool:
    domain = address.rpartition("@")[2].strip().lower().rstrip(".")
    return bool(domain) and domain not in RESERVED_DOMAINS and not domain.endswith(RESERVED_SUFFIXES)


def _spawn(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="eco-mailer", daemon=True).start()


def send(to: str, subject: str, body: str) -> bool:
    """Antrekan email di thread latar agar respons tidak menunggu server SMTP (dan waktu respons tidak membocorkan
    apakah email terdaftar). Mengembalikan False bila SMTP belum dikonfigurasi atau alamat memakai domain khusus uji."""
    if not configured() or not deliverable(to):
        return False
    message = EmailMessage()
    message["From"] = get_settings().smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    _spawn(lambda: _deliver(message))
    return True
