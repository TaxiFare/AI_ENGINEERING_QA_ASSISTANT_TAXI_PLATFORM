"""The retriever used by the workflow and by the evaluation harness."""

from collections.abc import Iterable, Mapping

from backend.api.assistant_api.rag.index import SearchIndex
from backend.api.assistant_api.rag.models import ChunkKind, Passage, as_kinds


class IndexRetriever:
    """Lexical retrieval over current, not deleted chunks of the given kinds."""

    def __init__(self, index: SearchIndex) -> None:
        self._index = index

    def search(
        self,
        query: str,
        *,
        k: int = 5,
        kind: ChunkKind | Iterable[ChunkKind] | None = None,
        filters: Mapping[str, str] | None = None,
    ) -> list[Passage]:
        return self._index.search(query, k=k, kinds=as_kinds(kind), filters=filters)
