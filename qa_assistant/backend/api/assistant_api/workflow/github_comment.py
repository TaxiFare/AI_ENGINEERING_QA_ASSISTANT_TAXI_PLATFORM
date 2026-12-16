"""Render a stored ticket assessment as a GitHub issue comment."""

from backend.api.assistant_api.domain.models import Review, ReviewStatus


def render_format_comment(reason: str, delivery_id: str) -> str:
    return _render_format_comment(
        reason,
        f"qa-assistant-format:{delivery_id}",
        "After fixing the ticket, move it from Draft to Backlog again to request a review.",
    )


def render_done_format_comment(reason: str, content_hash: str) -> str:
    return _render_format_comment(
        reason,
        f"qa-assistant-done-format:{content_hash}",
        "After fixing the ticket, it can be indexed during the next synchronization.",
    )


def _render_format_comment(reason: str, marker: str, instruction: str) -> str:
    return "\n".join([
        "## QA Assistant: ticket format required",
        "",
        f"**Issue:** {reason}.",
        "No model review was run. Please update the ticket using this format:",
        "",
        "**Issue title:** `TX-123: Short description`",
        "",
        "```markdown",
        "### Story",
        "",
        "Describe the user story.",
        "",
        "### Acceptance criteria",
        "",
        "- [ ] AC-123-1: Describe an acceptance criterion.",
        "",
        "### Reference",
        "",
        "- [§5.1 Specification section](https://example.com/functional-spec)",
        "```",
        "",
        "Story must not be empty; at least one acceptance criterion, a § section number, "
        "and an HTTP(S) specification URL are required. Replace the example URL with your specification. "
        + instruction,
        "",
        f"<!-- {marker} -->",
    ])


def render_review_comment(review: Review) -> str:
    report = review.report
    if review.status == ReviewStatus.BLOCKED or report is None or report.ticket_assessment is None:
        raise ValueError("A completed model assessment is required for a GitHub comment")

    assessment = report.ticket_assessment
    lines = [
        "## QA Assistant review",
        "",
        f"**Ticket:** {review.ticket_id}",
        f"**Status:** {review.status.value}",
        "",
        "### Summary",
        report.summary,
        "",
        assessment.summary,
        "",
        "### Findings",
    ]
    if not assessment.findings:
        lines.append("No findings were reported.")
    for index, finding in enumerate(assessment.findings, start=1):
        target = f" — {finding.criterion_id}" if finding.criterion_id else ""
        lines.extend([
            "",
            f"#### {index}. {finding.category}{target}",
            finding.explanation,
            "",
            f"**Question:** {finding.question}",
        ])
        references = []
        for evidence in finding.spec_evidence:
            reference = evidence.source
            if evidence.section:
                reference += f" §{evidence.section}"
            if evidence.line is not None:
                reference += f" (line {evidence.line})"
            if reference not in references:
                references.append(reference)
        if references:
            lines.append(f"**References:** {', '.join(references)}")
    questions = [criterion for criterion in report.criteria if criterion.question]
    if questions:
        lines.extend(["", "### Rule-based clarification questions"])
        for criterion in questions:
            lines.append(f"- **{criterion.criterion_id}:** {criterion.question}")
    if report.notes:
        lines.extend(["", "### Review notes"])
        lines.extend(f"- {note}" for note in report.notes)
    if report.related_done_tickets:
        lines.extend(["", "### Related completed tickets"])
        for ticket in report.related_done_tickets:
            lines.append(f"- [{ticket.ticket_id}]({ticket.issue_url})")
    lines.extend([
        "",
        "> AI-generated review; human verification is required. "
        "No findings does not prove the ticket is complete or correct.",
        "",
        f"<!-- qa-assistant-review:{review.id} -->",
    ])
    return "\n".join(lines)
