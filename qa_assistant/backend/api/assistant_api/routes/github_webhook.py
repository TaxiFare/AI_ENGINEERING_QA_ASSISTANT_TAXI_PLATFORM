import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
from uuid import UUID

import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError

from backend.adapters.github.issues import GitHubIssueError, fetch_issue
from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.rag.github_done import request_done_sync
from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.workflow.github_reviews import GitHubDeliveryConflict, get_github_review_queue

router = APIRouter()
logger = logging.getLogger("qa_assistant.github_webhook")

NODE_ID_PATTERN = r"^[A-Za-z0-9_=/+-]{1,256}$"


class FieldValue(BaseModel):
    field_node_id: str = Field(pattern=NODE_ID_PATTERN)
    field_type: str


class StatusOption(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)


class StatusChange(FieldValue):
    previous: StatusOption | None = Field(default=None, alias="from")
    current: StatusOption | None = Field(default=None, alias="to")


class Changes(BaseModel):
    field_value: FieldValue


class ProjectItem(BaseModel):
    node_id: str = Field(pattern=NODE_ID_PATTERN)
    project_node_id: str = Field(pattern=NODE_ID_PATTERN)
    content_node_id: str = Field(pattern=NODE_ID_PATTERN)
    content_type: str


class ProjectItemEdit(BaseModel):
    action: str
    changes: Changes
    projects_v2_item: ProjectItem


@router.post("/github/webhook")
async def github_webhook(request: Request):
    secret = os.getenv("GITHUB_WEBHOOK_SECRET")
    status_field_id = os.getenv("GITHUB_PROJECT_STATUS_FIELD_ID")
    if not secret or not secret.strip() or not status_field_id or not status_field_id.strip():
        logger.error("GitHub webhook configuration is incomplete")
        raise HTTPException(status_code=503, detail="GitHub webhook is not configured")

    body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not re.fullmatch(r"sha256=[0-9a-f]{64}", signature) or not hmac.compare_digest(
        expected, signature
    ):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    event = request.headers.get("X-GitHub-Event")
    if not event:
        raise HTTPException(status_code=400, detail="Missing GitHub event header")
    if event != "projects_v2_item":
        return {"ok": True}

    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("action"), str):
        raise HTTPException(status_code=400, detail="Invalid GitHub event payload")
    if payload["action"] != "edited":
        return {"ok": True}
    try:
        edit = ProjectItemEdit.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail="Invalid project item edit payload") from exc

    field = edit.changes.field_value
    item = edit.projects_v2_item
    if (
        field.field_node_id == status_field_id.strip()
        and field.field_type == "single_select"
        and item.content_type == "Issue"
    ):
        try:
            status_change = StatusChange.model_validate(payload["changes"]["field_value"])
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail="Invalid status change payload") from exc
        values = status_change.model_dump(
            include={"previous", "current"}, by_alias=True, exclude_unset=True
        )
        logger.info(
            "GitHub project issue status field changed project_id=%s item_id=%s issue_id=%s field_id=%s status_change=%s",
            item.project_node_id,
            item.node_id,
            item.content_node_id,
            field.field_node_id,
            json.dumps(values, ensure_ascii=True),
        )
        if os.getenv("RAG_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}:
            try:
                request_done_sync(Database(Settings.from_env().database_path))
            except (sqlite3.Error, OSError, ValueError) as exc:
                logger.error("GitHub Done synchronization enqueue failed error_type=%s", type(exc).__name__)
                raise HTTPException(status_code=503, detail="GitHub Done synchronization queue unavailable") from exc
        if "previous" not in status_change.model_fields_set or "current" not in status_change.model_fields_set:
            logger.warning(
                "GitHub status change payload missing from or to issue_id=%s",
                item.content_node_id,
            )
        review_transition = (
            status_change.previous is not None
            and status_change.previous.name == "Draft"
            and status_change.current is not None
            and status_change.current.name == "Backlog"
        )
        if review_transition:
            logger.info(
                "GitHub review transition matched issue_id=%s",
                item.content_node_id,
            )
            if os.getenv("GITHUB_REVIEW_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}:
                delivery = request.headers.get("X-GitHub-Delivery", "")
                try:
                    delivery = str(UUID(delivery))
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail="Invalid GitHub delivery ID") from exc
                try:
                    state = get_github_review_queue().enqueue(delivery, item.node_id, item.content_node_id)
                except GitHubDeliveryConflict as exc:
                    logger.error("GitHub review delivery ID conflicts with an existing job")
                    raise HTTPException(status_code=409, detail="GitHub delivery ID conflict") from exc
                except ValueError as exc:
                    logger.error("GitHub review enqueue failed error_type=%s", type(exc).__name__)
                    raise HTTPException(status_code=503, detail="GitHub review queue configuration failed") from exc
                except (sqlite3.Error, OSError) as exc:
                    logger.error("GitHub review enqueue failed error_type=%s", type(exc).__name__)
                    raise HTTPException(status_code=503, detail="GitHub review queue unavailable") from exc
                logger.info("GitHub review delivery_id=%s queue_state=%s", delivery, state)
                return {"ok": True}
        try:
            issue = await run_in_threadpool(fetch_issue, item.content_node_id)
        except (GitHubIssueError, ValueError, jwt.PyJWTError) as exc:
            logger.warning(
                "GitHub issue lookup failed issue_id=%s error_type=%s",
                item.content_node_id,
                type(exc).__name__,
            )
            raise HTTPException(status_code=503, detail="GitHub issue lookup failed") from exc
        logger.info(
            "GitHub issue fetched issue_id=%s repository=%r issue_number=%s",
            issue.node_id,
            issue.repository.name_with_owner,
            issue.number,
        )
        if os.getenv("LOG_GITHUB_ISSUE_DETAILS", "").strip().lower() in {"1", "true", "yes", "on"}:
            logger.info("GitHub issue details %s", issue.model_dump_json())
    return {"ok": True}