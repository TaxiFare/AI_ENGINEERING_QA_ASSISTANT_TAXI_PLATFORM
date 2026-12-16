import pytest
import requests

from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.rag.hybrid import (
    QUERY_PREFIX,
    HybridRetriever,
    TEIEmbeddings,
    TEIError,
)
from backend.api.assistant_api.rag.index import MemoryIndex
from backend.api.assistant_api.rag.models import Chunk, ChunkKind
from backend.api.assistant_api.rag.retriever import IndexRetriever


def spec(key, text, source="docs/spec.md"):
    return Chunk(
        key=key, kind=ChunkKind.SPEC, source=source, version="1",
        content_hash="hash", section=key, text=text,
    )


class FakeEmbeddings:
    def __init__(self):
        self.calls = []
        self.model = "first-model"

    def signature(self):
        return self.model

    def embed(self, texts):
        self.calls.append(texts)
        return [
            [0.0, 1.0] if text.startswith(QUERY_PREFIX) or "semantic" in text
            else [1.0, 0.0]
            for text in texts
        ]


def test_hybrid_fuses_lexical_and_semantic_and_refreshes_cached_documents():
    index = MemoryIndex()
    lexical_chunk = spec("1", "apple lexical")
    semantic_chunk = spec("2", "semantic banana")
    index.upsert([lexical_chunk, semantic_chunk])
    lexical = IndexRetriever(index)
    embeddings = FakeEmbeddings()
    hybrid = HybridRetriever(lexical, index, embeddings)

    assert [item.chunk.key for item in lexical.search("apple", k=2, kind=ChunkKind.SPEC)] == ["1"]
    results = hybrid.search("apple", k=2, kind=ChunkKind.SPEC)
    assert [item.chunk.key for item in results] == ["1", "2"]
    assert results[0].score == pytest.approx(1 / 61 + 1 / 62)
    assert results[1].score == pytest.approx(1 / 61)
    assert embeddings.calls == [
        ["apple lexical", "semantic banana"], [QUERY_PREFIX + "apple"]
    ]

    hybrid.search("apple", k=2, kind=ChunkKind.SPEC)
    assert embeddings.calls[-1] == [QUERY_PREFIX + "apple"]
    assert len(embeddings.calls) == 3
    index.upsert([semantic_chunk.model_copy(update={"text": "semantic changed"})])
    hybrid.search("apple", k=2, kind=ChunkKind.SPEC)
    assert embeddings.calls[-2:] == [["semantic changed"], [QUERY_PREFIX + "apple"]]
    embeddings.model = "replacement-model"
    hybrid.search("apple", k=2, kind=ChunkKind.SPEC)
    assert embeddings.calls[-2:] == [
        ["apple lexical", "semantic changed"], [QUERY_PREFIX + "apple"]
    ]


def test_hybrid_respects_source_filter_and_keeps_test_retrieval_lexical():
    index = MemoryIndex()
    index.upsert([
        spec("1", "apple lexical", "one.md"),
        spec("2", "semantic banana", "two.md"),
        Chunk(key="test", kind=ChunkKind.TEST, source="test.py", version="1",
              content_hash="hash", text="apple test"),
    ])
    embeddings = FakeEmbeddings()
    hybrid = HybridRetriever(IndexRetriever(index), index, embeddings)
    assert [item.chunk.key for item in hybrid.search(
        "apple", k=5, kind=ChunkKind.SPEC, filters={"source": "two.md"}
    )] == ["2"]
    assert embeddings.calls[0] == ["semantic banana"]
    calls = len(embeddings.calls)
    assert [item.chunk.key for item in hybrid.search("apple", kind=ChunkKind.TEST)] == ["test"]
    assert len(embeddings.calls) == calls


def test_dense_only_results_are_deterministic_and_limited():
    index = MemoryIndex()
    chunks = [spec("1", "semantic one"), spec("2", "semantic two")]
    index.upsert(chunks)
    hybrid = HybridRetriever(IndexRetriever(index), index, FakeEmbeddings())
    results = hybrid.search("unmatched", k=1, kind=ChunkKind.SPEC)
    assert [item.chunk.id for item in results] == [min(chunk.id for chunk in chunks)]


def test_retrieval_rejects_an_index_change_between_search_and_snapshot():
    index = MemoryIndex()
    index.upsert([spec("1", "apple")])
    lexical = IndexRetriever(index)

    class ChangedCorpus:
        def current_spec_chunks(self):
            return [spec("1", "changed")]

    hybrid = HybridRetriever(lexical, ChangedCorpus(), FakeEmbeddings())
    with pytest.raises(ValueError, match="index changed"):
        hybrid.search("apple", kind=ChunkKind.SPEC)


def test_embedding_failure_is_not_silently_replaced_by_lexical():
    index = MemoryIndex()
    index.upsert([spec("1", "apple")])

    class BrokenEmbeddings:
        def signature(self):
            return "test"

        def embed(self, texts):
            raise TEIError("TEI unavailable")

    hybrid = HybridRetriever(IndexRetriever(index), index, BrokenEmbeddings())
    with pytest.raises(TEIError, match="TEI unavailable"):
        hybrid.search("apple", kind=ChunkKind.SPEC)


def test_tei_embeds_and_normalizes_batch(monkeypatch):
    seen = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [[3, 4], [0, 2]]

    def post(url, json, timeout):
        seen.append((url, json, timeout))
        return Response()

    monkeypatch.setattr(requests, "post", post)
    result = TEIEmbeddings("http://tei:80", 2).embed(["first", "second"])
    assert result[0] == pytest.approx([0.6, 0.8])
    assert result[1] == pytest.approx([0.0, 1.0])
    assert seen == [(
        "http://tei:80/embed", {"inputs": ["first", "second"], "truncate": True}, (5, 120)
    )]


@pytest.mark.parametrize("value", [
    [], [[1]], [[0, 0]], [[float("nan"), 1]], [[True, 1]],
])
def test_tei_rejects_bad_embeddings(monkeypatch, value):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return value

    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Response())
    with pytest.raises(TEIError):
        TEIEmbeddings("http://tei:80", 2).embed(["text"])


def test_tei_reports_http_errors_and_model_metadata_changes(monkeypatch):
    class Response:
        def __init__(self, value):
            self.value = value

        def raise_for_status(self):
            pass

        def json(self):
            return self.value

    metadata = {"model_id": "first", "model_sha": "abc"}
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Response(metadata))
    tei = TEIEmbeddings("http://tei:80", 2)
    first = tei.signature()
    metadata["model_sha"] = "def"
    assert tei.signature() != first
    metadata.clear()
    with pytest.raises(TEIError, match="metadata"):
        tei.signature()

    def fail(*args, **kwargs):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "post", fail)
    with pytest.raises(TEIError, match="could not process"):
        tei.embed(["text"])


def test_hybrid_configuration_is_opt_in():
    assert not Settings().rag_hybrid_enabled
    with pytest.raises(ValueError, match="RAG_HYBRID_ENABLED"):
        Settings(rag_hybrid_enabled=True)
    settings = Settings(
        rag_enabled=True, rag_hybrid_enabled=True, meili_url="http://meili:7700",
        meili_key="key", tei_url="http://tei:80",
    )
    assert settings.rag_hybrid_enabled
