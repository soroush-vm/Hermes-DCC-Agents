from fastapi import APIRouter, Depends

from app.core.security.authentication import get_current_context
from app.core.security.context import ExecutionContext

router = APIRouter(prefix="/api/v1/dcc", tags=["dcc"])


@router.get("/whoami")
async def whoami(ctx: ExecutionContext = Depends(get_current_context)):
    return {
        "user_id": ctx.user_id,
        "role": ctx.role,
    }
