from fastapi import APIRouter

from nexus.api.routes.controls import router as controls_router
from nexus.api.routes.engines import router as engines_router
from nexus.api.routes.files import router as files_router
from nexus.api.routes.schedules import router as schedules_router
from nexus.api.routes.tasks import router as tasks_router
from nexus.api.websocket import router as websocket_router

api_router = APIRouter()


@api_router.get("/health", tags=["health"])
async def health_check() -> dict[str, str]:
	return {"status": "ok"}


api_router.include_router(tasks_router)
api_router.include_router(engines_router)
api_router.include_router(controls_router)
api_router.include_router(files_router)
api_router.include_router(schedules_router)
api_router.include_router(websocket_router)
