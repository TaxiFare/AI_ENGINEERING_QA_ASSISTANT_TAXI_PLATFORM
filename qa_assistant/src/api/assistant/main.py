import ast
import os
from datetime import datetime, timezone

import requests
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate
from src.agents.chat_agent import chat_agent
from src.agents.analyze_agent import analyze_agent
from src.agents.generate_agent import generate_agent
from src.agents.explain_agent import explain_agent
from src.memory.memory import alice_config, bob_config, charlie_config, pipeline_history
from src.core.schemas import (
    CodeAnalysisRequest,
    FullPipelineRequest,
    HistoryInput,
    TestExplanationRequest,
    UnitTestGenerationRequest,
    ChatInput,
)
from src.prompts.prompts import (
    code_analysis_prompt,
    unit_test_generation_prompt,
    test_explanation_prompt,
)

app = FastAPI(
    title="Assistant API",
    description="API for interacting with the assistant",
    version="1.0.0",
)

bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> str:
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    auth_url = os.getenv("AUTH_URL", "http://localhost:8001").rstrip("/")
    try:
        response = requests.get(
            f"{auth_url}/verify",
            headers={"Authorization": f"Bearer {credentials.credentials}"},
            timeout=5,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise HTTPException(
            status_code=503, detail="Authentication service unavailable"
        ) from exc
    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="Authentication service error")
    try:
        payload = response.json()
    except requests.exceptions.JSONDecodeError as exc:
        raise HTTPException(
            status_code=502, detail="Invalid authentication response"
        ) from exc
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("username"), str)
        or not payload["username"]
    ):
        raise HTTPException(status_code=502, detail="Invalid authentication response")
    return payload["username"]


def check_session(session_id: str, user: str) -> None:
    if session_id != user:
        raise HTTPException(status_code=403, detail="Session does not belong to user")


def parse_python(code: str) -> ast.Module:
    if not code.strip():
        raise HTTPException(status_code=422, detail="Enter Python code.")
    try:
        tree = ast.parse(code)
        compile(tree, "<input>", "exec", dont_inherit=True)
        return tree
    except SyntaxError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid Python syntax on line {exc.lineno}: {exc.msg}",
        ) from exc


def validate_analysis_code(code: str) -> ast.Module:
    tree = parse_python(code)
    values = (ast.Constant, ast.Name, ast.Dict, ast.List, ast.Tuple, ast.Set)
    if not tree.body or all(
        isinstance(statement, ast.Expr) and isinstance(statement.value, values)
        for statement in tree.body
    ):
        raise HTTPException(
            status_code=422, detail="Enter Python code, not just a value or data."
        )
    return tree


def validate_function(tree: ast.Module) -> None:
    def is_function(node: ast.stmt) -> bool:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return True
        if isinstance(node, ast.Assign):
            return isinstance(node.value, ast.Lambda) and any(
                isinstance(target, ast.Name) for target in node.targets
            )
        return (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and isinstance(node.value, ast.Lambda)
        )

    if not any(
        is_function(statement)
        or (
            isinstance(statement, ast.ClassDef)
            and any(is_function(member) for member in statement.body)
        )
        for statement in tree.body
    ):
        raise HTTPException(
            status_code=422, detail="Enter a Python function to generate a test."
        )


def has_pytest_tests(tree: ast.Module) -> bool:
    def is_test(node: ast.stmt) -> bool:
        return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        )

    for statement in tree.body:
        if is_test(statement):
            return True
        if isinstance(statement, ast.ClassDef):
            is_test_class = statement.name.startswith("Test") or any(
                isinstance(base, ast.Name) and base.id == "TestCase"
                or isinstance(base, ast.Attribute) and base.attr == "TestCase"
                for base in statement.bases
            )
            if is_test_class and any(is_test(member) for member in statement.body):
                return True
    return False


def validate_pytest(code: str) -> None:
    if has_pytest_tests(parse_python(code)):
        return
    raise HTTPException(
        status_code=422, detail="Enter a pytest test function or test class."
    )


def timestamped_messages(
    prompt: ChatPromptTemplate, timestamp: str, **values: str
) -> list[BaseMessage]:
    messages = prompt.format_messages(**values)[1:]
    for message in messages:
        if isinstance(message, HumanMessage):
            message.additional_kwargs["timestamp"] = timestamp
    return messages


def record_pipeline(session_id: str, code: str, result: dict, timestamp: str):
    pipeline_history.invoke(
        {"entry": {"code": code, "result": result, "timestamp": timestamp}},
        config={"configurable": {"thread_id": f"pipeline:{session_id}"}},
    )


@app.post("/analyze")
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
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/generate_test")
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
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/explain_test")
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
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/full_pipeline")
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
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/chat")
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
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/history")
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
        raise HTTPException(status_code=500, detail=str(e))
