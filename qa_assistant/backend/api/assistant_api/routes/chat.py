from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from backend.api.assistant_api.core.logging import log_operation_failure
from langchain_core.messages import HumanMessage
from backend.api.assistant_api.core.schemas import ChatInput
from backend.api.assistant_api.agents.chat_agent import chat_agent

from .common import get_current_user

router = APIRouter()


@router.post("/chat")
async def chat(input: ChatInput, user: str = Depends(get_current_user)):
    configurable = input.config.get("configurable")
    if (
        not isinstance(configurable, dict)
        or configurable.get("thread_id") != f"chat:{user}"
    ):
        raise HTTPException(status_code=403, detail="Session does not belong to user")
    try:
        response = chat_agent.invoke(
            {
                "messages": [
                    HumanMessage(
                        content=input.message,
                        additional_kwargs={
                            "timestamp": datetime.now(timezone.utc).isoformat()
                        },
                    )
                ]
            },
            config={"configurable": {"thread_id": f"chat:{user}"}},
        )
        return {"response": response["structured_response"]}
    except Exception as e:
        log_operation_failure("chat", e)
        raise HTTPException(status_code=500, detail="Internal server error") from e

