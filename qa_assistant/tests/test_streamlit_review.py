from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
from streamlit.testing.v1 import AppTest

APP_PATH = str(Path(__file__).resolve().parents[1] / "frontend" / "app.py")
# The first table render imports pandas and pyarrow, which can exceed the 3 s default.
TIMEOUT = 30


class Response:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status
        self.ok = status < 400

    def json(self):
        return self.data


REVIEW = {
    "id": "review-1",
    "ticket_id": "TX-109",
    "status": "awaiting_clarification",
    "created_at": "2026-01-01",
    "report": {
        "mode": "simulated",
        "title": "Fast enough API",
        "summary": "1 of 1 criteria need a clarification.",
        "criteria": [
            {
                "criterion_id": "AC-109-1",
                "status": "uncertain",
                "text": "The API responds fast enough.",
                "question": "What response time is required?",
                "rationale": "No expected result.",
                "next_action": "Answer.",
            }
        ],
        "citations": [],
        "scope": {"test_files": []},
        "notes": [],
    },
}

SUMMARY = {
    "since": "2026-01-01T00:00:00+00:00",
    "requests": {"total": 3, "routes": []},
    "llm": {
        "calls": 1,
        "errors": 0,
        "input_tokens": 10,
        "output_tokens": 5,
        "average_ms": 12.0,
        "cost_usd": None,
        "unpriced_calls": 1,
    },
    "reviews": {},
}


@pytest.fixture
def api(monkeypatch):
    def post(url, json, headers, timeout):
        if url.endswith("/login"):
            return Response({"session_id": "alice", "access_token": "token"})
        return Response(REVIEW, 201)

    def get(url, headers, timeout):
        assert headers == {"Authorization": "Bearer token"}
        if url.endswith("/tickets"):
            return Response([{"id": "TX-109", "title": "Fast", "status": "ready_for_test"}])
        if url.endswith("/reviews"):
            return Response([])
        if url.endswith("/feedback"):
            return Response([])
        return Response(SUMMARY)

    mocks = Mock(post=Mock(side_effect=post), get=Mock(side_effect=get))
    monkeypatch.setattr(requests, "post", mocks.post)
    monkeypatch.setattr(requests, "get", mocks.get)
    return mocks


def open_page(page):
    app = AppTest.from_file(APP_PATH, default_timeout=TIMEOUT).run()
    app.text_input[0].set_value("alice")
    app.text_input[1].set_value("secure-password")
    next(item for item in app.button if item.label == "Sign in").click().run()
    app.radio[0].set_value(page).run()
    assert not app.exception
    return app


@pytest.mark.parametrize(("value", "expected"), [
    (None, ["Ticket review", "Monitoring", "History", "Chat"]),
    ("false", ["Ticket review", "Monitoring", "History", "Chat"]),
    ("TRUE", [
        "Ticket review", "Code analysis", "Test generation", "Test explanation",
        "Complete pipeline", "Monitoring", "History", "Chat",
    ]),
])
def test_feature_menu_respects_legacy_flag(api, monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("DISPLAY_LEGACY_POC_FEATURES", raising=False)
    else:
        monkeypatch.setenv("DISPLAY_LEGACY_POC_FEATURES", value)
    app = open_page("Ticket review")
    assert app.radio[0].options == expected
    assert app.radio[0].value == "Ticket review"


def test_invalid_legacy_flag_is_reported(api, monkeypatch):
    monkeypatch.setenv("DISPLAY_LEGACY_POC_FEATURES", "invalid")
    app = AppTest.from_file(APP_PATH, default_timeout=TIMEOUT).run()
    app.text_input[0].set_value("alice")
    app.text_input[1].set_value("secure-password")
    next(item for item in app.button if item.label == "Sign in").click().run()
    assert app.error[0].value == "DISPLAY_LEGACY_POC_FEATURES must be true or false."


def test_review_page_shows_the_question_of_an_ambiguous_ticket(api):
    app = open_page("Ticket review")
    app.text_input[0].set_value("tx-109")
    next(item for item in app.button if item.label == "Request review").click().run()

    assert not app.exception
    assert api.post.call_args.kwargs["json"] == {"ticket_id": "TX-109"}
    assert app.warning[0].value == "What response time is required?"


@pytest.mark.parametrize("mode", ["live", "llm"])
def test_review_page_shows_model_evidence(api, mode):
    review = deepcopy(REVIEW)
    review["report"]["mode"] = mode
    excerpt = "### Responses\n\n| Situation | Status |\n| --- | --- |\n| Invalid | `422` |"
    review["report"]["ticket_assessment"] = {
        "summary": "Clarification needed.",
        "findings": [{
            "category": "contradiction", "criterion_id": "AC-109-1",
            "explanation": "The limit differs.", "question": "Which limit applies?",
            "spec_indices": [0],
            "spec_evidence": [{
                "source": "docs/FUNCTIONAL_SPEC.md", "section": "5.1",
                "version": "1", "line": 12, "content_hash": "abc",
                "excerpt": "Stored snapshot; do not display.",
            }],
        }],
    }
    api.post.side_effect = lambda url, json, headers, timeout: (
        Response({"session_id": "alice", "access_token": "token"})
        if url.endswith("/login") else Response(review, 201)
    )
    original_get = api.get.side_effect
    api.get.side_effect = lambda url, headers, timeout: (
        Response([{"spec_index": 0, "passage": {
            **review["report"]["ticket_assessment"]["findings"][0]["spec_evidence"][0],
            "excerpt": excerpt,
        }}])
        if url.endswith("/evidence") else original_get(url, headers, timeout)
    )
    app = open_page("Ticket review")
    next(item for item in app.button if item.label == "Request review").click().run()
    assert not app.exception
    assert any("**Mode:** live" in item.value for item in app.markdown)
    assert any("5.1" in item.label for item in app.expander)
    assert any(item.value == excerpt for item in app.markdown)
    assert not any(item.value == "Stored snapshot; do not display." for item in app.markdown)
    assert any(item.value == "Which limit applies?" for item in app.warning)
    api.get.side_effect = lambda url, headers, timeout: (
        Response({"detail": "Specification index is unavailable."}, 503)
        if url.endswith("/evidence") else original_get(url, headers, timeout)
    )
    app.run()
    assert any("Specification index is unavailable" in item.value for item in app.error)
    assert not any(item.value == "Stored snapshot; do not display." for item in app.markdown)


def test_feedback_buttons_save_and_restore_model_evidence(api):
    review = deepcopy(REVIEW)
    review["report"]["citations"] = [{
        "section": "5.1", "revision": 1, "heading": "Limit",
        "reason": "Referenced", "text": "The limit is 5.",
    }]
    review["report"]["ticket_assessment"] = {
        "summary": "Check the limit.",
        "findings": [{
            "category": "missing", "explanation": "Missing limit.", "question": "Which?",
            "spec_indices": [0],
            "spec_evidence": [{
                "source": "spec.md", "section": "5.1", "version": "1",
                "line": 12, "content_hash": "abc", "excerpt": "The limit is 5.",
            }],
        }, {
            "category": "missing", "explanation": "Other limit.", "question": "Which?",
            "spec_indices": [1],
            "spec_evidence": [{
                "source": "spec.md", "section": "5.2", "version": "1",
                "line": 20, "content_hash": "abc", "excerpt": "Other evidence.",
            }],
        }],
    }
    votes = {}

    def post(url, json, headers, timeout):
        if url.endswith("/login"):
            return Response({"session_id": "alice", "access_token": "token"})
        if url.endswith("/feedback"):
            key = (json["target_type"], json["finding_index"], json["citation_index"])
            votes[key] = json["helpful"]
            return Response({"saved": True})
        return Response(review, 201)

    def get(url, headers, timeout):
        if url.endswith("/tickets"):
            return Response([])
        if url.endswith("/reviews"):
            return Response([review])
        if url.endswith("/reviews/review-1"):
            return Response(review)
        if url.endswith("/evidence"):
            finding_index = int(url.split("/")[-2])
            finding = review["report"]["ticket_assessment"]["findings"][finding_index]
            return Response([{"spec_index": finding["spec_indices"][0], "passage": finding["spec_evidence"][0]}])
        return Response([
            {
                "target_type": key[0], "finding_index": key[1], "citation_index": key[2],
                "helpful_count": int(value), "not_helpful_count": int(not value),
                "my_vote": value,
            }
            for key, value in votes.items()
        ])

    api.post.side_effect = post
    api.get.side_effect = get
    app = open_page("Ticket review")
    next(item for item in app.button if item.label == "Request review").click().run()
    assert not app.exception
    assert len([item for item in app.button if item.label == "Helpful"]) == 2
    assert not any(item.label.startswith("Specification 5.1 (revision") for item in app.expander)
    next(item for item in app.button if item.key == "feedback-review-1-evidence-1-0-True").click().run()
    assert votes[("evidence", 1, 0)] is True
    assert next(item for item in app.button if item.key == "feedback-review-1-evidence-1-0-True").disabled
    next(item for item in app.button if item.key == "feedback-review-1-evidence-1-0-False").click().run()
    next(item for item in app.button if item.key == "feedback-review-1-evidence-0-0-True").click().run()
    assert votes == {("evidence", 1, 0): False, ("evidence", 0, 0): True}
    assert not app.exception
    app = open_page("Ticket review")
    app.selectbox[0].set_value("review-1").run()
    next(item for item in app.button if item.label == "Load review").click().run()
    assert next(item for item in app.button if item.key == "feedback-review-1-evidence-1-0-False").disabled
    assert next(item for item in app.button if item.key == "feedback-review-1-evidence-0-0-True").disabled
    assert any(item.value == "Your feedback: Not helpful" for item in app.caption)
    assert any(item.value == "Your feedback: Helpful" for item in app.caption)
    assert not app.exception


def test_blocked_review_does_not_claim_ticket_was_not_found(api):
    review = deepcopy(REVIEW)
    review["status"] = "blocked"
    review["report"] = {"summary": "Model assessment failed; see the service log."}
    api.post.side_effect = lambda url, json, headers, timeout: (
        Response({"session_id": "alice", "access_token": "token"})
        if url.endswith("/login") else Response(review, 201)
    )
    app = open_page("Ticket review")
    next(item for item in app.button if item.label == "Request review").click().run()
    assert not app.exception
    assert any(item.value == "TX-109" for item in app.subheader)
    assert not any("no ticket found" in item.value for item in app.subheader)
    assert app.error[0].value == "Model assessment failed; see the service log."


def test_monitoring_page_does_not_invent_a_cost(api):
    app = open_page("Monitoring")

    assert {item.label: item.value for item in app.metric}["Estimated cost"] == "unknown"
    cards = [item for item in app.get("flex_container") if item.proto.flex_container.border]
    assert len(cards) == 4
    assert [item.label for item in cards[0].metric] == [
        "Requests", "Model calls", "Tokens (in / out)", "Estimated cost"
    ]
    assert [card.subheader[0].value for card in cards[1:]] == [
        "RAG retrieval", "Requests by route", "Reviews by status"
    ]


def test_monitoring_page_shows_retrieval_metrics(api):
    summary = deepcopy(SUMMARY)
    summary["rag"] = {
        "searches": 3, "empty": 1, "errors": 1, "fallbacks": 2,
        "returned_passages": 2,
        "average_ms": 12.5,
        "by_kind": [
            {"kind": "spec", "searches": 2, "empty": 1, "errors": 0, "fallbacks": 2,
             "returned_passages": 2, "average_ms": 10.0},
            {"kind": "test", "searches": 1, "empty": 0, "errors": 1, "fallbacks": 0,
             "returned_passages": 0, "average_ms": 17.5},
        ],
    }
    api.get.side_effect = lambda url, headers, timeout: Response(summary)
    app = open_page("Monitoring")

    metrics = {item.label: item.value for item in app.metric}
    assert metrics["Searches"] == "3"
    assert metrics["Empty searches"] == "1"
    assert metrics["Lexical fallbacks"] == "2"
    assert metrics["Search errors"] == "1"
    assert metrics["Average search latency"] == "12.5 ms"
    assert any("before workflow selection and validation" in item.value for item in app.caption)


def test_expired_token_returns_to_sign_in(api):
    app = AppTest.from_file(APP_PATH, default_timeout=TIMEOUT).run()
    app.text_input[0].set_value("alice")
    app.text_input[1].set_value("secure-password")
    next(item for item in app.button if item.label == "Sign in").click().run()
    api.get.side_effect = lambda url, headers, timeout: Response({"detail": "x"}, 401)
    app.radio[0].set_value("Monitoring").run()

    assert "token" not in app.session_state
