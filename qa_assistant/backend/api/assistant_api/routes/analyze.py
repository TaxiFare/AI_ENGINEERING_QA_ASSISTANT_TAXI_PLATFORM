from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from backend.api.assistant_api.core.logging import log_operation_failure
from backend.api.assistant_api.core.schemas import CodeAnalysisRequest
from backend.api.assistant_api.agents.analyze_agent import analyze_agent
from backend.api.assistant_api.prompts.prompts import code_analysis_prompt

from .common import check_session, get_current_user, timestamped_messages, validate_analysis_code

router = APIRouter()


@router.post("/analyze")
async def analyze_code(
    input: CodeAnalysisRequest, user: str = Depends(get_current_user)
):
    check_session(input.session_id, user)
    validate_analysis_code(input.code)
    try:
        config = {"configurable": {"thread_id": f"analyze:{input.session_id}"}}
        messages = timestamped_messages(
            code_analysis_prompt, datetime.now(timezone.utc).isoformat(), code=input.code
        )
        analysis = analyze_agent.invoke(
            {"messages": messages},
            config=config,
        )
        return analysis["structured_response"]
    except Exception as e:
        log_operation_failure("analyze", e)
        raise HTTPException(status_code=500, detail="Internal server error") from e

