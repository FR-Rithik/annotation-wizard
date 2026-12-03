"""FastAPI application entrypoint."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import admin, auth, datasets, exports, models, ops, review, runs
from app.core.config import get_settings
from app.core.contracts import API_PREFIX
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger, request_id_var, user_id_var

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        started = time.perf_counter()
        supplied_request_id = request.headers.get("X-Request-Id", "")
        try:
            req_id = str(uuid.UUID(supplied_request_id))
        except ValueError:
            req_id = str(uuid.uuid4())
        tok_req = request_id_var.set(req_id)
        tok_uid = user_id_var.set("-")
        try:
            response = await call_next(request)
            response.headers["X-Request-Id"] = req_id
            user_id_var.set(getattr(request.state, "user_id", "-"))
            logger.info(
                "HTTP request",
                extra={
                    "route": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            return response
        finally:
            request_id_var.reset(tok_req)
            user_id_var.reset(tok_uid)

    register_exception_handlers(app)

    app.include_router(ops.router, prefix=API_PREFIX)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(models.router, prefix=API_PREFIX)
    app.include_router(datasets.router, prefix=API_PREFIX)
    app.include_router(runs.router, prefix=API_PREFIX)
    app.include_router(review.router, prefix=API_PREFIX)
    app.include_router(exports.router, prefix=API_PREFIX)
    app.include_router(admin.router, prefix=API_PREFIX)
    return app


app = create_app()
