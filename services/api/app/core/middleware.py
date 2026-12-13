from collections import OrderedDict, deque
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.errors import error_response

COOKIE_NAMES = {"wishlist_refresh_dev", "__Secure-wishlist_refresh"}


def install_security_middleware(app: FastAPI) -> None:
    # Per-process guard; production edge limits must complement this behind a proxy.
    buckets: OrderedDict[tuple, deque] = OrderedDict()
    limits = {"login": (10, 60), "change-password": (5, 60)}

    @app.middleware("http")
    async def protect_auth(request: Request, call_next):
        is_api = request.url.path.startswith("/api/v1/")
        if request.method == "POST" and request.url.path.startswith("/api/v1/auth/"):
            if (
                request.headers.get("content-type", "").split(";")[0].strip().lower()
                != "application/json"
            ):
                return error_response(415, "JSON_REQUIRED", "A JSON body is required")
            native = (
                request.headers.get("x-client-type") == "mobile"
                and "origin" not in request.headers
                and "cookie" not in request.headers
                and not any(key.startswith("sec-fetch-") for key in request.headers)
            )
            if not native and (
                request.headers.get("origin") not in settings.cors_origins
                or request.headers.get("x-csrf-protection") != "1"
            ):
                return error_response(
                    403, "CSRF_REJECTED", "Browser request could not be verified"
                )
            request.state.auth_transport = "mobile" if native else "web"
            endpoint = request.url.path.rsplit("/", 1)[-1]
            limit, window = limits.get(endpoint, (60, 60))
            if endpoint == "register":
                limit, window = settings.registration_ip_hourly_limit, 3600
            elif request.url.path == "/api/v1/auth/email-verification/resend":
                limit, window = settings.verification_resend_ip_hourly_limit, 3600
            elif request.url.path == "/api/v1/auth/email-verification/confirm":
                limit, window = settings.verification_confirm_ip_minute_limit, 60
            key = (request.client.host if request.client else "unknown", endpoint)
            now = monotonic()
            bucket = buckets.setdefault(key, deque())
            buckets.move_to_end(key)
            while bucket and bucket[0] <= now - window:
                bucket.popleft()
            if len(bucket) >= limit:
                response = error_response(
                    429, "RATE_LIMITED", "Too many requests; try again later"
                )
                response.headers["Retry-After"] = str(window)
                return response
            bucket.append(now)
            if len(buckets) > 10000:
                buckets.popitem(last=False)
        response = await call_next(request)
        if is_api:
            response.headers["Cache-Control"] = "no-store"
        return response

    # Outer CORS middleware also decorates CSRF/validation error responses.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-CSRF-Protection",
            "X-Client-Type",
        ],
    )
