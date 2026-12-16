import pytest

from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.domain.models import ReviewStatus
from backend.api.assistant_api.observability.metrics import Metrics
from backend.api.assistant_api.observability.rag import InstrumentedRetriever
from backend.api.assistant_api.rag.hybrid import HybridRetriever, TEIError
from backend.api.assistant_api.rag.models import ChunkKind
from backend.api.assistant_api.workflow.factory import build_services

from test_rag_ingest import Setup


class FailingRetriever:
    def search(self, query, *, k=5, kind=None, filters=None):
        raise ConnectionError("search service down")


@pytest.fixture
def setup(tmp_path):
    prepared = Setup(tmp_path)
    prepared.ingestor.run()
    return prepared


def review(setup, retriever, ticket="TX-1"):
    services = build_services(setup.settings, retriever=retriever)
    return services.reviews.request_review(ticket, "alice")[0]


def test_reports_carry_candidate_passages_with_their_origin(setup):
    result = review(setup, setup.retriever)
    criterion = next(c for c in result.report.criteria if c.criterion_id == "AC-1-2")

    spec = criterion.retrieved_spec[0]
    assert (spec.kind, spec.section, spec.version) == ("spec", "1.1", "1")
    assert spec.content_hash and spec.excerpt
    test = criterion.candidate_tests[0]
    assert (test.source, test.symbol, test.sha) == ("tests/test_shop.py", "test_five_items", "abc123")
    assert any("not evidence" in note for note in result.report.notes)


def test_retrieval_does_not_change_the_review_outcome(setup):
    with_rag = review(setup, setup.retriever)
    without = review(setup, None)

    assert with_rag.status == without.status == ReviewStatus.AWAITING_ASSESSMENT
    assert {c.status for c in with_rag.report.criteria} == {"uncertain"}


def test_without_a_retriever_the_report_is_unchanged(setup):
    result = review(setup, None)

    assert all(not c.retrieved_spec and not c.candidate_tests for c in result.report.criteria)
    assert not any("candidates" in note for note in result.report.notes)


def test_a_failing_search_does_not_block_the_review(setup):
    result = review(setup, FailingRetriever())

    assert result.status == ReviewStatus.AWAITING_ASSESSMENT
    assert any("Retrieval is unavailable" in note for note in result.report.notes)
    assert "search service down" not in " ".join(result.report.notes)


def test_tei_failure_falls_back_to_lexical_retrieval(setup):
    class BrokenEmbeddings:
        def signature(self):
            return "test-model"

        def embed(self, texts):
            raise TEIError("TEI unavailable")

    metrics = Metrics()
    hybrid = HybridRetriever(setup.retriever, setup.index, BrokenEmbeddings())
    retriever = InstrumentedRetriever(hybrid, metrics)
    result = review(setup, retriever)

    assert result.status == ReviewStatus.AWAITING_ASSESSMENT
    assert all(criterion.retrieved_spec for criterion in result.report.criteria)
    assert any("lexical-only results were used" in note for note in result.report.notes)
    assert metrics.summary()["rag"]["fallbacks"] > 0


def test_an_ambiguous_criterion_still_asks_for_a_clarification(setup):
    result = review(setup, setup.retriever, ticket="TX-2")

    assert result.status == ReviewStatus.AWAITING_CLARIFICATION
    assert result.report.criteria[0].question


def test_retrieval_needs_the_search_service_to_be_configured():
    with pytest.raises(ValueError, match="RAG_ENABLED"):
        Settings(rag_enabled=True)
    assert Settings().rag_enabled is False


def test_rag_is_off_unless_enabled_in_the_environment(monkeypatch):
    monkeypatch.setenv("LLM_REVIEW_ENABLED", "false")
    for value, expected in [("", False), ("false", False), ("true", True), ("1", True)]:
        monkeypatch.setenv("RAG_ENABLED", value)
        monkeypatch.setenv("MEILI_URL", "http://localhost:7700")
        monkeypatch.setenv("MEILI_KEY", "k" * 20)
        assert Settings.from_env().rag_enabled is expected
