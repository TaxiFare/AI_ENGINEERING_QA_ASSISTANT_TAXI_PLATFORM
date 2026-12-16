import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    from backend.api.authentication_api.routes import auth
    from backend.api.authentication_api.main import app

    database = sqlite3.connect(":memory:", check_same_thread=False)
    database.execute(
        "CREATE TABLE users "
        "(username TEXT PRIMARY KEY, salt BLOB NOT NULL, password_hash BLOB NOT NULL)"
    )
    monkeypatch.setattr(auth, "database", database)
    monkeypatch.setattr(auth, "sessions", {})
    yield TestClient(app)
    database.close()


def test_signup_login_and_verify_flow(client):
    credentials = {"username": "alice", "password": "secure-password"}
    signup = client.post(
        "/signup",
        json={**credentials, "password_confirm": credentials["password"]},
    )
    assert signup.status_code == 200
    assert signup.json() == {"status": "created"}

    login = client.post("/login", json=credentials)
    assert login.status_code == 200
    token = login.json()["access_token"]

    verify = client.get("/verify", headers={"Authorization": f"Bearer {token}"})
    assert verify.status_code == 200
    assert verify.json() == {"username": "alice"}


def test_signup_rejects_duplicate_username(client):
    credentials = {
        "username": "alice",
        "password": "secure-password",
        "password_confirm": "secure-password",
    }
    assert client.post("/signup", json=credentials).status_code == 200
    duplicate = client.post("/signup", json=credentials)
    assert duplicate.status_code == 409


@pytest.mark.parametrize(
    ("endpoint", "payload"),
    [
        ("/signup", {"username": "alice", "password": "secure-password", "password_confirm": "different"}),
        ("/signup", {"username": "ab", "password": "secure-password", "password_confirm": "secure-password"}),
        ("/login", {"username": "alice", "password": "short"}),
    ],
)
def test_credentials_validation_is_preserved(client, endpoint, payload):
    assert client.post(endpoint, json=payload).status_code == 422
