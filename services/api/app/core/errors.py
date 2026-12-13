from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


def error_response(status: int, code: str, message: str, fields=None):
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "fields": fields or []}},
        headers=headers,
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(APIError)
    async def api_error(request: Request, exc: APIError):
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Never echo bodies, submitted secrets, validator context, or rejected key names.
        fields = [
            {
                "path": list(
                    e["loc"][:-1] if e["type"] == "extra_forbidden" else e["loc"]
                ),
                "message": "Invalid value",
            }
            for e in exc.errors()
        ]
        return error_response(422, "VALIDATION_ERROR", "Invalid request", fields)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if not request.url.path.startswith("/api/v1/"):
            return JSONResponse(
                status_code=exc.status_code, content={"detail": exc.detail}
            )
        return error_response(
            exc.status_code, "HTTP_ERROR", "Request could not be completed"
        )
