"""Process metrics for sizing model-call admission and the job queue (#829)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from backend.api.limiter import limiter
from backend.api.observability_auth import require_observability_token
from backend.api.schemas import MetricsResponse
from backend.config.settings import settings
from backend.services.model_call_metrics import model_call_metrics
from backend.services.model_calls import model_call_snapshot
from backend.services.queue_service import unified_queue

router = APIRouter(tags=["metrics"], dependencies=[Depends(require_observability_token)])


@router.get("/metrics", response_model=MetricsResponse)
@limiter.limit("60/minute")
async def metrics(request: Request):
    """Admission occupancy, rejections, retries, degraded objects and queue depth.

    The counters are per process and monotonic until a restart; the gauges are
    the runner's instantaneous snapshot. A multi-replica deployment aggregates
    the same document per instance, as ADR-0033 records. The route stays async
    so the queue snapshot is read on the event loop that mutates it.
    """
    model_calls = model_call_snapshot()
    return MetricsResponse.model_validate({
        "model_calls": model_calls,
        "admission": model_call_metrics.snapshot(),
        "queue": unified_queue.stats(),
        "capacity": {
            # The executor's actual limits, not a settings value that may have
            # changed after the process owner was built.
            "model_call_workers": model_calls["workers"],
            "model_call_max_pending": model_calls["max_pending"],
            "queue_max_concurrent": unified_queue.max_concurrent,
            "vision_concurrency": settings.vision_concurrency,
        },
    })
