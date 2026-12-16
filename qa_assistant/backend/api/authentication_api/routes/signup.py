import secrets
import sqlite3

from fastapi import APIRouter, HTTPException
from backend.api.authentication_api.core.schemas import RegisterUser

from backend.api.authentication_api.routes import auth

router = APIRouter()


@router.post("/signup")
def signup(input: RegisterUser):
    salt = secrets.token_bytes(16)
    hashed = auth.password_hash(input.password.get_secret_value(), salt)
    with auth.lock:
        try:
            auth.database.execute(
                "INSERT INTO users (username, salt, password_hash) VALUES (?, ?, ?)",
                (input.username, salt, hashed),
            )
            auth.database.commit()
        except sqlite3.IntegrityError as exc:
            auth.database.rollback()
            raise HTTPException(
                status_code=409, detail="Username already exists"
            ) from exc
    return {"status": "created"}
