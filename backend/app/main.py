
"""
Khoster - FastAPI application entry point.

Provides:
- Application initialization.
- CORS configuration.
- Health and readiness endpoints.
- API documentation.
- Application lifecycle management.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.database import verify_database_connection


# ==========================================
# LOGGING
# ==========================================

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format=(
        "%(asctime)s | %(levelname)s | "
        "%(name)s | %(message)s"
    ),
)

logger = logging.getLogger("khoster")


# ==========================================
# APPLICATION LIFECYCLE
# ==========================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application startup and shutdown."""

    logger.info("Starting %s", settings.app_name)

    yield

    logger.info("Shutting down %s", settings.app_name)


# ==========================================
# FASTAPI APPLICATION
# ==========================================

app = FastAPI(
    title=settings.app_name,
    description="Khoster community download-sharing API.",
    version="1.0.0",
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
    lifespan=lifespan,
)


# ==========================================
# CORS CONFIGURATION
# ==========================================

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=[
        "GET",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS",
    ],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "Origin",
        "X-Request-ID",
    ],
    expose_headers=[
        "X-Request-ID",
    ],
    max_age=600,
)


# ==========================================
# REQUEST ID MIDDLEWARE
# ==========================================

@app.middleware("http")
async def request_id_middleware(
    request: Request,
    call_next,
):
    """Attach a request identifier to each response."""

    import uuid

    request_id = str(uuid.uuid4())
    request.state.request_id = request_id

    response = await call_next(request)

    response.headers["X-Request-ID"] = request_id

    return response


# ==========================================
# GLOBAL ERROR HANDLER
# ==========================================

@app.exception_handler(Exception)
async def unexpected_error_handler(
    request: Request,
    exc: Exception,
):
    """Return a safe error response without leaking internals."""

    request_id = getattr(
        request.state,
        "request_id",
        "unknown",
    )

    logger.exception(
        "Unhandled application error. Request ID: %s",
        request_id,
    )

    return JSONResponse(
        status_code=500,
        content={
            "detail": "An unexpected server error occurred.",
            "request_id": request_id,
        },
    )


# ==========================================
# ROOT ENDPOINT
# ==========================================

@app.get(
    "/",
    tags=["System"],
    summary="Khoster API information",
)
def root():
    """Return basic API information."""

    return {
        "name": settings.app_name,
        "version": app.version,
        "status": "running",
        "documentation": (
            "/docs" if not settings.is_production else None
        ),
    }


# ==========================================
# HEALTH CHECK
# ==========================================

@app.get(
    "/health",
    tags=["System"],
    summary="Application health check",
)
def health():
    """
    Liveness check.

    Returns success when the API process is responding.
    Does not require the database to be available.
    """

    return {
        "status": "healthy",
        "service": "khoster-api",
    }


# ==========================================
# READINESS CHECK
# ==========================================

@app.get(
    "/ready",
    tags=["System"],
    summary="Application readiness check",
)
def readiness():
    """
    Readiness check.

    Verifies that required database connectivity works.
    """

    try:
        verify_database_connection()

    except Exception:
        logger.exception("Database readiness check failed")

        raise HTTPException(
            status_code=503,
            detail="Khoster is not ready.",
        )

    return {
        "status": "ready",
        "database": "connected",
    }


# ==========================================
# API ROUTERS
# ==========================================

# Feature routers will be registered here as they are
# implemented. Keeping their registration in one place
# makes the API easier to maintain and extend.
