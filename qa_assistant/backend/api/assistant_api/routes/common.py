import ast
import os

import requests
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate
from backend.api.assistant_api.memory.memory import pipeline_history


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


