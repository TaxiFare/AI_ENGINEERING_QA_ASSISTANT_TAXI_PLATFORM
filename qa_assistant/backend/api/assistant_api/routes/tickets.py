from fastapi import APIRouter, Depends, HTTPException

from backend.adapters.catalog.tickets import CatalogueError
from backend.api.assistant_api.domain.models import Ticket
from backend.api.assistant_api.routes.common import get_current_user
from backend.api.assistant_api.routes.workflow_dependencies import get_services
from backend.api.assistant_api.workflow.factory import Services

router = APIRouter()


@router.get("/tickets", response_model=list[Ticket])
def list_tickets(
    user: str = Depends(get_current_user), services: Services = Depends(get_services)
):
    try:
        return services.tickets.all()
    except CatalogueError as exc:
        raise HTTPException(status_code=503, detail="The ticket catalogue is unavailable.") from exc
