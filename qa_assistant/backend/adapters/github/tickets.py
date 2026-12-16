"""Convert the project's GitHub issue template to a review ticket."""

import re
from urllib.parse import urlsplit

from backend.adapters.github.issues import GitHubIssue
from backend.api.assistant_api.domain.models import AcceptanceCriterion, Ticket

TICKET_TITLE = re.compile(r"^(TX-\d{1,6}):\s*(\S.*)$")
HEADING = re.compile(r"^###\s+(.+?)\s*$")
CRITERION = re.compile(r"^\s*[-*]\s+\[[ xX]\]\s+(AC-\d+-\d+):\s*(\S.*)$")
SECTION = re.compile(r"§\s*(\d+(?:\.\d+)*)")
URL = re.compile(r"https?://[^\s<>()\[\]]+", re.IGNORECASE)
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.IGNORECASE)


class GitHubTicketFormatError(ValueError):
    pass


def has_reference_url(text: str) -> bool:
    for match in URL.finditer(text):
        try:
            parsed = urlsplit(match.group().rstrip(".,;"))
            host = parsed.hostname
            port = parsed.port
            labels = host.encode("idna").decode("ascii").split(".") if host else []
        except (UnicodeError, ValueError):
            continue
        if (
            parsed.username is None
            and parsed.password is None
            and (port is None or 1 <= port <= 65535)
            and len(labels) >= 2
            and all(HOST_LABEL.fullmatch(label) for label in labels)
        ):
            return True
    return False


def issue_to_ticket(issue: GitHubIssue) -> Ticket:
    title_match = TICKET_TITLE.fullmatch(issue.title.strip())
    if title_match is None:
        raise GitHubTicketFormatError("GitHub issue title must start with a TX ticket ID")
    ticket_id, title = title_match.groups()
    lines = issue.body.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and lines[0].startswith("## "):
        body_title = TICKET_TITLE.fullmatch(lines[0][3:].strip())
        if body_title is None or body_title.group(1) != ticket_id:
            raise GitHubTicketFormatError("GitHub issue body heading does not match its ticket ID")
        lines = lines[1:]

    story: list[str] = []
    criteria: list[AcceptanceCriterion] = []
    sections: list[str] = []
    references: list[str] = []
    extra_references: list[str] = []
    additional_context: list[str] = []
    part = ""
    seen_headings: set[str] = set()
    for line in lines:
        heading = HEADING.fullmatch(line)
        if heading:
            name = heading.group(1).strip().lower()
            if name not in {"story", "acceptance criteria", "reference"}:
                part = "additional"
                additional_context.append(line)
                continue
            if name in seen_headings:
                raise GitHubTicketFormatError("GitHub issue contains a duplicate section")
            seen_headings.add(name)
            part = name
        elif part == "acceptance criteria":
            if not line.strip():
                continue
            match = CRITERION.fullmatch(line)
            if match is None:
                raise GitHubTicketFormatError("GitHub issue contains an invalid acceptance criterion")
            if any(item.id == match.group(1) for item in criteria):
                raise GitHubTicketFormatError("GitHub issue contains a duplicate acceptance criterion")
            criteria.append(AcceptanceCriterion(id=match.group(1), text=match.group(2)))
        elif part == "reference":
            if line.strip():
                references.append(line)
            found = SECTION.findall(line)
            sections.extend(found)
            if line.strip() and not found:
                extra_references.append(line)
        elif part == "story":
            story.append(line)
        else:
            additional_context.append(line)

    missing = {"story", "acceptance criteria", "reference"} - seen_headings
    if missing:
        raise GitHubTicketFormatError(f"GitHub issue is missing required sections: {', '.join(sorted(missing))}")
    if not "\n".join(story).strip():
        raise GitHubTicketFormatError("GitHub issue story must not be empty")
    if not criteria:
        raise GitHubTicketFormatError("GitHub issue must have at least one acceptance criterion")
    if not references:
        raise GitHubTicketFormatError("GitHub issue reference must not be empty")
    if not sections or not has_reference_url("\n".join(references)):
        raise GitHubTicketFormatError(
            "GitHub issue reference must contain at least one § section number and an HTTP(S) URL"
        )

    return Ticket(
        id=ticket_id,
        title=title,
        story="\n".join(story + additional_context + extra_references).strip(),
        module="",
        priority="",
        status="Backlog",
        acceptance_criteria=criteria,
        spec_sections=list(dict.fromkeys(sections)),
    )
