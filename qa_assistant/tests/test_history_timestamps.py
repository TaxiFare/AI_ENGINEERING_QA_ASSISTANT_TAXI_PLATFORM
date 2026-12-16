from conftest import patch_agent, patch_pipeline_history

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_groq import ChatGroq
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph


@pytest.fixture
def history_client(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common, full_pipeline
    from backend.api.assistant_api.core.schemas import (
        CodeAnalysisResult,
        GeneratedTestResult,
        TestExplanationResult,
    )

    responses = {
        "analyze": CodeAnalysisResult(
            is_optimal=True, issues="none", improvements="none"
        ),
        "generate": GeneratedTestResult(test="def test_example(): pass"),
        "explain": TestExplanationResult(explanation="Explanation"),
        "chat": SimpleNamespace(response="Hello"),
    }

    class Agent:
        def __init__(self, response):
            builder = StateGraph(MessagesState)
            builder.add_node(
                "respond", lambda state: {"messages": [AIMessage(content="ok")]}
            )
            builder.add_edge(START, "respond")
            builder.add_edge("respond", END)
            self.graph = builder.compile(checkpointer=InMemorySaver())
            self.response = response

        def invoke(self, payload, config):
            self.graph.invoke(payload, config)
            return {"structured_response": self.response}

        def get_state(self, config):
            return self.graph.get_state(config)

    for kind, response in responses.items():
        name = "generate_agent" if kind == "generate" else f"{kind}_agent"
        patch_agent(monkeypatch, name, Agent(response))
    user = uuid4().hex
    monkeypatch.setitem(
        main.app.dependency_overrides, common.get_current_user, lambda: user
    )
    return TestClient(main.app), user


def assert_utc_timestamp(value, before, after):
    timestamp = datetime.fromisoformat(value)
    assert timestamp.utcoffset() == timezone.utc.utcoffset(timestamp)
    assert before <= timestamp <= after


@pytest.mark.parametrize(
    ("endpoint", "history_type", "field", "content"),
    [
        ("analyze", "analyze", "code", "def add(a, b): return a + b"),
        ("generate_test", "generate", "function", "def add(a, b): return a + b"),
        ("explain_test", "explain", "test", "def test_add(): assert 1 + 1 == 2"),
        ("chat", "chat", "message", "Hello"),
    ],
)
def test_history_timestamps_survive_checkpoints(
    history_client, endpoint, history_type, field, content
):
    client, user = history_client
    before = datetime.now(timezone.utc)
    payload = {field: content}
    if endpoint == "chat":
        payload["config"] = {"configurable": {"thread_id": f"chat:{user}"}}
    else:
        payload["session_id"] = user
    for _ in range(2):
        response = client.post(f"/{endpoint}", json=payload)
        assert response.status_code == 200, response.text
    after = datetime.now(timezone.utc)
    history = client.post(
        "/history", json={"history_type": history_type, "session_id": user}
    ).json()["history"]
    assert [item["type"] for item in history] == ["human", "ai", "human", "ai"]
    assert_utc_timestamp(history[0]["timestamp"], before, after)
    assert_utc_timestamp(history[2]["timestamp"], before, after)
    assert history[0]["timestamp"] <= history[2]["timestamp"]


@pytest.mark.parametrize("is_optimal", [True, False])
def test_pipeline_history_has_request_timestamp(history_client, is_optimal):
    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common, full_pipeline
    from backend.api.assistant_api.core.schemas import CodeAnalysisResult

    client, user = history_client
    full_pipeline.analyze_agent.response = CodeAnalysisResult(
        is_optimal=is_optimal, issues="none", improvements="none"
    )
    before = datetime.now(timezone.utc)
    response = client.post(
        "/full_pipeline",
        json={"session_id": user, "code": "def add(a, b): return a + b"},
    )
    after = datetime.now(timezone.utc)
    assert response.status_code == 200, response.text
    pipeline = client.post(
        "/history", json={"history_type": "pipeline", "session_id": user}
    ).json()["history"]
    timestamp = pipeline[0]["timestamp"]
    assert_utc_timestamp(timestamp, before, after)
    kinds = ("analyze", "generate", "explain") if is_optimal else ("analyze",)
    for kind in kinds:
        history = client.post(
            "/history", json={"history_type": kind, "session_id": user}
        ).json()["history"]
        assert history[0]["timestamp"] == timestamp


@pytest.mark.parametrize(
    ("endpoint", "kind", "field", "content", "output"),
    [
        (
            "analyze",
            "analyze",
            "code",
            "def add(a, b): return a + b",
            '{"is_optimal":true,"issues":"none","improvements":"none"}',
        ),
        (
            "generate_test",
            "generate",
            "function",
            "def add(a, b): return a + b",
            '{"test":"def test_add(): pass"}',
        ),
        (
            "explain_test",
            "explain",
            "test",
            "def test_add(): assert 1 + 1 == 2",
            '{"explanation":"Explanation"}',
        ),
        ("chat", "chat", "message", "Hi", '{"response":"Hello"}'),
    ],
)
def test_timestamp_is_preserved_by_real_agent(
    monkeypatch, endpoint, kind, field, content, output
):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    from langchain_groq.chat_models import _convert_message_to_dict
    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common, full_pipeline

    user = uuid4().hex
    monkeypatch.setitem(
        main.app.dependency_overrides, common.get_current_user, lambda: user
    )
    sent_messages = []

    def generate(_self, messages, **kwargs):
        sent_messages.extend(messages)
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=output))]
        )

    monkeypatch.setattr(ChatGroq, "_generate", generate)
    client = TestClient(main.app)
    payload = {field: content}
    if kind == "chat":
        payload["config"] = {"configurable": {"thread_id": f"chat:{user}"}}
    else:
        payload["session_id"] = user
    before = datetime.now(timezone.utc)
    response = client.post(f"/{endpoint}", json=payload)
    after = datetime.now(timezone.utc)
    assert response.status_code == 200, response.text
    history = client.post(
        "/history", json={"history_type": kind, "session_id": user}
    ).json()["history"]
    assert_utc_timestamp(history[0]["timestamp"], before, after)
    assert "timestamp" not in _convert_message_to_dict(sent_messages[-1])
