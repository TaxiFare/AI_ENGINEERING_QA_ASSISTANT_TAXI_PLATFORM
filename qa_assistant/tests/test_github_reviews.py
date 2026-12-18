import threading
import time
from unittest.mock import Mock

import pytest

from backend.adapters.github.issues import GitHubIssue, GitHubIssueAdapter, GitHubIssueError
from backend.adapters.github.tickets import issue_to_ticket
from backend.api.assistant_api.domain.models import (
    CoverageStatus,
    CriterionResult,
    Report,
    RetrievedPassage,
    Review,
    ReviewStatus,
    TicketAssessment,
    TicketFinding,
)
from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.workflow.github_comment import render_review_comment
from backend.api.assistant_api.workflow.github_reviews import (
    TICKET_FORMAT_VERSION,
    GitHubReviewQueue,
    GitHubReviewWorker,
    process_comment,
    process_job,
    process_update,
)

DELIVERY = "c225a068-1f54-44c8-9d8b-1e4dc5102248"


@pytest.fixture
def issue():
    return GitHubIssue.model_validate({
        "id": "I_123",
        "number": 42,
        "title": "TX-101: Prediction input contract",
        "body": (
            "## TX-101: Prediction input contract\n\n"
            "### Story\n\nAs a client, I want clear errors.\n\n"
            "### Acceptance criteria\n\n"
            "- [ ] AC-101-1: Bounds are accepted.\n"
            "- [x] AC-101-2: Invalid input returns 422.\n\n"
            "### Reference\n\n"
            "- [§5.1 Input contract](https://example.test/spec#51)\n"
            "- [§5.2 Responses](https://example.test/spec#52)\n"
        ),
        "url": "https://example.test/issues/42",
        "state": "OPEN",
        "repository": {"nameWithOwner": "example/repo"},
    })


@pytest.fixture
def database(tmp_path):
    return Database(tmp_path / "workflow.sqlite3")


@pytest.fixture
def queue(tmp_path, database, monkeypatch, issue):
    monkeypatch.setenv("GITHUB_REVIEW_COMMENT_ENABLED", "false")
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = issue
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))
    return GitHubReviewQueue(database, tmp_path / "workflow.sqlite3")


@pytest.fixture
def stored_review(database):
    review = Review(
        id="review-1",
        ticket_id="TX-101",
        issue_number=42,
        status=ReviewStatus.AWAITING_CLARIFICATION,
        requested_by="github-webhook",
        created_at="2026-01-01",
        updated_at="2026-01-01",
        report=Report(
            mode="live",
            ticket_id="TX-101",
            issue_number=42,
            summary="Review requires clarification.",
            criteria=[CriterionResult(
                criterion_id="AC-101-2",
                text="Invalid input returns an error.",
                status=CoverageStatus.UNCERTAIN,
                rationale="Coverage was not assessed.",
                next_action="Clarify.",
                question="Which error is returned?",
            )],
            notes=["Specification context was incomplete."],
            ticket_assessment=TicketAssessment(
                summary="The input contract has open questions.",
                findings=[
                    TicketFinding(
                        category="ambiguity",
                        criterion_id="AC-101-1",
                        explanation="The boundary is unclear.",
                        question="Are the bounds inclusive?",
                        spec_evidence=[RetrievedPassage(
                            kind="spec",
                            source="docs/FUNCTIONAL_SPEC.md",
                            version="1",
                            content_hash="hash",
                            section="5.1",
                            line=12,
                            excerpt="Requirement excerpt",
                        )],
                    ),
                    TicketFinding(
                        category="missing_information",
                        criterion_id=None,
                        explanation="The error format is missing.",
                        question="What error format is expected?",
                    ),
                ],
            ),
        ),
    )
    with database.transaction(write=True) as db:
        db.execute(
            "INSERT INTO reviews (id, ticket_id, issue_number, status, requested_by, report, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (review.id, review.ticket_id, review.issue_number, review.status, review.requested_by,
             review.report.model_dump_json(), review.created_at, review.updated_at),
        )
    return review


def comment_state(database, review_id):
    with database.transaction() as db:
        return db.execute(
            "SELECT state, comment_url FROM github_review_comments WHERE review_id = ?", (review_id,)
        ).fetchone()


def format_comment_state(database, delivery_id):
    with database.transaction() as db:
        return db.execute(
            "SELECT state, comment_url FROM github_format_comments WHERE delivery_id = ?", (delivery_id,)
        ).fetchone()


def prepare_comment_job(queue, review):
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.finish(DELIVERY, review_id=review.id, create_comment=True)
    comment = queue.claim_comment()
    assert comment is not None
    return comment


def test_comment_contains_review_findings_questions_and_references(stored_review):
    result = render_review_comment(stored_review)
    assert "The input contract has open questions." in result
    assert "ambiguity — AC-101-1" in result
    assert "The boundary is unclear." in result
    assert "Are the bounds inclusive?" in result
    assert "docs/FUNCTIONAL_SPEC.md §5.1 (line 12)" in result
    assert "What error format is expected?" in result
    assert "Which error is returned?" in result
    assert "Specification context was incomplete." in result
    assert "human verification is required" in result
    assert "<!-- qa-assistant-review:review-1 -->" in result


def test_empty_findings_and_blocked_review(stored_review):
    stored_review.report.ticket_assessment.findings = []
    assert "No findings were reported." in render_review_comment(stored_review)
    stored_review.status = ReviewStatus.BLOCKED
    with pytest.raises(ValueError, match="assessment"):
        render_review_comment(stored_review)


def test_comment_is_posted_once_and_remembers_url(queue, database, stored_review, issue, monkeypatch):
    comment = prepare_comment_job(queue, stored_review)
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = issue
    adapter.create_comment.return_value = "https://github.com/example/repo/issues/42#issuecomment-1"
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))
    services = Mock()
    services.review_store.get.return_value = stored_review

    process_comment(queue, comment, services)

    assert tuple(comment_state(database, stored_review.id)) == (
        "posted", "https://github.com/example/repo/issues/42#issuecomment-1"
    )
    assert queue.enqueue_comment(DELIVERY) == "posted"
    assert queue.claim_comment() is None
    adapter.create_comment.assert_called_once()
    assert "Are the bounds inclusive?" in adapter.create_comment.call_args.args[1]
    adapter.close.assert_called_once()


def test_comment_timeout_is_uncertain_and_never_automatically_retried(queue, database, stored_review, issue, monkeypatch):
    comment = prepare_comment_job(queue, stored_review)
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = issue
    adapter.create_comment.side_effect = GitHubIssueError("check whether it was posted")
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))
    services = Mock()
    services.review_store.get.return_value = stored_review

    process_comment(queue, comment, services)

    assert comment_state(database, stored_review.id)["state"] == "uncertain"
    queue.recover()
    assert queue.enqueue_comment(DELIVERY) == "uncertain"
    assert queue.claim_comment() is None
    assert queue.claim_update() is None
    adapter.create_comment.assert_called_once()


def test_questions_update_only_after_comment_is_posted(queue, stored_review, issue, monkeypatch):
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.save_ticket(DELIVERY, issue_to_ticket(issue), issue.number)
    queue.finish(DELIVERY, review_id=stored_review.id, create_comment=True)
    comment = queue.claim_comment()
    assert comment is not None
    adapter = GitHubIssueAdapter.from_env()
    adapter.create_comment.return_value = "https://example.test/comment"
    services = Mock()
    services.review_store.get.return_value = stored_review
    monkeypatch.setenv("GITHUB_PROJECT_STATUS_FIELD_ID", "field")

    assert queue.claim_update() is None
    process_comment(queue, comment, services)
    update = queue.claim_update()
    assert update is not None and update.label == "Needs Answers"
    process_update(queue, update)
    adapter.set_workflow_label.assert_called_once_with(issue, "Needs Answers")
    adapter.set_project_status.assert_called_once_with("PVTI_1", "I_123", "field", "Draft")
    assert queue.retry_update(DELIVERY) == "applied"


@pytest.mark.parametrize(
    ("status", "label", "draft"),
    [(ReviewStatus.AWAITING_ASSESSMENT, "AI Approved", False),
     (ReviewStatus.BLOCKED, "Review Error", True)],
)
def test_review_outcomes_set_workflow_label(queue, issue, monkeypatch, status, label, draft):
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    monkeypatch.setenv("GITHUB_PROJECT_STATUS_FIELD_ID", "field")
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.return_value = (
        Mock(id="review-1", status=status, report=Mock(mode="live", ticket_assessment=Mock())), True
    )
    adapter = GitHubIssueAdapter.from_env()
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    job = queue.claim()
    assert job is not None
    process_job(queue, job, lambda: services)
    adapter.set_workflow_label.assert_called_once_with(issue, "Reviewing")
    update = queue.claim_update()
    assert update is not None and update.label == label
    process_update(queue, update)
    assert adapter.set_workflow_label.call_args.args == (issue, label)
    if draft:
        adapter.set_project_status.assert_called_once_with("PVTI_1", "I_123", "field", "Draft")
    else:
        adapter.set_project_status.assert_not_called()


def test_failed_update_can_retry_without_repeating_review(queue, issue, monkeypatch):
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    monkeypatch.setenv("GITHUB_PROJECT_STATUS_FIELD_ID", "field")
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.return_value = (Mock(id="review-1", status=ReviewStatus.BLOCKED), True)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    job = queue.claim()
    assert job is not None
    process_job(queue, job, lambda: services)
    update = queue.claim_update()
    assert update is not None
    adapter = GitHubIssueAdapter.from_env()
    adapter.set_project_status.side_effect = GitHubIssueError("permission denied")
    with pytest.raises(GitHubIssueError):
        process_update(queue, update)
    queue.finish_update(DELIVERY, error_type="GitHubIssueError")
    assert queue.retry_update(DELIVERY) == "requeued"
    update = queue.claim_update()
    assert update is not None
    adapter.set_project_status.side_effect = None
    process_update(queue, update)
    services.reviews.request_review.assert_called_once()


def test_review_failure_queues_review_error(queue, issue, monkeypatch):
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.side_effect = ValueError("failed")
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    job = queue.claim()
    assert job is not None
    process_job(queue, job, lambda: services)
    update = queue.claim_update()
    assert update is not None and update.label == "Review Error"
    assert queue.claim_comment() is None


def test_questions_do_not_update_when_comments_are_disabled(queue, issue, stored_review, monkeypatch):
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.return_value = (stored_review, True)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    job = queue.claim()
    assert job is not None
    process_job(queue, job, lambda: services)
    assert queue.claim_comment() is None
    assert queue.claim_update() is None
    GitHubIssueAdapter.from_env().set_workflow_label.assert_called_once_with(issue, "Reviewing")


def test_review_does_not_run_if_reviewing_label_fails(queue, issue, monkeypatch):
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    adapter = GitHubIssueAdapter.from_env()
    adapter.set_workflow_label.side_effect = GitHubIssueError("permission denied")
    services = Mock()
    services.settings.llm_review_enabled = True
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    job = queue.claim()
    assert job is not None
    with pytest.raises(GitHubIssueError):
        process_job(queue, job, lambda: services)
    services.reviews.request_review.assert_not_called()


def test_recovered_old_update_is_skipped_when_newer_delivery_exists(queue):
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.finish(DELIVERY, error_type="Error", update_label="Review Error")
    assert queue.claim_update() is not None
    queue.recover()
    queue.enqueue("6a3635c0-2199-4bf8-80db-7f6fb1d00001", "PVTI_1", "I_123")
    assert queue.claim_update() is None
    assert queue.retry_update(DELIVERY) == "skipped"


def test_comment_recovery_only_retries_before_post_started(queue, database, stored_review):
    prepare_comment_job(queue, stored_review)
    queue.recover()
    comment = queue.claim_comment()
    assert comment is not None
    queue.start_comment_post(comment.review_id)
    queue.recover()
    assert comment_state(database, stored_review.id)["state"] == "uncertain"
    assert queue.claim_comment() is None


def test_comment_is_not_sent_to_different_issue_number(queue, database, stored_review, issue, monkeypatch):
    comment = prepare_comment_job(queue, stored_review)
    adapter = Mock(spec=GitHubIssueAdapter)
    issue.number = 43
    adapter.get_by_node_id.return_value = issue
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))
    services = Mock()
    services.review_store.get.return_value = stored_review
    with pytest.raises(ValueError, match="does not match"):
        process_comment(queue, comment, services)
    adapter.create_comment.assert_not_called()
    assert comment_state(database, stored_review.id)["state"] == "preparing"
    adapter.close.assert_called_once()


def test_worker_posts_comment_after_review_when_enabled(queue, database, stored_review, issue, monkeypatch):
    monkeypatch.setenv("GITHUB_REVIEW_COMMENT_ENABLED", "true")
    monkeypatch.setenv("GITHUB_PROJECT_STATUS_FIELD_ID", "field")
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = issue
    adapter.create_comment.return_value = "https://github.com/example/repo/issues/42#issuecomment-1"
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.return_value = (stored_review, True)
    services.review_store.get.return_value = stored_review
    monkeypatch.setattr("backend.api.assistant_api.routes.workflow_dependencies.get_services", lambda: services)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    worker = GitHubReviewWorker(queue)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            row = comment_state(database, stored_review.id)
            if row is not None and row["state"] == "posted" and adapter.set_project_status.called:
                break
            time.sleep(0.05)
        else:
            pytest.fail("worker did not post the review comment")
    finally:
        worker.stop()
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "completed"
    adapter.create_comment.assert_called_once()
    assert [call.args[1] for call in adapter.set_workflow_label.call_args_list] == ["Reviewing", "Needs Answers"]
    adapter.set_project_status.assert_called_once_with("PVTI_1", "I_123", "field", "Draft")
    services.reviews.request_review.assert_called_once()


def test_pending_comments_are_not_posted_when_disabled(queue, database, stored_review, monkeypatch):
    monkeypatch.setenv("GITHUB_REVIEW_COMMENT_ENABLED", "false")
    prepare_comment_job(queue, stored_review)
    queue.recover()
    worker = GitHubReviewWorker(queue)
    worker.start()
    try:
        time.sleep(0.2)
    finally:
        worker.stop()
    assert comment_state(database, stored_review.id)["state"] == "pending"


@pytest.mark.parametrize(
    ("failure_at", "expected_state"),
    [("get_by_node_id", "failed"), ("create_comment", "uncertain")],
)
def test_worker_surfaces_comment_failures_without_auto_retry(
    queue, database, stored_review, issue, monkeypatch, caplog, failure_at, expected_state
):
    monkeypatch.setenv("GITHUB_REVIEW_COMMENT_ENABLED", "true")
    prepare_comment_job(queue, stored_review)
    queue.recover()
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = issue
    getattr(adapter, failure_at).side_effect = GitHubIssueError("API request failed")
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))
    services = Mock()
    services.review_store.get.return_value = stored_review
    monkeypatch.setattr("backend.api.assistant_api.routes.workflow_dependencies.get_services", lambda: services)
    worker = GitHubReviewWorker(queue)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if comment_state(database, stored_review.id)["state"] == expected_state:
                break
            time.sleep(0.05)
        else:
            pytest.fail("worker did not record the comment failure")
    finally:
        worker.stop()
    assert "GitHub review comment" in caplog.text
    assert queue.claim_comment() is None
    if failure_at == "create_comment":
        adapter.create_comment.assert_called_once()
        assert queue.enqueue_comment(DELIVERY) == "uncertain"
    else:
        adapter.create_comment.assert_not_called()
        assert queue.enqueue_comment(DELIVERY) == "requeued"


def test_issue_template_converts_to_review_ticket(issue):
    ticket = issue_to_ticket(issue)
    assert ticket.id == "TX-101"
    assert ticket.title == "Prediction input contract"
    assert ticket.story == "As a client, I want clear errors."
    assert [(criterion.id, criterion.text) for criterion in ticket.acceptance_criteria] == [
        ("AC-101-1", "Bounds are accepted."),
        ("AC-101-2", "Invalid input returns 422."),
    ]
    assert ticket.spec_sections == ["5.1", "5.2"]


@pytest.mark.parametrize(
    "body",
    [
        "### Story\nText\n### Reference\nLink",
        "### Story\n \n### Acceptance criteria\n- [ ] AC-101-1: Valid\n### Reference\nLink",
        "### Story\nText\n### Acceptance criteria\n### Reference\nLink",
        "### Story\nText\n### Acceptance criteria\n- [ ] AC-101-1: Valid\n### Reference\n ",
        "### Story\nText\n### Acceptance criteria\n- [ ] AC-101-1: Valid",
        "Text\n### Acceptance criteria\n- [ ] AC-101-1: Valid\n### Reference\nLink",
    ],
)
def test_missing_or_empty_required_sections_are_invalid(issue, body):
    issue.body = body
    with pytest.raises(ValueError):
        issue_to_ticket(issue)


def test_additional_sections_and_reference_are_preserved(issue):
    issue.body = (
        "### Story\nStory text\n### Context\nMore context\n"
        "### Acceptance criteria\n- [ ] AC-101-1: Valid\n"
        "### Reference\n§5.1\nhttps://example.test/spec\nAdditional context\n"
    )
    ticket = issue_to_ticket(issue)
    assert "Story text" in ticket.story
    assert "More context" in ticket.story
    assert "Additional context" in ticket.story
    assert ticket.spec_sections == ["5.1"]


@pytest.mark.parametrize(
    "reference",
    [
        "Functional spec: -",
        "§5.1",
        "https://example.test/spec",
        "§5.1 https://",
        "§5.1 https://-",
        "§5.1 https://example.test:bad/spec",
        "§5.1 ftp://example.test/spec",
    ],
)
def test_reference_requires_section_and_valid_http_url(issue, reference):
    issue.body = (
        "### Story\nAs a product owner, I want the predictions to be more accurate.\n"
        "### Acceptance criteria\n- [ ] AC-111-1: The model is more accurate than today.\n"
        f"### Reference\n{reference}\n"
    )
    with pytest.raises(ValueError, match="§ section number and an HTTP\\(S\\) URL"):
        issue_to_ticket(issue)


def test_vague_criterion_is_left_for_review_when_format_is_valid(issue):
    issue.title = "TX-111: Prediction accuracy"
    issue.body = (
        "### Story\nAs a product owner, I want the predictions to be more accurate.\n"
        "### Acceptance criteria\n- [ ] AC-111-1: The model is more accurate than today.\n"
        "### Reference\n- [§5.1 Specification](https://example.test/spec)\n"
    )
    ticket = issue_to_ticket(issue)
    assert ticket.acceptance_criteria[0].text == "The model is more accurate than today."


@pytest.mark.parametrize(
    "body",
    [
        "## TX-999: Other\n\nA story.",
        "### Acceptance criteria\n- [ ] no criterion ID",
        "### Acceptance criteria\n- [ ] AC-101-1: One\n- [x] AC-101-1: Two",
        "### Reference\n### Reference",
    ],
)
def test_invalid_template_is_reported(issue, body):
    issue.body = body
    with pytest.raises(ValueError):
        issue_to_ticket(issue)


def test_queue_deduplicates_and_recovers_snapshot(queue, issue):
    ticket = issue_to_ticket(issue)
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "queued"
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "pending"
    job = queue.claim()
    assert job is not None
    queue.save_ticket(DELIVERY, ticket, issue.number)
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "processing"
    queue.recover()
    resumed = queue.claim()
    assert resumed is not None
    assert resumed.ticket == ticket.model_dump_json()
    assert resumed.issue_number == 42
    queue.finish(DELIVERY, review_id="review-1")
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "completed"
    assert queue.claim() is None
    with pytest.raises(ValueError, match="conflicts"):
        queue.enqueue(DELIVERY, "PVTI_other", "I_123")


def test_failed_job_can_be_redelivered(queue):
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.finish(DELIVERY, error_type="GitHubIssueError")
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "requeued"
    assert queue.claim() is not None


def test_processing_uses_issue_snapshot(queue, issue, monkeypatch):
    fetch = Mock(return_value=issue)
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", fetch)
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.return_value = (
        Mock(id="review-1", status=ReviewStatus.AWAITING_ASSESSMENT,
             report=Mock(mode="live", ticket_assessment=Mock())), True
    )
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    job = queue.claim()
    assert job is not None
    process_job(queue, job, lambda: services)
    args, kwargs = services.reviews.request_review.call_args
    assert args == ("TX-101", "github-webhook", 42, DELIVERY)
    assert kwargs["ticket"].story == "As a client, I want clear errors."
    fetch.assert_called_once_with("I_123")
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "completed"


def test_recovered_job_uses_saved_snapshot_without_fetch(queue, issue, monkeypatch):
    fetch = Mock()
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", fetch)
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.return_value = (
        Mock(id="review-1", status=ReviewStatus.AWAITING_ASSESSMENT,
             report=Mock(mode="live", ticket_assessment=Mock())), False
    )
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.save_ticket(DELIVERY, issue_to_ticket(issue), issue.number)
    queue.recover()
    resumed = queue.claim()
    assert resumed is not None
    assert resumed.format_version == TICKET_FORMAT_VERSION

    process_job(queue, resumed, lambda: services)

    fetch.assert_not_called()
    assert services.reviews.request_review.call_args.kwargs["ticket"].story == "As a client, I want clear errors."


def test_old_unvalidated_snapshot_is_rechecked_before_any_model_call(queue, database, issue, monkeypatch):
    ticket = issue_to_ticket(issue)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.save_ticket(DELIVERY, ticket, issue.number)
    with database.transaction(write=True) as db:
        db.execute("DELETE FROM github_review_ticket_validations WHERE delivery_id = ?", (DELIVERY,))
    queue.recover()
    job = queue.claim()
    assert job is not None and job.format_version is None
    issue.body = "Missing the required sections"
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    services_factory = Mock()

    process_job(queue, job, services_factory)

    services_factory.assert_not_called()
    assert format_comment_state(database, DELIVERY)["state"] == "pending"


def test_previous_format_version_is_revalidated(queue, database, issue, monkeypatch):
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.save_ticket(DELIVERY, issue_to_ticket(issue), issue.number)
    with database.transaction(write=True) as db:
        db.execute("UPDATE github_review_ticket_validations SET version = 1 WHERE delivery_id = ?", (DELIVERY,))
    queue.recover()
    job = queue.claim()
    assert job is not None
    issue.body = issue.body.replace("- [§5.1 Input contract](https://example.test/spec#51)", "Functional spec: -")
    issue.body = issue.body.replace("- [§5.2 Responses](https://example.test/spec#52)", "")
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    services_factory = Mock()

    process_job(queue, job, services_factory)

    services_factory.assert_not_called()
    assert format_comment_state(database, DELIVERY)["state"] == "pending"


def test_invalid_ticket_posts_format_reminder_without_initializing_model(queue, database, issue, monkeypatch):
    monkeypatch.setenv("GITHUB_REVIEW_COMMENT_ENABLED", "true")
    issue.title = "TX-111: Prediction accuracy"
    issue.body = (
        "### Story\nAs a product owner, I want the predictions to be more accurate.\n"
        "### Acceptance criteria\n- [ ] AC-111-1: The model is more accurate than today.\n"
        "### Reference\nFunctional spec: -\n"
    )
    fetch = Mock(return_value=issue)
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", fetch)
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = issue
    adapter.create_comment.return_value = "https://github.com/example/repo/issues/42#issuecomment-2"
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))
    services_factory = Mock(side_effect=AssertionError("Model services must not be constructed"))
    monkeypatch.setattr("backend.api.assistant_api.routes.workflow_dependencies.get_services", services_factory)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    worker = GitHubReviewWorker(queue)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            row = format_comment_state(database, DELIVERY)
            if row is not None and row["state"] == "posted":
                break
            time.sleep(0.05)
        else:
            pytest.fail("worker did not post the format reminder")
    finally:
        worker.stop()

    services_factory.assert_not_called()
    adapter.create_comment.assert_called_once()
    body = adapter.create_comment.call_args.args[1]
    assert all(heading in body for heading in ("### Story", "### Acceptance criteria", "### Reference"))
    assert "reference must contain at least one § section number and an HTTP(S) URL" in body
    assert "No model review was run" in body
    assert "Move it from Draft to Backlog".lower() in body.lower()
    assert "<!-- qa-assistant-format:" + DELIVERY + " -->" in body
    with database.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0

    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "requeued"
    job = queue.claim()
    assert job is not None
    process_job(queue, job, services_factory)
    assert queue.claim_comment() is None
    adapter.create_comment.assert_called_once()
    services_factory.assert_not_called()


def test_format_comment_is_skipped_when_issue_was_fixed(queue, database, issue, monkeypatch):
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.fail_format(DELIVERY, 42, "GitHub issue is missing a required section")
    comment = queue.claim_comment()
    assert comment is not None
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = issue
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))

    process_comment(queue, comment, None)

    assert format_comment_state(database, DELIVERY)["state"] == "skipped"
    adapter.create_comment.assert_not_called()


def test_format_comment_timeout_remains_uncertain_after_redelivery(queue, database, issue, monkeypatch):
    issue.body = ""
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.fail_format(DELIVERY, 42, "GitHub issue is missing a required section")
    comment = queue.claim_comment()
    assert comment is not None
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_by_node_id.return_value = issue
    adapter.create_comment.side_effect = GitHubIssueError("timeout")
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", Mock(return_value=adapter))

    process_comment(queue, comment, None)
    queue.recover()
    assert format_comment_state(database, DELIVERY)["state"] == "uncertain"
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "requeued"
    assert queue.claim() is not None
    queue.fail_format(DELIVERY, 42, "GitHub issue is missing a required section")
    assert queue.claim_comment() is None
    adapter.create_comment.assert_called_once()


@pytest.mark.parametrize(("started_post", "expected"), [(False, "pending"), (True, "uncertain")])
def test_format_comment_restart_recovery(queue, database, started_post, expected):
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    queue.fail_format(DELIVERY, 42, "Invalid format")
    assert queue.claim_comment() is not None
    if started_post:
        queue.start_comment_post(None, delivery_id=DELIVERY)

    queue.recover()

    assert format_comment_state(database, DELIVERY)["state"] == expected


def test_format_comment_stays_pending_while_comments_disabled(queue, database, issue, monkeypatch):
    issue.body = ""
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    services_factory = Mock(side_effect=AssertionError("Model services must not be constructed"))
    monkeypatch.setattr("backend.api.assistant_api.routes.workflow_dependencies.get_services", services_factory)
    adapter_factory = Mock()
    monkeypatch.setattr(GitHubIssueAdapter, "from_env", adapter_factory)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    worker = GitHubReviewWorker(queue)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and format_comment_state(database, DELIVERY) is None:
            time.sleep(0.05)
        assert format_comment_state(database, DELIVERY)["state"] == "pending"
    finally:
        worker.stop()
    services_factory.assert_not_called()
    adapter_factory.assert_not_called()


def test_worker_recovers_and_processes_pending_job(queue, issue, monkeypatch):
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    services = Mock()
    services.settings.llm_review_enabled = True
    services.reviews.request_review.return_value = (
        Mock(id="review-1", status=ReviewStatus.AWAITING_ASSESSMENT,
             report=Mock(mode="live", ticket_assessment=Mock())), True
    )
    monkeypatch.setattr("backend.api.assistant_api.routes.workflow_dependencies.get_services", lambda: services)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    assert queue.claim() is not None
    worker = GitHubReviewWorker(queue)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "completed":
                break
            time.sleep(0.05)
        else:
            pytest.fail("worker did not recover and process the job")
    finally:
        worker.stop()
    services.reviews.request_review.assert_called_once()


def test_workers_do_not_process_same_delivery_concurrently(queue, issue, monkeypatch):
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    entered = threading.Event()
    release = threading.Event()
    services = Mock()
    services.settings.llm_review_enabled = True

    def review(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return Mock(id="review-1", status=ReviewStatus.AWAITING_ASSESSMENT,
                    report=Mock(mode="live", ticket_assessment=Mock())), True

    services.reviews.request_review.side_effect = review
    monkeypatch.setattr("backend.api.assistant_api.routes.workflow_dependencies.get_services", lambda: services)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    first, second = GitHubReviewWorker(queue), GitHubReviewWorker(queue)
    first.start()
    try:
        assert entered.wait(5)
        second.start()
        try:
            time.sleep(2.2)
            services.reviews.request_review.assert_called_once()
            release.set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "completed":
                    break
                time.sleep(0.05)
            else:
                pytest.fail("worker did not finish")
        finally:
            release.set()
            second.stop()
    finally:
        release.set()
        first.stop()
    services.reviews.request_review.assert_called_once()


def test_invalid_issue_is_logged_and_can_be_requeued(queue, issue, monkeypatch, caplog):
    issue.body = "### Acceptance criteria\n- [ ] Missing identifier"
    monkeypatch.setattr("backend.api.assistant_api.workflow.github_reviews.fetch_issue", Mock(return_value=issue))
    services = Mock()
    services.settings.llm_review_enabled = True
    monkeypatch.setattr("backend.api.assistant_api.routes.workflow_dependencies.get_services", lambda: services)
    queue.enqueue(DELIVERY, "PVTI_1", "I_123")
    worker = GitHubReviewWorker(queue)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "GitHub ticket format invalid" not in caplog.text:
            time.sleep(0.05)
        assert "GitHub issue contains an invalid acceptance criterion" in caplog.text
    finally:
        worker.stop()
    services.reviews.request_review.assert_not_called()
    assert queue.enqueue(DELIVERY, "PVTI_1", "I_123") == "requeued"
