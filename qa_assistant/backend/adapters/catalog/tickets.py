"""Ticket source backed by the provided catalogue files (simulated tracker)."""

import csv
import io
import re
from pathlib import Path

from backend.api.assistant_api.core.sources import SourceError, SourceReader
from backend.api.assistant_api.domain.models import AcceptanceCriterion, Ticket

CRITERION = re.compile(r"^(AC-\d+-\d+):\s*(.+)$")
SECTION_REFERENCE = re.compile(r"§\s*(\d+(?:\.\d+)*)")


class CatalogueError(Exception):
    pass


class CatalogueTicketSource:
    def __init__(self, catalogue_path: Path, reader: SourceReader):
        self._tickets_file = catalogue_path / "tabular_data" / "tickets.csv"
        self._reader = reader

    def all(self) -> list[Ticket]:
        try:
            rows = csv.DictReader(
                io.StringIO(self._reader.read_text(self._tickets_file))
            )
            if not rows.fieldnames or "spec_sections" not in rows.fieldnames:
                raise CatalogueError("Missing column in the ticket catalogue: spec_sections")
            return [self._ticket(row) for row in rows]
        except SourceError as exc:
            raise CatalogueError(str(exc)) from exc
        except KeyError as exc:
            raise CatalogueError(
                f"Missing column in the ticket catalogue: {exc}"
            ) from exc

    def get(self, ticket_id: str) -> Ticket | None:
        return next((item for item in self.all() if item.id == ticket_id), None)

    @staticmethod
    def _ticket(row: dict[str, str]) -> Ticket:
        acceptance_criteria = []
        for part in row["acceptance_criteria"].split("|"):
            match = CRITERION.match(part.strip())
            if match is None:
                raise CatalogueError(f"Unreadable criterion in {row['ticket_id']}")
            acceptance_criteria.append(
                AcceptanceCriterion(id=match[1], text=match[2].strip())
            )
        references = row["spec_sections"]
        if references is None:
            raise CatalogueError(f"Missing spec sections value in {row['ticket_id']}")
        sections = []
        if references.strip():
            for part in references.split("|"):
                match = SECTION_REFERENCE.fullmatch(part.strip())
                if match is None:
                    raise CatalogueError(f"Unreadable spec section in {row['ticket_id']}")
                sections.append(match[1])
        return Ticket(
            id=row["ticket_id"],
            title=row["title"],
            story=row["story"],
            module=row["module"],
            priority=row["priority"],
            status=row["status"],
            acceptance_criteria=acceptance_criteria,
            spec_sections=sections,
        )
