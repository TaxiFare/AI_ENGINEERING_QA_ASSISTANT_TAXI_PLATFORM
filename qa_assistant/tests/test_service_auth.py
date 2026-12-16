from uuid import uuid4
from types import SimpleNamespace

import pytest
import requests
from fastapi.testclient import TestClient


@pytest.fixture
def clients(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common
    from backend.api.authentication_api.routes import auth
    from backend.api.authentication_api.main import app as auth_app

    auth_client = TestClient(auth_app)

    def verify_request(url, headers, timeout, allow_redirects):
        assert url.endswith("/verify")
        assert allow_redirects is False
        return auth_client.get("/verify", headers=headers)

    monkeypatch.setattr(common.requests, "get", verify_request)
    return TestClient(main.app), auth_client


def test_signup_login_and_authorized_history(clients):
    main, auth = clients
    username = f"u{uuid4().hex[:12]}"
    credentials = {"username": username, "password": "secure-password"}
    signup = auth.post("/signup", json={**credentials, "password_confirm": "secure-password"})
    assert signup.status_code == 200
    assert auth.post("/signup", json={**credentials, "password_confirm": "secure-password"}).status_code == 409
    assert auth.post("/login", json={**credentials, "password": "incorrect-password"}).status_code == 401
    login = auth.post("/login", json=credentials)
    assert login.status_code == 200
    assert login.json()["session_id"] == username
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    assert main.post("/history", json={"history_type": "pipeline", "session_id": username}).status_code == 401
    history = main.post(
        "/history", json={"history_type": "pipeline", "session_id": username}, headers=headers
    )
    assert history.status_code == 200
    assert history.json() == {"history": []}
    assert main.post(
        "/history", json={"history_type": "pipeline", "session_id": "someone_else"}, headers=headers
    ).status_code == 403
    assert main.post(
        "/chat",
        json={"message": "hello", "config": {"configurable": {"thread_id": "chat:someone_else"}}},
        headers=headers,
    ).status_code == 403
    assert main.post(
        "/history",
        json={"history_type": "pipeline", "session_id": username},
        headers={"Authorization": "Bearer invalid"},
    ).status_code == 401


@pytest.mark.parametrize("endpoint", ["analyze", "generate_test", "explain_test", "full_pipeline", "chat", "history"])
def test_all_assistant_endpoints_require_authentication(clients, endpoint):
    main, _ = clients
    assert main.post(f"/{endpoint}", json={}).status_code == 401


def test_auth_service_unavailable_is_reported(clients, monkeypatch):
    main, _ = clients
    from backend.api.assistant_api.routes import common as assistant

    def unavailable(*args, **kwargs):
        raise requests.ConnectionError("connection failed")

    monkeypatch.setattr(assistant.requests, "get", unavailable)
    response = main.post(
        "/history",
        json={"history_type": "pipeline", "session_id": "alice"},
        headers={"Authorization": "Bearer token"},
    )
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication service unavailable"}


@pytest.mark.parametrize(
    "auth_response",
    [
        SimpleNamespace(status_code=500),
        SimpleNamespace(status_code=200, json=lambda: {"username": None}),
    ],
)
def test_invalid_auth_service_response_is_reported(clients, monkeypatch, auth_response):
    main, _ = clients
    from backend.api.assistant_api.routes import common as assistant

    monkeypatch.setattr(assistant.requests, "get", lambda *args, **kwargs: auth_response)
    response = main.post(
        "/history",
        json={"history_type": "pipeline", "session_id": "alice"},
        headers={"Authorization": "Bearer token"},
    )
    assert response.status_code == 502


def test_expired_token_is_rejected(clients):
    _, client = clients
    from backend.api.authentication_api.routes import auth

    username = f"u{uuid4().hex[:12]}"
    credentials = {"username": username, "password": "secure-password"}
    assert client.post("/signup", json={**credentials, "password_confirm": "secure-password"}).status_code == 200
    token = client.post("/login", json=credentials).json()["access_token"]
    import time
    auth.sessions[token] = (username, time.monotonic() - 1)
    assert client.get("/verify", headers={"Authorization": f"Bearer {token}"}).status_code == 401
