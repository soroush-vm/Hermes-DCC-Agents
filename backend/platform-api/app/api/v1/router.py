from fastapi import APIRouter

from app.agents.dcc.api import router as dcc_router

api_router = APIRouter()

api_router.include_router(dcc_router)
