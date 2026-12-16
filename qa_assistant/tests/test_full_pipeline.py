from conftest import patch_agent, patch_pipeline_history

from types import SimpleNamespace
from uuid import uuid4
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver


@pytest.mark.parametrize("is_optimal", [True, False])
def test_full_pipeline_passes_formatted_messages_to_agents(monkeypatch, is_optimal):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common, full_pipeline
    from backend.api.assistant_api.core.schemas import CodeAnalysisResult
    from backend.api.assistant_api.memory.memory import builder

    session_id = str(uuid4())
    monkeypatch.setitem(main.app.dependency_overrides, common.get_current_user, lambda: session_id)
    patch_pipeline_history(monkeypatch, builder.compile(checkpointer=InMemorySaver()))

    class StubAgent:
        def __init__(self, response, expected_message, expected_thread):
            self.response = response
            self.expected_message = expected_message
            self.expected_thread = expected_thread
            self.called = False

        def invoke(self, payload, config):
            assert list(payload) == ["messages"]
            assert len(payload["messages"]) == 1
            assert payload["messages"][0].type == "human"
            assert payload["messages"][0].content == self.expected_message
            assert config["configurable"]["thread_id"] == self.expected_thread
            self.called = True
            return {"structured_response": self.response}

    analysis = StubAgent(
        CodeAnalysisResult(is_optimal=is_optimal, issues="issues", improvements="fix"),
        "Code:\ndef add(a, b): return a + b",
        f"analyze:{session_id}",
    )
    generation = StubAgent(
        SimpleNamespace(test="def test_add(): pass"),
        "Function:\ndef add(a, b): return a + b",
        f"generate:{session_id}",
    )
    explanation = StubAgent(
        SimpleNamespace(explanation="Explanation"),
        "Test:\ndef test_add(): pass",
        f"explain:{session_id}",
    )
    patch_agent(monkeypatch, "analyze_agent", analysis)
    patch_agent(monkeypatch, "generate_agent", generation)
    patch_agent(monkeypatch, "explain_agent", explanation)

    client = TestClient(main.app)
    request = {"code": "def add(a, b): return a + b", "session_id": session_id}
    response = client.post(
        "/full_pipeline",
        json=request,
    )

    assert response.status_code == 200, response.text
    assert analysis.called
    assert generation.called is is_optimal
    assert explanation.called is is_optimal
    if is_optimal:
        assert response.json()["test"] == "def test_add(): pass"
        assert response.json()["explanation"] == "Explanation"

    second_response = client.post("/full_pipeline", json=request)
    assert second_response.status_code == 200, second_response.text
    history = client.post(
        "/history", json={"history_type": "pipeline", "session_id": session_id}
    )
    assert history.status_code == 200, history.text
    entries = history.json()["history"]
    assert len(entries) == 2
    for entry, result in zip(entries, (response.json(), second_response.json())):
        assert entry["code"] == request["code"]
        assert entry["result"] == result
        timestamp = datetime.fromisoformat(entry["timestamp"])
        assert timestamp.utcoffset() == timezone.utc.utcoffset(timestamp)

    other_session = str(uuid4())
    monkeypatch.setitem(
        main.app.dependency_overrides, common.get_current_user, lambda: other_session
    )
    other_history = client.post(
        "/history", json={"history_type": "pipeline", "session_id": other_session}
    )
    assert other_history.status_code == 200
    assert other_history.json() == {"history": []}


@pytest.mark.parametrize("history_type", ["analyze", "generate", "explain", "chat"])
def test_history_uses_matching_agent(monkeypatch, history_type):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common, full_pipeline

    monkeypatch.setitem(main.app.dependency_overrides, common.get_current_user, lambda: "alice")

    class StubAgent:
        def __init__(self, name):
            self.name = name

        def get_state(self, config):
            assert config["configurable"]["thread_id"] == f"{history_type}:alice"
            message = SimpleNamespace(type="human", content=self.name, additional_kwargs={})
            return SimpleNamespace(values={"messages": [message]})

    for kind in ("analyze", "generate", "explain", "chat"):
        patch_agent(monkeypatch, f"{kind}_agent", StubAgent(kind))

    response = TestClient(main.app).post(
        "/history", json={"history_type": history_type, "session_id": "alice"}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"history": [{"type": "human", "content": history_type}]}
