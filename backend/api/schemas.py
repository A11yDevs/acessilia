from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class UploadResponse(BaseModel):
    task_id: str
    job_token: str
    position: int
    message: str


class CancelResponse(BaseModel):
    task_id: str
    status: str
    remote_cancellation: str | None = None


class JobStatus(BaseModel):
    task_id: str
    arquivo: str
    status: str
    progresso: float
    etapa_atual: str
    erros: list[str] = Field(default_factory=list)
    avisos: list[str] = Field(default_factory=list)
    download_url: str | None = None
    email_delivery: str | None = None
    criado_em: float | None = None
    fim: float | None = None
    cancellation_requested_at: float | None = None
    cancellation_elapsed_seconds: int | None = None
    remote_cancellation: str | None = None


class DownloadFormat(BaseModel):
    ext: str
    label: str
    size: str
    url: str


class DownloadInfo(BaseModel):
    filename: str
    stem: str
    criado_em: str | None = None
    formats: list[DownloadFormat]


class HistoryItem(BaseModel):
    task_id: str
    arquivo: str
    extensao: str
    status: str
    modo: str
    pipeline: str
    erro: str
    resultado_resumo: str
    tempo_segundos: float
    criado_em: str | None = None
    concluido_em: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class StatsResponse(BaseModel):
    total: int
    sucesso: int
    erros: int
    tempo_medio_segundos: float


class HealthResponse(BaseModel):
    status: str
    model_client: str
    model_name: str
    model_reachable: bool
    queue_size: int
    git_commit: str = ""
    image_tag: str = ""
    container_id: str = ""
    image_digest: str = ""
    ghcr_latest_sha: str = ""
    last_check: str = ""
    last_update: str = ""
    update_available: bool = False
    #: True when the auto-updater's last check is too old to trust; up_to_date is
    #: then false, since nothing confirms the running image is still the latest.
    update_check_stale: bool = False
    up_to_date: bool = False


class ModelCallSnapshot(BaseModel):
    #: Instantaneous occupancy; the counters below are monotonic per process.
    active: int
    pending: int
    abandoned: int
    rejections: int
    expirations: int
    closed: bool
    workers: int
    max_pending: int
    submitted: int
    admitted: int
    completed: int
    failed: int
    #: Seconds since this executor owner started counting. A reset identifies
    #: a new owner generation; the endpoint never creates one just to read.
    uptime_seconds: float
    #: Capacity pressure separated from shutdown, so a deploy does not look
    #: like an admission problem (#829).
    rejected_capacity: int
    rejected_closed: int
    #: Cumulative outcomes for a call whose reservation was abandoned or that
    #: received ``ModelCallClosed`` (#974). ``abandoned_total`` counts worker
    #: reservations still active when a running timeout, caller cancellation or
    #: shutdown abandoned them; it is not limited to inference that started.
    #: ``cancelled_total`` counts caller cancellations, including pending calls
    #: that never held a reservation, so it is not a subset of
    #: ``abandoned_total``. ``closed_total`` counts calls that actually received
    #: ``ModelCallClosed``: a submission after close, or a pending/active call
    #: closed by shutdown; an already terminal call is not counted.
    abandoned_total: int
    cancelled_total: int
    closed_total: int


class AdmissionMetricsSnapshot(BaseModel):
    #: Seconds since the process started counting, not a wall-clock timestamp.
    uptime_seconds: float
    admission_retries: int
    admission_retry_recovered: int
    retries_by_kind: dict[str, int]
    recovered_by_kind: dict[str, int]
    deferred_steps: int
    deferred_targets: int
    deferred_by_method: dict[str, int]
    deferred_by_kind: dict[str, int]
    degraded_targets: int
    degraded_by_kind: dict[str, int]
    degraded_by_reason: dict[str, int]


class QueueSnapshot(BaseModel):
    queued: int
    active: int
    started: int
    processing: int
    max_concurrent: int
    completed: int
    failed: int
    cancelled: int
    cancelled_queued: int
    interrupted: int
    wait_seconds_total: float
    run_seconds_total: float


class MetricsCapacity(BaseModel):
    model_call_workers: int
    model_call_max_pending: int
    queue_max_concurrent: int
    vision_concurrency: int


class MetricsResponse(BaseModel):
    model_calls: ModelCallSnapshot
    admission: AdmissionMetricsSnapshot
    queue: QueueSnapshot
    capacity: MetricsCapacity
