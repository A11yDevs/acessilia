from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    API_INTERNAL_ERROR_DETAIL,
    API_RATE_LIMIT_DETAIL,
    LOG_API_ERROR,
    LOG_API_STARTED,
)
from acessilia_core.logger import logger
from backend.api.limiter import limiter
from backend.api.routes import (
    audit,
    download,
    health,
    history,
    jobs,
    logs,
    metrics,
    operations,
)
from backend.config.process_setup import setup_process
from backend.services.access_log_filter import AccessLogFilter
from backend.services.cleanup_service import periodic_cleanup
from backend.services.download_token_service import limpar_tokens_expirados
from backend.services.queue_service import unified_queue


@asynccontextmanager
async def _lifespan(app: FastAPI):
    from backend.services.runtime_lease import runtime_lease
    from backend.services.shutdown import reset as reset_shutdown

    # A fresh startup forgets a previous shutdown (tests run several lifespans
    # in one process); only the shutdown path sets the signal again.
    reset_shutdown()
    with runtime_lease():
        setup_process(jobs_at_once=unified_queue.max_concurrent)
        from backend.services.model_calls import get_model_calls, shutdown_model_calls
        get_model_calls()
        from acessilia_core.blocking import run_blocking
        from backend.services.history_service import limpar_orfas
        await run_blocking(limpar_orfas)
        from backend.api.worker import recover_pending_jobs
        await recover_pending_jobs()
        unified_queue.start_worker()
        await limpar_tokens_expirados()
        cleanup_task = asyncio.create_task(periodic_cleanup())
        logger.info(t(LOG_API_STARTED))
        access_logger = logging.getLogger("uvicorn.access")
        access_filter = AccessLogFilter()
        access_logger.addFilter(access_filter)
        try:
            yield
        finally:
            # A shutdown is not a job cancellation: mark it before the queue
            # worker stops its callbacks, so they keep their durable state and
            # the next startup can resume them (#407).
            from backend.services.shutdown import begin_shutdown, reset

            begin_shutdown()
            access_logger.removeFilter(access_filter)
            if unified_queue._worker_task is not None:
                unified_queue._worker_task.cancel()
                try:
                    await unified_queue._worker_task
                except asyncio.CancelledError:
                    pass
            cleanup_task.cancel()
            try:
                await cleanup_task
            except asyncio.CancelledError:
                pass
            # Every callback observed the signal; do not leak it into another
            # lifespan started in the same process (the test suite).
            shutdown_model_calls()
            reset()


def create_app() -> FastAPI:
    app = FastAPI(title="Acessilia API", version="1.0.0", lifespan=_lifespan)
    app.state.limiter = limiter

    @app.exception_handler(RateLimitExceeded)
    async def _rate_limit_handler(request: Request, exc: RateLimitExceeded):
        return JSONResponse(
            status_code=429,
            content={"detail": t(API_RATE_LIMIT_DETAIL)},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)

    @app.exception_handler(Exception)
    async def _global_exception_handler(request: Request, exc: Exception):
        route = request.scope.get("route")
        path = getattr(route, "path", "<unmatched>")
        logger.exception(t(LOG_API_ERROR).format(error=exc, path=path))
        return JSONResponse(
            status_code=500,
            content={"detail": t(API_INTERNAL_ERROR_DETAIL)},
        )

    app.include_router(jobs.router, prefix="/api/v1")
    app.include_router(download.router, prefix="/api/v1")
    app.include_router(history.router, prefix="/api/v1")
    app.include_router(health.router, prefix="/api/v1")
    app.include_router(logs.router, prefix="/api/v1")
    app.include_router(metrics.router, prefix="/api/v1")
    app.include_router(operations.router, prefix="/api/v1")
    app.include_router(audit.router, prefix="/api/v1")
    return app


app = create_app()
