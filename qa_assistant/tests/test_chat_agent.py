from unittest.mock import patch
from uuid import uuid4

from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_groq import ChatGroq


def test_chat_agent_returns_structured_response_and_retains_history(monkeypatch):
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    from backend.api.assistant_api.agents.chat_agent import chat_agent
    from backend.api.assistant_api.core.schemas import FreeConversationResponse

    results = [
        ChatResult(generations=[ChatGeneration(message=AIMessage(content=content))])
        for content in ['{"response": "Hello"}', '{"response": "Welcome back"}']
    ]
    config = {"configurable": {"thread_id": str(uuid4())}}
    def generate_response(*args, **kwargs):
        assert kwargs["response_format"]["type"] == "json_schema"
        return results.pop(0)

    with patch.object(ChatGroq, "_generate", side_effect=generate_response) as generate:
        first = chat_agent.invoke({"messages": [{"role": "user", "content": "Hi"}]}, config)
        second = chat_agent.invoke(
            {"messages": [{"role": "user", "content": "I'm back"}]}, config
        )

    assert first["structured_response"] == FreeConversationResponse(response="Hello")
    assert second["structured_response"] == FreeConversationResponse(response="Welcome back")
    messages = generate.call_args_list[1].args[0]
    assert [message.content for message in messages[1:]] == [
        "Hi",
        '{"response": "Hello"}',
        "I'm back",
    ]
    assert generate.call_args_list[0].kwargs["response_format"]["type"] == "json_schema"
