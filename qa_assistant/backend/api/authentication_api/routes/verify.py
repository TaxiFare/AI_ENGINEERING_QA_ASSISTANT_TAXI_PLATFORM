import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.api.authentication_api.routes import auth

router = APIRouter()
bearer = HTTPBearer(auto_error=False)


@router.get("/verify")
def verify(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    with auth.lock:
        session = auth.sessions.get(credentials.credentials)
        if session is not None and session[1] <= time.monotonic():
            del auth.sessions[credentials.credentials]
            session = None
    if session is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {"username": session[0]}
