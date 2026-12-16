import sqlite3
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def auth_client(monkeypatch):
    from backend.api.authentication_api.main import app
    from backend.api.authentication_api.routes import auth

    database = sqlite3.connect(":memory:", check_same_thread=False)
    database.execute(
        "CREATE TABLE users "
        "(username TEXT PRIMARY KEY, salt BLOB NOT NULL, password_hash BLOB NOT NULL)"
    )
    monkeypatch.setattr(auth, "database", database)
    monkeypatch.setattr(auth, "sessions", {})
    with TestClient(app) as client:
        yield client, auth
    database.close()


def test_routers_share_users_and_sessions(auth_client):
    client, auth = auth_client
    credentials = {"username": "alice", "password": "secure-password"}
    signup_data = {**credentials, "password_confirm": credentials["password"]}

    signup = client.post("/signup", json=signup_data)
    assert signup.status_code == 200
    assert signup.json() == {"status": "created"}
    assert client.post("/signup", json=signup_data).status_code == 409
    assert client.post("/login", json={**credentials, "password": "incorrect"}).status_code == 401

    response = client.post("/login", json=credentials)
    assert response.status_code == 200
    assert response.json()["session_id"] == "alice"
    assert response.json()["token_type"] == "bearer"
    token = response.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    verified = client.get("/verify", headers=headers)
    assert verified.status_code == 200
    assert verified.json() == {"username": "alice"}

    auth.sessions[token] = ("alice", time.monotonic() - 1)
    expired = client.get("/verify", headers=headers)
    assert expired.status_code == 401
    assert expired.headers["www-authenticate"] == "Bearer"
    assert token not in auth.sessions


def test_verify_requires_bearer_token(auth_client):
    client, _ = auth_client
    response = client.get("/verify")
    assert response.status_code == 401
    assert response.json() == {"detail": "Bearer token required"}
    assert response.headers["www-authenticate"] == "Bearer"
