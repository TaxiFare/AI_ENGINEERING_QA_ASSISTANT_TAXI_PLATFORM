"""Wire the workflow from settings."""

from collections.abc import Callable
from dataclasses import dataclass

from backend.adapters.catalog.tickets import CatalogueTicketSource
from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.core.sources import SourceReader
from backend.api.assistant_api.domain.models import ReviewStatus
from backend.api.assistant_api.observability.metrics import metrics
from backend.api.assistant_api.observability.rag import InstrumentedRetriever
from backend.api.assistant_api.rag.index import MeilisearchIndex
from backend.api.assistant_api.rag.models import Retriever
from backend.api.assistant_api.rag.retriever import IndexRetriever
from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.store.documents import DocumentStore
from backend.api.assistant_api.store.reviews import ReviewStore
from backend.api.assistant_api.workflow.assessment import Assessor
from backend.api.assistant_api.workflow.service import SPEC_SOURCE, ReviewService


@dataclass(frozen=True)
class Services:
    settings: Settings
    tickets: CatalogueTicketSource
    reviews: ReviewService
    review_store: ReviewStore
    documents: DocumentStore


def build_reader(settings: Settings) -> SourceReader:
    """The only files the workflow and the ingestion may read.

    Held-out data is not part of the list.
    """
    return SourceReader(
        [
            settings.sut_path / SPEC_SOURCE,
            settings.sut_path / "tests",
            settings.catalogue_path / "tabular_data",
            settings.catalogue_path / "source_documents",
        ]
    )


def build_retriever(settings: Settings) -> Retriever | None:
    """Build the configured retriever over the Meilisearch index."""
    if not settings.rag_enabled:
        return None
    from backend.api.assistant_api.core.clients import create_meili_client

    index = MeilisearchIndex(create_meili_client(), settings.meili_index)
    retriever: Retriever = IndexRetriever(index)
    if settings.rag_hybrid_enabled:
        from backend.api.assistant_api.rag.hybrid import HybridRetriever, TEIEmbeddings

        if settings.tei_url is None:
            raise ValueError("RAG_HYBRID_ENABLED requires TEI_URL")
        retriever = HybridRetriever(retriever, index, TEIEmbeddings(settings.tei_url, settings.embed_dim))
    return InstrumentedRetriever(retriever, metrics)


def build_services(
    settings: Settings,
    on_finished: Callable[[ReviewStatus], None] = lambda status: None,
    retriever: Retriever | None = None,
    assessor: Assessor | None = None,
) -> Services:
    reader = build_reader(settings)
    database = Database(settings.database_path)
    tickets = CatalogueTicketSource(settings.catalogue_path, reader)
    review_store = ReviewStore(database)
    documents = DocumentStore(database)
    if assessor is None and settings.llm_review_enabled:
        from backend.api.assistant_api.agents.ticket_review_agent import LLMAssessor
        from backend.api.assistant_api.core.llm import get_llm

        assessor = LLMAssessor(
            get_llm(settings),
            retry_model=(
                get_llm(settings, bypass_cache=True)
                if settings.proxy_url is not None
                else None
            ),
        )
    reviews = ReviewService(
        tickets=tickets,
        reviews=review_store,
        documents=documents,
        reader=reader,
        sut_path=settings.sut_path,
        sut_revision=settings.sut_revision,
        on_finished=on_finished,
        retriever=retriever if retriever is not None else build_retriever(settings),
        assessor=assessor,
    )
    return Services(settings, tickets, reviews, review_store, documents)
