from conftest import patch_agent, patch_pipeline_history

import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph

from backend.api.assistant_api.core.schemas import (
    CodeAnalysisResult,
    FreeConversationResponse,
    GeneratedTestResult,
    TestExplanationResult as ExplanationResult,
)


class StubAgent:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def invoke(self, payload, config):
        self.calls.append((payload, config))
        return {"structured_response": self.result}


class StubChatAgent:
    def __init__(self):
        builder = StateGraph(MessagesState)
        builder.add_node("respond", self.respond)
        builder.add_edge(START, "respond")
        builder.add_edge("respond", END)
        self.graph = builder.compile(checkpointer=InMemorySaver())

    @staticmethod
    def respond(state):
        response = f"Response to: {state['messages'][-1].content}"
        return {"messages": [AIMessage(content=json.dumps({"response": response}))]}

    def invoke(self, payload, config):
        state = self.graph.invoke(payload, config)
        content = json.loads(state["messages"][-1].content)
        return {"structured_response": FreeConversationResponse(**content)}

    def get_state(self, config):
        return self.graph.get_state(config)


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common, full_pipeline
    from backend.api.assistant_api.memory.memory import builder

    patch_pipeline_history(monkeypatch, builder.compile(checkpointer=InMemorySaver()))
    monkeypatch.setitem(
        main.app.dependency_overrides, common.get_current_user, lambda: "alice"
    )
    return main, TestClient(main.app)


def test_analyze_endpoint_returns_structured_output(api, monkeypatch):
    main, client = api
    analysis = CodeAnalysisResult(is_optimal=True, issues="none", improvements="none")
    agent = StubAgent(analysis)
    patch_agent(monkeypatch, "analyze_agent", agent)

    response = client.post(
        "/analyze",
        json={"code": "def add(a, b): return a + b", "session_id": "alice"},
    )

    assert response.status_code == 200
    assert response.json() == analysis.model_dump()
    payload, config = agent.calls[0]
    assert payload["messages"][0].content == "Code:\ndef add(a, b): return a + b"
    assert config["configurable"]["thread_id"] == "analyze:alice"


def test_full_pipeline_stops_when_analysis_is_not_optimal(api, monkeypatch):
    main, client = api
    analysis = CodeAnalysisResult(
        is_optimal=False,
        issues="Missing docstring",
        improvements="Add a docstring",
    )
    generation = StubAgent(GeneratedTestResult(test="def test_add(): pass"))
    explanation = StubAgent(ExplanationResult(explanation="Explanation"))
    patch_agent(monkeypatch, "analyze_agent", StubAgent(analysis))
    patch_agent(monkeypatch, "generate_agent", generation)
    patch_agent(monkeypatch, "explain_agent", explanation)

    response = client.post(
        "/full_pipeline",
        json={"code": "def add(a, b): return a + b", "session_id": "alice"},
    )

    assert response.status_code == 200
    assert response.json() == analysis.model_dump()
    assert not generation.calls
    assert not explanation.calls


def test_full_pipeline_continues_when_code_is_optimal(api, monkeypatch):
    main, client = api
    analysis = CodeAnalysisResult(is_optimal=True, issues="none", improvements="none")
    test_code = "def test_add(): assert add(1, 2) == 3"
    generation = StubAgent(GeneratedTestResult(test=test_code))
    explanation = StubAgent(ExplanationResult(explanation="Checks addition."))
    patch_agent(monkeypatch, "analyze_agent", StubAgent(analysis))
    patch_agent(monkeypatch, "generate_agent", generation)
    patch_agent(monkeypatch, "explain_agent", explanation)

    response = client.post(
        "/full_pipeline",
        json={"code": "def add(a, b): return a + b", "session_id": "alice"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "analysis": analysis.model_dump(),
        "test": test_code,
        "explanation": "Checks addition.",
    }
    assert generation.calls[0][1]["configurable"]["thread_id"] == "generate:alice"
    assert explanation.calls[0][1]["configurable"]["thread_id"] == "explain:alice"


def test_chat_and_history_are_scoped_by_user(api, monkeypatch):
    from backend.api.assistant_api.routes import common

    main, client = api
    patch_agent(monkeypatch, "chat_agent", StubChatAgent())

    alice = client.post(
        "/chat",
        json={"message": "Hello from Alice", "config": {"configurable": {"thread_id": "chat:alice"}}},
    )
    assert alice.status_code == 200
    assert alice.json()["response"]["response"] == "Response to: Hello from Alice"

    monkeypatch.setitem(
        main.app.dependency_overrides, common.get_current_user, lambda: "bob"
    )
    bob = client.post(
        "/chat",
        json={"message": "Hello from Bob", "config": {"configurable": {"thread_id": "chat:bob"}}},
    )
    assert bob.status_code == 200
    assert bob.json()["response"]["response"] == "Response to: Hello from Bob"
    assert client.post(
        "/history", json={"history_type": "chat", "session_id": "alice"}
    ).status_code == 403
    bob_history = client.post(
        "/history", json={"history_type": "chat", "session_id": "bob"}
    )

    monkeypatch.setitem(
        main.app.dependency_overrides, common.get_current_user, lambda: "alice"
    )
    alice_history = client.post(
        "/history", json={"history_type": "chat", "session_id": "alice"}
    )
    for history, expected in (
        (alice_history, "Hello from Alice"),
        (bob_history, "Hello from Bob"),
    ):
        assert history.status_code == 200
        messages = history.json()["history"]
        assert [message["type"] for message in messages] == ["human", "ai"]
        assert messages[0]["content"] == expected
        assert json.loads(messages[1]["content"])["response"] == f"Response to: {expected}"
