from fastapi import APIRouter, Depends, Response

from backend.api.assistant_api.observability.metrics import metrics
from backend.api.assistant_api.routes.common import get_current_user

router = APIRouter()


@router.get("/monitoring/summary")
def monitoring_summary(user: str = Depends(get_current_user)):
    return metrics.summary()


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics():
    return Response(content=metrics.render(), headers={"Content-Type": metrics.content_type})
