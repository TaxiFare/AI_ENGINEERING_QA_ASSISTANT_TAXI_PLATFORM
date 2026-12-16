import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from backend.api.assistant_api.observability.llm import (
    LLMMetricsHandler,
    configured_prices,
)
from backend.api.assistant_api.observability.metrics import Metrics
from backend.api.assistant_api.observability.rag import InstrumentedRetriever
from backend.api.assistant_api.rag.models import Chunk, ChunkKind, Passage

USAGE = {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500}


def call(metrics, prices):
    model = GenericFakeChatModel(
        messages=iter([AIMessage(content="hello", usage_metadata=USAGE)]),
        callbacks=[LLMMetricsHandler(metrics, "fake", prices)],
    )
    model.invoke("hi")
    return metrics.summary()["llm"]


def test_tokens_latency_and_cost_are_recorded():
    llm = call(Metrics(), (2.0, 4.0))

    assert (llm["calls"], llm["errors"]) == (1, 0)
    assert (llm["input_tokens"], llm["output_tokens"]) == (1000, 500)
    assert llm["cost_usd"] == pytest.approx(0.004)
    assert llm["average_ms"] is not None


def test_cost_is_unknown_without_configured_prices():
    llm = call(Metrics(), None)

    assert llm["cost_usd"] is None
    assert llm["unpriced_calls"] == 1


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, None),
        ({"LLM_INPUT_COST_PER_MTOK": "1"}, None),
        ({"LLM_INPUT_COST_PER_MTOK": "<price>", "LLM_OUTPUT_COST_PER_MTOK": "2"}, None),
        ({"LLM_INPUT_COST_PER_MTOK": "-1", "LLM_OUTPUT_COST_PER_MTOK": "2"}, None),
        ({"LLM_INPUT_COST_PER_MTOK": "0.5", "LLM_OUTPUT_COST_PER_MTOK": "2"}, (0.5, 2.0)),
    ],
)
def test_prices_come_only_from_configuration(env, expected):
    assert configured_prices(env) == expected


def call_with_metadata(metrics, metadata):
    model = GenericFakeChatModel(
        messages=iter(
            [AIMessage(content="hello", usage_metadata=USAGE, response_metadata=metadata)]
        ),
        callbacks=[LLMMetricsHandler(metrics, "fake", None)],
    )
    model.invoke("hi")
    return metrics.summary()["llm"]


def test_proxy_fallback_is_counted():
    llm = call_with_metadata(
        Metrics(),
        {"model_name": "openai/gpt-oss-120b", "headers": {"X-LiteLLM-Attempted-Fallbacks": "1"}},
    )

    assert llm["fallbacks"] == 1


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"headers": {}},
        {"headers": {"x-litellm-attempted-fallbacks": "0"}},
        {"headers": {"x-litellm-attempted-fallbacks": "not-a-number"}},
    ],
)
def test_calls_without_fallback_are_not_counted(metadata):
    assert call_with_metadata(Metrics(), metadata)["fallbacks"] == 0


def test_failed_model_calls_are_counted():
    metrics = Metrics()

    def fail():
        raise RuntimeError("provider down")
        yield

    model = GenericFakeChatModel(
        messages=fail(), callbacks=[LLMMetricsHandler(metrics, "fake")]
    )
    with pytest.raises(RuntimeError):
        model.invoke("hi")

    assert metrics.summary()["llm"]["errors"] == 1


def test_retrieval_metrics_count_results_empty_and_errors_without_query_labels():
    passage = Passage(chunk=Chunk(
        key="one", kind=ChunkKind.SPEC, source="spec", version="1",
        content_hash="hash", text="private passage",
    ))

    class Retriever:
        def search(self, query, *, k=5, kind=None, filters=None):
            assert (k, filters) == (3, {"source": "spec"})
            if query == "failure":
                raise ConnectionError("search failed")
            return [passage] if query == "private query" else []

    metrics = Metrics()
    retriever = InstrumentedRetriever(Retriever(), metrics)
    assert retriever.search("private query", k=3, kind=ChunkKind.SPEC, filters={"source": "spec"}) == [passage]
    assert retriever.search("no match", k=3, kind=ChunkKind.SPEC, filters={"source": "spec"}) == []
    with pytest.raises(ConnectionError, match="search failed"):
        retriever.search("failure", k=3, kind=ChunkKind.TEST, filters={"source": "spec"})

    rag = metrics.summary()["rag"]
    assert (rag["searches"], rag["empty"], rag["errors"], rag["returned_passages"]) == (3, 1, 1, 1)
    assert rag["average_ms"] is not None
    by_kind = {item["kind"]: item for item in rag["by_kind"]}
    assert (by_kind["spec"]["searches"], by_kind["spec"]["empty"]) == (2, 1)
    assert by_kind["test"]["errors"] == 1
    rendered = metrics.render().decode()
    assert 'qa_rag_searches_total{kind="spec",outcome="success"} 1.0' in rendered
    assert "private query" not in rendered and "private passage" not in rendered


def test_lexical_fallback_retrieval_is_counted():
    passage = Passage(chunk=Chunk(
        key="fallback", kind=ChunkKind.SPEC, source="spec", version="1",
        content_hash="hash", text="fallback passage",
    ))

    class Retriever:
        def search(self, query, *, k=5, kind=None, filters=None):
            return []

        def search_lexical(self, query, *, k=5, kind=None, filters=None):
            return [passage]

    metrics = Metrics()
    retriever = InstrumentedRetriever(Retriever(), metrics)
    assert retriever.search_lexical("query", kind=ChunkKind.SPEC) == [passage]
    rag = metrics.summary()["rag"]
    assert rag["fallbacks"] == 1
    assert rag["by_kind"][0]["fallbacks"] == 1


def test_retrieval_metrics_have_no_latency_before_any_search():
    rag = Metrics().summary()["rag"]
    assert rag["searches"] == rag["empty"] == rag["errors"] == 0
    assert rag["average_ms"] is None
    assert rag["by_kind"] == []


def test_workflow_factory_instruments_enabled_retrieval(monkeypatch):
    from backend.api.assistant_api.core.config import Settings
    from backend.api.assistant_api.core import clients
    from backend.api.assistant_api.workflow import factory

    class EmptyIndex:
        def search(self, query, *, k, kinds=(), filters=None):
            return []

    metrics = Metrics()
    monkeypatch.setattr(factory, "metrics", metrics)
    monkeypatch.setattr(clients, "create_meili_client", lambda: object())
    monkeypatch.setattr(factory, "MeilisearchIndex", lambda client, uid: EmptyIndex())
    settings = Settings(rag_enabled=True, meili_url="http://localhost:7700", meili_key="key")
    retriever = factory.build_retriever(settings)

    assert retriever.search("test", kind=ChunkKind.SPEC) == []
    assert metrics.summary()["rag"]["empty"] == 1


def test_review_retrieval_is_exposed_in_monitoring_and_prometheus(tmp_path, monkeypatch):
    from backend.api.assistant_api.main import app
    from backend.api.assistant_api.routes import monitoring
    from backend.api.assistant_api.routes.common import get_current_user
    from backend.api.assistant_api.routes.workflow_dependencies import get_services
    from backend.api.assistant_api.workflow.factory import build_services
    from test_rag_ingest import Setup

    setup = Setup(tmp_path)
    assert not setup.ingestor.run().errors
    metrics = Metrics()
    retriever = InstrumentedRetriever(setup.retriever, metrics)
    services = build_services(setup.settings, retriever=retriever)
    monkeypatch.setattr(monitoring, "metrics", metrics)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: "alice")
    monkeypatch.setitem(app.dependency_overrides, get_services, lambda: services)
    client = TestClient(app)

    review = client.post("/reviews", json={"ticket_id": "TX-1"})
    assert review.status_code == 201
    summary = client.get("/monitoring/summary")
    assert summary.status_code == 200
    rag = summary.json()["rag"]
    assert rag["searches"] == 4
    assert {row["kind"]: row["searches"] for row in rag["by_kind"]} == {"spec": 2, "test": 2}
    prometheus = client.get("/metrics")
    assert prometheus.status_code == 200
    assert 'qa_rag_search_duration_seconds_count{kind="spec"} 2.0' in prometheus.text


def test_existing_assistant_endpoints_report_model_usage(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    from langchain_groq import ChatGroq

    from backend.api.assistant_api.main import app
    from backend.api.assistant_api.observability.metrics import metrics
    from backend.api.assistant_api.routes.common import get_current_user

    answer = {"is_optimal": True, "issues": "none", "improvements": "none"}

    def generate(self, messages, stop=None, run_manager=None, **kwargs):
        message = AIMessage(content=json.dumps(answer), usage_metadata=USAGE)
        return ChatResult(generations=[ChatGeneration(message=message)])

    monkeypatch.setattr(ChatGroq, "_generate", generate)
    monkeypatch.setitem(
        app.dependency_overrides, get_current_user, lambda: "metrics_user"
    )
    before = metrics.summary()["llm"]

    response = TestClient(app).post(
        "/analyze", json={"code": "def f(): return 1", "session_id": "metrics_user"}
    )
    after = metrics.summary()["llm"]

    assert response.status_code == 200
    assert after["calls"] == before["calls"] + 1
    assert after["input_tokens"] == before["input_tokens"] + 1000
