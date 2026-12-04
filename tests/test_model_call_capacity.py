"""The model-call capacity is sized for the queue's concurrency (#590).

The runner rejects at capacity instead of queueing without bound (ADR-0021).
The queue's jobs multiply each stage's ``VISION_CONCURRENCY``, so the process
must reserve enough pending calls or over-capacity calls degrade objects as
if the provider had failed. The same file covers the multi-job gate that keeps
that concurrency experimental until #238 W1 lands (#830).
"""

from __future__ import annotations

import asyncio
import copy
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from backend.config.settings import Settings, settings
from backend.services.model_calls import ModelCallExecutor, ModelCallLimits
from backend.services.queue_service import (
    QueueItem,
    UnifiedQueue,
    create_unified_queue,
    unified_queue,
)


async def _until(predicate, timeout: float = 10.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


def _isolated_dirs(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TEMP_DIR", str(tmp_path / "temp"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LOGS_DIR", str(tmp_path / "logs"))


def test_the_default_pending_capacity_covers_the_configured_jobs(monkeypatch, tmp_path):
    _isolated_dirs(monkeypatch, tmp_path)
    monkeypatch.setenv("QUEUE_MAX_CONCURRENT", "5")
    monkeypatch.setenv("QUEUE_MULTI_JOB_EXPERIMENTAL", "true")
    monkeypatch.setenv("VISION_CONCURRENCY", "2")
    monkeypatch.setenv("MODEL_CALL_WORKERS", "4")
    monkeypatch.delenv("MODEL_CALL_MAX_PENDING", raising=False)

    configured = Settings()

    # 5 jobs x 2 calls = 10, minus the 4 workers.
    assert configured.model_call_max_pending == 6
    assert configured.model_call_admission_floor() == 6
    assert configured.model_call_capacity_warning() is None


def test_an_explicit_pending_capacity_too_small_for_the_jobs_is_reported():
    jobs, vision, workers, pending = 5, 2, 4, 4
    configured = replace(
        settings,
        queue_max_concurrent=jobs,
        queue_multi_job_experimental=True,
        vision_concurrency=vision,
        model_call_workers=workers,
        model_call_max_pending=pending,
    )

    warning = configured.model_call_capacity_warning()

    assert configured.model_call_admission_floor() == jobs * vision - workers
    assert warning is not None
    assert "nominal model-call admission capacity" in warning
    assert f"{jobs * vision} calls" in warning
    assert f"Raise MODEL_CALL_MAX_PENDING to at least {jobs * vision - workers}" in warning
    assert (
        f"cancellation overlap can present up to {(jobs + 1) * vision} calls"
        in warning
    )
    assert "not covered" in warning


def test_nominal_capacity_that_covers_the_jobs_does_not_warn_about_overlap():
    """#968: nominal cover is accepted; overlap remains a degraded mode."""
    configured = replace(
        settings,
        queue_max_concurrent=1,
        queue_multi_job_experimental=False,
        vision_concurrency=2,
        model_call_workers=2,
        model_call_max_pending=0,
    )

    # W + P == J * V (2 + 0 == 1 * 2), while overlap = (J + 1) * V == 4.
    assert configured.model_call_workers + configured.model_call_max_pending == (
        configured.queue_max_concurrent * configured.vision_concurrency
    )
    assert (configured.queue_max_concurrent + 1) * configured.vision_concurrency == 4
    assert configured.model_call_admission_floor() == 0
    assert configured.model_call_capacity_warning() is None


def test_the_warning_uses_the_effective_jobs_override():
    configured = replace(
        settings,
        queue_max_concurrent=5,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=1,
        model_call_max_pending=0,
    )

    warning = configured.model_call_capacity_warning(jobs_at_once=1)

    assert warning is not None
    assert "1 job(s)" in warning
    assert "2 calls" in warning
    assert "cancellation overlap can present up to 4 calls" in warning


def test_capacity_that_covers_the_jobs_is_not_reported():
    configured = replace(
        settings,
        queue_max_concurrent=5,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=6,
    )

    assert configured.model_call_capacity_warning() is None


def test_a_post_construction_mutation_is_revalidated_explicitly():
    configured = replace(settings)
    configured.max_pages = 0

    with pytest.raises(ValueError, match="MAX_PAGES must be positive"):
        configured.validate()


def test_create_unified_queue_revalidates_every_invariant():
    configured = replace(settings)
    configured.max_pages = 0

    with pytest.raises(ValueError, match="MAX_PAGES must be positive"):
        create_unified_queue(configured)


def test_setup_process_revalidates_the_consumed_settings(tmp_path):
    from backend.config import process_setup

    configured = replace(settings, logs_dir=tmp_path / "logs")
    configured.max_pages = 0

    with pytest.raises(ValueError, match="MAX_PAGES must be positive"):
        process_setup.setup_process(configured, environ={})


def test_setup_process_rejects_before_any_side_effect(tmp_path, monkeypatch):
    """RV-03: the rejection happens before locales, the logger or any warning."""
    from acessilia_core import i18n, logger as core_logger
    from backend.config import process_setup

    configured = replace(settings, logs_dir=tmp_path / "logs")
    configured.max_pages = 0

    calls: list[str] = []
    monkeypatch.setattr(
        i18n, "configure_locales", lambda *a, **k: calls.append("configure_locales")
    )
    monkeypatch.setattr(core_logger, "setup_logger", lambda **k: calls.append("setup_logger"))
    monkeypatch.setattr(
        process_setup,
        "warn_deprecated_configuration",
        lambda *a, **k: calls.append("warn_deprecated_configuration"),
    )
    monkeypatch.setattr(
        process_setup,
        "warn_model_call_capacity",
        lambda *a, **k: calls.append("warn_model_call_capacity"),
    )
    monkeypatch.setattr(
        process_setup,
        "warn_multi_job_experimental",
        lambda *a, **k: calls.append("warn_multi_job_experimental"),
    )

    with pytest.raises(ValueError, match="MAX_PAGES must be positive"):
        process_setup.setup_process(configured, environ={})

    assert calls == []


def test_a_post_construction_reset_to_the_sentinel_is_rejected_not_rederived():
    """RV-03: -1 is the derive sentinel only at construction (#935)."""
    configured = replace(settings)
    configured.model_call_max_pending = -1

    with pytest.raises(ValueError, match="MODEL_CALL_MAX_PENDING must be zero or positive"):
        create_unified_queue(configured)


def test_a_mutated_concurrency_rederives_the_pending_capacity():
    """The #935 scope scenario: a stale derived value must not reach the queue."""
    configured = Settings(
        queue_max_concurrent=1,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=-1,
    )
    # 1 job x 2 calls = 2, below the 4 workers: the historical floor applies.
    assert configured.model_call_max_pending == 4

    configured.queue_max_concurrent = 10
    create_unified_queue(configured)

    # 10 jobs x 2 calls = 20, minus the 4 workers.
    assert configured.model_call_max_pending == 16


def test_an_explicit_pending_capacity_survives_a_concurrency_mutation():
    """ADR-0021: an explicit value stays below the floor with only a warning."""
    configured = Settings(
        queue_max_concurrent=1,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=2,
    )

    configured.queue_max_concurrent = 10
    configured.revalidate()

    assert configured.model_call_max_pending == 2
    assert configured.model_call_capacity_warning() is not None


def test_an_explicit_assignment_after_derivation_is_not_overwritten():
    """A later explicit value, even one that coincides with the derived one,
    must not be silently replaced once its inputs change again."""
    configured = Settings(
        queue_max_concurrent=1,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=-1,
    )
    assert configured.model_call_max_pending == 4

    configured.model_call_max_pending = 4  # explicit, coincidentally equal
    configured.queue_max_concurrent = 10
    configured.revalidate()

    assert configured.model_call_max_pending == 4


def test_copy_copy_preserves_the_derived_marker():
    """``backend/api/worker.py`` snapshots settings with ``copy.copy`` (#380)."""
    configured = Settings(
        queue_max_concurrent=1,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=-1,
    )

    snapshot = copy.copy(configured)
    snapshot.queue_max_concurrent = 10
    snapshot.revalidate()

    assert snapshot.model_call_max_pending == 16
    assert configured.model_call_max_pending == 4


def test_dataclasses_replace_does_not_carry_the_derived_marker():
    """``dataclasses.replace()`` re-runs ``__post_init__`` with whatever value
    the field already holds. Since that is a concrete number, not ``-1``, the
    clone is not tracked as derived: a pre-existing sentinel limitation,
    unrelated to this fix. Passing ``-1`` again re-derives, as at any other
    construction."""
    configured = Settings(
        queue_max_concurrent=1,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=-1,
    )
    assert configured.model_call_max_pending == 4

    cloned = replace(configured)
    cloned.queue_max_concurrent = 10
    cloned.revalidate()
    assert cloned.model_call_max_pending == 4

    rederived = replace(configured, model_call_max_pending=-1, queue_max_concurrent=10)
    assert rederived.model_call_max_pending == 16


def test_the_queue_uses_the_configured_concurrency():
    assert unified_queue.max_concurrent == settings.queue_max_concurrent


def test_multi_job_concurrency_requires_the_experimental_opt_in(monkeypatch, tmp_path):
    _isolated_dirs(monkeypatch, tmp_path)
    monkeypatch.setenv("QUEUE_MAX_CONCURRENT", "2")
    monkeypatch.delenv("QUEUE_MULTI_JOB_EXPERIMENTAL", raising=False)

    with pytest.raises(ValueError, match="QUEUE_MULTI_JOB_EXPERIMENTAL=true"):
        Settings()


@pytest.mark.parametrize("value", ["false", "0", "no", "off"])
def test_a_false_opt_in_does_not_enable_multi_job(monkeypatch, tmp_path, value):
    _isolated_dirs(monkeypatch, tmp_path)
    monkeypatch.setenv("QUEUE_MAX_CONCURRENT", "2")
    monkeypatch.setenv("QUEUE_MULTI_JOB_EXPERIMENTAL", value)

    with pytest.raises(ValueError, match="QUEUE_MULTI_JOB_EXPERIMENTAL=true"):
        Settings()


@pytest.mark.parametrize("value", ["", "maybe", "2"])
def test_unknown_opt_in_values_fail_closed(monkeypatch, tmp_path, value):
    _isolated_dirs(monkeypatch, tmp_path)
    monkeypatch.setenv("QUEUE_MAX_CONCURRENT", "2")
    monkeypatch.setenv("QUEUE_MULTI_JOB_EXPERIMENTAL", value)

    with pytest.raises(ValueError, match="QUEUE_MULTI_JOB_EXPERIMENTAL=true"):
        Settings()


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", "sim", "TRUE", " true "])
def test_truthy_opt_in_values_enable_multi_job(monkeypatch, tmp_path, value):
    _isolated_dirs(monkeypatch, tmp_path)
    monkeypatch.setenv("QUEUE_MAX_CONCURRENT", "2")
    monkeypatch.setenv("QUEUE_MULTI_JOB_EXPERIMENTAL", value)

    configured = Settings()

    assert configured.queue_max_concurrent == 2
    assert configured.queue_multi_job_experimental is True


def test_single_job_concurrency_does_not_require_the_opt_in(monkeypatch, tmp_path):
    _isolated_dirs(monkeypatch, tmp_path)
    monkeypatch.setenv("QUEUE_MAX_CONCURRENT", "1")
    monkeypatch.delenv("QUEUE_MULTI_JOB_EXPERIMENTAL", raising=False)

    configured = Settings()

    assert configured.queue_max_concurrent == 1
    assert configured.queue_multi_job_experimental is False


def test_rebuilding_settings_revalidates_the_gate():
    with pytest.raises(ValueError, match="QUEUE_MULTI_JOB_EXPERIMENTAL=true"):
        replace(
            settings,
            queue_max_concurrent=2,
            queue_multi_job_experimental=False,
        )


def test_the_queue_constructor_requires_the_experimental_opt_in():
    with pytest.raises(ValueError, match="QUEUE_MULTI_JOB_EXPERIMENTAL=true"):
        UnifiedQueue(max_concurrent=2)

    queue = UnifiedQueue(max_concurrent=2, allow_multi_job=True)

    assert queue.max_concurrent == 2


@pytest.mark.parametrize("allow_multi_job", [False, None, 1, "false", "true"])
def test_a_truthy_programmatic_authorization_is_not_enough(allow_multi_job):
    with pytest.raises(ValueError, match="QUEUE_MULTI_JOB_EXPERIMENTAL=true"):
        UnifiedQueue(max_concurrent=2, allow_multi_job=allow_multi_job)


@pytest.mark.parametrize("opt_in", [False, None, 1, "false", "true"])
def test_a_truthy_programmatic_settings_authorization_is_not_enough(opt_in):
    with pytest.raises(ValueError, match="QUEUE_MULTI_JOB_EXPERIMENTAL=true"):
        replace(
            settings,
            queue_max_concurrent=2,
            queue_multi_job_experimental=opt_in,
        )


def test_the_queue_factory_revalidates_a_mutated_settings():
    configured = replace(
        settings,
        queue_max_concurrent=1,
        queue_multi_job_experimental=False,
    )
    configured.queue_max_concurrent = 2

    with pytest.raises(ValueError, match="QUEUE_MULTI_JOB_EXPERIMENTAL=true"):
        create_unified_queue(configured)


def test_the_queue_factory_accepts_a_mutated_settings_with_the_opt_in():
    configured = replace(
        settings,
        queue_max_concurrent=1,
        queue_multi_job_experimental=True,
    )
    configured.queue_max_concurrent = 2

    assert create_unified_queue(configured).max_concurrent == 2


def test_a_queue_built_from_settings_uses_its_concurrency():
    configured = replace(
        settings, queue_max_concurrent=3, queue_multi_job_experimental=True
    )

    assert create_unified_queue(configured).max_concurrent == 3


def test_the_queue_refuses_a_nonpositive_concurrency():
    with pytest.raises(ValueError):
        UnifiedQueue(max_concurrent=0)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("queue_max_concurrent", 0),
        ("model_call_workers", 0),
        ("vision_concurrency", 0),
        ("model_call_max_pending", -2),
    ],
)
def test_invalid_model_call_settings_are_refused(field, value):
    with pytest.raises(ValueError):
        replace(settings, **{field: value})


def test_the_minus_one_sentinel_derives_the_pending_floor():
    configured = replace(
        settings,
        queue_max_concurrent=5,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=-1,
    )

    # 5 jobs x 2 calls = 10, minus the 4 workers.
    assert configured.model_call_max_pending == 6


@pytest.mark.asyncio
async def test_queue_jobs_use_the_derived_model_call_capacity(tmp_path):
    """Two jobs at once share the process runner without an admission rejection.

    The deterministic integration: the queue starts both jobs, each submits
    two stage-bounded calls, and the runner has one worker plus the three
    pending slots derived from ``2 × 2 − 1``. The first provider call blocks,
    so the other three wait in the runner; once released, all complete.
    """
    configured = replace(
        settings,
        queue_max_concurrent=2,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=1,
    )
    assert configured.model_call_admission_floor() == 3
    runner = ModelCallExecutor(
        ModelCallLimits(
            workers=configured.model_call_workers,
            max_pending=configured.model_call_admission_floor(),
        )
    )
    queue = create_unified_queue(configured)
    release = threading.Event()
    calls: list[str] = []
    lock = threading.Lock()

    def provider(label: str) -> str:
        with lock:
            calls.append(label)
        release.wait(10)
        return label

    async def job(label: str) -> list[str]:
        slots = asyncio.Semaphore(configured.vision_concurrency)

        async def one(index: int) -> str:
            async with slots:
                return await runner.run(
                    lambda: provider(f"{label}-{index}"),
                    timeout=10,
                    label=f"{label}-{index}",
                )

        return await asyncio.gather(*(one(index) for index in range(2)))

    results: dict[str, list[str]] = {}

    async def callback(label: str) -> None:
        results[label] = await job(label)

    queue.start_worker()
    try:
        for label in ("a", "b"):
            await queue.enqueue(
                QueueItem(
                    file_path=tmp_path / label,
                    filename=label,
                    source="test",
                    callback=callback,
                    callback_args={"label": label},
                )
            )
        await _until(lambda: runner.snapshot()["active"] == 1)
        await _until(lambda: runner.snapshot()["pending"] == 3)
        release.set()
        await _until(lambda: len(results) == 2)
    finally:
        release.set()
        if queue._worker_task is not None:
            queue._worker_task.cancel()
            await asyncio.gather(queue._worker_task, return_exceptions=True)
        runner.close(wait=True)

    assert results == {"a": ["a-0", "a-1"], "b": ["b-0", "b-1"]}
    assert sorted(calls) == ["a-0", "a-1", "b-0", "b-1"]


def test_the_startup_warning_is_logged_once_per_process(monkeypatch):
    from acessilia_core import logger as core_logger
    from backend.config import process_setup

    warned: list[str] = []
    monkeypatch.setattr(process_setup, "_LOGGED_CONFIGURATION_WARNINGS", set())
    monkeypatch.setattr(core_logger, "logger", SimpleNamespace(warning=warned.append))
    configured = replace(
        settings,
        queue_max_concurrent=5,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=4,
    )

    process_setup.warn_model_call_capacity(configured)
    process_setup.warn_model_call_capacity(configured)

    assert len(warned) == 1
    assert "MODEL_CALL_MAX_PENDING" in warned[0]


def test_the_startup_wrapper_stays_silent_when_nominal_is_covered(monkeypatch):
    from acessilia_core import logger as core_logger
    from backend.config import process_setup

    warned: list[str] = []
    monkeypatch.setattr(process_setup, "_LOGGED_CONFIGURATION_WARNINGS", set())
    monkeypatch.setattr(core_logger, "logger", SimpleNamespace(warning=warned.append))
    configured = replace(
        settings,
        queue_max_concurrent=1,
        queue_multi_job_experimental=False,
        vision_concurrency=2,
        model_call_workers=2,
        model_call_max_pending=0,
    )

    process_setup.warn_model_call_capacity(configured)

    # Nominal demand is covered; the overlap warning is deliberately absent.
    assert warned == []


def test_the_multi_job_startup_warning_is_logged_once_per_process(monkeypatch):
    from acessilia_core import logger as core_logger
    from backend.config import process_setup

    warned: list[str] = []
    monkeypatch.setattr(process_setup, "_LOGGED_CONFIGURATION_WARNINGS", set())
    monkeypatch.setattr(core_logger, "logger", SimpleNamespace(warning=warned.append))
    configured = replace(
        settings,
        queue_max_concurrent=2,
        queue_multi_job_experimental=True,
    )

    process_setup.warn_multi_job_experimental(configured)
    process_setup.warn_multi_job_experimental(
        replace(configured, queue_max_concurrent=3)
    )

    assert len(warned) == 1
    assert "QUEUE_MAX_CONCURRENT=2" in warned[0]
    assert "#238 W1" in warned[0]


def test_the_multi_job_startup_warning_is_silent_for_one_job(monkeypatch):
    from acessilia_core import logger as core_logger
    from backend.config import process_setup

    warned: list[str] = []
    monkeypatch.setattr(process_setup, "_LOGGED_CONFIGURATION_WARNINGS", set())
    monkeypatch.setattr(core_logger, "logger", SimpleNamespace(warning=warned.append))
    configured = replace(
        settings,
        queue_max_concurrent=1,
        queue_multi_job_experimental=False,
    )

    process_setup.warn_multi_job_experimental(configured)

    assert warned == []


def test_setup_process_runs_the_capacity_and_multi_job_checks(monkeypatch):
    from acessilia_core import i18n, logger as core_logger
    from backend.config import process_setup

    checked: list[tuple[object, int | None]] = []
    multi_job: list[tuple[object, int | None]] = []
    monkeypatch.setattr(
        process_setup,
        "warn_model_call_capacity",
        lambda configured, *, jobs_at_once=None: checked.append((configured, jobs_at_once)),
    )
    monkeypatch.setattr(
        process_setup,
        "warn_multi_job_experimental",
        lambda configured, *, jobs_at_once=None: multi_job.append(
            (configured, jobs_at_once)
        ),
    )
    monkeypatch.setattr(process_setup, "warn_deprecated_configuration", lambda *a, **k: None)
    monkeypatch.setattr(core_logger, "setup_logger", lambda **_kwargs: None)
    monkeypatch.setattr(i18n, "configure_locales", lambda *_args: None)
    monkeypatch.setattr(i18n, "configure_server_locale", lambda *_args: None)

    process_setup.setup_process(settings, environ={}, jobs_at_once=3)

    assert checked == [(settings, 3)]
    assert multi_job == [(settings, 3)]
