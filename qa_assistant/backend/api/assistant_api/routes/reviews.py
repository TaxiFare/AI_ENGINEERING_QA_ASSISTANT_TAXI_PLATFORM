import logging

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from meilisearch.errors import MeilisearchError
from pydantic import BaseModel, Field, ValidationError

from backend.api.assistant_api.domain.models import (
    CitationFeedbackRequest,
    CitationFeedbackSummary,
    FindingEvidence,
    Review,
)
from backend.api.assistant_api.rag.index import MeilisearchIndex
from backend.api.assistant_api.rag.models import ChunkKind
from backend.api.assistant_api.routes.common import get_current_user
from backend.api.assistant_api.routes.workflow_dependencies import (
    get_passage_index,
    get_services,
    request_id,
)
from backend.api.assistant_api.store.reviews import (
    CitationChanged,
    CitationNotFound,
    IdempotencyConflict,
    ReviewNotFound,
)
from backend.api.assistant_api.workflow.factory import Services

router = APIRouter()
logger = logging.getLogger("qa_assistant.workflow")


class ReviewRequest(BaseModel):
    ticket_id: str = Field(pattern=r"^TX-\d{1,6}$", description="Catalogue ticket id")
    issue_number: int | None = Field(default=None, ge=1, description="GitHub issue number")


@router.post("/reviews", response_model=Review, status_code=201)
def create_review(
    body: ReviewRequest,
    response: Response,
    key: str | None = request_id,
    user: str = Depends(get_current_user),
    services: Services = Depends(get_services),
):
    try:
        review, created = services.reviews.request_review(body.ticket_id, user, body.issue_number, key)
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not created:
        response.status_code = 200
    return review


@router.get("/reviews", response_model=list[Review])
def list_reviews(
    user: str = Depends(get_current_user), services: Services = Depends(get_services)
):
    return services.review_store.recent()


@router.get("/reviews/{review_id}", response_model=Review)
def get_review(
    review_id: str,
    user: str = Depends(get_current_user),
    services: Services = Depends(get_services),
):
    review = services.review_store.get(review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    return review


@router.get(
    "/reviews/{review_id}/findings/{finding_index}/evidence",
    response_model=list[FindingEvidence],
)
def get_finding_evidence(
    review_id: str,
    finding_index: int = Path(ge=0),
    user: str = Depends(get_current_user),
    services: Services = Depends(get_services),
    index: MeilisearchIndex = Depends(get_passage_index),
):
    review = services.review_store.get(review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    assessment = review.report.ticket_assessment if review.report else None
    if assessment is None or finding_index >= len(assessment.findings):
        raise HTTPException(status_code=404, detail="Finding not found.")
    finding = assessment.findings[finding_index]
    if finding.spec_indices is None or len(finding.spec_indices) != len(finding.spec_evidence):
        raise HTTPException(status_code=410, detail="This review has no saved source indices.")
    result = []
    for spec_index, expected in zip(finding.spec_indices, finding.spec_evidence, strict=True):
        if expected.chunk_id is None:
            raise HTTPException(status_code=410, detail="This review has no saved source identity.")
        try:
            chunk = index.get(expected.chunk_id)
        except (MeilisearchError, ValidationError) as exc:
            logger.warning("citation_lookup_failed error_type=%s", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Specification index is unavailable.") from exc
        if chunk is None:
            raise HTTPException(status_code=404, detail="Referenced specification passage not found.")
        if (
            chunk.id != expected.chunk_id
            or chunk.kind != ChunkKind.SPEC
            or chunk.source != expected.source
            or chunk.version != expected.version
            or chunk.content_hash != expected.content_hash
            or chunk.section != expected.section
            or chunk.line != expected.line
            or chunk.text[:len(expected.excerpt)] != expected.excerpt
        ):
            raise HTTPException(status_code=409, detail="Indexed specification passage has changed.")
        result.append(FindingEvidence(
            spec_index=spec_index,
            passage=expected.model_copy(update={"excerpt": chunk.text[:len(expected.excerpt)]}),
        ))
    return result


@router.get("/reviews/{review_id}/feedback", response_model=list[CitationFeedbackSummary])
def get_feedback(
    review_id: str,
    user: str = Depends(get_current_user),
    services: Services = Depends(get_services),
):
    try:
        return services.review_store.feedback(review_id, user)
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="Review not found.") from exc


@router.post("/reviews/{review_id}/feedback")
def save_feedback(
    review_id: str,
    body: CitationFeedbackRequest,
    user: str = Depends(get_current_user),
    services: Services = Depends(get_services),
):
    try:
        services.review_store.save_feedback(review_id, user, body)
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="Review not found.") from exc
    except CitationNotFound as exc:
        raise HTTPException(status_code=404, detail="Citation not found in review.") from exc
    except CitationChanged as exc:
        raise HTTPException(
            status_code=409, detail="The citation or finding has changed; reload the review."
        ) from exc
    return {"saved": True}
