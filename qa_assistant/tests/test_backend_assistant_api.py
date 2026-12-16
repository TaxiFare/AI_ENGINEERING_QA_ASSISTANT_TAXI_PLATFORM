from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    from backend.api.assistant_api.main import app
    from backend.api.assistant_api.routes import (
        analyze, chat, common, explain_test, full_pipeline, generate_test, history,
    )
    from backend.api.assistant_api.memory.memory import builder

    pipeline_history = builder.compile(checkpointer=InMemorySaver())
    monkeypatch.setattr(common, "pipeline_history", pipeline_history)
    monkeypatch.setattr(history, "pipeline_history", pipeline_history)
    monkeypatch.setitem(app.dependency_overrides, common.get_current_user, lambda: "alice")
    return TestClient(app), (analyze, chat, explain_test, full_pipeline, generate_test, history)


@pytest.mark.parametrize(
    ("route_index", "agent_name", "path", "payload"),
    [
        (0, "analyze_agent", "/analyze", {"session_id": "alice", "code": "x = 1"}),
        (2, "explain_agent", "/explain_test", {"session_id": "alice", "test": "def test_it(): pass"}),
        (4, "generate_agent", "/generate_test", {"session_id": "alice", "function": "def f(): pass"}),
        (1, "chat_agent", "/chat", {"message": "Hi", "config": {"configurable": {"thread_id": "chat:alice"}}}),
    ],
)
def test_individual_routers_invoke_agents(api, monkeypatch, route_index, agent_name, path, payload):
    client, routes = api
    agent = Mock()
    agent.invoke.return_value = {"structured_response": {"response": "ok"}}
    monkeypatch.setattr(routes[route_index], agent_name, agent)
    response = client.post(path, json=payload)
    assert response.status_code == 200
    assert response.json() == ({"response": {"response": "ok"}} if path == "/chat" else {"response": "ok"})
    assert agent.invoke.call_count == 1


def test_openapi_groups_only_legacy_poc_endpoints(api):
    client, _ = api
    paths = client.get("/openapi.json").json()["paths"]
    grouped = {
        path
        for path, operations in paths.items()
        for operation in operations.values()
        if "Legacy POC Features" in operation.get("tags", [])
    }
    assert grouped == {"/analyze", "/generate_test", "/explain_test", "/full_pipeline"}
    assert paths["/chat"]["post"]["tags"] == ["chat"]
    assert paths["/history"]["post"]["tags"] == ["history"]


def test_pipeline_records_history_shared_with_history_router(api, monkeypatch):
    from backend.api.assistant_api.core.schemas import CodeAnalysisResult, GeneratedTestResult, TestExplanationResult

    client, routes = api
    pipeline = routes[3]
    analysis = CodeAnalysisResult(is_optimal=True, issues="none", improvements="none")
    agents = [
        ("analyze_agent", analysis),
        ("generate_agent", GeneratedTestResult(test="def test_f(): pass")),
        ("explain_agent", TestExplanationResult(explanation="Explanation")),
    ]
    for name, result in agents:
        agent = Mock()
        agent.invoke.return_value = {"structured_response": result}
        monkeypatch.setattr(pipeline, name, agent)

    code = "def f(): pass"
    response = client.post("/full_pipeline", json={"session_id": "alice", "code": code})
    assert response.status_code == 200
    assert response.json() == {
        "analysis": analysis.model_dump(),
        "test": "def test_f(): pass",
        "explanation": "Explanation",
    }
    history = client.post("/history", json={"session_id": "alice", "history_type": "pipeline"})
    assert history.status_code == 200
    assert history.json()["history"][0]["result"] == response.json()


def test_pipeline_stops_after_unsuccessful_analysis(api, monkeypatch):
    from backend.api.assistant_api.core.schemas import CodeAnalysisResult

    client, routes = api
    pipeline = routes[3]
    analysis = CodeAnalysisResult(is_optimal=False, issues="issue", improvements="fix")
    analyzer = Mock()
    analyzer.invoke.return_value = {"structured_response": analysis}
    generator = Mock()
    monkeypatch.setattr(pipeline, "analyze_agent", analyzer)
    monkeypatch.setattr(pipeline, "generate_agent", generator)

    response = client.post(
        "/full_pipeline", json={"session_id": "alice", "code": "def f(): pass"}
    )
    assert response.status_code == 200
    assert response.json() == analysis.model_dump()
    generator.invoke.assert_not_called()
    history = client.post("/history", json={"session_id": "alice", "history_type": "pipeline"})
    assert history.json()["history"][0]["result"] == response.json()


def test_validation_and_session_checks_remain_on_routers(api, monkeypatch):
    client, routes = api
    agent = Mock()
    monkeypatch.setattr(routes[4], "generate_agent", agent)
    invalid = client.post("/generate_test", json={"session_id": "alice", "function": "x = 1"})
    assert invalid.status_code == 422
    forbidden = client.post("/generate_test", json={"session_id": "bob", "function": "def f(): pass"})
    assert forbidden.status_code == 403
    agent.invoke.assert_not_called()


def test_agent_failure_logs_only_safe_metadata(api, monkeypatch, capsys):
    import json
    from backend.api.assistant_api.core.logging import configure_logging, logger

    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "level", logger.level)
    monkeypatch.setattr(logger, "propagate", logger.propagate)
    configure_logging()
    client, routes = api
    agent = Mock()
    agent.invoke.side_effect = RuntimeError("secret-test-token")
    monkeypatch.setattr(routes[0], "analyze_agent", agent)

    response = client.post("/analyze", json={"session_id": "alice", "code": "x = 1"})

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    record = json.loads(capsys.readouterr().err)
    assert record["operation"] == "analyze"
    assert record["error_type"] == "RuntimeError"
    assert "secret-test-token" not in json.dumps(record)


@pytest.mark.parametrize("path", ["analyze", "generate_test", "explain_test", "full_pipeline", "chat", "history"])
def test_all_routers_require_authentication(api, path):
    from backend.api.assistant_api.main import app
    from backend.api.assistant_api.routes.common import get_current_user

    client, _ = api
    app.dependency_overrides.pop(get_current_user)
    response = client.post(f"/{path}", json={})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
