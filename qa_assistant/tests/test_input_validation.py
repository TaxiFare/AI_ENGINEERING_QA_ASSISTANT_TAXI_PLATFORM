from conftest import patch_agent, patch_pipeline_history

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common, full_pipeline

    monkeypatch.setitem(main.app.dependency_overrides, common.get_current_user, lambda: "alice")
    agents = {
        name: Mock()
        for name in ("analyze_agent", "generate_agent", "explain_agent")
    }
    for name, agent in agents.items():
        patch_agent(monkeypatch, name, agent)
    return TestClient(main.app), agents


@pytest.mark.parametrize(
    ("endpoint", "field", "value"),
    [
        ("analyze", "code", "not Python prose!"),
        ("analyze", "code", "def add(a, b):\n    retur a + b"),
        ("analyze", "code", "return 1"),
        ("analyze", "code", '{"type":"human","content":"Code: example"}'),
        ("analyze", "code", "dfgfdgfd"),
        ("generate_test", "function", "dfgfdgfd"),
        ("generate_test", "function", "public int add(int a, int b) { return a + b; }"),
        ("generate_test", "function", "x = 1"),
        ("generate_test", "function", "# def fake(): pass"),
        ("explain_test", "test", "def add(a, b):\n    return a + b"),
        ("explain_test", "test", "# def test_fake(): pass"),
        ("explain_test", "test", "dfgfdgfd"),
        ("explain_test", "test", "def test_invalid(:\n    pass"),
        ("full_pipeline", "code", "public int add(int a, int b) { return a + b; }"),
    ],
)
def test_invalid_input_is_rejected_before_agent_invocation(api, endpoint, field, value):
    client, agents = api
    response = client.post(f"/{endpoint}", json={field: value, "session_id": "alice"})

    assert response.status_code == 422, response.text
    assert isinstance(response.json()["detail"], str)
    for agent in agents.values():
        agent.invoke.assert_not_called()


@pytest.mark.parametrize(
    ("endpoint", "field", "value", "agent_name"),
    [
        ("analyze", "code", "x = 1\nprint(x)", "analyze_agent"),
        ("generate_test", "function", "def add(a, b):\n    return a + b", "generate_agent"),
        ("generate_test", "function", "add = lambda a, b: a + b", "generate_agent"),
        ("generate_test", "function", "class Calculator:\n    def add(self, a, b):\n        return a + b", "generate_agent"),
        ("explain_test", "test", "def test_add():\n    assert add(1, 2) == 3", "explain_agent"),
        ("explain_test", "test", "class TestAdd:\n    def test_add(self):\n        assert True", "explain_agent"),
        ("explain_test", "test", "import unittest\nclass AdditionTests(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(1 + 2, 3)", "explain_agent"),
    ],
)
def test_valid_input_reaches_agent(api, endpoint, field, value, agent_name):
    client, agents = api
    agents[agent_name].invoke.return_value = {"structured_response": {"ok": True}}

    response = client.post(f"/{endpoint}", json={field: value, "session_id": "alice"})

    assert response.status_code == 200, response.text
    agents[agent_name].invoke.assert_called_once()


def test_pipeline_does_not_generate_tests_for_non_function_code(api):
    client, agents = api
    agents["analyze_agent"].invoke.return_value = {
        "structured_response": Mock(is_optimal=True)
    }

    response = client.post(
        "/full_pipeline", json={"code": "x = 1", "session_id": "alice"}
    )

    assert response.status_code == 422, response.text
    assert "Python function" in response.json()["detail"]
    agents["generate_agent"].invoke.assert_not_called()
    agents["explain_agent"].invoke.assert_not_called()


@pytest.mark.parametrize(
    "code",
    [
        "import pytest\nfrom __main__ import add\n\n"
        "def test_add_integers():\n    assert add(1, 2) == 3\n\n"
        "def test_add_strings():\n    assert add('foo', 'bar') == 'foobar'\n",
        "class TestAdd:\n    def test_add(self):\n        assert True",
        "def add(a, b):\n    return a + b\n\ndef test_add():\n    assert add(1, 2) == 3",
    ],
)
def test_pipeline_rejects_pytest_code_before_analysis(api, code):
    client, agents = api
    response = client.post("/full_pipeline", json={"code": code, "session_id": "alice"})

    assert response.status_code == 422, response.text
    assert "pytest test" in response.json()["detail"]
    for agent in agents.values():
        agent.invoke.assert_not_called()


def test_pipeline_still_analyzes_application_function(api, monkeypatch):
    from backend.api.assistant_api import main
    from backend.api.assistant_api.routes import common, full_pipeline
    from backend.api.assistant_api.core.schemas import CodeAnalysisResult

    client, agents = api
    analysis = CodeAnalysisResult(is_optimal=False, issues="issue", improvements="fix")
    agents["analyze_agent"].invoke.return_value = {"structured_response": analysis}
    monkeypatch.setattr(full_pipeline, "record_pipeline", Mock())

    response = client.post(
        "/full_pipeline",
        json={"code": "def add(a, b):\n    return a + b", "session_id": "alice"},
    )

    assert response.status_code == 200, response.text
    agents["analyze_agent"].invoke.assert_called_once()
