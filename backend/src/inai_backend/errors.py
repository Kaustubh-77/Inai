"""Problem-details error model (RFC 9457 style) with stable error codes.

Error responses never echo request bodies, tokens or transcript text.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"


class ApiError(Exception):
    """An expected, client-visible error with a stable code."""

    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        detail: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.extra = extra or {}

    def body(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "type": f"https://inai.app/problems/{self.code}",
            "title": self.title,
            "status": self.status,
            "code": self.code,
        }
        if self.detail is not None:
            body["detail"] = self.detail
        body.update(self.extra)
        return body


def not_found() -> ApiError:
    # Identical for "does not exist" and "belongs to another user", so existence is not disclosed.
    return ApiError(404, "not_found", "Not found")


def unauthenticated() -> ApiError:
    return ApiError(401, "unauthenticated", "Authentication required")


def _problem(error: ApiError) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
    return JSONResponse(
        error.body(), status_code=error.status, media_type=PROBLEM_JSON, headers=headers
    )


def install_error_handlers(app: FastAPI) -> None:
    async def handle_api_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ApiError)
        return _problem(exc)

    async def handle_validation(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)
        # Report field locations and error types only, never the submitted values.
        fields = [
            {"loc": [str(p) for p in err.get("loc", ())], "type": str(err.get("type", ""))}
            for err in exc.errors()
        ]
        return _problem(
            ApiError(422, "validation_error", "Request validation failed", extra={"errors": fields})
        )

    async def handle_http(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StarletteHTTPException)
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _problem(ApiError(exc.status_code, code, str(exc.detail)))

    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(RequestValidationError, handle_validation)
    app.add_exception_handler(StarletteHTTPException, handle_http)
