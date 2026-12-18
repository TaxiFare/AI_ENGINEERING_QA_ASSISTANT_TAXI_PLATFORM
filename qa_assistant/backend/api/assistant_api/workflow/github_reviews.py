"""Persist and process GitHub-triggered review requests."""

import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

import jwt
import requests
from meilisearch.errors import MeilisearchError

from backend.adapters.github.issues import GitHubIssue, GitHubIssueAdapter, GitHubIssueError, fetch_issue
from backend.adapters.github.tickets import GitHubTicketFormatError, issue_to_ticket
from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.domain.models import ReviewStatus, Ticket
from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.store.documents import utc_now
from backend.api.assistant_api.workflow.factory import Services
from backend.api.assistant_api.workflow.github_comment import render_format_comment, render_review_comment

logger = logging.getLogger("qa_assistant.github_webhook")
TICKET_FORMAT_VERSION = 2


@dataclass(frozen=True)
class GitHubReviewJob:
    delivery_id: str
    item_id: str
    issue_id: str
    ticket: str | None
    issue_number: int | None
    format_version: int | None


@dataclass(frozen=True)
class GitHubCommentJob:
    review_id: str | None
    issue_id: str
    delivery_id: str | None = None
    issue_number: int | None = None


@dataclass(frozen=True)
class GitHubUpdateJob:
    delivery_id: str
    item_id: str
    issue_id: str
    issue_number: int
    label: Literal["Needs Answers", "AI Approved", "Review Error"]


class GitHubDeliveryConflict(ValueError):
    pass


class GitHubReviewConfigurationError(ValueError):
    pass


class GitHubReviewQueue:
    def __init__(self, database: Database, database_path: Path):
        self._database = database
        self.lock_path = database_path.with_name(database_path.name + ".github-review.lock")

    def enqueue(self, delivery_id: str, item_id: str, issue_id: str) -> str:
        delivery_id = str(UUID(delivery_id))
        now = utc_now()
        with self._database.transaction(write=True) as db:
            row = db.execute(
                "SELECT item_id, issue_id, state FROM github_review_jobs WHERE delivery_id = ?",
                (delivery_id,),
            ).fetchone()
            if row is not None:
                if (row["item_id"], row["issue_id"]) != (item_id, issue_id):
                    raise GitHubDeliveryConflict("GitHub delivery ID conflicts with an existing job")
                if row["state"] == "failed":
                    db.execute(
                        "UPDATE github_review_jobs SET state = 'pending', error_type = NULL, updated_at = ? "
                        "WHERE delivery_id = ?",
                        (now, delivery_id),
                    )
                    return "requeued"
                return row["state"]
            db.execute(
                "INSERT INTO github_review_jobs "
                "(delivery_id, item_id, issue_id, state, created_at, updated_at) "
                "VALUES (?, ?, ?, 'pending', ?, ?)",
                (delivery_id, item_id, issue_id, now, now),
            )
            return "queued"

    def recover(self) -> None:
        with self._database.transaction(write=True) as db:
            db.execute(
                "UPDATE github_review_jobs SET state = 'pending', updated_at = ? "
                "WHERE state = 'processing'",
                (utc_now(),),
            )
            db.execute(
                "UPDATE github_review_updates SET state = 'pending', updated_at = ? WHERE state = 'processing'",
                (utc_now(),),
            )
            db.execute(
                "UPDATE github_review_comments SET state = 'pending', updated_at = ? WHERE state = 'preparing'",
                (utc_now(),),
            )
            uncertain = db.execute(
                "UPDATE github_review_comments SET state = 'uncertain', updated_at = ? WHERE state = 'posting'",
                (utc_now(),),
            ).rowcount
            db.execute(
                "UPDATE github_format_comments SET state = 'pending', updated_at = ? WHERE state = 'preparing'",
                (utc_now(),),
            )
            uncertain += db.execute(
                "UPDATE github_format_comments SET state = 'uncertain', updated_at = ? WHERE state = 'posting'",
                (utc_now(),),
            ).rowcount
        if uncertain:
            logger.warning("GitHub comment delivery uncertain count=%s; inspect the issue before retrying", uncertain)

    def claim(self) -> GitHubReviewJob | None:
        with self._database.transaction(write=True) as db:
            row = db.execute(
                "SELECT j.delivery_id, j.item_id, j.issue_id, j.ticket, j.issue_number, v.version AS format_version "
                "FROM github_review_jobs j LEFT JOIN github_review_ticket_validations v ON v.delivery_id = j.delivery_id "
                "WHERE j.state = 'pending' ORDER BY j.rowid LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE github_review_jobs SET state = 'processing', updated_at = ? WHERE delivery_id = ?",
                (utc_now(), row["delivery_id"]),
            )
            return GitHubReviewJob(**dict(row))

    def save_ticket(self, delivery_id: str, ticket: Ticket, issue_number: int) -> None:
        with self._database.transaction(write=True) as db:
            changed = db.execute(
                "UPDATE github_review_jobs SET ticket = ?, issue_number = ?, updated_at = ? "
                "WHERE delivery_id = ? AND state = 'processing'",
                (ticket.model_dump_json(), issue_number, utc_now(), delivery_id),
            ).rowcount
            if changed != 1:
                raise ValueError("GitHub review job is no longer processing")
            db.execute(
                "INSERT INTO github_review_ticket_validations (delivery_id, version) VALUES (?, ?) "
                "ON CONFLICT(delivery_id) DO UPDATE SET version = excluded.version",
                (delivery_id, TICKET_FORMAT_VERSION),
            )

    def fail_format(self, delivery_id: str, issue_number: int, reason: str) -> None:
        now = utc_now()
        with self._database.transaction(write=True) as db:
            changed = db.execute(
                "UPDATE github_review_jobs SET state = 'failed', error_type = ?, updated_at = ? "
                "WHERE delivery_id = ? AND state = 'processing'",
                ("GitHubTicketFormatError", now, delivery_id),
            ).rowcount
            if changed != 1:
                raise ValueError("GitHub review job is no longer processing")
            db.execute(
                "INSERT INTO github_format_comments "
                "(delivery_id, issue_number, reason, state, created_at, updated_at) VALUES (?, ?, ?, 'pending', ?, ?) "
                "ON CONFLICT(delivery_id) DO UPDATE SET issue_number = excluded.issue_number, reason = excluded.reason, "
                "state = 'pending', error_type = NULL, updated_at = excluded.updated_at "
                "WHERE github_format_comments.state IN ('failed', 'skipped')",
                (delivery_id, issue_number, reason, now, now),
            )

    def review_started(self, delivery_id: str) -> bool:
        with self._database.transaction() as db:
            return db.execute(
                "SELECT 1 FROM reviews WHERE requested_by = ? AND idempotency_key = ?",
                ("github-webhook", delivery_id),
            ).fetchone() is not None

    def finish(
        self,
        delivery_id: str,
        *,
        review_id: str | None = None,
        error_type: str | None = None,
        create_comment: bool = False,
        update_label: Literal["AI Approved", "Review Error"] | None = None,
    ) -> None:
        if create_comment and (review_id is None or error_type is not None):
            raise ValueError("A successful review is required to queue a comment")
        state = "failed" if error_type is not None else "completed"
        with self._database.transaction(write=True) as db:
            changed = db.execute(
                "UPDATE github_review_jobs SET state = ?, review_id = ?, error_type = ?, updated_at = ? "
                "WHERE delivery_id = ? AND state = 'processing'",
                (state, review_id, error_type, utc_now(), delivery_id),
            ).rowcount
            if changed != 1:
                raise ValueError("GitHub review job is no longer processing")
            if create_comment:
                now = utc_now()
                db.execute(
                    "INSERT INTO github_review_comments "
                    "(review_id, delivery_id, state, created_at, updated_at) VALUES (?, ?, 'pending', ?, ?) "
                    "ON CONFLICT(review_id) DO NOTHING",
                    (review_id, delivery_id, now, now),
                )
            if update_label is not None:
                db.execute(
                    "INSERT INTO github_review_updates (delivery_id, label, state, updated_at) "
                    "VALUES (?, ?, 'pending', ?) ON CONFLICT(delivery_id) DO UPDATE SET "
                    "label = excluded.label, state = 'pending', error_type = NULL, updated_at = excluded.updated_at",
                    (delivery_id, update_label, utc_now()),
                )

    def claim_update(self) -> GitHubUpdateJob | None:
        with self._database.transaction(write=True) as db:
            db.execute(
                "UPDATE github_review_updates SET state = 'skipped', updated_at = ? "
                "WHERE state = 'pending' AND EXISTS ("
                "SELECT 1 FROM github_review_jobs old JOIN github_review_jobs newer ON newer.issue_id = old.issue_id "
                "WHERE old.delivery_id = github_review_updates.delivery_id AND newer.rowid > old.rowid)",
                (utc_now(),),
            )
            row = db.execute(
                "SELECT u.delivery_id, j.item_id, j.issue_id, j.issue_number, u.label "
                "FROM github_review_updates u JOIN github_review_jobs j ON j.delivery_id = u.delivery_id "
                "WHERE u.state = 'pending' AND j.state IN ('completed', 'failed') ORDER BY j.rowid LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE github_review_updates SET state = 'processing', updated_at = ? WHERE delivery_id = ?",
                (utc_now(), row["delivery_id"]),
            )
            return GitHubUpdateJob(**dict(row))

    def finish_update(self, delivery_id: str, error_type: str | None = None) -> None:
        with self._database.transaction(write=True) as db:
            changed = db.execute(
                "UPDATE github_review_updates SET state = ?, error_type = ?, updated_at = ? "
                "WHERE delivery_id = ? AND state = 'processing'",
                ("failed" if error_type else "applied", error_type, utc_now(), delivery_id),
            ).rowcount
            if changed != 1:
                raise ValueError("GitHub review update is no longer processing")

    def retry_update(self, delivery_id: str) -> str:
        delivery_id = str(UUID(delivery_id))
        with self._database.transaction(write=True) as db:
            row = db.execute(
                "SELECT state FROM github_review_updates WHERE delivery_id = ?", (delivery_id,)
            ).fetchone()
            if row is None:
                raise ValueError("GitHub review update was not found")
            if row["state"] == "failed":
                db.execute(
                    "UPDATE github_review_updates SET state = 'pending', error_type = NULL, updated_at = ? "
                    "WHERE delivery_id = ?", (utc_now(), delivery_id),
                )
                return "requeued"
            return row["state"]

    def enqueue_comment(self, delivery_id: str) -> str:
        delivery_id = str(UUID(delivery_id))
        with self._database.transaction(write=True) as db:
            row = db.execute(
                "SELECT j.review_id, j.state, r.status FROM github_review_jobs j "
                "LEFT JOIN reviews r ON r.id = j.review_id WHERE j.delivery_id = ?",
                (delivery_id,),
            ).fetchone()
            if row is None or row["state"] != "completed" or row["review_id"] is None:
                raise ValueError("A completed GitHub review job is required")
            if row["status"] is None or row["status"] == ReviewStatus.BLOCKED:
                raise ValueError("A non-blocked review is required")
            existing = db.execute(
                "SELECT state FROM github_review_comments WHERE review_id = ?", (row["review_id"],)
            ).fetchone()
            now = utc_now()
            if existing is not None:
                if existing["state"] == "failed":
                    db.execute(
                        "UPDATE github_review_comments SET state = 'pending', error_type = NULL, updated_at = ? "
                        "WHERE review_id = ?",
                        (now, row["review_id"]),
                    )
                    return "requeued"
                return existing["state"]
            db.execute(
                "INSERT INTO github_review_comments "
                "(review_id, delivery_id, state, created_at, updated_at) VALUES (?, ?, 'pending', ?, ?)",
                (row["review_id"], delivery_id, now, now),
            )
            return "queued"

    def claim_comment(self) -> GitHubCommentJob | None:
        with self._database.transaction(write=True) as db:
            row = db.execute(
                "SELECT c.review_id, j.issue_id FROM github_review_comments c "
                "JOIN github_review_jobs j ON j.delivery_id = c.delivery_id "
                "WHERE c.state = 'pending' ORDER BY c.rowid LIMIT 1"
            ).fetchone()
            if row is not None:
                db.execute(
                    "UPDATE github_review_comments SET state = 'preparing', updated_at = ? WHERE review_id = ?",
                    (utc_now(), row["review_id"]),
                )
                return GitHubCommentJob(**dict(row))
            row = db.execute(
                "SELECT c.delivery_id, c.issue_number, j.issue_id FROM github_format_comments c "
                "JOIN github_review_jobs j ON j.delivery_id = c.delivery_id "
                "WHERE c.state = 'pending' ORDER BY c.rowid LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE github_format_comments SET state = 'preparing', updated_at = ? WHERE delivery_id = ?",
                (utc_now(), row["delivery_id"]),
            )
            return GitHubCommentJob(review_id=None, **dict(row))

    @staticmethod
    def _comment_target(review_id: str | None, delivery_id: str | None) -> tuple[str, str, str]:
        if review_id is not None and delivery_id is None:
            return "github_review_comments", "review_id", review_id
        if delivery_id is not None and review_id is None:
            return "github_format_comments", "delivery_id", delivery_id
        raise ValueError("Exactly one GitHub comment identifier is required")

    def start_comment_post(self, review_id: str | None, *, delivery_id: str | None = None) -> None:
        table, column, identifier = self._comment_target(review_id, delivery_id)
        with self._database.transaction(write=True) as db:
            changed = db.execute(
                f"UPDATE {table} SET state = 'posting', updated_at = ? "
                f"WHERE {column} = ? AND state = 'preparing'",
                (utc_now(), identifier),
            ).rowcount
            if changed != 1:
                raise ValueError("GitHub comment is no longer being prepared")

    def finish_comment(
        self, review_id: str | None, *, state: str, comment_url: str | None = None,
        error_type: str | None = None, delivery_id: str | None = None,
    ) -> bool:
        if state not in {"posted", "failed", "uncertain", "skipped"} or (state == "skipped" and delivery_id is None):
            raise ValueError("Invalid GitHub comment result")
        table, column, identifier = self._comment_target(review_id, delivery_id)
        previous = "preparing" if state in {"failed", "skipped"} else "posting"
        with self._database.transaction(write=True) as db:
            changed = db.execute(
                f"UPDATE {table} SET state = ?, comment_url = ?, error_type = ?, updated_at = ? "
                f"WHERE {column} = ? AND state = ?",
                (state, comment_url, error_type, utc_now(), identifier, previous),
            ).rowcount
            if changed == 1 and state == "posted" and review_id is not None:
                db.execute(
                    "INSERT INTO github_review_updates (delivery_id, label, state, updated_at) "
                    "SELECT c.delivery_id, 'Needs Answers', 'pending', ? FROM github_review_comments c "
                    "JOIN reviews r ON r.id = c.review_id "
                    "WHERE c.review_id = ? AND r.status = ? ON CONFLICT(delivery_id) DO NOTHING",
                    (utc_now(), review_id, ReviewStatus.AWAITING_CLARIFICATION),
                )
            return changed == 1


@lru_cache
def get_github_review_queue() -> GitHubReviewQueue:
    path = Settings.from_env().database_path
    return GitHubReviewQueue(Database(path), path)


def process_job(queue: GitHubReviewQueue, job: GitHubReviewJob, services_factory: Callable[[], Services]) -> None:
    if job.ticket is None or job.format_version != TICKET_FORMAT_VERSION:
        issue: GitHubIssue = fetch_issue(job.issue_id)
        try:
            ticket = issue_to_ticket(issue)
        except GitHubTicketFormatError as exc:
            queue.fail_format(job.delivery_id, issue.number, str(exc))
            logger.warning(
                "GitHub ticket format invalid delivery_id=%s reason=%s",
                job.delivery_id, str(exc),
            )
            return
        issue_number = issue.number
        if job.ticket is not None:
            previous = Ticket.model_validate_json(job.ticket)
            if (previous != ticket or job.issue_number != issue_number) and queue.review_started(job.delivery_id):
                raise GitHubIssueError("Issue changed since review began; create a new status transition")
        queue.save_ticket(job.delivery_id, ticket, issue_number)
        logger.info(
            "GitHub issue fetched issue_id=%s repository=%r issue_number=%s",
            issue.node_id,
            issue.repository.name_with_owner,
            issue.number,
        )
        if os.getenv("LOG_GITHUB_ISSUE_DETAILS", "").strip().lower() in {"1", "true", "yes", "on"}:
            logger.info("GitHub issue details %s", issue.model_dump_json())
    else:
        ticket = Ticket.model_validate_json(job.ticket)
        if job.issue_number is None:
            raise ValueError("GitHub review job is missing its issue number")
        issue_number = job.issue_number

    services = services_factory()
    if not services.settings.llm_review_enabled:
        raise GitHubReviewConfigurationError("GitHub reviews require LLM_REVIEW_ENABLED")
    adapter = GitHubIssueAdapter.from_env()
    try:
        issue = adapter.get_by_node_id(job.issue_id)
        if issue.number != issue_number:
            raise GitHubIssueError("GitHub issue number does not match the stored job")
        adapter.set_workflow_label(issue, "Reviewing")
    finally:
        adapter.close()
    try:
        review, _ = services.reviews.request_review(
            ticket.id, "github-webhook", issue_number, job.delivery_id, ticket=ticket,
        )
        if review is None:
            raise ValueError("GitHub review could not be loaded")
        if review.status not in {
            ReviewStatus.AWAITING_ASSESSMENT, ReviewStatus.AWAITING_CLARIFICATION, ReviewStatus.BLOCKED,
        }:
            raise ValueError("GitHub review returned an unexpected status")
        if review.status != ReviewStatus.BLOCKED and (
            review.report is None or review.report.mode != "live" or review.report.ticket_assessment is None
        ):
            raise ValueError("GitHub review did not return a model assessment")
    except (GitHubIssueError, ValueError, jwt.PyJWTError, OSError, requests.RequestException, MeilisearchError) as exc:
        queue.finish(job.delivery_id, error_type=type(exc).__name__, update_label="Review Error")
        logger.error("GitHub review failed delivery_id=%s error_type=%s", job.delivery_id, type(exc).__name__)
        return
    queue.finish(
        job.delivery_id,
        review_id=review.id,
        create_comment=comments_enabled() and review.status != ReviewStatus.BLOCKED,
        update_label=(
            "Review Error" if review.status == ReviewStatus.BLOCKED
            else "AI Approved" if review.status == ReviewStatus.AWAITING_ASSESSMENT
            else None
        ),
    )
    if review.status == ReviewStatus.BLOCKED:
        logger.warning("GitHub review blocked delivery_id=%s review_id=%s", job.delivery_id, review.id)
    else:
        logger.info("GitHub review completed delivery_id=%s review_id=%s status=%s", job.delivery_id, review.id, review.status)


def comments_enabled() -> bool:
    return os.getenv("GITHUB_REVIEW_COMMENT_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def process_update(queue: GitHubReviewQueue, job: GitHubUpdateJob) -> None:
    adapter = GitHubIssueAdapter.from_env()
    try:
        issue = adapter.get_by_node_id(job.issue_id)
        if issue.number != job.issue_number:
            raise GitHubIssueError("GitHub issue number does not match the stored job")
        adapter.set_workflow_label(issue, job.label)
        if job.label != "AI Approved":
            field_id = os.getenv("GITHUB_PROJECT_STATUS_FIELD_ID", "").strip()
            adapter.set_project_status(job.item_id, job.issue_id, field_id, "Draft")
        queue.finish_update(job.delivery_id)
        logger.info("GitHub review update applied delivery_id=%s label=%r", job.delivery_id, job.label)
    finally:
        adapter.close()


def process_comment(queue: GitHubReviewQueue, job: GitHubCommentJob, services: Services | None) -> None:
    if job.review_id is not None:
        if services is None:
            raise ValueError("Review services are required for a review comment")
        review = services.review_store.get(job.review_id)
        if review is None:
            raise ValueError("GitHub comment review was not found")
        body = render_review_comment(review)
        issue_number = review.issue_number
    elif job.delivery_id is not None and job.issue_number is not None:
        body = ""
        issue_number = job.issue_number
    else:
        raise ValueError("GitHub format comment is missing required identifiers")
    identifier = job.review_id or job.delivery_id
    kind, key = ("review", "review_id") if job.review_id is not None else ("format", "delivery_id")
    adapter = GitHubIssueAdapter.from_env()
    try:
        issue = adapter.get_by_node_id(job.issue_id)
        if issue.number != issue_number:
            raise ValueError("GitHub issue number does not match the stored job")
        if job.delivery_id is not None:
            try:
                issue_to_ticket(issue)
            except GitHubTicketFormatError as exc:
                body = render_format_comment(str(exc), job.delivery_id)
            else:
                if not queue.finish_comment(None, state="skipped", delivery_id=job.delivery_id):
                    raise ValueError("GitHub format comment could not be marked as skipped")
                logger.info("GitHub format comment skipped because the issue is already valid delivery_id=%s", job.delivery_id)
                return
        queue.start_comment_post(job.review_id, delivery_id=job.delivery_id)
        try:
            url = adapter.create_comment(issue, body)
        except (GitHubIssueError, ValueError, jwt.PyJWTError, OSError, requests.RequestException) as exc:
            if not queue.finish_comment(job.review_id, state="uncertain", error_type=type(exc).__name__, delivery_id=job.delivery_id):
                raise ValueError("GitHub comment delivery state could not be recorded") from exc
            logger.error(
                "GitHub %s comment delivery uncertain %s=%s error_type=%s; inspect the issue before retrying",
                kind, key, identifier, type(exc).__name__,
            )
            return
        if not queue.finish_comment(job.review_id, state="posted", comment_url=url, delivery_id=job.delivery_id):
            raise ValueError("GitHub comment could not be marked as posted")
        logger.info("GitHub %s comment posted %s=%s comment_url=%s", kind, key, identifier, url)
    finally:
        adapter.close()


class GitHubReviewWorker:
    def __init__(self, queue: GitHubReviewQueue):
        self._queue = queue
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="github-review-worker", daemon=True)

    def start(self) -> None:
        with self._queue.lock_path.open("a"):
            pass
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        if self._thread.is_alive():
            logger.warning("GitHub review worker is still processing during shutdown")

    def _run(self) -> None:
        import fcntl

        from backend.api.assistant_api.routes.workflow_dependencies import get_services

        with self._queue.lock_path.open("a") as lock:
            waiting_logged = False
            while not self._stop.is_set():
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if not waiting_logged:
                        logger.info("GitHub review worker waiting for the active worker")
                        waiting_logged = True
                    self._stop.wait(2)
            else:
                return

            logger.info("GitHub review worker started")
            needs_recovery = True
            while not self._stop.is_set():
                try:
                    if needs_recovery:
                        self._queue.recover()
                        needs_recovery = False
                    update = self._queue.claim_update()
                    if update is not None:
                        try:
                            process_update(self._queue, update)
                        except (GitHubIssueError, ValueError, jwt.PyJWTError, OSError, requests.RequestException) as exc:
                            self._queue.finish_update(update.delivery_id, error_type=type(exc).__name__)
                            logger.error(
                                "GitHub review update failed delivery_id=%s error_type=%s; retry after fixing the issue",
                                update.delivery_id, type(exc).__name__,
                            )
                        continue
                    comment = self._queue.claim_comment() if comments_enabled() else None
                    if comment is not None:
                        try:
                            process_comment(self._queue, comment, get_services() if comment.review_id else None)
                        except (GitHubIssueError, ValueError, jwt.PyJWTError, OSError, requests.RequestException, MeilisearchError) as exc:
                            failed = self._queue.finish_comment(
                                comment.review_id, state="failed", error_type=type(exc).__name__, delivery_id=comment.delivery_id
                            )
                            if not failed:
                                self._queue.finish_comment(
                                    comment.review_id, state="uncertain", error_type=type(exc).__name__, delivery_id=comment.delivery_id
                                )
                            logger.error(
                                "GitHub %s comment failed %s=%s error_type=%s; inspect the issue before retrying",
                                "review" if comment.review_id is not None else "format",
                                "review_id" if comment.review_id is not None else "delivery_id",
                                comment.review_id or comment.delivery_id,
                                type(exc).__name__,
                            )
                        continue
                    job = self._queue.claim()
                    if job is None:
                        self._stop.wait(2)
                        continue
                    try:
                        process_job(self._queue, job, get_services)
                    except (GitHubIssueError, ValueError, jwt.PyJWTError, OSError, requests.RequestException, MeilisearchError) as exc:
                        self._queue.finish(job.delivery_id, error_type=type(exc).__name__)
                        if isinstance(exc, (GitHubTicketFormatError, GitHubReviewConfigurationError, GitHubIssueError)):
                            logger.error(
                                "GitHub review job failed delivery_id=%s error_type=%s reason=%s",
                                job.delivery_id, type(exc).__name__, str(exc),
                            )
                        else:
                            logger.error(
                                "GitHub review job failed delivery_id=%s error_type=%s",
                                job.delivery_id, type(exc).__name__,
                            )
                except sqlite3.Error as exc:
                    logger.error("GitHub review queue database operation failed error_type=%s", type(exc).__name__)
                    needs_recovery = True
                    self._stop.wait(5)
