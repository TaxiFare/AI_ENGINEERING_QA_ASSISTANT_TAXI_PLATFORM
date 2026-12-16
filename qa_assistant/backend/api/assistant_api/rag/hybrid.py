"""Experimental lexical and local TEI retrieval combined with reciprocal rank fusion."""

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from threading import Lock
from typing import Protocol

import requests

from backend.api.assistant_api.rag.index import check_filters
from backend.api.assistant_api.rag.models import (
    Chunk,
    ChunkKind,
    Passage,
    Retriever,
    as_kinds,
)
from backend.api.assistant_api.store.documents import refuse_held_out

RRF_K = 60
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class SpecCorpus(Protocol):
    def current_spec_chunks(self) -> list[Chunk]: ...


class Embeddings(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...
    def signature(self) -> str: ...


class TEIError(Exception):
    pass


class TEIEmbeddings:
    def __init__(self, base_url: str, dimensions: int):
        self._base_url = base_url.rstrip("/")
        self._dimensions = dimensions

    def info(self) -> dict:
        try:
            response = requests.get(f"{self._base_url}/info", timeout=(5, 10))
            response.raise_for_status()
            info = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise TEIError("The local TEI embedding service is unavailable.") from exc
        if not isinstance(info, dict) or not isinstance(info.get("model_id"), str):
            raise TEIError("TEI returned invalid model metadata.")
        return info

    def signature(self) -> str:
        info = self.info()
        return json.dumps(
            {name: info.get(name) for name in (
                "model_id", "model_sha", "model_dtype", "model_type", "max_input_length"
            )},
            sort_keys=True,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            response = requests.post(
                f"{self._base_url}/embed",
                json={"inputs": texts, "truncate": True},
                timeout=(5, 120),
            )
            response.raise_for_status()
            values = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise TEIError("The local TEI embedding service could not process the request.") from exc
        if not isinstance(values, list) or len(values) != len(texts):
            raise TEIError("TEI returned an unexpected number of embeddings.")
        vectors = []
        for value in values:
            if (
                not isinstance(value, list)
                or len(value) != self._dimensions
                or any(
                    isinstance(item, bool)
                    or not isinstance(item, (int, float))
                    or not math.isfinite(item)
                    for item in value
                )
            ):
                raise TEIError("TEI returned an invalid embedding.")
            magnitude = math.sqrt(sum(item * item for item in value))
            if not math.isfinite(magnitude) or magnitude == 0:
                raise TEIError("TEI returned a zero or invalid embedding.")
            vectors.append([item / magnitude for item in value])
        return vectors


class HybridRetriever:
    """Fuse the existing lexical ranking with cosine-ranked spec chunks."""

    def __init__(self, lexical: Retriever, corpus: SpecCorpus, embeddings: Embeddings):
        self._lexical = lexical
        self._corpus = corpus
        self._embeddings = embeddings
        self._vectors: dict[str, tuple[str, list[float]]] = {}
        self._signature: str | None = None
        self._lock = Lock()

    def search_lexical(
        self,
        query: str,
        *,
        k: int = 5,
        kind: ChunkKind | Iterable[ChunkKind] | None = None,
        filters: Mapping[str, str] | None = None,
    ) -> list[Passage]:
        return self._lexical.search(query, k=k, kind=kind, filters=filters)

    def _document_vectors(self, chunks: list[Chunk]) -> dict[str, list[float]]:
        with self._lock:
            signature = self._embeddings.signature()
            if signature != self._signature:
                self._vectors.clear()
                self._signature = signature
            fingerprints = {
                chunk.id: hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()
                for chunk in chunks
            }
            if len(fingerprints) != len(chunks):
                raise ValueError("The specification index contains duplicate chunk identities.")
            changed = [
                chunk for chunk in chunks
                if chunk.id not in self._vectors
                or self._vectors[chunk.id][0] != fingerprints[chunk.id]
            ]
            for chunk in changed:
                refuse_held_out(chunk.source, chunk.text)
            for start in range(0, len(changed), 16):
                batch = changed[start:start + 16]
                vectors = self._embeddings.embed([chunk.text for chunk in batch])
                if len(vectors) != len(batch):
                    raise ValueError("The embedding service returned an unexpected vector count.")
                for chunk, vector in zip(batch, vectors, strict=True):
                    self._vectors[chunk.id] = (fingerprints[chunk.id], vector)
            self._vectors = {
                chunk_id: value for chunk_id, value in self._vectors.items()
                if chunk_id in fingerprints
            }
            return {chunk_id: self._vectors[chunk_id][1] for chunk_id in fingerprints}

    def search(
        self,
        query: str,
        *,
        k: int = 5,
        kind: ChunkKind | Iterable[ChunkKind] | None = None,
        filters: Mapping[str, str] | None = None,
    ) -> list[Passage]:
        kinds = as_kinds(kind)
        forwarded_kind = kind if kind is None or isinstance(kind, ChunkKind) else kinds
        lexical = self.search_lexical(query, k=k, kind=forwarded_kind, filters=filters)
        if kinds != (ChunkKind.SPEC,) or k <= 0:
            return lexical
        selected = check_filters(filters)
        chunks = [
            chunk for chunk in self._corpus.current_spec_chunks()
            if all(str(getattr(chunk, name)) == value for name, value in selected.items())
        ]
        if not chunks:
            if lexical:
                raise ValueError("The specification index changed during retrieval.")
            return []
        by_id = {chunk.id: chunk for chunk in chunks}
        for passage in lexical:
            current = by_id.get(passage.chunk.id)
            if current is None or current.text != passage.chunk.text:
                raise ValueError("The specification index changed during retrieval.")

        vectors = self._document_vectors(chunks)
        refuse_held_out("query", query)
        query_vectors = self._embeddings.embed([QUERY_PREFIX + query])
        if len(query_vectors) != 1:
            raise ValueError("The embedding service returned an unexpected vector count.")
        query_vector = query_vectors[0]
        if any(len(vector) != len(query_vector) for vector in vectors.values()):
            raise ValueError("Document and query embeddings have different dimensions.")
        dense = sorted(
            chunks,
            key=lambda chunk: (
                -sum(a * b for a, b in zip(query_vector, vectors[chunk.id], strict=True)),
                chunk.id,
            ),
        )[:k]

        scores: dict[str, float] = {}
        for ranked in ([item.chunk for item in lexical], dense):
            for rank, chunk in enumerate(ranked, 1):
                scores[chunk.id] = scores.get(chunk.id, 0.0) + 1 / (RRF_K + rank)
        ranked_ids = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:k]
        return [Passage(chunk=by_id[chunk_id], score=scores[chunk_id]) for chunk_id in ranked_ids]
