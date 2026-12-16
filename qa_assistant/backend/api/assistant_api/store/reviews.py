"""Durable review records and their state transitions."""

import hashlib
from datetime import datetime, timezone

from backend.api.assistant_api.domain.models import (
    CitationFeedbackRequest,
    CitationFeedbackSummary,
    CitationTarget,
    Report,
    Review,
    ReviewEvent,
    ReviewStatus,
    check_transition,
)
from backend.api.assistant_api.store.database import Database


class IdempotencyConflict(Exception):
    pass


class ReviewNotFound(Exception):
    pass


class CitationNotFound(Exception):
    pass


class CitationChanged(Exception):
    pass


def _target_hash(review: Review, target: CitationTarget) -> str | None:
    report = review.report
    if report is None:
        return None
    if target.target_type == "citation":
        items = report.citations
        context = None
    else:
        assessment = report.ticket_assessment
        if assessment is None or target.finding_index is None:
            return None
        if target.finding_index >= len(assessment.findings):
            return None
        context = assessment.findings[target.finding_index]
        items = context.spec_evidence
    if target.citation_index >= len(items):
        return None
    value = context if context is not None else items[target.citation_index]
    return hashlib.sha256(value.model_dump_json().encode()).hexdigest()


class ReviewStore:
    def __init__(self, database: Database):
        self._database = database

    def create(
        self,
        review_id: str,
        ticket_id: str,
        issue_number: int | None,
        requested_by: str,
        idempotency_key: str | None,
        at: str,
    ) -> tuple[Review, bool]:
        """Create a review, or return the one already created with this key."""
        with self._database.transaction(write=True) as db:
            if idempotency_key is not None:
                row = db.execute(
                    "SELECT id, ticket_id, issue_number FROM reviews "
                    "WHERE requested_by = ? AND idempotency_key = ?",
                    (requested_by, idempotency_key),
                ).fetchone()
                if row is not None:
                    if (row["ticket_id"], row["issue_number"]) != (
                        ticket_id,
                        issue_number,
                    ):
                        raise IdempotencyConflict(
                            "This idempotency key was used for a different request."
                        )
                    return self._load(db, row["id"]), False
            db.execute(
                "INSERT INTO reviews (id, ticket_id, issue_number, status, requested_by, "
                "idempotency_key, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    review_id,
                    ticket_id,
                    issue_number,
                    ReviewStatus.REQUESTED,
                    requested_by,
                    idempotency_key,
                    at,
                    at,
                ),
            )
            self._record(
                db, review_id, None, ReviewStatus.REQUESTED, "Review requested", at
            )
            return self._load(db, review_id), True

    def transition(
        self,
        review_id: str,
        current: ReviewStatus,
        new: ReviewStatus,
        reason: str,
        at: str,
        report: Report | None = None,
    ) -> bool:
        """Move a review only if it is still in the expected state."""
        check_transition(current, new)
        with self._database.transaction(write=True) as db:
            changed = db.execute(
                "UPDATE reviews SET status = ?, updated_at = ?, "
                "report = COALESCE(?, report) WHERE id = ? AND status = ?",
                (
                    new,
                    at,
                    report.model_dump_json() if report else None,
                    review_id,
                    current,
                ),
            ).rowcount
            if changed:
                self._record(db, review_id, current, new, reason, at)
            return bool(changed)

    def get(self, review_id: str) -> Review | None:
        with self._database.transaction() as db:
            return self._load(db, review_id)

    def recent(self, limit: int = 50) -> list[Review]:
        with self._database.transaction() as db:
            rows = db.execute(
                "SELECT id FROM reviews ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._load(db, row["id"]) for row in rows]

    def save_feedback(self, review_id: str, actor: str, feedback: CitationFeedbackRequest) -> None:
        with self._database.transaction(write=True) as db:
            review = self._load(db, review_id)
            if review is None:
                raise ReviewNotFound()
            target_hash = _target_hash(review, feedback)
            if target_hash is None:
                raise CitationNotFound()
            expected_hash = hashlib.sha256(feedback.expected.model_dump_json().encode()).hexdigest()
            if target_hash != expected_hash:
                raise CitationChanged()
            now = datetime.now(timezone.utc).isoformat()
            db.execute(
                "INSERT INTO citation_feedback "
                "(review_id, target_type, finding_index, citation_index, target_hash, "
                "actor, helpful, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (review_id, target_type, finding_index, citation_index, actor) "
                "DO UPDATE SET target_hash = excluded.target_hash, helpful = excluded.helpful, "
                "updated_at = excluded.updated_at",
                (
                    review_id, feedback.target_type,
                    feedback.finding_index if feedback.finding_index is not None else -1,
                    feedback.citation_index, target_hash, actor, feedback.helpful, now, now,
                ),
            )

    def feedback(self, review_id: str, actor: str) -> list[CitationFeedbackSummary]:
        with self._database.transaction() as db:
            review = self._load(db, review_id)
            if review is None:
                raise ReviewNotFound()
            rows = db.execute(
                "SELECT * FROM citation_feedback WHERE review_id = ?", (review_id,)
            ).fetchall()
            summaries: dict[tuple[str, int, int], CitationFeedbackSummary] = {}
            for row in rows:
                target = CitationTarget(
                    target_type=row["target_type"],
                    finding_index=row["finding_index"] if row["finding_index"] >= 0 else None,
                    citation_index=row["citation_index"],
                )
                if _target_hash(review, target) != row["target_hash"]:
                    continue
                key = (row["target_type"], row["finding_index"], row["citation_index"])
                if key not in summaries:
                    summaries[key] = CitationFeedbackSummary(
                        **target.model_dump(), helpful_count=0, not_helpful_count=0, my_vote=None
                    )
                summary = summaries[key]
                if row["helpful"]:
                    summary.helpful_count += 1
                else:
                    summary.not_helpful_count += 1
                if row["actor"] == actor:
                    summary.my_vote = bool(row["helpful"])
            return list(summaries.values())

    @staticmethod
    def _record(db, review_id, current, new, reason, at) -> None:
        db.execute(
            "INSERT INTO review_events (review_id, from_status, to_status, reason, at) "
            "VALUES (?, ?, ?, ?, ?)",
            (review_id, current, new, reason, at),
        )

    @staticmethod
    def _load(db, review_id: str) -> Review | None:
        row = db.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if row is None:
            return None
        events = db.execute(
            "SELECT from_status, to_status, reason, at FROM review_events "
            "WHERE review_id = ? ORDER BY id",
            (review_id,),
        ).fetchall()
        return Review(
            id=row["id"],
            ticket_id=row["ticket_id"],
            issue_number=row["issue_number"],
            status=row["status"],
            requested_by=row["requested_by"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            report=Report.model_validate_json(row["report"]) if row["report"] else None,
            events=[ReviewEvent(**dict(event)) for event in events],
        )
