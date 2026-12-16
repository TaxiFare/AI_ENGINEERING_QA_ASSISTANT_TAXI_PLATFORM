import pytest
from fastapi.testclient import TestClient
from meilisearch.errors import MeilisearchError

from backend.api.assistant_api.domain.models import Report, ReviewStatus, TicketAssessment
from backend.api.assistant_api.rag.index import MemoryIndex
from backend.api.assistant_api.rag.models import Chunk, ChunkKind, Passage
from backend.api.assistant_api.routes.common import get_current_user
from backend.api.assistant_api.routes.workflow_dependencies import get_passage_index, get_services
from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.store.reviews import ReviewStore
from backend.api.assistant_api.workflow.factory import build_services
from backend.api.assistant_api.workflow.service import ReviewService
from workflow_fixtures import make_settings


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    from backend.api.assistant_api.main import app

    services = build_services(make_settings(tmp_path))
    index = MemoryIndex()
    monkeypatch.setitem(app.dependency_overrides, get_services, lambda: services)
    monkeypatch.setitem(app.dependency_overrides, get_passage_index, lambda: index)

    def sign_in(user):
        monkeypatch.setitem(
            app.dependency_overrides, get_current_user, lambda: user
        )

    sign_in("alice")
    client = TestClient(app)
    client.sign_in = sign_in
    client.services = services
    client.index = index
    return client


DOCUMENT = {
    "title": "Answer",
    "doc_class": "clarification",
    "source": "clarifications/TX-2",
    "content": "Agreed target: to be decided.",
}


def test_review_is_created_once_per_key_and_can_be_read(api):
    headers = {"Idempotency-Key": "click-1"}
    first = api.post("/reviews", json={"ticket_id": "TX-1"}, headers=headers)
    again = api.post("/reviews", json={"ticket_id": "TX-1"}, headers=headers)
    other = api.post("/reviews", json={"ticket_id": "TX-2"}, headers=headers)

    assert (first.status_code, again.status_code, other.status_code) == (201, 200, 409)
    assert again.json()["id"] == first.json()["id"]
    assert first.json()["status"] == "awaiting_assessment"
    assert api.get(f"/reviews/{first.json()['id']}").json() == first.json()
    assert [item["id"] for item in api.get("/reviews").json()] == [first.json()["id"]]
    assert api.get("/reviews/unknown").status_code == 404
    assert [item["id"] for item in api.get("/tickets").json()] == ["TX-1", "TX-2"]


@pytest.mark.parametrize(
    "body", [{}, {"ticket_id": "../etc"}, {"ticket_id": "TX-1", "issue_number": 0}]
)
def test_invalid_review_requests_are_rejected(api, body):
    assert api.post("/reviews", json=body).status_code == 422


def test_only_maintainers_change_documents(api):
    api.sign_in("mallory")
    assert api.post("/documents", json=DOCUMENT).status_code == 403
    assert api.delete("/documents/any").status_code == 403

    api.sign_in("alice")
    created = api.post("/documents", json=DOCUMENT)
    assert created.status_code == 201
    document_id = created.json()["document"]["id"]
    assert api.post("/documents", json=DOCUMENT).status_code == 200
    edited = api.put(f"/documents/{document_id}", json={"content": "Second version."})
    assert (edited.status_code, edited.json()["revision"]) == (201, 2)
    assert api.delete(f"/documents/{document_id}").status_code == 204

    api.sign_in("mallory")
    assert len(api.get(f"/documents/{document_id}/revisions").json()) == 2
    assert [event["action"] for event in api.get("/audit").json()] == [
        "add",
        "edit",
        "delete",
    ]


def test_held_out_document_is_refused(api):
    body = {**DOCUMENT, "source": "data/evaluation_sets/reference_cases.csv"}

    assert api.post("/documents", json=body).status_code == 422
    assert api.put("/documents/missing", json={"content": "x"}).status_code == 404


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/tickets"),
        ("get", "/reviews"),
        ("get", "/reviews/any/feedback"),
        ("post", "/reviews/any/feedback"),
        ("get", "/reviews/any/findings/0/evidence"),
        ("get", "/documents"),
        ("get", "/audit"),
        ("get", "/monitoring/summary"),
        ("delete", "/documents/any"),
    ],
)
def test_routes_require_a_token(monkeypatch, method, path):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    from backend.api.assistant_api.main import app

    assert getattr(TestClient(app), method)(path).status_code == 401


def test_requests_are_measured_by_route_template(api):
    review_id = api.post("/reviews", json={"ticket_id": "TX-1"}).json()["id"]
    api.get(f"/reviews/{review_id}")
    api.get("/no-such-page")

    text = api.get("/metrics").text
    routes = {
        item["route"] for item in api.get("/monitoring/summary").json()["requests"]["routes"]
    }

    assert 'route="/reviews/{review_id}"' in text
    assert review_id not in text
    assert "no-such-page" not in text
    assert {"/reviews", "/reviews/{review_id}", "unmatched"} <= routes
    assert 'route="/metrics"' not in text


def test_citation_feedback_is_persistent_per_user_and_citation(api):
    review = api.post("/reviews", json={"ticket_id": "TX-1"}).json()
    report = Report.model_validate(review["report"])
    assert report.citations
    passage = {
        "kind": "spec", "source": "spec.md", "version": "1",
        "content_hash": "abc", "excerpt": "Relevant passage",
    }
    report.ticket_assessment = TicketAssessment.model_validate({
        "summary": "Findings",
        "findings": [
            {"category": "missing", "explanation": "Missing.", "question": "?",
             "spec_evidence": [passage]},
            {"category": "missing", "explanation": "Also missing.", "question": "?",
             "spec_evidence": [passage]},
        ],
    })
    assert api.services.review_store.transition(
        review["id"], ReviewStatus.AWAITING_ASSESSMENT, ReviewStatus.AWAITING_CLARIFICATION,
        "Findings", "2026-01-01", report,
    )
    path = f"/reviews/{review['id']}/feedback"
    citation = {
        "target_type": "citation", "citation_index": 0, "helpful": True,
        "expected": report.citations[0].model_dump(),
    }
    evidence = {
        "target_type": "evidence", "finding_index": 0, "citation_index": 0, "helpful": False,
        "expected": report.ticket_assessment.findings[0].model_dump(),
    }
    other_evidence = {
        **evidence, "finding_index": 1, "helpful": True,
        "expected": report.ticket_assessment.findings[1].model_dump(),
    }
    assert api.get(path).json() == []
    for vote in (citation, evidence, other_evidence):
        assert api.post(path, json=vote).json() == {"saved": True}
    assert api.post(path, json={**citation, "helpful": False}).status_code == 200
    api.sign_in("bob")
    assert api.post(path, json=citation).status_code == 200
    feedback = api.get(path).json()
    by_target = {(x["target_type"], x["finding_index"]): x for x in feedback}
    assert by_target[("citation", None)] == {
        "target_type": "citation", "finding_index": None, "citation_index": 0,
        "helpful_count": 1, "not_helpful_count": 1, "my_vote": True,
    }
    assert by_target[("evidence", 0)]["my_vote"] is None
    assert by_target[("evidence", 0)]["not_helpful_count"] == 1
    assert by_target[("evidence", 1)]["helpful_count"] == 1

    reopened = ReviewStore(Database(api.services.settings.database_path))
    assert {item.target_type for item in reopened.feedback(review["id"], "alice")} == {
        "citation", "evidence"
    }
    assert next(item for item in reopened.feedback(review["id"], "alice")
                if item.target_type == "citation").my_vote is False

    report.citations[0].text = "Changed source text."
    report.ticket_assessment.findings[0].explanation = "Updated finding."
    assert api.services.review_store.transition(
        review["id"], ReviewStatus.AWAITING_CLARIFICATION, ReviewStatus.AWAITING_CASE_APPROVAL,
        "Updated report", "2026-01-02", report,
    )
    remaining = api.get(path).json()
    assert [(item["target_type"], item["finding_index"]) for item in remaining] == [
        ("evidence", 1)
    ]
    assert api.post(path, json=citation).status_code == 409
    assert api.post(path, json=evidence).status_code == 409


def test_feedback_rejects_unknown_targets_and_invalid_shapes(api):
    review = api.post("/reviews", json={"ticket_id": "TX-1"}).json()
    path = f"/reviews/{review['id']}/feedback"
    vote = {
        "target_type": "citation", "citation_index": 0, "helpful": True,
        "expected": review["report"]["citations"][0],
    }
    assert api.get("/reviews/missing/feedback").status_code == 404
    assert api.post("/reviews/missing/feedback", json=vote).status_code == 404
    assert api.post(path, json={**vote, "citation_index": 999}).status_code == 404
    finding = {"category": "missing", "explanation": "Missing.", "question": "?"}
    assert api.post(path, json={
        **vote, "target_type": "evidence", "finding_index": 0, "expected": finding
    }).status_code == 404
    for invalid in (
        {**vote, "citation_index": -1},
        {**vote, "target_type": "evidence"},
        {**vote, "finding_index": 0},
        {**vote, "helpful": "yes"},
    ):
        assert api.post(path, json=invalid).status_code == 422
    assert api.get(path).json() == []


def test_finding_evidence_comes_from_exact_indexed_passage(api, monkeypatch):
    review = api.post("/reviews", json={"ticket_id": "TX-1"}).json()
    report = Report.model_validate(review["report"])
    chunk = Chunk(
        key="spec|docs/FUNCTIONAL_SPEC.md|1|2", kind=ChunkKind.SPEC,
        source="docs/FUNCTIONAL_SPEC.md", version="1", content_hash="hash",
        section="2", line=10, text="Evidence " * 120,
    )
    api.index.upsert([chunk])
    passage = ReviewService._passage(Passage(chunk=chunk))
    report.ticket_assessment = TicketAssessment.model_validate({
        "summary": "Findings",
        "findings": [
            {"category": "contradiction", "explanation": "Mismatch.", "question": "?",
             "spec_indices": [3], "spec_evidence": [passage.model_dump()]},
            {"category": "ambiguity", "explanation": "Older.", "question": "?",
             "spec_evidence": [passage.model_dump()]},
        ],
    })
    assert api.services.review_store.transition(
        review["id"], ReviewStatus.AWAITING_ASSESSMENT, ReviewStatus.AWAITING_CLARIFICATION,
        "Findings", "2026-01-01", report,
    )
    path = f"/reviews/{review['id']}/findings/0/evidence"
    response = api.get(path)
    assert response.status_code == 200
    assert response.json()[0]["spec_index"] == 3
    assert response.json()[0]["passage"]["excerpt"] == chunk.text[:800]
    assert response.json()[0]["passage"]["truncated"] is True
    assert api.get(f"/reviews/{review['id']}/findings/1/evidence").status_code == 410
    assert api.get(f"/reviews/{review['id']}/findings/9/evidence").status_code == 404
    assert api.get("/reviews/missing/findings/0/evidence").status_code == 404

    api.index.upsert([chunk.model_copy(update={"text": "Changed."})])
    assert api.get(path).status_code == 409
    monkeypatch.setattr(api.index, "get", lambda chunk_id: None)
    assert api.get(path).status_code == 404

    def unavailable(chunk_id):
        raise MeilisearchError("unavailable")

    monkeypatch.setattr(api.index, "get", unavailable)
    assert api.get(path).status_code == 503
