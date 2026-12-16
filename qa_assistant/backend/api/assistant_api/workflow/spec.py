"""Split a markdown specification into numbered, citable sections."""

import re
from dataclasses import dataclass

HEADING = re.compile(r"^(#{2,6})\s+(\d+(?:\.\d+)*)\.?\s+(.+?)\s*$")


@dataclass(frozen=True)
class Section:
    number: str
    heading: str
    line: int
    text: str


def split_sections(markdown: str) -> dict[str, Section]:
    """Return sections by number. A section includes its subsections."""
    lines = markdown.splitlines()
    headings: list[tuple[int, int, str, str]] = []
    boundaries: list[tuple[int, int]] = []
    fenced = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or not line.startswith("#"):
            continue
        level = len(line) - len(line.lstrip("#"))
        boundaries.append((index, level))
        match = HEADING.match(line)
        if match:
            headings.append((index, level, match[2], match[3]))

    sections = {}
    for index, level, number, heading in headings:
        end = next(
            (i for i, other in boundaries if i > index and other <= level), len(lines)
        )
        sections[number] = Section(
            number=number,
            heading=heading,
            line=index + 1,
            text="\n".join(lines[index:end]).strip(),
        )
    return sections
