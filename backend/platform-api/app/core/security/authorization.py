from fastapi import HTTPException

from app.core.security.context import ExecutionContext


def require_permission(ctx: ExecutionContext, permission: str) -> None:
    if permission not in ctx.permissions:
        raise HTTPException(status_code=403, detail=f"missing permission: {permission}")
