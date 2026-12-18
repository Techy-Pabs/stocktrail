import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import RedirectResponse

from app.core.config import database_warnings, settings
from app.core.errors import ErrorResponse, install_error_handlers
from app.core.logging import configure_logging
from app.docs import examples
from app.docs.text import API_DESCRIPTION, TAGS
from app.routers import auth, customers, health, me, products, returns, sales, stock, suppliers, users

configure_logging(production=settings.is_production)
logger = logging.getLogger("app")
request_logger = logging.getLogger("app.requests")

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("Stocktrail starting", extra={"environment": settings.environment})
    for warning in database_warnings(settings):
        logger.warning(warning)
    yield


# The Swagger docs stay on in production too: they are the live demo
app = FastAPI(
    lifespan=lifespan,
    title="Stocktrail",
    summary="Inventory API for Nigerian community pharmacies",
    description=API_DESCRIPTION,
    version="0.9.0",
    openapi_tags=TAGS,
)

# Every error, from every route, as {"error": {"code", "message", "details"}}
install_error_handlers(app)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """One log line per request: method, path, status and how long it took.
    Never headers (tokens, Idempotency-Key), the query string or the body."""
    started = time.perf_counter()
    status_code = 500  # if the request raises, the error handler answers 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        request_logger.info(
            "%s %s %s",
            request.method,
            request.url.path,
            status_code,
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )


# Every route lives under /api/v1. Declaring 422 here makes the docs show the
# shared error shape instead of FastAPI's default validation error.
api = APIRouter(
    prefix=API_PREFIX,
    responses={422: examples.response("Invalid request (see error.details)", examples.VALIDATION_ERROR, ErrorResponse)},
)
api.include_router(health.router)
api.include_router(auth.router)
api.include_router(me.router)
api.include_router(users.router)
api.include_router(products.router)
api.include_router(suppliers.router)
api.include_router(stock.router)
api.include_router(customers.router)
api.include_router(sales.router)
api.include_router(returns.router)
app.include_router(api)


# Visiting the base URL opens the Swagger page. Hidden from the docs themselves.
@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/docs")
