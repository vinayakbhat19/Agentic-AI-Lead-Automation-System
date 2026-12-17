"""Central API router registration."""

from fastapi import APIRouter

from backend.api.routes.enquiries import router as enquiries_router
from backend.api.routes.follow_ups import router as follow_ups_router
from backend.api.routes.health import router as health_router
from backend.api.routes.leads import router as leads_router
from backend.api.routes.qualification import router as qualification_router
from backend.api.routes.reviews import router as reviews_router
from backend.api.routes.scoring import router as scoring_router
from backend.api.routes.webhooks import router as webhooks_router

# Root-level system routes (e.g. /health)
system_router = APIRouter()
system_router.include_router(health_router)

# Versioned API router for domain endpoints (e.g. /api/v1/...)
api_router = APIRouter()
api_router.include_router(webhooks_router)
api_router.include_router(enquiries_router)
api_router.include_router(leads_router)
api_router.include_router(qualification_router)
api_router.include_router(scoring_router)
api_router.include_router(follow_ups_router)
api_router.include_router(reviews_router)
