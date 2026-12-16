"""Hold-out guardrail and checks against the real catalogue files."""

import csv
import re

import pytest

from backend.adapters.catalog.tickets import CatalogueError, CatalogueTicketSource
from backend.api.assistant_api.core.config import ASSISTANT_ROOT, Settings
from backend.api.assistant_api.core.sources import SourceNotAllowed, SourceReader
from backend.api.assistant_api.workflow.ambiguity import clarification_question
from backend.api.assistant_api.workflow.factory import build_services

HELD_OUT = ASSISTANT_ROOT / "docs" / "data" / "evaluation_sets" / "reference_cases.csv"
SPEC = ASSISTANT_ROOT.parent / "docs" / "FUNCTIONAL_SPEC.md"
needs_repository = pytest.mark.skipif(
    not SPEC.is_file(), reason="needs the full repository checkout"
)


def test_reader_refuses_everything_outside_the_allowlist(tmp_path):
    allowed = tmp_path / "allowed"
    (allowed / "evaluation_sets").mkdir(parents=True)
    (allowed / "evaluation_sets" / "cases.csv").write_text("x")
    (tmp_path / "secret.txt").write_text("x")
    (allowed / "link.txt").symlink_to(tmp_path / "secret.txt")
    reader = SourceReader([allowed])

    for path in (
        tmp_path / "secret.txt",
        allowed / ".." / "secret.txt",
        allowed / "link.txt",
        allowed / "evaluation_sets" / "cases.csv",
    ):
        with pytest.raises(SourceNotAllowed):
            reader.read_text(path)


@needs_repository
def test_workflow_cannot_read_held_out_data(tmp_path):
    settings = Settings.from_env().model_copy(
        update={"database_path": tmp_path / "db.sqlite3"}
    )
    services = build_services(settings)

    with pytest.raises(SourceNotAllowed):
        services.tickets._reader.read_text(HELD_OUT)
    for ticket in services.tickets.all():
        review, _ = services.reviews.request_review(ticket.id, "alice")
        assert "REF-0" not in review.model_dump_json()


@needs_repository
def test_catalogue_is_read_completely(tmp_path):
    settings = Settings.from_env().model_copy(
        update={"database_path": tmp_path / "db.sqlite3"}
    )
    tickets = {item.id: item for item in build_services(settings).tickets.all()}

    assert sorted(tickets) == [f"TX-{number}" for number in range(101, 112)]
    assert tickets["TX-101"].spec_sections == ["5.1", "5.2"]
    assert len(tickets["TX-101"].acceptance_criteria) == 5
    flagged = [
        criterion.id
        for ticket in tickets.values()
        for criterion in ticket.acceptance_criteria
        if clarification_question(criterion.text)
    ]
    assert sorted(flagged) == ["AC-109-1", "AC-110-1", "AC-111-1"]


def test_ticket_csv_spec_sections_match_user_stories():
    catalogue = ASSISTANT_ROOT / "docs" / "data"
    with (catalogue / "tabular_data" / "tickets.csv").open(
        encoding="utf-8", newline=""
    ) as file:
        rows = list(csv.DictReader(file))
    text = (catalogue / "source_documents" / "user_stories.md").read_text(
        encoding="utf-8"
    )
    sections = {
        ticket_id: re.findall(r"§\s*(\d+(?:\.\d+)*)", heading)
        for ticket_id, heading in re.findall(
            r"(?m)^## (TX-\d+):([^\n]*)$", text
        )
    }

    assert {row["ticket_id"] for row in rows} == sections.keys()
    for row in rows:
        references = [
            section.strip() for section in row["spec_sections"].split("|")
            if section.strip()
        ]
        assert all(re.fullmatch(r"§\d+(?:\.\d+)*", ref) for ref in references)
        assert [ref[1:] for ref in references] == sections[row["ticket_id"]]


@pytest.mark.parametrize(
    "field",
    ["5.1", "§5.1 | invalid", "§5.1 |", "§5.1, §5.2"],
)
def test_ticket_catalogue_rejects_malformed_section_references(tmp_path, field):
    path = tmp_path / "tabular_data" / "tickets.csv"
    path.parent.mkdir()
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            ["ticket_id", "title", "story", "acceptance_criteria", "module", "priority", "status", "spec_sections"]
        )
        writer.writerow(["TX-1", "Title", "Story", "AC-1-1: Test", "api", "high", "open", field])
    source = CatalogueTicketSource(tmp_path, SourceReader([tmp_path]))

    with pytest.raises(CatalogueError, match="Unreadable spec section in TX-1"):
        source.all()


def test_ticket_catalogue_requires_spec_sections_column(tmp_path):
    path = tmp_path / "tabular_data" / "tickets.csv"
    path.parent.mkdir()
    path.write_text("ticket_id,title\n", encoding="utf-8")
    source = CatalogueTicketSource(tmp_path, SourceReader([tmp_path]))

    with pytest.raises(CatalogueError, match="Missing column.*spec_sections"):
        source.all()
