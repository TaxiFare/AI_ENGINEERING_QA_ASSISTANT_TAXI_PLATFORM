from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from backend.api.assistant_api.core.logging import log_operation_failure
from backend.api.assistant_api.core.schemas import FullPipelineRequest
from backend.api.assistant_api.agents.analyze_agent import analyze_agent
from backend.api.assistant_api.agents.generate_agent import generate_agent
from backend.api.assistant_api.agents.explain_agent import explain_agent
from backend.api.assistant_api.prompts.prompts import code_analysis_prompt, unit_test_generation_prompt, test_explanation_prompt

from .common import (
    check_session, get_current_user, has_pytest_tests, record_pipeline,
    timestamped_messages, validate_analysis_code, validate_function,
)

router = APIRouter()


@router.post("/full_pipeline")
async def full_pipeline(
    input: FullPipelineRequest, user: str = Depends(get_current_user)
):
    check_session(input.session_id, user)
    tree = validate_analysis_code(input.code)
    if has_pytest_tests(tree):
        raise HTTPException(
            status_code=422,
            detail="Enter application code, not pytest test code, for the pipeline.",
        )
    timestamp = datetime.now(timezone.utc).isoformat()
    try:
        analysis_result = analyze_agent.invoke(
            {
                "messages": timestamped_messages(
                    code_analysis_prompt, timestamp, code=input.code
                )
            },
            config={"configurable": {"thread_id": f"analyze:{input.session_id}"}},
        )
        analysis = analysis_result["structured_response"]
        if not analysis.is_optimal:
            record_pipeline(
                input.session_id, input.code, analysis.model_dump(), timestamp
            )
            return analysis
        else:
            validate_function(tree)
            test_result = generate_agent.invoke(
                {
                    "messages": timestamped_messages(
                        unit_test_generation_prompt, timestamp, function=input.code
                    )
                },
                config={"configurable": {"thread_id": f"generate:{input.session_id}"}},
            )
            test = test_result["structured_response"]

            explanation_result = explain_agent.invoke(
                {
                    "messages": timestamped_messages(
                        test_explanation_prompt, timestamp, test=test.test
                    )
                },
                config={"configurable": {"thread_id": f"explain:{input.session_id}"}},
            )
            explanation = explanation_result["structured_response"]
            result = {
                "analysis": analysis.model_dump(),
                "test": test.test,
                "explanation": explanation.explanation,
            }
            record_pipeline(input.session_id, input.code, result, timestamp)
            return result
    except HTTPException:
        raise
    except Exception as e:
        log_operation_failure("full_pipeline", e)
        raise HTTPException(status_code=500, detail="Internal server error") from e

