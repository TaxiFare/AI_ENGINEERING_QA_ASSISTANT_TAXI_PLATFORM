import os
from uuid import uuid4

import pytest
import requests

RUN_CONTAINER_TESTS = os.getenv("RUN_CONTAINER_TESTS") == "true"
AUTH_URL = os.getenv("AUTH_URL", "http://auth:8001")
API_URL = os.getenv("API_URL", "http://assistant:8000")


pytestmark = pytest.mark.skipif(
    not RUN_CONTAINER_TESTS,
    reason="Ces tests sont destinés au conteneur de test Docker.",
)


def _signup_and_login(username: str):
    credentials = {"username": username, "password": "secure-password"}
    signup = requests.post(
        f"{AUTH_URL}/signup",
        json={**credentials, "password_confirm": "secure-password"},
        timeout=30,
    )
    signup.raise_for_status()
    response = requests.post(
        f"{AUTH_URL}/login",
        json=credentials,
        timeout=30,
    )
    response.raise_for_status()
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_container_auth_and_history_flow():
    username = f"u{uuid4().hex[:12]}"
    headers = _signup_and_login(username)
    payload = {"history_type": "pipeline", "session_id": username}
    assert (
        requests.post(f"{API_URL}/history", json=payload, timeout=30).status_code == 401
    )
    history = requests.post(
        f"{API_URL}/history", json=payload, headers=headers, timeout=30
    )
    history.raise_for_status()
    assert history.json() == {"history": []}
    payload["session_id"] = "another_user"
    assert (
        requests.post(
            f"{API_URL}/history", json=payload, headers=headers, timeout=30
        ).status_code
        == 403
    )


def test_container_review_reads_the_mounted_sources():
    headers = _signup_and_login(f"u{uuid4().hex[:12]}")
    response = requests.post(
        f"{API_URL}/reviews", headers=headers, json={"ticket_id": "TX-101"}, timeout=30
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "awaiting_assessment"
    assert [item["section"] for item in body["report"]["citations"]] == ["5.1", "5.2"]
    assert body["report"]["scope"]["test_files"]
    metrics = requests.get(f"{API_URL}/metrics", timeout=30)
    assert 'qa_reviews_total{status="awaiting_assessment"}' in metrics.text


@pytest.mark.skipif(
    os.getenv("RUN_LLM_CONTAINER_TESTS") != "true",
    reason="Requires a live LLM API key.",
)
def test_container_analyze_returns_expected_shape():
    username = f"u{uuid4().hex[:12]}"
    headers = _signup_and_login(username)
    response = requests.post(
        f"{API_URL}/analyze",
        headers=headers,
        json={"code": "def add(a, b):\n    return a + b", "session_id": username},
        timeout=60,
    )
    response.raise_for_status()
    body = response.json()
    assert set(body.keys()) == {"is_optimal", "issues", "improvements"}
    assert isinstance(body["is_optimal"], bool)
    assert isinstance(body["issues"], str)
    assert isinstance(body["improvements"], str)


@pytest.mark.skipif(
    os.getenv("RUN_LLM_CONTAINER_TESTS") != "true",
    reason="Requires a live LLM API key.",
)
def test_container_chat_and_history():
    username = f"u{uuid4().hex[:12]}"
    headers = _signup_and_login(username)
    chat = requests.post(
        f"{API_URL}/chat",
        headers=headers,
        json={
            "message": "Bonjour depuis Docker",
            "config": {"configurable": {"thread_id": f"chat:{username}"}},
        },
        timeout=60,
    )
    chat.raise_for_status()
    body = chat.json()
    assert isinstance(body["response"]["response"], str)
    assert body["response"]["response"].strip() != ""

    history = requests.post(
        f"{API_URL}/history",
        headers=headers,
        json={"history_type": "chat", "session_id": username},
        timeout=30,
    )
    history.raise_for_status()
    payload = history.json()["history"]
    assert len(payload) >= 2
    assert payload[0]["content"] == "Bonjour depuis Docker"
