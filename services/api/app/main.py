from fastapi import APIRouter, FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.errors import install_error_handlers
from app.core.middleware import install_security_middleware
from app.db.session import engine
from app.routers import auth, users


def create_app() -> FastAPI:
    application = FastAPI(title="Universal Wishlist API", version="0.1.0")
    install_error_handlers(application)
    install_security_middleware(application)
    application.include_router(auth.router, prefix="/api/v1")
    application.include_router(users.router, prefix="/api/v1")
    application.include_router(health_router)

    @application.get("/api/v1/capabilities", tags=["capabilities"])
    def capabilities():
        return {
            "email_verification_enabled": settings.email_delivery_enabled,
            "email_invitations_enabled": False,
        }

    return application


health_router = APIRouter(tags=["health"])


@health_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@health_router.get("/ready")
def readiness() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            vector_version = connection.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one_or_none()
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        ) from None

    if vector_version is None:
        raise HTTPException(
            status_code=503,
            detail="Vector extension unavailable",
        )

    return {"status": "ready"}


app = create_app()
