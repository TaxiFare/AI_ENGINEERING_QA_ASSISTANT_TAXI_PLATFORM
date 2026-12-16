from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from backend.api.assistant_api.routes.common import get_current_user
from backend.api.assistant_api.routes.workflow_dependencies import get_services, maintainer, request_id
from backend.api.assistant_api.store.documents import (
    AuditEvent,
    Document,
    DocumentClass,
    DocumentConflict,
    DocumentDeleted,
    DocumentError,
    DocumentNotFound,
    DocumentResult,
    HeldOutDocument,
    Revision,
)
from backend.api.assistant_api.workflow.factory import Services

router = APIRouter()
MAX_DOCUMENT_CHARACTERS = 200_000
ERROR_STATUS = {
    DocumentNotFound: 404,
    DocumentDeleted: 409,
    DocumentConflict: 409,
    HeldOutDocument: 422,
}


class NewDocument(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    doc_class: DocumentClass
    source: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=MAX_DOCUMENT_CHARACTERS)


class DocumentContent(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_DOCUMENT_CHARACTERS)


def document_failure(error: DocumentError) -> HTTPException:
    return HTTPException(status_code=ERROR_STATUS.get(type(error), 400), detail=str(error))


@router.get("/documents", response_model=list[Document])
def list_documents(
    user: str = Depends(get_current_user), services: Services = Depends(get_services)
):
    return services.documents.all()


@router.post("/documents", response_model=DocumentResult, status_code=201)
def add_document(
    body: NewDocument,
    response: Response,
    key: str | None = request_id,
    user: str = Depends(maintainer),
    services: Services = Depends(get_services),
):
    try:
        result = services.documents.add(**body.model_dump(), actor=user, request_id=key)
    except DocumentError as exc:
        raise document_failure(exc) from exc
    if not result.created:
        response.status_code = 200
    return result


@router.put("/documents/{document_id}", response_model=DocumentResult)
def edit_document(
    document_id: str,
    body: DocumentContent,
    response: Response,
    key: str | None = request_id,
    user: str = Depends(maintainer),
    services: Services = Depends(get_services),
):
    try:
        result = services.documents.edit(document_id, body.content, user, key)
    except DocumentError as exc:
        raise document_failure(exc) from exc
    response.status_code = 201 if result.created else 200
    return result


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(
    document_id: str,
    key: str | None = request_id,
    user: str = Depends(maintainer),
    services: Services = Depends(get_services),
):
    try:
        services.documents.delete(document_id, user, key)
    except DocumentError as exc:
        raise document_failure(exc) from exc


@router.get("/documents/{document_id}/revisions", response_model=list[Revision])
def list_revisions(
    document_id: str,
    user: str = Depends(get_current_user),
    services: Services = Depends(get_services),
):
    try:
        return services.documents.revisions(document_id)
    except DocumentError as exc:
        raise document_failure(exc) from exc


@router.get("/audit", response_model=list[AuditEvent])
def audit_log(
    document_id: str | None = None,
    user: str = Depends(get_current_user),
    services: Services = Depends(get_services),
):
    return services.documents.audit(document_id)
