from datetime import UTC, datetime
from time import monotonic, sleep

from fastapi import APIRouter, Request, Response

from app.core.config import settings
from app.core.dependencies import DB, CurrentUser
from app.core.errors import APIError
from app.core.middleware import COOKIE_NAMES
from app.core.security import access_token
from app.schemas.auth import (
    ChangePassword,
    EmailInput,
    EnrollmentResponse,
    Login,
    MobileTokenResponse,
    RefreshInput,
    Register,
    TokenResponse,
    UserResponse,
    VerificationConfirm,
)
from app.services import auth, verification

router = APIRouter(prefix="/auth", tags=["authentication"])
COOKIE_PATH = "/api/v1/auth"


def clear_cookie(response: Response):
    response.delete_cookie(
        settings.cookie_name,
        path=COOKIE_PATH,
        secure=settings.secure_cookie,
        httponly=True,
        samesite="lax",
    )


def token_response(response, user, raw, session):
    result = TokenResponse(
        access_token=access_token(user.id),
        expires_in=settings.access_token_seconds,
        user=UserResponse.model_validate(user),
    )
    if session.client_type == "web":
        response.set_cookie(
            settings.cookie_name,
            raw,
            path=COOKIE_PATH,
            secure=settings.secure_cookie,
            httponly=True,
            samesite="lax",
            expires=session.expires_at.astimezone(UTC),
            max_age=max(
                0, int((session.expires_at - datetime.now(UTC)).total_seconds())
            ),
        )
    else:
        result = MobileTokenResponse(**result.model_dump(), refresh_token=raw)
    return result


def get_refresh(request: Request, data: RefreshInput) -> tuple[str | None, str]:
    cookies = [
        request.cookies[name] for name in COOKIE_NAMES if name in request.cookies
    ]
    if len(cookies) > 1 or (cookies and data.refresh_token is not None):
        raise APIError(400, "MIXED_REFRESH_TRANSPORT", "Use one refresh mechanism")
    transport = request.state.auth_transport
    if transport == "web" and data.refresh_token is not None:
        raise APIError(400, "MIXED_REFRESH_TRANSPORT", "Browser sessions use cookies")
    token = (
        request.cookies.get(settings.cookie_name)
        if transport == "web"
        else data.refresh_token
    )
    if token is not None and not 40 <= len(token) <= 256:
        raise APIError(401, "INVALID_REFRESH_TOKEN", "Session is not valid")
    return token, transport


def enrollment_ack(started: float) -> EnrollmentResponse:
    # Small shared timing floor, not a claim of constant-time database operations.
    sleep(max(0, 0.25 - (monotonic() - started)))
    return EnrollmentResponse()


@router.post("/register", status_code=202, response_model=EnrollmentResponse)
def register(data: Register, db: DB):
    started = monotonic()
    if data.invitation_token is not None:
        # Event invitation tables/services are a later milestone; never silently
        # discard context or accept a recipient substitution before validation exists.
        raise APIError(404, "INVITATION_INVALID", "Invitation is not available")
    auth.register(db, data)
    return enrollment_ack(started)


@router.post("/email-verification/confirm", status_code=204)
def confirm_email(data: VerificationConfirm, db: DB):
    verification.confirm(db, data.token.get_secret_value())
    return Response(status_code=204)


@router.post(
    "/email-verification/resend", status_code=202, response_model=EnrollmentResponse
)
def resend_verification(data: EmailInput, db: DB):
    started = monotonic()
    verification.resend(db, str(data.email))
    return enrollment_ack(started)


@router.post("/login", response_model=MobileTokenResponse | TokenResponse)
def login(data: Login, request: Request, response: Response, db: DB):
    if data.client_type != request.state.auth_transport:
        raise APIError(
            400, "TRANSPORT_MISMATCH", "Client transport does not match login"
        )
    user, raw, session = auth.login(
        db, str(data.email), data.password.get_secret_value(), data.client_type
    )
    return token_response(response, user, raw, session)


@router.post("/refresh", response_model=MobileTokenResponse | TokenResponse)
def refresh(data: RefreshInput, request: Request, response: Response, db: DB):
    raw, transport = get_refresh(request, data)
    if raw is None:
        raise APIError(401, "INVALID_REFRESH_TOKEN", "Session is not valid")
    user, token, session = auth.rotate(db, raw, transport)
    return token_response(response, user, token, session)


@router.post("/logout", status_code=204)
def logout(data: RefreshInput, request: Request, db: DB):
    raw, transport = get_refresh(request, data)
    auth.logout(db, raw, transport)
    response = Response(status_code=204)
    if transport == "web":
        clear_cookie(response)
    return response


@router.post("/change-password", status_code=204)
def change_password(data: ChangePassword, user: CurrentUser, db: DB, request: Request):
    auth.change_password(
        db,
        user,
        data.current_password.get_secret_value(),
        data.new_password.get_secret_value(),
    )
    response = Response(status_code=204)
    if request.state.auth_transport == "web":
        clear_cookie(response)
    return response
