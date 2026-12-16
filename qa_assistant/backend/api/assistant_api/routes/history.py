from fastapi import APIRouter, Depends, HTTPException
from backend.api.assistant_api.core.logging import log_operation_failure
from backend.api.assistant_api.core.schemas import HistoryInput
from backend.api.assistant_api.agents.analyze_agent import analyze_agent
from backend.api.assistant_api.agents.generate_agent import generate_agent
from backend.api.assistant_api.agents.explain_agent import explain_agent
from backend.api.assistant_api.agents.chat_agent import chat_agent
from backend.api.assistant_api.memory.memory import pipeline_history

from .common import check_session, get_current_user

router = APIRouter()


@router.post("/history")
def history(input: HistoryInput, user: str = Depends(get_current_user)):
    check_session(input.session_id, user)
    if input.history_type not in ["analyze", "generate", "explain", "chat", "pipeline"]:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid history type: {input.history_type}. Must be one of 'analyze', 'generate', 'explain', 'chat', or 'pipeline'.",
        )
    try:
        if input.history_type == "pipeline":
            state = pipeline_history.get_state(
                {"configurable": {"thread_id": f"pipeline:{input.session_id}"}}
            )
            return {"history": state.values.get("history", [])}

        agents = {
            "analyze": analyze_agent,
            "generate": generate_agent,
            "explain": explain_agent,
            "chat": chat_agent,
        }
        state = agents[input.history_type].get_state(
            {"configurable": {"thread_id": f"{input.history_type}:{input.session_id}"}}
        )
        messages = state.values.get("messages", [])
        history = []
        for message in messages:
            item = {"type": message.type, "content": message.content}
            timestamp = message.additional_kwargs.get("timestamp")
            if isinstance(timestamp, str):
                item["timestamp"] = timestamp
            history.append(item)
        return {"history": history}
    except Exception as e:
        log_operation_failure("history", e)
        raise HTTPException(status_code=500, detail="Internal server error") from e

