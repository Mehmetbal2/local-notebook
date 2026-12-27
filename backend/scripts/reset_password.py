#!/usr/bin/env python3
"""Set a new password for an account from the terminal, for a forgotten admin password.

    ./start.sh reset-password [user name]

The new password is typed twice and is never shown, logged or taken from the command line.
Whoever can run this can already read the database file, so it opens nothing new.
"""

from __future__ import annotations

import asyncio
import getpass
import logging
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "packages"))

MIN_LENGTH = 6
MAX_BYTES = 72  # bcrypt reads no more than this

TEXTS = {
    "tr": {
        "no_db": "Veritabanı bulunamadı: {path}\nUygulamayı en az bir kez başlatmış olmalısınız.",
        "unknown": "'{name}' adında bir kullanıcı yok. Kayıtlı kullanıcılar: {names}",
        "account": "Kullanıcı: {name}",
        "hint": "Yeni şifreyi yazın. Yazarken ekranda hiçbir şey görünmez; bu normaldir.",
        "first": "Yeni şifre: ",
        "second": "Yeni şifre (tekrar): ",
        "short": "Şifre en az {n} karakter olmalı.",
        "long": "Şifre çok uzun (en çok {n} bayt).",
        "differ": "İki şifre aynı değil.",
        "cancelled": "Vazgeçildi; şifre değişmedi.",
        "failed": "Şifre değişmedi.",
        "done": "Şifre değiştirildi. '{name}' kullanıcı adı ve yeni şifreyle giriş yapabilirsiniz.\n"
                "Bu hesabın açık oturumları kapatıldı.",
        "old_file": "Artık geçerli olmayan ilk şifre dosyasını silebilirsiniz: {path}",
    },
    "en": {
        "no_db": "Database not found: {path}\nThe app must have been started at least once.",
        "unknown": "There is no user named '{name}'. Existing users: {names}",
        "account": "User: {name}",
        "hint": "Type the new password. Nothing appears on the screen while you type; that is normal.",
        "first": "New password: ",
        "second": "New password (again): ",
        "short": "The password must have at least {n} characters.",
        "long": "The password is too long (at most {n} bytes).",
        "differ": "The two passwords are not the same.",
        "cancelled": "Cancelled; the password was not changed.",
        "failed": "The password was not changed.",
        "done": "Password changed. You can sign in as '{name}' with the new password.\n"
                "Open sessions of this account were closed.",
        "old_file": "You can delete the file with the first password, which no longer works: {path}",
    },
}


def text(key: str, **values) -> str:
    language = os.getenv("LC_ALL") or os.getenv("LC_MESSAGES") or os.getenv("LANG") or ""
    return TEXTS["tr" if language.lower().startswith("tr") else "en"][key].format(**values)


def ask_password(ask=getpass.getpass, attempts: int = 3) -> str | None:
    """The new password, typed twice; None when it was not usable after a few tries."""
    print(text("hint"))
    for _ in range(attempts):
        password = ask(text("first"))
        if len(password) < MIN_LENGTH:
            print(text("short", n=MIN_LENGTH))
        elif len(password.encode("utf-8")) > MAX_BYTES:
            print(text("long", n=MAX_BYTES))
        elif ask(text("second")) != password:
            print(text("differ"))
        else:
            return password
    return None


async def reset(name: str, ask=getpass.getpass) -> int:
    import models  # noqa: F401
    from database import AsyncSessionLocal, engine
    from dependencies.auth import hash_password
    from models.user import User
    from sqlalchemy import select
    from utils.usernames import find_user

    try:
        async with AsyncSessionLocal() as db:
            user = await find_user(db, name)
            if user is None:
                names = (await db.execute(select(User.username).order_by(User.username))).scalars().all()
                print(text("unknown", name=name, names=", ".join(names) or "-"))
                return 1
            user_id, username, is_admin = user.id, user.username, user.is_admin
        print(text("account", name=username))

        password = ask_password(ask)
        if password is None:
            print(text("failed"))
            return 1
        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            # Sign-in tokens carry a fingerprint of the password hash, so old ones stop working.
            user.password_hash = hash_password(password)
            await db.commit()
    finally:
        await engine.dispose()

    print(text("done", name=username))
    old_file = data_dir() / "admin_password.txt"
    if is_admin and old_file.exists():
        print(text("old_file", path=old_file))
    return 0


def data_dir() -> Path:
    return Path(os.getenv("LOCAL_NOTEBOOK_DATA_DIR") or BACKEND_DIR.parent / "local-notebook-data")


def main() -> int:
    path = data_dir() / "local_notebook.db"
    if not path.exists():
        print(text("no_db", path=path))
        return 1
    os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    logging.disable(logging.CRITICAL)
    name = sys.argv[1] if len(sys.argv) > 1 else os.getenv("ADMIN_USERNAME") or "admin"
    try:
        return asyncio.run(reset(name))
    except (KeyboardInterrupt, EOFError):
        print("\n" + text("cancelled"))
        return 1


if __name__ == "__main__":
    sys.exit(main())
