"""Measure retrieval without recording queries or result contents."""

import time
from collections.abc import Callable, Iterable, Mapping

from backend.api.assistant_api.observability.metrics import Metrics
from backend.api.assistant_api.rag.models import (
    ChunkKind,
    LexicalFallbackRetriever,
    Passage,
    Retriever,
    as_kinds,
)


class InstrumentedRetriever:
    def __init__(self, retriever: Retriever, metrics: Metrics) -> None:
        self._retriever = retriever
        self._metrics = metrics

    def search(
        self,
        query: str,
        *,
        k: int = 5,
        kind: ChunkKind | Iterable[ChunkKind] | None = None,
        filters: Mapping[str, str] | None = None,
    ) -> list[Passage]:
        return self._run_search(
            self._retriever.search, query, k=k, kind=kind, filters=filters
        )

    def search_lexical(
        self,
        query: str,
        *,
        k: int = 5,
        kind: ChunkKind | Iterable[ChunkKind] | None = None,
        filters: Mapping[str, str] | None = None,
    ) -> list[Passage]:
        if not isinstance(self._retriever, LexicalFallbackRetriever):
            raise RuntimeError("The configured retriever has no lexical fallback.")
        return self._run_search(
            self._retriever.search_lexical,
            query,
            k=k,
            kind=kind,
            filters=filters,
            fallback=True,
        )

    def _run_search(
        self,
        search: Callable[..., list[Passage]],
        query: str,
        *,
        k: int,
        kind: ChunkKind | Iterable[ChunkKind] | None,
        filters: Mapping[str, str] | None,
        fallback: bool = False,
    ) -> list[Passage]:
        kinds = as_kinds(kind)
        label = kinds[0].value if len(kinds) == 1 else "mixed" if kinds else "all"
        forwarded_kind = kind if kind is None or isinstance(kind, ChunkKind) else kinds
        start = time.perf_counter()
        try:
            passages = search(query, k=k, kind=forwarded_kind, filters=filters)
        except Exception:
            self._metrics.rag_searches.labels(label, "error").inc()
            raise
        else:
            outcome = "fallback" if fallback else "success" if passages else "empty"
            self._metrics.rag_searches.labels(label, outcome).inc()
            self._metrics.rag_results.labels(label).observe(len(passages))
            return passages
        finally:
            self._metrics.rag_duration.labels(label).observe(time.perf_counter() - start)
