"""List the existing tests of the system under test without running them."""

import ast
import hashlib
from pathlib import Path

from backend.api.assistant_api.core.sources import SourceReader
from backend.api.assistant_api.domain.models import ExistingTestFile, ExistingTest


def collect_tests(
    reader: SourceReader, sut_path: Path
) -> tuple[list[ExistingTestFile], list[str]]:
    """Return the test files found and notes about files that could not be read."""
    files: list[ExistingTestFile] = []
    notes: list[str] = []
    root = sut_path.resolve()
    for path in reader.list_files(sut_path / "tests", "test_*.py"):
        text = reader.read_text(path)
        relative = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(text)
        except SyntaxError:
            notes.append(f"{relative} could not be parsed and was not inspected.")
            continue
        tests = sorted(
            (
                ExistingTest(name=node.name, line=node.lineno)
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test_")
            ),
            key=lambda test: test.line,
        )
        files.append(
            ExistingTestFile(
                path=relative,
                content_hash=hashlib.sha256(text.encode()).hexdigest(),
                tests=tests,
            )
        )
    return files, notes
