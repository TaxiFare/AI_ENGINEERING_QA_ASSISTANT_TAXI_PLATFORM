import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.adapters.github.issues import GitHubIssue, GitHubIssueAdapter, GitHubIssueError
from backend.adapters.github.tickets import issue_to_ticket
from backend.api.assistant_api.rag.chunking import chunk_stories
from backend.api.assistant_api.rag.github_done import (
    CSV_SOURCE,
    GitHubDoneWorker,
    _complete_generation,
    _pending_generation,
    request_done_sync,
    sync_done_issues,
)
from backend.api.assistant_api.rag.index import MemoryIndex
from backend.api.assistant_api.rag.models import Chunk, ChunkKind
from backend.api.assistant_api.store.database import Database


@pytest.fixture
def issue():
    return GitHubIssue.model_validate({
        "id": "I_done",
        "number": 42,
        "title": "TX-101: Input validation",
        "body": (
            "### Story\nAs a client I want clear errors.\n"
            "### Acceptance criteria\n- [ ] AC-101-1: Invalid input returns 422.\n"
            "### Reference\n- [§5.1](https://example.test/spec)\n"
        ),
        "url": "https://example.test/issues/42",
        "state": "CLOSED",
        "repository": {"nameWithOwner": "example/repo"},
    })


@pytest.fixture
def database(tmp_path):
    return Database(tmp_path / "workflow.sqlite3")


def test_sync_migrates_ticket_data_without_touching_spec_or_tests(database, issue, monkeypatch):
    monkeypatch.setenv("GITHUB_REVIEW_COMMENT_ENABLED", "true")
    index = MemoryIndex()
    old = chunk_stories([issue_to_ticket(issue)], source=CSV_SOURCE, content_hash="a" * 64)
    test = Chunk(key="test", kind=ChunkKind.TEST, source="tests/test_api.py", version="1", content_hash="a", text="test")
    spec = Chunk(key="spec", kind=ChunkKind.SPEC, source="docs/FUNCTIONAL_SPEC.md", version="1", content_hash="b", text="spec")
    unrelated = Chunk(key="other", kind=ChunkKind.TEST, source=CSV_SOURCE, version="1", content_hash="c", text="test")
    index.upsert([*old, test, spec, unrelated])
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_done_project_issues.return_value = [issue]

    assert sync_done_issues(index, database, adapter, "field") == (1, 0)
    assert index.get(unrelated.id) == unrelated
    assert not any(
        chunk.source == CSV_SOURCE and chunk.kind in (ChunkKind.STORY, ChunkKind.CRITERION)
        for chunk in index._chunks.values()
    )
    assert index.get(test.id) == test and index.get(spec.id) == spec
    active = [chunk for chunk in index._chunks.values() if chunk.source == "github_issue/I_done" and chunk.current]
    assert {chunk.kind for chunk in active} == {ChunkKind.STORY, ChunkKind.CRITERION}
    adapter.create_comment.assert_not_called()
    assert sync_done_issues(index, database, adapter, "field") == (1, 0)
    assert len(index._chunks) == 5


def test_done_issue_changed_or_removed_is_reconciled(database, issue):
    index = MemoryIndex()
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_done_project_issues.return_value = [issue]
    sync_done_issues(index, database, adapter, "field")
    issue.body = issue.body.replace("returns 422", "returns an error")
    sync_done_issues(index, database, adapter, "field")
    chunks = [chunk for chunk in index._chunks.values() if chunk.source == "github_issue/I_done"]
    assert sum(chunk.current and not chunk.deleted for chunk in chunks) == 2
    assert sum(not chunk.current for chunk in chunks) == 2
    adapter.get_done_project_issues.return_value = []
    sync_done_issues(index, database, adapter, "field")
    assert all(chunk.deleted for chunk in index._chunks.values())


def test_incomplete_project_read_preserves_old_index(database, issue):
    index = MemoryIndex()
    old = chunk_stories([issue_to_ticket(issue)], source=CSV_SOURCE, content_hash="a" * 64)
    index.upsert(old)
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_done_project_issues.side_effect = GitHubIssueError("unavailable")
    with pytest.raises(GitHubIssueError):
        sync_done_issues(index, database, adapter, "field")
    assert all(index.get(chunk.id) == chunk for chunk in old)


@pytest.mark.parametrize("timeout", [False, True])
def test_invalid_done_issue_warned_once_and_not_indexed(database, issue, monkeypatch, timeout):
    monkeypatch.setenv("GITHUB_REVIEW_COMMENT_ENABLED", "true")
    issue.body = "### Story\nMissing the required sections."
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_done_project_issues.return_value = [issue]
    if timeout:
        adapter.create_comment.side_effect = GitHubIssueError("timeout")
    index = MemoryIndex()

    assert sync_done_issues(index, database, adapter, "field") == (0, 1)
    assert sync_done_issues(index, database, adapter, "field") == (0, 1)
    assert index.count() == 0
    adapter.create_comment.assert_called_once()
    assert "next synchronization" in adapter.create_comment.call_args.args[1]
    with database.transaction() as db:
        state = db.execute("SELECT state FROM github_done_format_warnings").fetchone()["state"]
    assert state == ("uncertain" if timeout else "posted")


def test_sync_requests_are_not_lost_during_processing(database):
    request_done_sync(database)
    started, completed = _pending_generation(database)
    assert (started, completed) == (1, 0)
    request_done_sync(database)
    _complete_generation(database, started)
    assert _pending_generation(database) == (2, 1)


def test_changed_issue_is_not_warned_from_stale_snapshot(database, issue, monkeypatch):
    monkeypatch.setenv("GITHUB_REVIEW_COMMENT_ENABLED", "true")
    issue.body = "Invalid"
    adapter = Mock(spec=GitHubIssueAdapter)
    adapter.get_done_project_issues.side_effect = [[issue], []]

    assert sync_done_issues(MemoryIndex(), database, adapter, "field") == (0, 1)

    adapter.create_comment.assert_not_called()
    assert _pending_generation(database) == (1, 0)


def test_worker_runs_initial_sync_and_processes_later_requests(database, tmp_path, monkeypatch):
    sync = Mock(return_value=(0, 0))
    monkeypatch.setattr("backend.api.assistant_api.rag.github_done.sync_from_env", sync)
    worker = GitHubDoneWorker(database, tmp_path / "workflow.sqlite3")
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and sync.call_count < 1:
            time.sleep(0.05)
        assert sync.call_count == 1
        request_done_sync(database)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and _pending_generation(database) != (1, 1):
            time.sleep(0.05)
        assert _pending_generation(database) == (1, 1)
        assert sync.call_count == 2
    finally:
        worker.stop()


def test_worker_reconciles_every_hour(database, tmp_path, monkeypatch):
    clock = [0.0]
    sync_times = []
    monkeypatch.setattr(
        "backend.api.assistant_api.rag.github_done.time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    monkeypatch.setattr(
        "backend.api.assistant_api.rag.github_done.sync_from_env", lambda _: sync_times.append(clock[0])
    )
    class StopAfterHour:
        def is_set(self):
            return clock[0] > 3600

        def wait(self, _):
            clock[0] = {0.0: 3599.0, 3599.0: 3600.0}.get(clock[0], 3601.0)

    worker = GitHubDoneWorker(database, tmp_path / "workflow.sqlite3")
    monkeypatch.setattr(worker, "_stop", StopAfterHour())
    worker._run()
    assert sync_times == [0.0, 3600.0]
