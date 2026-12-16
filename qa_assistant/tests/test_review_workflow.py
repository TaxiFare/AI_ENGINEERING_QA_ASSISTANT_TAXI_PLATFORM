import pytest

from backend.api.assistant_api.domain.models import InvalidTransition, ReviewStatus
from backend.api.assistant_api.store.reviews import IdempotencyConflict
from backend.api.assistant_api.workflow.factory import build_services
from workflow_fixtures import SPEC, make_settings


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def services(settings):
    return build_services(settings)


def request(services, ticket_id="TX-1", **kwargs):
    return services.reviews.request_review(ticket_id, "alice", **kwargs)[0]


def test_clear_ticket_is_prepared_but_not_judged(services):
    review = request(services, issue_number=42)
    report = review.report

    assert review.status == ReviewStatus.AWAITING_ASSESSMENT
    assert (report.ticket_id, report.issue_number, report.mode) == ("TX-1", 42, "simulated")
    assert [item.criterion_id for item in report.criteria] == ["AC-1-1", "AC-1-2"]
    # A listed test is not evidence of coverage.
    assert {item.status for item in report.criteria} == {"uncertain"}
    assert [(c.section, c.revision) for c in report.citations] == [("1.1", 1)]
    assert report.citations[0].reason == "Named by ticket TX-1 in the ticket catalogue."
    assert "not a heading" in report.citations[0].text
    assert report.scope.sut_revision == "abc123"
    assert report.scope.test_files[0].path == "tests/test_shop.py"
    assert [test.name for test in report.scope.test_files[0].tests] == ["test_five_items"]
    assert [event.to_status for event in review.events] == [
        "requested",
        "analyzing",
        "awaiting_assessment",
    ]


def test_review_uses_csv_sections_without_user_stories(services, settings):
    (settings.catalogue_path / "source_documents" / "user_stories.md").unlink()
    tickets = settings.catalogue_path / "tabular_data" / "tickets.csv"
    tickets.write_text(
        tickets.read_text(encoding="utf-8").replace("§1.1", "§1.1 | §2"),
        encoding="utf-8",
    )

    review = request(services)

    assert review.status == ReviewStatus.AWAITING_ASSESSMENT
    assert [citation.section for citation in review.report.citations] == ["1.1", "2"]


def test_ambiguous_criterion_asks_a_question_without_inventing_a_value(services):
    review = request(services, "TX-2")

    assert review.status == ReviewStatus.AWAITING_CLARIFICATION
    question = review.report.criteria[0].question
    assert "fast enough" in question
    assert not any(character.isdigit() for character in question)
    assert review.report.citations == []


def test_unknown_ticket_is_blocked_with_an_explanation(services):
    review = request(services, "TX-999")

    assert review.status == ReviewStatus.BLOCKED
    assert "TX-999 is not in the ticket catalogue" in review.report.summary
    assert review.report.criteria == []


def test_repeated_request_key_returns_the_same_review(services):
    first, created = services.reviews.request_review("TX-1", "alice", idempotency_key="k")
    again, created_again = services.reviews.request_review(
        "TX-1", "alice", idempotency_key="k"
    )

    assert (created, created_again) == (True, False)
    assert again.id == first.id
    assert len(again.events) == 3
    assert len(services.review_store.recent()) == 1
    with pytest.raises(IdempotencyConflict):
        services.reviews.request_review("TX-2", "alice", idempotency_key="k")


def test_new_request_without_the_key_starts_a_new_review(services):
    assert request(services).id != request(services).id


def test_review_survives_a_restart(settings):
    review = request(build_services(settings))

    assert build_services(settings).review_store.get(review.id) == review


def test_interrupted_review_resumes_when_requested_again(services):
    store = services.review_store
    stuck, _ = store.create("r1", "TX-1", None, "alice", "k", "now")
    store.transition(stuck.id, ReviewStatus.REQUESTED, ReviewStatus.ANALYZING, "x", "now")

    resumed = request(services, idempotency_key="k")

    assert resumed.id == "r1"
    assert resumed.status == ReviewStatus.AWAITING_ASSESSMENT


def test_state_changes_are_checked(services):
    review = request(services)
    store = services.review_store

    with pytest.raises(InvalidTransition):
        store.transition(
            review.id, review.status, ReviewStatus.IMPLEMENTING, "skip approval", "now"
        )
    # The expected state no longer matches, so nothing changes.
    assert not store.transition(
        review.id, ReviewStatus.ANALYZING, ReviewStatus.BLOCKED, "stale", "now"
    )
    assert store.get(review.id).status == review.status


def test_changed_specification_creates_a_revision_and_keeps_old_citations(
    services, settings
):
    old = request(services)
    spec = settings.sut_path / "docs" / "FUNCTIONAL_SPEC.md"
    spec.write_text(SPEC.replace("1 to 5", "1 to 8"), encoding="utf-8")

    new = request(services)

    assert [c.revision for c in new.report.citations] == [2]
    stored = services.review_store.get(old.id).report.citations[0]
    assert stored.revision == 1
    assert "1 to 5" in stored.text


def test_deleted_specification_blocks_new_reviews(services):
    request(services)
    document = services.documents.all()[0]
    services.documents.delete(document.id, "alice")

    review = request(services)

    assert review.status == ReviewStatus.BLOCKED
    assert "deleted" in review.report.summary


def test_missing_tests_folder_blocks_instead_of_reporting_a_gap(services, settings):
    (settings.sut_path / "tests" / "test_shop.py").unlink()
    (settings.sut_path / "tests").rmdir()

    assert request(services).status == ReviewStatus.BLOCKED


def test_unexpected_failure_does_not_leak_details(services, monkeypatch):
    def fail(*args):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(
        "backend.api.assistant_api.workflow.service.collect_tests", fail
    )

    review = request(services)

    assert review.status == ReviewStatus.BLOCKED
    assert "secret" not in review.model_dump_json()
