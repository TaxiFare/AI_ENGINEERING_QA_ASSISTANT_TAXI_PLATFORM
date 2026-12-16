"""Versioned documents: immutable revisions, soft delete and an audit log."""

import hashlib
import sqlite3
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from enum import StrEnum

from pydantic import BaseModel

from backend.api.assistant_api.core.sources import HELD_OUT_IDENTIFIER, is_held_out
from backend.api.assistant_api.store.database import Database


class DocumentClass(StrEnum):
    SPECIFICATION = "specification"
    CLARIFICATION = "clarification"
    TICKET_SOURCE = "ticket_source"
    CONTEXT = "context"


class Document(BaseModel):
    id: str
    title: str
    doc_class: DocumentClass
    source: str
    status: str
    created_at: str
    latest_revision: int


class Revision(BaseModel):
    document_id: str
    number: int
    content_hash: str
    created_by: str
    created_at: str
    content: str


class AuditEvent(BaseModel):
    actor: str
    action: str
    document_id: str
    revision_before: int | None
    revision_after: int | None
    content_hash: str | None
    request_id: str | None
    at: str


class DocumentResult(BaseModel):
    document: Document
    revision: int
    created: bool


class DocumentError(Exception):
    pass


class DocumentNotFound(DocumentError):
    pass


class DocumentDeleted(DocumentError):
    pass


class DocumentConflict(DocumentError):
    pass


class HeldOutDocument(DocumentError):
    pass


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def refuse_held_out(source: str, content: str) -> None:
    if is_held_out(source) or HELD_OUT_IDENTIFIER.search(content):
        raise HeldOutDocument(
            "Held-out evaluation data cannot be added to the document store."
        )


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DocumentStore:
    def __init__(
        self,
        database: Database,
        clock: Callable[[], str] = utc_now,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
    ):
        self._database = database
        self._clock = clock
        self._new_id = new_id

    def add(
        self,
        *,
        title: str,
        doc_class: DocumentClass,
        source: str,
        content: str,
        actor: str,
        request_id: str | None = None,
    ) -> DocumentResult:
        refuse_held_out(source, content)
        digest = content_hash(content)
        fingerprint = f"add:{source}:{doc_class}:{digest}"
        with self._database.transaction(write=True) as db:
            replay = self._replay(db, request_id, fingerprint)
            if replay:
                return replay
            same = db.execute(
                "SELECT r.document_id, r.number FROM revisions r "
                "JOIN documents d ON d.id = r.document_id "
                "WHERE d.status = 'active' AND r.content_hash = ? "
                "ORDER BY d.source = ? DESC, r.number LIMIT 1",
                (digest, source),
            ).fetchone()
            if same:
                return self._result(db, same["document_id"], same["number"], False)
            if self._active_id(db, source):
                raise DocumentConflict(
                    "A document with this source already exists; edit it instead."
                )
            return self._insert(
                db, title, doc_class, source, content, actor, request_id, fingerprint
            )

    def edit(
        self,
        document_id: str,
        content: str,
        actor: str,
        request_id: str | None = None,
    ) -> DocumentResult:
        digest = content_hash(content)
        fingerprint = f"edit:{document_id}:{digest}"
        with self._database.transaction(write=True) as db:
            replay = self._replay(db, request_id, fingerprint)
            if replay:
                return replay
            document = self._document(db, document_id)
            if document.status != "active":
                raise DocumentDeleted("The document is deleted.")
            refuse_held_out(document.source, content)
            latest = self._revision(db, document_id, document.latest_revision)
            if latest.content_hash == digest:
                return self._result(db, document_id, latest.number, False)
            number = self._append(db, document_id, latest.number, content, actor)
            self._audit(
                db,
                actor,
                "edit",
                document_id,
                latest.number,
                number,
                digest,
                request_id,
            )
            self._remember(db, request_id, fingerprint, document_id, number)
            return self._result(db, document_id, number, True)

    def delete(
        self, document_id: str, actor: str, request_id: str | None = None
    ) -> None:
        with self._database.transaction(write=True) as db:
            document = self._document(db, document_id)
            if document.status != "active":
                return
            db.execute(
                "UPDATE documents SET status = 'deleted' WHERE id = ?", (document_id,)
            )
            self._audit(
                db,
                actor,
                "delete",
                document_id,
                document.latest_revision,
                None,
                None,
                request_id,
            )

    def sync(
        self, *, source: str, title: str, content: str, actor: str = "workflow"
    ) -> tuple[Document, Revision]:
        """Return the stored revision that matches a specification file.
        The file in the checkout is what a review inspects, so a revision with the
        same content is reused and new content becomes a new revision. A deleted
        document is never brought back automatically.
        """
        digest = content_hash(content)
        with self._database.transaction(write=True) as db:
            document_id = self._active_id(db, source)
            if document_id is None:
                if db.execute(
                    "SELECT 1 FROM documents WHERE source = ?", (source,)
                ).fetchone():
                    raise DocumentDeleted(
                        f"{source} was deleted from the document store."
                    )
                refuse_held_out(source, content)
                result = self._insert(
                    db,
                    title,
                    DocumentClass.SPECIFICATION,
                    source,
                    content,
                    actor,
                    None,
                    "",
                )
                document_id, number = result.document.id, result.revision
            else:
                match = db.execute(
                    "SELECT number FROM revisions WHERE document_id = ? AND content_hash = ? "
                    "ORDER BY number DESC LIMIT 1",
                    (document_id, digest),
                ).fetchone()
                if match:
                    number = match["number"]
                else:
                    refuse_held_out(source, content)
                    before = self._document(db, document_id).latest_revision
                    number = self._append(db, document_id, before, content, actor)
                    self._audit(
                        db, actor, "edit", document_id, before, number, digest, None
                    )
            return self._document(db, document_id), self._revision(
                db, document_id, number
            )

    def all(self) -> list[Document]:
        with self._database.transaction() as db:
            rows = db.execute(
                "SELECT id FROM documents ORDER BY created_at, rowid"
            ).fetchall()
            return [self._document(db, row["id"]) for row in rows]

    def revisions(self, document_id: str) -> list[Revision]:
        with self._database.transaction() as db:
            self._document(db, document_id)
            rows = db.execute(
                "SELECT * FROM revisions WHERE document_id = ? ORDER BY number",
                (document_id,),
            ).fetchall()
            return [Revision(**dict(row)) for row in rows]

    def audit(self, document_id: str | None = None) -> list[AuditEvent]:
        query = (
            "SELECT actor, action, document_id, revision_before, revision_after, "
            "content_hash, request_id, at FROM audit"
        )
        with self._database.transaction() as db:
            if document_id:
                rows = db.execute(
                    query + " WHERE document_id = ? ORDER BY id", (document_id,)
                )
            else:
                rows = db.execute(query + " ORDER BY id")
            return [AuditEvent(**dict(row)) for row in rows.fetchall()]

    def _insert(
        self, db, title, doc_class, source, content, actor, request_id, fingerprint
    ) -> DocumentResult:
        document_id = self._new_id()
        db.execute(
            "INSERT INTO documents (id, title, doc_class, source, status, created_at) "
            "VALUES (?, ?, ?, ?, 'active', ?)",
            (document_id, title, doc_class, source, self._clock()),
        )
        number = self._append(db, document_id, 0, content, actor)
        self._audit(
            db,
            actor,
            "add",
            document_id,
            None,
            number,
            content_hash(content),
            request_id,
        )
        self._remember(db, request_id, fingerprint, document_id, number)
        return self._result(db, document_id, number, True)

    def _append(self, db, document_id, previous, content, actor) -> int:
        number = previous + 1
        db.execute(
            "INSERT INTO revisions (document_id, number, content_hash, content, created_by, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (document_id, number, content_hash(content), content, actor, self._clock()),
        )
        return number

    def _audit(
        self, db, actor, action, document_id, before, after, digest, request_id
    ) -> None:
        db.execute(
            "INSERT INTO audit (actor, action, document_id, revision_before, revision_after, "
            "content_hash, request_id, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                actor,
                action,
                document_id,
                before,
                after,
                digest,
                request_id,
                self._clock(),
            ),
        )

    def _replay(self, db, request_id, fingerprint) -> DocumentResult | None:
        if request_id is None:
            return None
        row = db.execute(
            "SELECT * FROM requests WHERE request_id = ?", (request_id,)
        ).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != fingerprint:
            raise DocumentConflict(
                "This request id was used for a different operation."
            )
        return self._result(db, row["document_id"], row["revision"], False)

    @staticmethod
    def _remember(db, request_id, fingerprint, document_id, number) -> None:
        if request_id is not None:
            db.execute(
                "INSERT INTO requests (request_id, fingerprint, document_id, revision) "
                "VALUES (?, ?, ?, ?)",
                (request_id, fingerprint, document_id, number),
            )

    @staticmethod
    def _active_id(db: sqlite3.Connection, source: str) -> str | None:
        row = db.execute(
            "SELECT id FROM documents WHERE source = ? AND status = 'active'", (source,)
        ).fetchone()
        return row["id"] if row else None

    @staticmethod
    def _document(db: sqlite3.Connection, document_id: str) -> Document:
        row = db.execute(
            "SELECT d.*, (SELECT MAX(number) FROM revisions r WHERE r.document_id = d.id) "
            "AS latest_revision FROM documents d WHERE d.id = ?",
            (document_id,),
        ).fetchone()
        if row is None:
            raise DocumentNotFound("Document not found.")
        return Document(**dict(row))

    @staticmethod
    def _revision(db: sqlite3.Connection, document_id: str, number: int) -> Revision:
        row = db.execute(
            "SELECT * FROM revisions WHERE document_id = ? AND number = ?",
            (document_id, number),
        ).fetchone()
        return Revision(**dict(row))

    def _result(self, db, document_id, number, created) -> DocumentResult:
        return DocumentResult(
            document=self._document(db, document_id), revision=number, created=created
        )
