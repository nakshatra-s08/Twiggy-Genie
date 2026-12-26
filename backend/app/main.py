"""FastAPI application entrypoint for Twiggy Genie (Phases 1 & 2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import re
import traceback

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.routing import Route

from app.agent.routes import router as agent_router
from app.api.cart import router as cart_router
from app.api.eval import router as eval_router
from app.api.orders import router as orders_router
from app.api.profile import router as profile_router
from app.api.restaurant_ops import router as restaurant_ops_router
from app.api.restaurants import router as restaurants_router
from app.auth.routes import router as auth_router
from app.commerce.errors import CommerceError
from app.config import get_settings
from app.database.connection import check_database_connection
from app.delivery.router import router as delivery_router
from app.mcp.server import build_mcp_asgi_app, create_mcp_server
from app.payments.router import router as payments_router

logger = logging.getLogger("twiggy.db")

_REDACTED_URL_RE = re.compile(r"(postgres(?:ql)?(?:\+\w+)?://)[^\s@]+@", re.IGNORECASE)
_REDACTED_SECRET_RE = re.compile(
    r"(password|passwd|secret|token|authorization|api[_-]?key)\s*[:=]\s*[^\s,;]+",
    re.IGNORECASE,
)


def _sanitize_db_error_message(raw: str) -> str:
    """Strip credentials, URLs, and parameter values from DB error messages."""
    first_line = raw.splitlines()[0].strip() if raw else ""
    first_line = _REDACTED_URL_RE.sub(r"\1[REDACTED]@", first_line)
    first_line = _REDACTED_SECRET_RE.sub(r"\1=[REDACTED]", first_line)
    return first_line[:300]


def _format_safe_sqlalchemy_log(request: Request, exc: SQLAlchemyError) -> str:
    """Format class, DBAPI orig error, path, and frame traceback without SQL parameters."""
    orig = getattr(exc, "orig", None)
    orig_type = type(orig).__name__ if orig is not None else "None"
    safe_detail = _sanitize_db_error_message(str(orig) if orig is not None else "")
    tb_frames = "".join(traceback.format_tb(exc.__traceback__)).strip()
    header = (
        f"Database error on {request.method} {request.url.path}: "
        f"exc={type(exc).__name__} orig={orig_type}"
    )
    if safe_detail:
        header += f" detail={safe_detail!r}"
    if tb_frames:
        return f"{header}\n{tb_frames}"
    return header


def _error_response(
    status_code: int, code: str, message: str, details: object | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details}},
    )


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance with mounted /mcp server."""
    settings = get_settings()
    mcp_server = create_mcp_server()
    mcp_asgi_app = build_mcp_asgi_app(mcp_server)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp_server.session_manager.run():
            yield

    application = FastAPI(
        title="Twiggy Genie API",
        version="0.3.0",
        description=(
            "Twiggy Genie modular monolith: PostgreSQL catalogue, JWT authentication, "
            "commerce engine, Streamable HTTP MCP server at /mcp, and Gemini-powered "
            "Genie streaming AI agent."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    application.state.mcp_server = mcp_server

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(CommerceError)
    async def commerce_exception_handler(_request: Request, exc: CommerceError) -> JSONResponse:
        return _error_response(exc.status_code, exc.code, exc.message, exc.details)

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
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        logger.error("%s", _format_safe_sqlalchemy_log(request, exc))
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

    # Register REST routers (Phases 1, 2, 3, 6 & 7)
    application.include_router(auth_router)
    application.include_router(profile_router)
    application.include_router(eval_router)
    application.include_router(restaurants_router)
    application.include_router(cart_router)
    application.include_router(orders_router)
    application.include_router(restaurant_ops_router)
    application.include_router(delivery_router)
    application.include_router(agent_router)
    application.include_router(payments_router)

    # Register exact /mcp Streamable HTTP endpoint (no 307 redirect on POST /mcp)
    application.router.routes.append(
        Route(
            "/mcp",
            endpoint=mcp_asgi_app,
            methods=["GET", "POST", "DELETE", "OPTIONS"],
        )
    )
    application.router.routes.append(
        Route(
            "/mcp/",
            endpoint=mcp_asgi_app,
            methods=["GET", "POST", "DELETE", "OPTIONS"],
        )
    )

    return application


app = create_app()
