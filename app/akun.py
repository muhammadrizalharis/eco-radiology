"""Perintah pengelola server untuk akun yang terkunci (mis. Super Admin kehilangan HP autentikator).

    python -m app.akun reset-2fa EMAIL     nonaktifkan verifikasi dua langkah
    python -m app.akun akhiri-sesi EMAIL   akhiri sesi aktif di semua perangkat
    python -m app.akun atur-sandi EMAIL    atur kata sandi baru (diketik, tidak tampil) dan akhiri sesi
"""
from __future__ import annotations

import sys
from getpass import getpass

from sqlalchemy import func, select

from . import twofa
from .db import SessionLocal
from .deps import end_session
from .models import User
from .security import hash_password, password_problem
from .services import audit

COMMANDS = {"reset-2fa", "akhiri-sesi", "atur-sandi"}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in COMMANDS:
        print(__doc__.strip())
        return 2
    command, email = argv[0], argv[1].strip().lower()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email))
        if user is None:
            print("Akun tidak ditemukan.")
            return 1
        if command == "reset-2fa":
            twofa.disable(db, user)
            audit(db, "reset_2fa", user, detail="lewat server")
        elif command == "atur-sandi":
            password = getpass("Kata sandi baru: ")
            problem = password_problem(password) or (None if getpass("Ulangi: ") == password else "Konfirmasi tidak sama.")
            if problem:
                print(problem)
                return 1
            user.password_hash = hash_password(password)
            end_session(user)
            audit(db, "reset_sandi", user, detail="lewat server")
        else:
            end_session(user)
            audit(db, "akhiri_sesi", user, detail="lewat server")
        db.commit()
    print("Selesai.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
