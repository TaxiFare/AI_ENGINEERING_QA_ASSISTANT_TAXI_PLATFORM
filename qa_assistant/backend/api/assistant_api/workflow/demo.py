"""Simulated demonstration: a clear, an ambiguous and an unknown ticket.
Run from the assistant folder: `make demo`. No service, network or model is used.
"""

import tempfile
from pathlib import Path

from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.domain.models import Review
from backend.api.assistant_api.workflow.factory import build_services

TICKETS = ("TX-101", "TX-109", "TX-999")


def render(review: Review) -> str:
    report = review.report
    lines = [
        f"=== {review.ticket_id} [{report.mode}] status: {review.status}",
        report.summary,
    ]
    for item in report.criteria:
        lines.append(f"  {item.criterion_id} ({item.status}) {item.text}")
        if item.question:
            lines.append(f"      question: {item.question}")
    for citation in report.citations:
        lines.append(
            f"  spec section {citation.section} (revision {citation.revision}): "
            f"{citation.heading}"
        )
    for file in report.scope.test_files:
        lines.append(f"  inspected {file.path}: {len(file.tests)} tests")
    lines += [f"  note: {note}" for note in report.notes]
    return "\n".join(lines)


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        settings = Settings.from_env().model_copy(
            update={"database_path": Path(folder) / "demo.sqlite3"}
        )
        services = build_services(settings)
        for ticket_id in TICKETS:
            review, _ = services.reviews.request_review(ticket_id, requested_by="demo")
            print(render(review), end="\n\n")


if __name__ == "__main__":
    main()
