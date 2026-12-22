"""FastAPI entry point for the Acme backend."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.health import router as health_router
from app.api.v1.identity import router as identity_router
from app.api.v1.sessions import router as sessions_router
from app.api.v1.conversations import router as conversations_router
from app.api.v1.tasks import router as tasks_router
from app.api.v1.approvals import router as approvals_router
from app.core.logging import setup_logging

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Configure application logging at startup."""
    setup_logging()
    logger.info("Application startup")
    yield


app = FastAPI(title="Acme Technologies Workflow API", version="0.1.0", lifespan=lifespan)
app.include_router(health_router)
app.include_router(identity_router)
app.include_router(sessions_router)
app.include_router(conversations_router)
app.include_router(tasks_router)
app.include_router(approvals_router)
