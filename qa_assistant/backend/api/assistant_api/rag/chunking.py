"""Pure functions that cut the sources into chunks. No I/O, no index."""

import ast
import re
from collections.abc import Sequence

from backend.api.assistant_api.domain.models import Ticket
from backend.api.assistant_api.rag.models import Chunk, ChunkKind
from backend.api.assistant_api.workflow.spec import HEADING

ANY_HEADING = re.compile(r"^#{1,6}\s")
MAX_CHARS = 3000


def _split_long(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Split on blank lines so that no part is longer than the limit."""
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for paragraph in re.split(r"\n\s*\n", text):
        if current and len(current) + len(paragraph) + 2 > limit:
            parts.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        parts.append(current)
    return parts


def chunk_specification(
    markdown: str, *, source: str, revision: int, content_hash: str
) -> list[Chunk]:
    """One chunk per numbered section, holding only that section's own text.

    A section that only groups subsections has no text of its own and gives no
    chunk. Headings inside code fences are not headings.
    """
    lines = markdown.splitlines()
    starts: list[int] = []
    fenced = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and ANY_HEADING.match(line):
            starts.append(index)

    chunks = []
    for position, start in enumerate(starts):
        match = HEADING.match(lines[start])
        if match is None:
            continue
        end = starts[position + 1] if position + 1 < len(starts) else len(lines)
        body = "\n".join(lines[start + 1 : end]).strip()
        if not body:
            continue
        number, heading = match[2], match[3]
        for part, text in enumerate(_split_long("\n".join(lines[start:end]).strip())):
            suffix = f"~{part + 1}" if part else ""
            chunks.append(
                Chunk(
                    key=f"spec|{source}|{revision}|{number}{suffix}",
                    kind=ChunkKind.SPEC,
                    source=source,
                    version=str(revision),
                    revision=revision,
                    content_hash=content_hash,
                    heading=heading,
                    section=number,
                    line=start + 1,
                    end_line=end,
                    text=text,
                )
            )
    return chunks


def chunk_stories(
    tickets: Sequence[Ticket], *, source: str, content_hash: str
) -> list[Chunk]:
    """One chunk per ticket and one per criterion. Wording is kept verbatim."""
    version = content_hash[:12]
    chunks = []
    for ticket in tickets:
        common = {
            "source": source,
            "version": version,
            "content_hash": content_hash,
            "ticket_id": ticket.id,
            "module": ticket.module,
            "priority": ticket.priority,
            "spec_sections": list(ticket.spec_sections),
        }
        criteria = "\n".join(
            f"{item.id}: {item.text}" for item in ticket.acceptance_criteria
        )
        chunks.append(
            Chunk(
                key=f"story|{source}|{version}|{ticket.id}",
                kind=ChunkKind.STORY,
                heading=ticket.title,
                text=f"{ticket.id}: {ticket.title}\n{ticket.story}\n{criteria}",
                **common,
            )
        )
        for item in ticket.acceptance_criteria:
            chunks.append(
                Chunk(
                    key=f"criterion|{source}|{version}|{item.id}",
                    kind=ChunkKind.CRITERION,
                    heading=ticket.title,
                    criterion_id=item.id,
                    text=item.text,
                    **common,
                )
            )
    return chunks


def _decorator_name(node: ast.expr) -> str:
    target = node.func if isinstance(node, ast.Call) else node
    return ast.unparse(target)


def _is_fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        _decorator_name(item).split(".")[-1] == "fixture" for item in node.decorator_list
    )


def chunk_tests(
    code: str, *, path: str, content_hash: str, sha: str | None = None
) -> list[Chunk]:
    """One chunk per test, fixture and helper, including decorators.

    Decorators stay in the text so that parametrization is visible. A chunk is a
    candidate to inspect, never evidence of coverage on its own.
    """
    tree = ast.parse(code)
    lines = code.splitlines()
    version = content_hash[:12]
    chunks: list[Chunk] = []

    def add(node, kind: ChunkKind, symbol: str, fixtures: list[str]) -> None:
        start = min([node.lineno, *(item.lineno for item in node.decorator_list)])
        chunks.append(
            Chunk(
                key=f"{kind.value}|{path}|{version}|{symbol}",
                kind=kind,
                source=path,
                version=version,
                content_hash=content_hash,
                sha=sha,
                heading=path,
                symbol=symbol,
                line=start,
                end_line=node.end_lineno,
                text="\n".join(lines[start - 1 : node.end_lineno]),
                fixtures=fixtures,
            )
        )

    def function(node, prefix: str = "") -> None:
        arguments = [
            item.arg
            for item in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
            if item.arg not in ("self", "cls")
        ]
        symbol = f"{prefix}{node.name}"
        if _is_fixture(node):
            add(node, ChunkKind.FIXTURE, symbol, arguments)
        elif node.name.startswith("test_"):
            add(node, ChunkKind.TEST, symbol, arguments)
        else:
            add(node, ChunkKind.HELPER, symbol, arguments)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function(node)
        elif isinstance(node, ast.ClassDef):
            if node.name.startswith("Test"):
                for member in node.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        function(member, f"{node.name}.")
            else:
                add(node, ChunkKind.HELPER, node.name, [])
    return chunks
