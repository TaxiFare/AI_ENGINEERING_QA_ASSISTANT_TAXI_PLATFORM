import os
import sqlite3
import subprocess
import sys

import pytest


def run_process(code, env):
    subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("variable", "module"),
    [
        ("AUTH_DATABASE_PATH", "backend.api.authentication_api.routes.auth"),
        ("CHECKPOINT_DATABASE_PATH", "backend.api.assistant_api.memory.memory"),
    ],
)
def test_empty_database_path_fails_explicitly(variable, module):
    env = os.environ.copy()
    env[variable] = ""
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert f"{variable} must not be empty" in result.stderr


def test_users_survive_restart_but_sessions_do_not(tmp_path):
    env = os.environ.copy()
    env.pop("DEV_AUTH_USERNAME", None)
    env.pop("DEV_AUTH_PASSWORD", None)
    env["AUTH_DATABASE_PATH"] = str(tmp_path / "users.sqlite3")
    token_file = tmp_path / "token"
    env["TEST_TOKEN_FILE"] = str(token_file)
    run_process(
        """
import os
from pathlib import Path
from fastapi.testclient import TestClient
from backend.api.authentication_api.main import app
client = TestClient(app)
credentials = {"username": "alice", "password": "secure-password"}
signup = client.post("/signup", json={**credentials, "password_confirm": credentials["password"]})
assert signup.status_code == 200
assert client.post("/signup", json={**credentials, "password_confirm": credentials["password"]}).status_code == 409
login = client.post("/login", json=credentials)
assert login.status_code == 200
Path(os.environ["TEST_TOKEN_FILE"]).write_text(login.json()["access_token"])
""",
        env,
    )
    run_process(
        """
import os
from pathlib import Path
from fastapi.testclient import TestClient
from backend.api.authentication_api.main import app
client = TestClient(app)
token = Path(os.environ["TEST_TOKEN_FILE"]).read_text()
assert client.get("/verify", headers={"Authorization": f"Bearer {token}"}).status_code == 401
assert client.post("/login", json={"username": "alice", "password": "wrong-password"}).status_code == 401
assert client.post("/login", json={"username": "alice", "password": "secure-password"}).status_code == 200
""",
        env,
    )
    with sqlite3.connect(env["AUTH_DATABASE_PATH"]) as db:
        salt, hashed = db.execute(
            "SELECT salt, password_hash FROM users WHERE username = ?", ("alice",)
        ).fetchone()
    assert len(salt) == 16
    assert isinstance(hashed, bytes) and hashed != b"secure-password"


def test_development_account_does_not_replace_existing_user(tmp_path):
    env = os.environ.copy()
    env["AUTH_DATABASE_PATH"] = str(tmp_path / "users.sqlite3")
    env["DEV_AUTH_USERNAME"] = "devuser"
    env["DEV_AUTH_PASSWORD"] = "first-password"
    run_process("from backend.api.authentication_api.main import app", env)
    env["DEV_AUTH_PASSWORD"] = "second-password"
    run_process(
        """
from fastapi.testclient import TestClient
from backend.api.authentication_api.main import app
client = TestClient(app)
assert client.post("/login", json={"username": "devuser", "password": "first-password"}).status_code == 200
assert client.post("/login", json={"username": "devuser", "password": "second-password"}).status_code == 401
""",
        env,
    )


def test_checkpoints_survive_restart_with_messages_and_pipeline(tmp_path):
    env = os.environ.copy()
    env.pop("PROXY_URL", None)
    env.pop("PROXY_KEY", None)
    env.update(
        CHECKPOINT_DATABASE_PATH=str(tmp_path / "checkpoints.sqlite3"),
        GROQ_API_KEY="test-key",
        CHAT_MODEL="groq:openai/gpt-oss-120b",
        LANGSMITH_TRACING="false",
        PYTHON_DOTENV_DISABLED="true",
    )
    run_process(
        """
from unittest.mock import patch
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_groq import ChatGroq
from backend.api.assistant_api.agents.chat_agent import chat_agent
from backend.api.assistant_api.memory.memory import pipeline_history
timestamp = "2026-11-30T03:12:34+00:00"
config = {"configurable": {"thread_id": "chat:alice"}}
message = HumanMessage(content="Hello", additional_kwargs={"timestamp": timestamp})
result = ChatResult(generations=[ChatGeneration(message=AIMessage(content='{"response":"Hello"}'))])
with patch.object(ChatGroq, "_generate", return_value=result):
    chat_agent.invoke({"messages": [message]}, config)
pipeline_history.invoke(
    {"entry": {"code": "x = 1", "result": {"is_optimal": True}, "timestamp": timestamp}},
    {"configurable": {"thread_id": "pipeline:alice"}},
)
""",
        env,
    )
    run_process(
        """
from backend.api.assistant_api.agents.chat_agent import chat_agent
from backend.api.assistant_api.core.schemas import FreeConversationResponse
from backend.api.assistant_api.memory.memory import pipeline_history
timestamp = "2026-11-30T03:12:34+00:00"
state = chat_agent.get_state({"configurable": {"thread_id": "chat:alice"}})
assert state.values["messages"][0].content == "Hello"
assert state.values["messages"][0].additional_kwargs["timestamp"] == timestamp
assert state.values["structured_response"] == FreeConversationResponse(response="Hello")
pipeline = pipeline_history.get_state({"configurable": {"thread_id": "pipeline:alice"}})
assert pipeline.values["history"] == [{"code": "x = 1", "result": {"is_optimal": True}, "timestamp": timestamp}]
other = pipeline_history.get_state({"configurable": {"thread_id": "pipeline:bob"}})
assert other.values.get("history", []) == []
""",
        env,
    )
