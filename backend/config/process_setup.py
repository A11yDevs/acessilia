"""The process's setup from the service's settings (ADR-0016, steps 3 and 5).

The logger, the translation catalogs and the server-side locale are set up
once per process, not per run. ``setup_process`` passes them the settings and
the environment at startup, so the core reads neither: each entry point (the
API, the CLI, the frontends' runner, the Telegram bot) calls it first.
Once the logger is set up, it warns about each deprecated configuration
name still in use (``deprecated_configuration``), about model-call capacity
too small for the queue's configured concurrency (#590) and about the
experimental multi-job mode when it is explicitly authorized (#830).
"""

from __future__ import annotations

import locale
import os
from collections.abc import Mapping

from backend.config.settings import (
    Settings,
    deprecated_configuration,
    multi_job_execution_authorized,
    settings as default_settings,
)


def setup_process(
    settings: Settings | None = None,
    environ: Mapping[str, str] | None = None,
    *,
    jobs_at_once: int | None = None,
) -> None:
    """Set up the logger (``LOG_LEVEL``, ``LOGS_DIR``), the offered locales
    (``I18N_LOCALES_ACTIVE``) and the server-side locale from ``settings``
    (the service's, by default) and ``environ`` (the process's): ``LOCALE``,
    then the shell's ``LANGUAGE``/``LC_ALL``/``LANG`` and C locale. The core
    reads no environment (ADR-0016, step 5). ``jobs_at_once`` lets the entry
    point pass the queue's actual concurrency to the model-call capacity check
    and the experimental multi-job warning; it defaults to
    ``QUEUE_MAX_CONCURRENT``."""
    from acessilia_core.i18n import (
        configure_locales,
        configure_server_locale,
        negotiate_server_locale,
    )
    from acessilia_core.logger import logger, setup_logger
    from backend.services.operation_journal import check_sqlite_version
    from backend.services.sqlite_runtime import (
        inspect_sqlite_runtime,
        verify_deploy_sqlite_build,
    )

    # Every production entry point must refuse before recovery or admission,
    # including the legacy profile (TOOLBOX_VERIFY_AUTHORITY=false).
    check_sqlite_version(enforce=True)
    runtime = inspect_sqlite_runtime()
    library_sha256 = verify_deploy_sqlite_build(runtime)

    s = default_settings if settings is None else settings
    s.revalidate()
    environment = os.environ if environ is None else environ
    hints = dict(environment)
    if s.locale:
        hints["LOCALE"] = s.locale
    configure_locales(s.i18n_locales_active)
    configure_server_locale(negotiate_server_locale(hints, _process_c_locale()))
    setup_logger(level=s.log_level, logs_dir=s.logs_dir)
    logger.info(
        "SQLite runtime pid={} module={} engine={} source_id={} library_sha256={}",
        os.getpid(), runtime.module_version, runtime.version, runtime.source_id, library_sha256,
    )
    warn_deprecated_configuration(s, environment)
    warn_model_call_capacity(s, jobs_at_once=jobs_at_once)
    warn_multi_job_experimental(s, jobs_at_once=jobs_at_once)


#: The deprecation messages this process has logged. The runner and the API
#: both set the process up, so each message is logged once, not once per call
#: (review of #586).
_LOGGED_DEPRECATIONS: set[str] = set()

#: Configuration warnings that must not be repeated when both the runner and
#: the API set the process up (#590).
_LOGGED_CONFIGURATION_WARNINGS: set[str] = set()

#: Fixed key for the one-per-process experimental multi-job warning. It is
#: separate from the message so a later call with another concurrency does not
#: emit the alert again (#830).
_MULTI_JOB_WARNING_KEY = "multi-job experimental"


def warn_deprecated_configuration(
    settings: Settings | None = None, environ: Mapping[str, str] | None = None
) -> None:
    """Log each deprecated configuration name still in use, once per process.

    ``setup_process`` calls it at startup. An entry point that reads the
    settings without setting the process up, such as
    ``scripts/pddl_pipeline.py``, calls it directly.
    """
    from acessilia_core.logger import logger

    s = default_settings if settings is None else settings
    environment = os.environ if environ is None else environ
    for message in deprecated_configuration(environment, s.pipeline_engine):
        if message not in _LOGGED_DEPRECATIONS:
            _LOGGED_DEPRECATIONS.add(message)
            logger.warning(message)


def warn_model_call_capacity(
    settings: Settings | None = None, *, jobs_at_once: int | None = None
) -> None:
    """Warn, once per process, when *nominal* model-call capacity cannot cover
    the jobs the queue may run at once (#590).

    ``jobs_at_once`` defaults to ``QUEUE_MAX_CONCURRENT``. Only the nominal
    ``jobs × VISION_CONCURRENCY`` demand is checked; absence of a warning does
    not guarantee that no call will be rejected, because cancellation overlap
    can retain one extra job and abandoned calls can keep reservations. The
    capacity is not refused at startup: over it a call is rejected and
    degrades only its object, while refusing would take the whole service down
    for a worst-case estimate (stages do not always reach
    ``VISION_CONCURRENCY``).
    """
    from acessilia_core.logger import logger

    s = default_settings if settings is None else settings
    message = s.model_call_capacity_warning(jobs_at_once)
    if message is None or message in _LOGGED_CONFIGURATION_WARNINGS:
        return
    _LOGGED_CONFIGURATION_WARNINGS.add(message)
    logger.warning(message)


def warn_multi_job_experimental(
    settings: Settings | None = None, *, jobs_at_once: int | None = None
) -> None:
    """Warn, once per process, when the experimental multi-job mode is active.

    ``jobs_at_once`` defaults to ``QUEUE_MAX_CONCURRENT``. The warning is
    emitted only when more than one job is authorized, so the normal
    single-job deployment stays silent. The configured limit is local to one
    queue instance and does not describe the transient cancellation overlap
    (#830).
    """
    from acessilia_core.logger import logger

    s = default_settings if settings is None else settings
    jobs = s.queue_max_concurrent if jobs_at_once is None else jobs_at_once
    if jobs <= 1 or not multi_job_execution_authorized(
        jobs, s.queue_multi_job_experimental
    ):
        return
    message = (
        "multi-job queue execution is enabled experimentally: "
        f"QUEUE_MAX_CONCURRENT={jobs}, and the limit is local to this queue "
        "instance; per-source fairness, a public cancellation API and "
        "memory/failure isolation from #238 W1 are still missing. "
        "Use it only in controlled experiments."
    )
    if _MULTI_JOB_WARNING_KEY in _LOGGED_CONFIGURATION_WARNINGS:
        return
    _LOGGED_CONFIGURATION_WARNINGS.add(_MULTI_JOB_WARNING_KEY)
    logger.warning(message)


def _process_c_locale() -> str | None:
    """The language of the process C locale inherited from the shell, read
    without side effects (``locale.getlocale`` only reads the current state).

    ``getlocale(LC_ALL)`` returns a composite of the categories when they
    differ (``"C/pt_BR"``, or ``"C/C"`` when none is set), so each category
    is tried, then ``LC_CTYPE`` (review of #568).
    """
    for category in (locale.LC_ALL, locale.LC_CTYPE):
        try:
            raw, _ = locale.getlocale(category)
        except Exception:  # noqa: BLE001, S112 - a locale hint never fails the startup
            continue
        language = _first_language(raw)
        if language:
            return language
    return None


def _first_language(raw: str | None) -> str | None:
    """The first category of a ``getlocale`` value that names a language."""
    for part in (raw or "").split("/"):
        part = part.strip()
        if part and part not in ("C", "POSIX"):
            return part
    return None


__all__ = [
    "setup_process",
    "warn_deprecated_configuration",
    "warn_model_call_capacity",
    "warn_multi_job_experimental",
]
