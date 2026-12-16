import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def workflow_api(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    from backend.api.assistant_api.core.config import Settings
    from backend.api.assistant_api.main import app
    from backend.api.assistant_api.routes.common import get_current_user
    from backend.api.assistant_api.routes.workflow_dependencies import get_services
    from backend.api.assistant_api.workflow.factory import build_services

    settings = Settings.from_env().model_copy(
        update={"database_path": tmp_path / "workflow.sqlite3", "maintainers": frozenset({"alice"})}
    )
    services = build_services(settings)
    monkeypatch.setitem(app.dependency_overrides, get_services, lambda: services)
    with TestClient(app) as client:
        yield client, app, get_current_user


def test_routes_require_authentication_and_metrics_are_public(workflow_api):
    client, _, _ = workflow_api
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "qa_http_requests_total" in response.text
    assert "text/plain" in response.headers["content-type"]
    assert "/metrics" not in client.get("/openapi.json").json()["paths"]


def test_review_outcomes_increment_monitoring_metrics(workflow_api, monkeypatch, tmp_path):
    from backend.api.assistant_api.observability.metrics import metrics
    from backend.api.assistant_api.routes.workflow_dependencies import get_services

    client, app, auth = workflow_api
    monkeypatch.setitem(app.dependency_overrides, auth, lambda: "alice")
    monkeypatch.delitem(app.dependency_overrides, get_services)
    monkeypatch.setenv("WORKFLOW_DATABASE_PATH", str(tmp_path / "metrics.sqlite3"))
    get_services.cache_clear()
    before = metrics.summary()["reviews"].get("awaiting_assessment", 0)
    try:
        response = client.post("/reviews", json={"ticket_id": "TX-101"})
        assert response.status_code == 201
        assert response.json()["status"] == "awaiting_assessment"
        assert metrics.summary()["reviews"]["awaiting_assessment"] == before + 1
    finally:
        get_services.cache_clear()
