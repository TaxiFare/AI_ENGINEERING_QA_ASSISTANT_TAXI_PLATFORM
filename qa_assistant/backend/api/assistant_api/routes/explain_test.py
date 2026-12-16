from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from backend.api.assistant_api.core.logging import log_operation_failure
from backend.api.assistant_api.core.schemas import TestExplanationRequest
from backend.api.assistant_api.agents.explain_agent import explain_agent
from backend.api.assistant_api.prompts.prompts import test_explanation_prompt

from .common import check_session, get_current_user, timestamped_messages, validate_pytest

router = APIRouter()


@router.post("/explain_test")
async def explain_test(
    input: TestExplanationRequest, user: str = Depends(get_current_user)
):
    check_session(input.session_id, user)
    validate_pytest(input.test)
    try:
        config = {"configurable": {"thread_id": f"explain:{input.session_id}"}}
        messages = timestamped_messages(
            test_explanation_prompt,
            datetime.now(timezone.utc).isoformat(),
            test=input.test,
        )
        explanation = explain_agent.invoke(
            {"messages": messages},
            config=config,
        )
        return explanation["structured_response"]
    except Exception as e:
        log_operation_failure("explain_test", e)
        raise HTTPException(status_code=500, detail="Internal server error") from e

