import hashlib
import os
import secrets
import sqlite3
from threading import Lock

database_path = os.getenv("AUTH_DATABASE_PATH", ":memory:")
if not database_path.strip():
    raise ValueError("AUTH_DATABASE_PATH must not be empty")
database = sqlite3.connect(database_path, check_same_thread=False)
database.execute(
    "CREATE TABLE IF NOT EXISTS users "
    "(username TEXT PRIMARY KEY, salt BLOB NOT NULL, password_hash BLOB NOT NULL)"
)
database.commit()
sessions = {}
lock = Lock()


def password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


dev_username = os.getenv("DEV_AUTH_USERNAME", "")
dev_password = os.getenv("DEV_AUTH_PASSWORD", "")
if dev_username or dev_password:
    if not 3 <= len(dev_username) <= 20 or len(dev_password) < 8:
        raise ValueError("Invalid development account configuration")
    salt = secrets.token_bytes(16)
    database.execute(
        "INSERT OR IGNORE INTO users (username, salt, password_hash) VALUES (?, ?, ?)",
        (dev_username, salt, password_hash(dev_password, salt)),
    )
    database.commit()


