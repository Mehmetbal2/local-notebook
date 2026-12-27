"""Tell whether the initial admin user still has the well-known default password "admin".

Used by start.ps1 ("lan on") before the app is opened to the local network. To change a
password use reset_password.py (start.ps1 reset-password / start.sh reset-password).

    python scripts/admin_password.py check   -> prints "default", "ok" or "missing"

The admin user is the one named by ADMIN_USERNAME (default "admin").
"""
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bcrypt  # noqa: E402

from paths import get_sqlite_db_path  # noqa: E402

DEFAULT_PASSWORD = "admin"


def main() -> int:
    username = (os.getenv("ADMIN_USERNAME") or "admin").strip() or "admin"
    con = sqlite3.connect(get_sqlite_db_path(), timeout=30)
    try:
        # Sign-in names are case-insensitive.
        row = con.execute(
            "SELECT password_hash FROM users WHERE lower(username) = lower(?)", (username,)
        ).fetchone()
    finally:
        con.close()
    if row is None:
        print("missing")
    elif bcrypt.checkpw(DEFAULT_PASSWORD.encode(), row[0].encode()):
        print("default")
    else:
        print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
