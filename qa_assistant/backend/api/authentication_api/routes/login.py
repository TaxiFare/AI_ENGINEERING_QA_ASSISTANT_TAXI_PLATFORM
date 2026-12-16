import secrets
import time

from fastapi import APIRouter, HTTPException
from backend.api.authentication_api.core.schemas import UserCredentials

from backend.api.authentication_api.routes import auth

router = APIRouter()


@router.post("/login")
def login(input: UserCredentials):
    with auth.lock:
        stored = auth.database.execute(
            "SELECT salt, password_hash FROM users WHERE username = ?",
            (input.username,),
        ).fetchone()
    if stored is None or not secrets.compare_digest(
        auth.password_hash(input.password.get_secret_value(), stored[0]), stored[1]
    ):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = secrets.token_urlsafe(32)
    with auth.lock:
        auth.sessions[token] = (input.username, time.monotonic() + 8 * 60 * 60)
    return {"session_id": input.username, "access_token": token, "token_type": "bearer"}
