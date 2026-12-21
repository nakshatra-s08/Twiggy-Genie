"""FastAPI application entrypoint for Twiggy Genie (Phase 1)."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.eval import router as eval_router
from app.api.profile import router as profile_router
from app.auth.routes import router as auth_router
from app.config import get_settings
from app.database.connection import check_database_connection


def _error_response(
    status_code: int, code: str, message: str, details: object | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details}},
    )


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()

    application = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        description=(
            "Phase 1 backend foundation for Twiggy Genie: PostgreSQL schema, "
            "dataset ingestion, JWT authentication, profile management, and "
            "evaluation-token provisioning."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        code_map = {
            400: "BAD_REQUEST",
            401: "UNAUTHORIZED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            409: "CONFLICT",
            422: "VALIDATION_ERROR",
        }
        code = code_map.get(exc.status_code, "HTTP_ERROR")
        message = exc.detail if isinstance(exc.detail, str) else "Request failed"
        details = None if isinstance(exc.detail, str) else exc.detail
        response = _error_response(exc.status_code, code, message, details)
        if exc.headers:
            for key, value in exc.headers.items():
                response.headers[key] = value
        return response

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized_errors = []
        for err in exc.errors():
            sanitized_errors.append(
                {
                    "loc": list(err.get("loc", ())),
                    "msg": str(err.get("msg", "Invalid value")),
                    "type": str(err.get("type", "validation_error")),
                }
            )
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            "Request validation failed",
            sanitized_errors,
        )

    @application.exception_handler(SQLAlchemyError)
    async def sqlalchemy_exception_handler(
        _request: Request, _exc: SQLAlchemyError
    ) -> JSONResponse:
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "DATABASE_ERROR",
            "An internal database error occurred",
        )

    @application.get("/health", tags=["Health"], summary="Service and database health check")
    def health() -> JSONResponse:
        try:
            check_database_connection()
        except Exception:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "error", "database": "unreachable"},
            )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ok", "database": "connected", "env": settings.app_env},
        )

    application.include_router(auth_router)
    application.include_router(profile_router)
    application.include_router(eval_router)
    return application


app = create_app()
