import hashlib
import os
import secrets
import sqlite3
import time
from threading import Lock

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from src.core.schemas import RegisterUser, UserCredentials

app = FastAPI(title="Auth API")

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
bearer = HTTPBearer(auto_error=False)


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


@app.post("/signup")
def signup(input: RegisterUser):
    salt = secrets.token_bytes(16)
    hashed = password_hash(input.password.get_secret_value(), salt)
    with lock:
        try:
            database.execute(
                "INSERT INTO users (username, salt, password_hash) VALUES (?, ?, ?)",
                (input.username, salt, hashed),
            )
            database.commit()
        except sqlite3.IntegrityError as exc:
            database.rollback()
            raise HTTPException(
                status_code=409, detail="Username already exists"
            ) from exc
    return {"status": "created"}


@app.post("/login")
def login(input: UserCredentials):
    with lock:
        stored = database.execute(
            "SELECT salt, password_hash FROM users WHERE username = ?",
            (input.username,),
        ).fetchone()
    if stored is None or not secrets.compare_digest(
        password_hash(input.password.get_secret_value(), stored[0]), stored[1]
    ):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = secrets.token_urlsafe(32)
    with lock:
        sessions[token] = (input.username, time.monotonic() + 8 * 60 * 60)
    return {"session_id": input.username, "access_token": token, "token_type": "bearer"}


@app.get("/verify")
def verify(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    with lock:
        session = sessions.get(credentials.credentials)
        if session is not None and session[1] <= time.monotonic():
            del sessions[credentials.credentials]
            session = None
    if session is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {"username": session[0]}
