from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import APIError
from app.db.session import get_db
from app.models import User

DB = Annotated[Session, Depends(get_db)]
bearer = HTTPBearer(auto_error=False)


def current_user(
    db: DB,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    try:
        if credentials is None or len(credentials.credentials) > 4096:
            raise ValueError()
        claims = jwt.decode(
            credentials.credentials,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["sub", "exp", "iat", "iss", "aud", "jti", "type"]},
        )
        if claims["type"] != "access":
            raise ValueError()
        user = db.get(User, UUID(claims["sub"]))
        if user is None:
            raise ValueError()
        return user
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise APIError(401, "INVALID_ACCESS_TOKEN", "Authentication required") from None


CurrentUser = Annotated[User, Depends(current_user)]


def require_admin(user: CurrentUser) -> User:
    # Role is loaded from PostgreSQL, not accepted from JWT/profile input.
    if user.platform_role != "admin":
        raise APIError(403, "ADMIN_REQUIRED", "Administrator access required")
    return user


def require_owner(owner_id: UUID, user: User) -> None:
    if owner_id != user.id:
        raise APIError(404, "NOT_FOUND", "Resource not found")
