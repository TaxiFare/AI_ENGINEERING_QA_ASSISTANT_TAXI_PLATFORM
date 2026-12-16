"""Synchronize completed GitHub Project issues into the ticket index."""

import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

import jwt
import requests
from meilisearch.errors import MeilisearchError

from backend.adapters.github.issues import GitHubIssue, GitHubIssueAdapter, GitHubIssueError
from backend.adapters.github.tickets import GitHubTicketFormatError, issue_to_ticket
from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.rag.chunking import chunk_stories
from backend.api.assistant_api.rag.index import IndexingError, SearchIndex
from backend.api.assistant_api.rag.models import ChunkKind
from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.store.documents import HeldOutDocument, content_hash, refuse_held_out, utc_now
from backend.api.assistant_api.workflow.github_comment import render_done_format_comment

logger = logging.getLogger("qa_assistant.github_ingest")
GITHUB_SOURCE = "github_issue/"
CSV_SOURCE = "tabular_data/tickets.csv"
LEGACY_SOURCE = "source_documents/user_stories.md"


def request_done_sync(database: Database) -> None:
    with database.transaction(write=True) as db:
        db.execute(
            "INSERT INTO github_done_sync (id, requested, completed) VALUES (1, 1, 0) "
            "ON CONFLICT(id) DO UPDATE SET requested = requested + 1"
        )


def _pending_generation(database: Database) -> tuple[int, int]:
    with database.transaction() as db:
        row = db.execute("SELECT requested, completed FROM github_done_sync WHERE id = 1").fetchone()
    return (row["requested"], row["completed"]) if row else (0, 0)


def _complete_generation(database: Database, generation: int) -> None:
    with database.transaction(write=True) as db:
        db.execute(
            "UPDATE github_done_sync SET completed = MAX(completed, ?) WHERE id = 1",
            (generation,),
        )


def _warn_invalid(
    database: Database, adapter: GitHubIssueAdapter, issue: GitHubIssue, reason: str
) -> None:
    if os.getenv("GITHUB_REVIEW_COMMENT_ENABLED", "").strip().lower() not in {"1", "true", "yes", "on"}:
        logger.warning("GitHub Done issue format warning not sent because comments are disabled issue_id=%s", issue.node_id)
        return
    digest = content_hash(json.dumps([issue.title, issue.body], ensure_ascii=True))
    with database.transaction(write=True) as db:
        inserted = db.execute(
            "INSERT INTO github_done_format_warnings (issue_id, content_hash, state, updated_at) "
            "VALUES (?, ?, 'posting', ?) ON CONFLICT(issue_id, content_hash) DO NOTHING",
            (issue.node_id, digest, utc_now()),
        ).rowcount
    if not inserted:
        return
    try:
        adapter.create_comment(issue, render_done_format_comment(reason, digest))
    except (GitHubIssueError, ValueError, jwt.PyJWTError, OSError, requests.RequestException) as exc:
        with database.transaction(write=True) as db:
            db.execute(
                "UPDATE github_done_format_warnings SET state = 'uncertain', updated_at = ? "
                "WHERE issue_id = ? AND content_hash = ? AND state = 'posting'",
                (utc_now(), issue.node_id, digest),
            )
        logger.error(
            "GitHub Done format comment uncertain issue_id=%s error_type=%s; inspect the issue before retrying",
            issue.node_id, type(exc).__name__,
        )
        return
    with database.transaction(write=True) as db:
        db.execute(
            "UPDATE github_done_format_warnings SET state = 'posted', updated_at = ? "
            "WHERE issue_id = ? AND content_hash = ? AND state = 'posting'",
            (utc_now(), issue.node_id, digest),
        )
    logger.info("GitHub Done format comment posted issue_id=%s", issue.node_id)


def sync_done_issues(
    index: SearchIndex, database: Database, adapter: GitHubIssueAdapter, field_id: str
) -> tuple[int, int]:
    issues = adapter.get_done_project_issues(field_id)
    if len({issue.node_id for issue in issues}) != len(issues):
        raise GitHubIssueError("GitHub project contains duplicate issue items")
    valid = []
    invalid = []
    for issue in issues:
        digest = content_hash(issue.model_dump_json())
        try:
            ticket = issue_to_ticket(issue)
        except GitHubTicketFormatError as exc:
            invalid.append((issue, digest, str(exc)))
            continue
        source = GITHUB_SOURCE + issue.node_id
        chunks = [
            chunk.model_copy(update={"issue_url": issue.url})
            for chunk in chunk_stories([ticket], source=source, content_hash=digest)
        ]
        for chunk in chunks:
            refuse_held_out(chunk.source, chunk.text)
        valid.append((source, digest, chunks))

    index.prepare()
    for source, digest, chunks in valid:
        index.upsert(chunks)
        index.retire(source, digest[:12])
    active_sources = {source for source, _, _ in valid}
    for source in index.sources((ChunkKind.STORY, ChunkKind.CRITERION)):
        if source.startswith(GITHUB_SOURCE) and source not in active_sources:
            index.mark_deleted(source)
    index.delete_ticket_source(CSV_SOURCE)
    index.delete_ticket_source(LEGACY_SOURCE)

    current_done = {
        issue.node_id: issue for issue in adapter.get_done_project_issues(field_id)
    } if invalid else {}
    for issue, digest, reason in invalid:
        current = current_done.get(issue.node_id)
        if current is None or content_hash(current.model_dump_json()) != digest:
            request_done_sync(database)
            logger.info("GitHub Done issue changed before its format warning issue_id=%s", issue.node_id)
            continue
        logger.warning("GitHub Done issue format invalid issue_id=%s reason=%s", issue.node_id, reason)
        _warn_invalid(database, adapter, issue, reason)
    logger.info("GitHub Done synchronization completed valid=%s invalid=%s", len(valid), len(invalid))
    return len(valid), len(invalid)


def sync_from_env(database: Database) -> tuple[int, int]:
    import fcntl

    from backend.api.assistant_api.core.clients import create_meili_client
    from backend.api.assistant_api.rag.index import MeilisearchIndex

    field_id = os.getenv("GITHUB_PROJECT_STATUS_FIELD_ID", "").strip()
    if not field_id:
        raise ValueError("GITHUB_PROJECT_STATUS_FIELD_ID is required for Done issue synchronization")
    settings = Settings.from_env()
    index = MeilisearchIndex(create_meili_client(), settings.meili_index)
    lock_path = settings.database_path.with_name(settings.database_path.name + ".github-done-sync.lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        adapter = GitHubIssueAdapter.from_env()
        try:
            return sync_done_issues(index, database, adapter, field_id)
        finally:
            adapter.close()


class GitHubDoneWorker:
    def __init__(self, database: Database, database_path: Path):
        self._database = database
        self._lock_path = database_path.with_name(database_path.name + ".github-done.lock")
        self._sync_lock_path = database_path.with_name(database_path.name + ".github-done-sync.lock")
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="github-done-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        if self._thread.is_alive():
            logger.warning("GitHub Done worker is still processing during shutdown")

    def _run(self) -> None:
        import fcntl

        with self._lock_path.open("a") as lock:
            while not self._stop.is_set():
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self._stop.wait(2)
            else:
                return
            logger.info("GitHub Done worker started")
            needs_recovery = True
            next_sync = 0.0
            while not self._stop.is_set():
                try:
                    if needs_recovery:
                        with self._sync_lock_path.open("a") as sync_lock:
                            fcntl.flock(sync_lock, fcntl.LOCK_EX)
                            with self._database.transaction(write=True) as db:
                                uncertain = db.execute(
                                    "UPDATE github_done_format_warnings SET state = 'uncertain', updated_at = ? "
                                    "WHERE state = 'posting'",
                                    (utc_now(),),
                                ).rowcount
                        if uncertain:
                            logger.warning(
                                "GitHub Done format comment delivery uncertain count=%s; inspect issues before retrying",
                                uncertain,
                            )
                        needs_recovery = False
                    requested, completed = _pending_generation(self._database)
                    if requested > completed or time.monotonic() >= next_sync:
                        sync_from_env(self._database)
                        _complete_generation(self._database, requested)
                        next_sync = time.monotonic() + 3600
                    self._stop.wait(2)
                except (GitHubIssueError, HeldOutDocument, IndexingError, ValueError, jwt.PyJWTError, OSError,
                        requests.RequestException, MeilisearchError, sqlite3.Error) as exc:
                    logger.error("GitHub Done synchronization failed error_type=%s", type(exc).__name__)
                    self._stop.wait(60)
