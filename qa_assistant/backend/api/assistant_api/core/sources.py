"""Guarded access to the files the assistant is allowed to read.
Reads are limited to an explicit allowlist. Held-out evaluation data is refused
even when it would fall inside an allowed folder.
"""

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

HELD_OUT_FOLDERS = frozenset({"evaluation", "evaluation_sets"})
HELD_OUT_FILES = frozenset({"reference_cases.csv"})
HELD_OUT_IDENTIFIER = re.compile(r"\bREF-\d{3}\b")


class SourceError(Exception):
    pass


class SourceNotAllowed(SourceError):
    pass


class SourceMissing(SourceError):
    pass


def is_held_out(path: str | Path) -> bool:
    parts = PurePosixPath(str(path).replace("\\", "/").lower()).parts
    return any(part in HELD_OUT_FOLDERS or part in HELD_OUT_FILES for part in parts)


class SourceReader:
    def __init__(self, allowed: Iterable[Path]):
        self._allowed = tuple(Path(path).resolve() for path in allowed)

    def _resolve(self, path: Path) -> Path:
        resolved = Path(path).resolve()
        for root in self._allowed:
            if resolved == root or root in resolved.parents:
                relative = (
                    resolved.name if resolved == root else resolved.relative_to(root)
                )
                if is_held_out(relative):
                    raise SourceNotAllowed(f"Held-out file refused: {resolved.name}")
                return resolved
        raise SourceNotAllowed(f"Path is outside the allowed sources: {resolved.name}")

    def read_text(self, path: Path) -> str:
        resolved = self._resolve(path)
        if not resolved.is_file():
            raise SourceMissing(f"Source file not found: {resolved.name}")
        return resolved.read_text(encoding="utf-8")

    def list_files(self, folder: Path, pattern: str) -> list[Path]:
        resolved = self._resolve(folder)
        if not resolved.is_dir():
            raise SourceMissing(f"Source folder not found: {resolved.name}")
        return sorted(path for path in resolved.rglob(pattern) if path.is_file())
