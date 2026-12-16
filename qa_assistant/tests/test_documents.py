import sqlite3

import pytest

from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.store.documents import (
    DocumentConflict,
    DocumentDeleted,
    DocumentStore,
    HeldOutDocument,
)


@pytest.fixture
def database(tmp_path):
    return Database(tmp_path / "documents.sqlite3")


@pytest.fixture
def store(database):
    return DocumentStore(database)


def add(store, content="## 1. A\ntext", source="docs/spec.md", **kwargs):
    return store.add(
        title="Spec",
        doc_class="specification",
        source=source,
        content=content,
        actor="alice",
        **kwargs,
    )


def test_adding_the_same_content_twice_keeps_one_revision(store):
    first, again = add(store), add(store)

    assert (first.created, again.created) == (True, False)
    assert again.document.id == first.document.id
    assert len(store.revisions(first.document.id)) == 1
    with pytest.raises(DocumentConflict):
        add(store, content="different")


@pytest.mark.parametrize(
    ("source", "content"),
    [
        ("qa_assistant/docs/data/evaluation_sets/reference_cases.csv", "x"),
        ("qa_assistant/evaluation/notes.md", "x"),
        ("copied.csv", "case_id\nREF-001,..."),
    ],
)
def test_held_out_data_is_refused(store, source, content):
    with pytest.raises(HeldOutDocument):
        add(store, source=source, content=content)
    assert store.all() == []


def test_edit_adds_a_revision_and_keeps_the_old_one(store):
    document_id = add(store).document.id

    edited = store.edit(document_id, "new text", "bob")

    assert (edited.revision, edited.created) == (2, True)
    assert [r.content for r in store.revisions(document_id)] == ["## 1. A\ntext", "new text"]
    assert store.edit(document_id, "new text", "bob").created is False
    with pytest.raises(HeldOutDocument):
        store.edit(document_id, "see REF-002", "bob")


def test_delete_is_soft_and_audited(store):
    document_id = add(store).document.id
    store.delete(document_id, "alice")
    store.delete(document_id, "alice")

    assert store.all()[0].status == "deleted"
    assert len(store.revisions(document_id)) == 1
    assert [event.action for event in store.audit(document_id)] == ["add", "delete"]
    with pytest.raises(DocumentDeleted):
        store.edit(document_id, "again", "alice")
    with pytest.raises(DocumentDeleted):
        store.sync(source="docs/spec.md", title="Spec", content="## 1. A\ntext")


def test_repeated_request_id_does_not_create_a_second_revision(store):
    document_id = add(store, request_id="add-1").document.id
    assert add(store, request_id="add-1").document.id == document_id
    store.edit(document_id, "v2", "alice", request_id="edit-1")
    replay = store.edit(document_id, "v2", "alice", request_id="edit-1")

    assert (replay.revision, replay.created) == (2, False)
    assert len(store.audit()) == 2
    with pytest.raises(DocumentConflict):
        store.edit(document_id, "v3", "alice", request_id="edit-1")


@pytest.mark.parametrize(
    "statement",
    ["UPDATE revisions SET content = 'x'", "DELETE FROM revisions", "DELETE FROM audit"],
)
def test_revisions_and_audit_cannot_be_rewritten(store, database, statement):
    add(store)

    with pytest.raises(sqlite3.IntegrityError):
        with database.transaction(write=True) as db:
            db.execute(statement)
