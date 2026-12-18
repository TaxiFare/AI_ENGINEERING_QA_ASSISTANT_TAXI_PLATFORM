import hashlib
import hmac
import json
import logging
import time
from unittest.mock import Mock

import jwt
import pytest
from fastapi.testclient import TestClient

from backend.adapters.github.issues import GitHubIssue, GitHubIssueAdapter, GitHubIssueError
from backend.api.assistant_api.domain.models import ReviewStatus
from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.workflow.github_reviews import GitHubReviewQueue, GitHubReviewWorker

SECRET = "test-webhook-secret"
FIELD_ID = "PVTSSF_status"


@pytest.fixture
def github_adapter(monkeypatch):
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = GitHubIssue.model_validate({
        "id": "I_issue",
        "number": 42,
        "title": "Private issue title",
        "body": "Private issue body",
        "url": "https://github.com/example/repo/issues/42",
        "state": "OPEN",
        "repository": {"nameWithOwner": "example/repo"},
    })
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))
    return adapter


@pytest.fixture
def client(monkeypatch, github_adapter):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("GITHUB_PROJECT_STATUS_FIELD_ID", FIELD_ID)
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("RAG_HYBRID_ENABLED", "false")
    monkeypatch.setenv("LLM_REVIEW_ENABLED", "false")
    monkeypatch.delenv("LOG_GITHUB_ISSUE_DETAILS", raising=False)
    monkeypatch.delenv("GITHUB_REVIEW_ENABLED", raising=False)
    from backend.api.assistant_api.main import app

    return TestClient(app)


def send(client, payload, event="projects_v2_item", secret=SECRET, delivery=None):
    body = json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    headers = {
        "X-GitHub-Event": event,
        "X-Hub-Signature-256": f"sha256={signature}",
        "Content-Type": "application/json",
    }
    if delivery is not None:
        headers["X-GitHub-Delivery"] = delivery
    return client.post(
        "/github/webhook",
        content=body,
        headers=headers,
    )


@pytest.fixture
def edit():
    return {
        "action": "edited",
        "changes": {"field_value": {
            "field_node_id": FIELD_ID,
            "field_type": "single_select",
            "from": {"id": "todo-id", "name": "Todo", "color": "GREEN"},
            "to": {"id": "progress-id", "name": "In Progress", "color": "YELLOW"},
        }},
        "projects_v2_item": {
            "node_id": "PVTI_item",
            "project_node_id": "PVT_project",
            "content_node_id": "I_issue",
            "content_type": "Issue",
        },
    }


def test_signed_status_change_fetches_issue(client, edit, caplog, github_adapter):
    with caplog.at_level(logging.INFO, logger="qa_assistant.github_webhook"):
        response = send(client, edit)

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert "project_id=PVT_project item_id=PVTI_item issue_id=I_issue field_id=PVTSSF_status" in caplog.text
    status_message = next(
        record.getMessage() for record in caplog.records
        if "status field changed" in record.getMessage()
    )
    assert json.loads(status_message.split(" status_change=", 1)[1]) == {
        "from": {"id": "todo-id", "name": "Todo"},
        "to": {"id": "progress-id", "name": "In Progress"},
    }
    assert "GitHub issue fetched issue_id=I_issue repository='example/repo' issue_number=42" in caplog.text
    assert "Private issue title" not in caplog.text
    assert "Private issue body" not in caplog.text
    github_adapter.get_by_node_id.assert_called_once_with("I_issue")
    github_adapter.close.assert_called_once()
    github_adapter.create_comment.assert_not_called()


@pytest.mark.parametrize("removed", ["from", "to", "both"])
def test_missing_status_values_are_reported_without_guessing(client, edit, caplog, removed):
    field = edit["changes"]["field_value"]
    if removed in ("from", "both"):
        del field["from"]
    if removed in ("to", "both"):
        del field["to"]
    with caplog.at_level(logging.INFO, logger="qa_assistant.github_webhook"):
        response = send(client, edit)

    assert response.status_code == 200
    message = next(record.getMessage() for record in caplog.records if "status field changed" in record.getMessage())
    values = json.loads(message.split(" status_change=", 1)[1])
    assert ("from" in values) == ("from" in field)
    assert ("to" in values) == ("to" in field)
    assert "payload missing from or to" in caplog.text


@pytest.mark.parametrize("key", ["from", "to"])
def test_null_status_value_is_distinct_from_missing(client, edit, caplog, key):
    edit["changes"]["field_value"][key] = None
    with caplog.at_level(logging.INFO, logger="qa_assistant.github_webhook"):
        response = send(client, edit)

    assert response.status_code == 200
    message = next(record.getMessage() for record in caplog.records if "status field changed" in record.getMessage())
    assert json.loads(message.split(" status_change=", 1)[1])[key] is None
    assert "payload missing from or to" not in caplog.text


@pytest.mark.parametrize(
    ("previous", "current", "matched"),
    [
        ("Draft", "Backlog", True),
        ("Todo", "Backlog", False),
        ("Draft", "Done", False),
        (None, "Backlog", False),
        ("Draft", None, False),
    ],
)
def test_review_transition_matches_only_draft_to_backlog(client, edit, caplog, previous, current, matched):
    field = edit["changes"]["field_value"]
    field["from"] = {"id": "previous", "name": previous} if previous else None
    field["to"] = {"id": "current", "name": current} if current else None
    with caplog.at_level(logging.INFO, logger="qa_assistant.github_webhook"):
        response = send(client, edit)

    assert response.status_code == 200
    assert ("GitHub review transition matched issue_id=I_issue" in caplog.text) is matched


def test_review_transition_is_enqueued_without_waiting_for_issue(client, edit, monkeypatch, github_adapter):
    monkeypatch.setenv("GITHUB_REVIEW_ENABLED", "true")
    queue = Mock()
    queue.enqueue.return_value = "queued"
    monkeypatch.setattr("backend.api.assistant_api.routes.github_webhook.get_github_review_queue", lambda: queue)
    edit["changes"]["field_value"]["from"]["name"] = "Draft"
    edit["changes"]["field_value"]["to"]["name"] = "Backlog"
    delivery = "c225a068-1f54-44c8-9d8b-1e4dc5102248"

    response = send(client, edit, delivery=delivery)

    assert response.status_code == 200
    queue.enqueue.assert_called_once_with(delivery, "PVTI_item", "I_issue")
    github_adapter.get_by_node_id.assert_not_called()


def test_status_change_queues_durable_done_sync(client, edit, monkeypatch, tmp_path):
    database = Database(tmp_path / "workflow.sqlite3")
    monkeypatch.setenv("RAG_ENABLED", "true")
    monkeypatch.setattr("backend.api.assistant_api.routes.github_webhook.Database", lambda _: database)
    monkeypatch.setattr(
        "backend.api.assistant_api.routes.github_webhook.Settings.from_env",
        lambda: Mock(database_path=tmp_path / "workflow.sqlite3"),
    )
    edit["changes"]["field_value"]["to"]["name"] = "Done"
    assert send(client, edit).status_code == 200
    with database.transaction() as db:
        row = db.execute("SELECT requested, completed FROM github_done_sync").fetchone()
    assert (row["requested"], row["completed"]) == (1, 0)


def test_signed_transition_is_processed_once_after_redelivery(client, edit, monkeypatch, github_adapter, tmp_path):
    monkeypatch.setenv("GITHUB_REVIEW_ENABLED", "true")
    path = tmp_path / "workflow.sqlite3"
    queue = GitHubReviewQueue(Database(path), path)
    monkeypatch.setattr("backend.api.assistant_api.routes.github_webhook.get_github_review_queue", lambda: queue)
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.return_value = (
        Mock(id="review-1", status=ReviewStatus.AWAITING_ASSESSMENT,
             report=Mock(mode="live", ticket_assessment=Mock())), True
    )
    monkeypatch.setattr("backend.api.assistant_api.routes.workflow_dependencies.get_services", lambda: services)
    github_adapter.get_by_node_id.return_value.title = "TX-101: Example"
    github_adapter.get_by_node_id.return_value.body = (
        "### Story\nStory\n\n### Acceptance criteria\n- [ ] AC-101-1: It works.\n"
        "\n### Reference\n- [§5.1](https://example.test/spec)\n"
    )
    edit["changes"]["field_value"]["from"]["name"] = "Draft"
    edit["changes"]["field_value"]["to"]["name"] = "Backlog"
    delivery = "c225a068-1f54-44c8-9d8b-1e4dc5102248"

    assert send(client, edit, delivery=delivery).status_code == 200
    assert send(client, edit, delivery=delivery).status_code == 200
    github_adapter.get_by_node_id.assert_not_called()
    worker = GitHubReviewWorker(queue)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if queue.enqueue(delivery, "PVTI_item", "I_issue") == "completed":
                break
            time.sleep(0.05)
        else:
            pytest.fail("worker did not complete queued review")
    finally:
        worker.stop()
    assert send(client, edit, delivery=delivery).status_code == 200
    assert github_adapter.get_by_node_id.call_count >= 2
    assert all(call.args == ("I_issue",) for call in github_adapter.get_by_node_id.call_args_list)
    services.reviews.request_review.assert_called_once()
    assert services.reviews.request_review.call_args.kwargs["ticket"].story == "Story"


@pytest.mark.parametrize("delivery", [None, "", "invalid"])
def test_review_transition_requires_valid_delivery_id(client, edit, monkeypatch, delivery, github_adapter):
    monkeypatch.setenv("GITHUB_REVIEW_ENABLED", "true")
    edit["changes"]["field_value"]["from"]["name"] = "Draft"
    edit["changes"]["field_value"]["to"]["name"] = "Backlog"
    assert send(client, edit, delivery=delivery).status_code == 400
    github_adapter.get_by_node_id.assert_not_called()


def test_invalid_signature_never_queues_review(client, edit, monkeypatch):
    monkeypatch.setenv("GITHUB_REVIEW_ENABLED", "true")
    queue = Mock()
    monkeypatch.setattr("backend.api.assistant_api.routes.github_webhook.get_github_review_queue", lambda: queue)
    edit["changes"]["field_value"]["from"]["name"] = "Draft"
    edit["changes"]["field_value"]["to"]["name"] = "Backlog"
    assert send(client, edit, secret="wrong", delivery="c225a068-1f54-44c8-9d8b-1e4dc5102248").status_code == 401
    queue.enqueue.assert_not_called()


@pytest.mark.parametrize("value", ["Todo", {"name": "Todo"}, {"id": "id", "name": ""}])
def test_invalid_status_value_returns_error(client, edit, github_adapter, value):
    edit["changes"]["field_value"]["to"] = value
    assert send(client, edit).status_code == 400
    github_adapter.get_by_node_id.assert_not_called()


def test_issue_details_are_logged_when_explicitly_enabled(client, edit, caplog, github_adapter, monkeypatch):
    monkeypatch.setenv("LOG_GITHUB_ISSUE_DETAILS", "true")
    github_adapter.get_by_node_id.return_value.body = 'First line\n"Second line"'
    with caplog.at_level(logging.INFO, logger="qa_assistant.github_webhook"):
        response = send(client, edit)

    assert response.status_code == 200
    details = next(
        record.getMessage().removeprefix("GitHub issue details ")
        for record in caplog.records
        if record.getMessage().startswith("GitHub issue details ")
    )
    assert json.loads(details) == {
        "node_id": "I_issue",
        "number": 42,
        "title": "Private issue title",
        "body": 'First line\n"Second line"',
        "url": "https://github.com/example/repo/issues/42",
        "state": "OPEN",
        "repository": {"name_with_owner": "example/repo"},
    }


@pytest.mark.parametrize("change", ["other_event", "other_action", "other_field", "other_type", "draft", "pull_request"])
def test_unrelated_deliveries_are_not_logged(client, edit, caplog, change, github_adapter):
    event = "projects_v2_item"
    if change == "other_event":
        event = "issues"
    elif change == "other_action":
        edit["action"] = "created"
    elif change == "other_field":
        edit["changes"]["field_value"]["field_node_id"] = "PVTSSF_other"
    elif change == "other_type":
        edit["changes"]["field_value"]["field_type"] = "text"
        edit["changes"]["field_value"]["to"] = "Some text"
    else:
        edit["projects_v2_item"]["content_type"] = "DraftIssue" if change == "draft" else "PullRequest"

    with caplog.at_level(logging.INFO, logger="qa_assistant.github_webhook"):
        response = send(client, edit, event=event)

    assert response.status_code == 200
    assert "status field changed" not in caplog.text
    github_adapter.get_by_node_id.assert_not_called()


@pytest.mark.parametrize("signature", ["", "sha256=bad", "sha256=" + "a" * 64, "sha512=" + "a" * 64])
def test_rejects_missing_or_invalid_signatures(client, edit, signature, caplog, github_adapter):
    response = client.post(
        "/github/webhook",
        content=json.dumps(edit).encode(),
        headers={"X-GitHub-Event": "projects_v2_item", "X-Hub-Signature-256": signature},
    )

    assert response.status_code == 401
    assert "status field changed" not in caplog.text
    github_adapter.get_by_node_id.assert_not_called()


@pytest.mark.parametrize(
    "error", [GitHubIssueError("private response"), jwt.InvalidKeyError("private key")]
)
def test_issue_lookup_failure_is_reported(client, edit, github_adapter, caplog, error):
    github_adapter.get_by_node_id.side_effect = error
    response = send(client, edit)

    assert response.status_code == 503
    assert response.json() == {"detail": "GitHub issue lookup failed"}
    assert "GitHub issue lookup failed" in caplog.text
    assert "private" not in caplog.text
    github_adapter.close.assert_called_once()


def test_invalid_app_configuration_is_reported(client, edit, monkeypatch, caplog):
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(side_effect=ValueError("private key")))
    response = send(client, edit)
    assert response.status_code == 503
    assert "private key" not in caplog.text


@pytest.mark.parametrize("setting", ["GITHUB_WEBHOOK_SECRET", "GITHUB_PROJECT_STATUS_FIELD_ID"])
def test_missing_configuration_disables_endpoint(client, monkeypatch, edit, setting):
    monkeypatch.delenv(setting)
    assert send(client, edit).status_code == 503


def test_invalid_edited_payload_returns_error(client, edit):
    del edit["changes"]["field_value"]["field_node_id"]
    response = send(client, edit)
    assert response.status_code == 400


def test_invalid_json_and_missing_event_return_errors(client):
    body = b"{"
    signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    headers = {"X-Hub-Signature-256": f"sha256={signature}"}
    assert client.post("/github/webhook", content=body, headers=headers).status_code == 400
    headers["X-GitHub-Event"] = "projects_v2_item"
    assert client.post("/github/webhook", content=body, headers=headers).status_code == 400


def test_ping_is_accepted(client):
    response = send(client, {}, event="ping")
    assert response.status_code == 200
