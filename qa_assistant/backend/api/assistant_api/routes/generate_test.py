from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from backend.api.assistant_api.core.logging import log_operation_failure
from backend.api.assistant_api.core.schemas import UnitTestGenerationRequest
from backend.api.assistant_api.agents.generate_agent import generate_agent
from backend.api.assistant_api.prompts.prompts import unit_test_generation_prompt

from .common import check_session, get_current_user, parse_python, timestamped_messages, validate_function

router = APIRouter()


@router.post("/generate_test")
async def generate_test(
    input: UnitTestGenerationRequest, user: str = Depends(get_current_user)
):
    check_session(input.session_id, user)
    validate_function(parse_python(input.function))
    try:
        config = {"configurable": {"thread_id": f"generate:{input.session_id}"}}
        messages = timestamped_messages(
            unit_test_generation_prompt,
            datetime.now(timezone.utc).isoformat(),
            function=input.function,
        )
        test = generate_agent.invoke(
            {"messages": messages},
            config=config,
        )
        return test["structured_response"]
    except Exception as e:
        log_operation_failure("generate_test", e)
        raise HTTPException(status_code=500, detail="Internal server error") from e

