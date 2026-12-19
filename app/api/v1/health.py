"""Application liveness route."""

from fastapi import APIRouter

from app.core.config import get_settings
from app.schemas.health import HealthResponse

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Check application liveness",
    description="Returns application metadata when the API is running. Does not check database readiness.",
)
def health() -> HealthResponse:
    """Report application liveness without accessing external resources."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        app_name=settings.app_name,
        app_version=settings.app_version,
        environment=settings.environment,
    )
