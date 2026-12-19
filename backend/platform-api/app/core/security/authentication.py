import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config.settings import settings
from app.core.security.context import ExecutionContext

bearer = HTTPBearer(auto_error=False)


async def get_current_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> ExecutionContext:
    """
    Identify the user from their Open WebUI session token.

    When a tool server uses the "Session" auth type, Open WebUI sends the
    user's own token as "Authorization: Bearer <token>". The token is signed
    with Open WebUI's WEBUI_SECRET_KEY (HS256), so JWT_SECRET must hold the
    same value. The user id is in the "id" claim.
    """
    if credentials is None:
        raise HTTPException(status_code=401, detail="missing user token")

    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="token expired")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid token")

    user_id = payload.get("id")
    if not user_id or payload.get("typ", "session") != "session":
        raise HTTPException(status_code=401, detail="invalid token")

    return ExecutionContext(user_id=str(user_id), role="user")
