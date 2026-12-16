import pytest

from backend.api.assistant_api.domain.models import (
    AcceptanceCriterion,
    InvalidTransition,
    Report,
    ReviewStatus,
    Ticket,
    check_transition,
)


def test_ticket_defaults_spec_sections_to_a_new_list():
    first = Ticket(
        id="TX-101",
        title="Example",
        story="As a user",
        module="pricing",
        priority="high",
        status="open",
        acceptance_criteria=[
            AcceptanceCriterion(id="AC-101-1", text="Accepts valid input")
        ],
    )
    second = Ticket(
        id="TX-102",
        title="Another",
        story="As an operator",
        module="pricing",
        priority="low",
        status="open",
        acceptance_criteria=[],
    )

    first.spec_sections.append("2.1")

    assert first.spec_sections == ["2.1"]
    assert second.spec_sections == []


def test_legacy_llm_report_mode_is_normalized_to_live():
    report = Report(mode="llm", ticket_id="TX-101", summary="Reviewed.")

    assert report.mode == "live"


def test_review_status_transition_rules_accept_and_reject_transitions():
    check_transition(ReviewStatus.REQUESTED, ReviewStatus.ANALYZING)

    with pytest.raises(InvalidTransition, match="requested -> completed is not allowed"):
        check_transition(ReviewStatus.REQUESTED, ReviewStatus.COMPLETED)
