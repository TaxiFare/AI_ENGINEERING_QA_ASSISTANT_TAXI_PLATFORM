import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.api.assistant_api.core.logging import configure_logging
from backend.api.assistant_api.observability.http import instrument
from backend.api.assistant_api.observability.metrics import metrics
from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.rag.github_done import GitHubDoneWorker
from backend.api.assistant_api.store.database import Database
from backend.api.assistant_api.routes import (
    analyze,
    chat,
    documents,
    explain_test,
    full_pipeline,
    generate_test,
    github_webhook,
    history,
    monitoring,
    reviews,
    tickets,
)
from backend.api.assistant_api.workflow.github_reviews import GitHubReviewWorker, get_github_review_queue


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    worker = None
    done_worker = None
    if os.getenv("GITHUB_REVIEW_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}:
        worker = GitHubReviewWorker(get_github_review_queue())
        worker.start()
    if (
        os.getenv("RAG_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}
        and os.getenv("GITHUB_PROJECT_STATUS_FIELD_ID", "").strip()
    ):
        settings = Settings.from_env()
        done_worker = GitHubDoneWorker(Database(settings.database_path), settings.database_path)
        done_worker.start()
    try:
        yield
    finally:
        if worker is not None:
            worker.stop()
        if done_worker is not None:
            done_worker.stop()


app = FastAPI(
    title="Assistant API",
    description="API for interacting with the assistant",
    version="1.0.0",
    lifespan=lifespan,
)

instrument(app, metrics)

app.include_router(analyze.router, tags=["Legacy POC Features"])
app.include_router(generate_test.router, tags=["Legacy POC Features"])
app.include_router(explain_test.router, tags=["Legacy POC Features"])
app.include_router(full_pipeline.router, tags=["Legacy POC Features"])
app.include_router(chat.router, tags=["chat"])
app.include_router(history.router, tags=["history"])
app.include_router(tickets.router, tags=["tickets"])
app.include_router(github_webhook.router, tags=["github"])
app.include_router(reviews.router, tags=["reviews"])
app.include_router(documents.router, tags=["documents"])
app.include_router(monitoring.router, tags=["monitoring"])