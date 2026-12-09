import datetime
import json
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from acessilia_core.cache_keys import options_cache_key
from acessilia_core.config import CoreConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_CANONICAL_JSON_SAVE_FAILED,
    LOG_ORCHESTRATOR_EMPTY_AGENT_RESPONSE,
    LOG_PIPELINE_ERROR,
    LOG_TASK_CANCELLED_BY_USER,
)
from acessilia_core.i18n.stage_messages import (
    STAGE_ANALYZING_FILE,
    STAGE_CANCELLED_BY_USER,
    STAGE_PREPARING_FILE,
    STAGE_PROCESSING_FAILED_LABEL,
    STAGE_PROCESSING_FINISHED,
    STAGE_PROCESSING_WITH_AI,
)
from acessilia_core.logger import logger
from acessilia_core.pipeline.canonical_builder import build_canonical_document
from acessilia_core.pipeline.orchestrator import PddlAccessibilityOrchestrator
from acessilia_core.pipeline.payload import (
    records_extraction_degradation,
    records_visual_failures,
)
from acessilia_core.ports import RunOutcome
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
)
from backend.agents.state_manager import TaskCancelledError, state_manager
from backend.config.core_config import core_config_from_settings
from backend.config.processing_identity import processing_cache_configuration
from backend.config.settings import Settings, settings
from backend.services import shutdown
from backend.services.cache import drop_cache, get_cached, set_cache
from backend.services.history_service import finalizar_conversao, registrar_conversao
from backend.services.model_call_metrics import record_payload_metadata
from backend.services.model_calls import get_model_calls
from backend.services.operation_registry import operation_registry
from backend.services.run_ports import service_run_ports
from docstruct.profiles import verbosity_for_mode
from docstruct.text.paragraphs import merge_broken_paragraphs


def _normalized_engine() -> str:
    engine = settings.pipeline_engine.strip().lower()
    if engine in {"pddl", "pmv"}:
        return "pddl"
    raise RuntimeError(
        f"Pipeline legado ({engine}) foi desativado. "
        f"Use PIPELINE_ENGINE=pddl para o pipeline PDDL+Toolbox."
    )


def _resolve_processing_configuration(
    config: CoreConfig | None, settings_snapshot: Settings | None,
) -> tuple[CoreConfig, Settings]:
    """Resolve the configuration and settings used by the same job."""
    service_settings = settings_snapshot if settings_snapshot is not None else settings
    if config is None:
        config = core_config_from_settings(service_settings)
    return config, service_settings


def _prepare_processed_result(
    result: str | dict[str, Any],
) -> tuple[str | dict[str, Any], str, dict[str, Any] | None, list[str] | None]:
    canonical_metadata = None
    technical_warnings = None
    if isinstance(result, dict):
        raw_text = result["text"]
        canonical_metadata = record_payload_metadata(result.get("canonical_metadata"))
        warnings = result.get("technical_warnings")
        if isinstance(warnings, list):
            technical_warnings = [str(item) for item in warnings]
    else:
        raw_text = result

    raw_text = merge_broken_paragraphs(raw_text)
    processed_result: str | dict[str, Any]
    if isinstance(result, dict):
        processed_result = {**result, "text": raw_text}
    else:
        processed_result = raw_text
    return processed_result, raw_text, canonical_metadata, technical_warnings


def _build_orchestrator():
    if _normalized_engine() == "pddl":
        fast_downward = (
            Path(settings.pddl_fast_downward).expanduser()
            if settings.pddl_fast_downward.strip()
            else None
        )
        alias = settings.pddl_fast_downward_alias.strip() or None
        return PddlAccessibilityOrchestrator(
            planner_backend=settings.pddl_planner_backend,
            preferred_plan=settings.pddl_preferred_plan,
            execute_dry_run=settings.pddl_execute_dry_run,
            fast_downward=fast_downward,
            fast_downward_alias=alias,
            fast_downward_search=settings.pddl_fast_downward_search,
            enable_ocr=False,
            extractor_backend="toolbox",
            max_replans=settings.pddl_max_replans,
            max_discovery_replans=settings.pddl_max_discovery_replans,
            planning_profile=settings.pddl_planning_profile,
        )
    raise RuntimeError("Pipeline legado desativado — use PIPELINE_ENGINE=pddl")


agente = _build_orchestrator()


def _cache_version(
    config: CoreConfig,
    mode: str = "normal",
    custom_prompt: str | None = None,
    thinking_mode: bool = False,
    *,
    settings_snapshot: Settings | None = None,
) -> str:
    """The processing cache's key for a job with ``config`` (#544).

    Built from the job's ``CoreConfig``, so a cached document is reused only
    by a job that would produce it again. ``settings_snapshot`` is the job's
    snapshot; the global settings are read by default.
    """
    engine = _normalized_engine()
    service_settings = settings_snapshot if settings_snapshot is not None else settings
    return options_cache_key(
        f"{config.models.ai_client}-{engine}-v15",
        mode=mode,
        custom_prompt=custom_prompt or "",
        thinking_mode=thinking_mode,
        configuration=processing_cache_configuration(config, settings=service_settings),
    )


def _salvar_json_canonico(canonical_document: dict, source_name: str) -> None:
    try:
        base = Path("var") / "output" / "canonical"
        ts = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        out_dir = base / ts
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(source_name).stem
        path = out_dir / f"{stem}.json"
        path.write_text(
            json.dumps(canonical_document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:
        logger.warning(t(LOG_CANONICAL_JSON_SAVE_FAILED).format(error=e))


def _payload_for_source(payload: Any, file_path: Path) -> Any:
    if not isinstance(payload, dict):
        return payload

    current = {**payload, "source_path": str(file_path)}
    pages = payload.get("pages")
    if isinstance(pages, list):
        current_pages = []
        for index, page in enumerate(pages):
            if not isinstance(page, dict):
                current_pages.append(page)
                continue
            page_path = (
                file_path.parent / f"pagina_{index + 1:03d}.pdf"
                if file_path.suffix.lower() == ".pdf"
                else file_path
            )
            current_pages.append({**page, "file_path": str(page_path)})
        current["pages"] = current_pages
    return current


def _canonical_details(payload: Any) -> tuple[dict[str, Any] | None, list[str] | None]:
    if not isinstance(payload, dict):
        return None, None
    metadata = payload.get("canonical_metadata")
    warnings = payload.get("technical_warnings")
    return (
        metadata if isinstance(metadata, dict) else None,
        [str(item) for item in warnings] if isinstance(warnings, list) else None,
    )


def _cache_entry_is_refused(
    cached: dict[str, Any], metadata: dict[str, Any], service_settings: Settings
) -> bool:
    """Whether a cached payload must not be reused, by its recorded facts."""
    execution_status = metadata.get("pddl_execution_status")
    if execution_status in {"failed", "replan-required"}:
        return True
    if not service_settings.pddl_execute_dry_run and execution_status == "dry-run-completed":
        return True
    media_inspection = metadata.get("pddl_media_inspection")
    if isinstance(media_inspection, dict) and media_inspection.get("status") == "failed":
        return True
    if cached.get("cacheable") is False:
        return True
    fusion = metadata.get("pddl_fusion") or {}
    if fusion.get("status") == "degraded":
        return True
    open_obligations = metadata.get("pddl_unsatisfied_obligations") or []
    if any(item.get("recovery") != "human-review" for item in open_obligations):
        return True
    if records_visual_failures(metadata.get("pddl_visual_failures")):
        return True
    return records_extraction_degradation(metadata.get("pddl_extraction_degraded"))


def _usable_cache(cached: Any, service_settings: Settings) -> dict[str, Any] | None:
    """The cached payload when ``cached`` is still reusable, otherwise None.

    A run degraded by a Toolbox or model failure is marked ``cacheable: false``
    and never written; the ``cacheable`` check also keeps that invariant
    explicit for entries written before the flag existed.
    """
    if not isinstance(cached, dict):
        return None
    metadata = cached.get("canonical_metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    return None if _cache_entry_is_refused(cached, metadata, service_settings) else cached


async def _store_processed_result(
    processed_result: str | dict[str, Any], file_path: Path, cache_variant: str
) -> None:
    """Store the canonical payload, or drop a degraded entry (#544)."""
    if not isinstance(processed_result, dict) or processed_result.get("cacheable", True):
        await set_cache(file_path, processed_result, cache_variant)
    else:
        # An entry refused above would otherwise be read and refused again
        # on every request while the reruns stay degraded.
        await drop_cache(file_path, cache_variant)
        logger.debug("Resultado degradado nao cacheado para {}", file_path.name)


async def _serve_cached(
    cached: dict[str, Any],
    *,
    file_path: Path,
    config: CoreConfig,
    shown_name: str,
    mode: str,
    external_task_id: bool,
    task_id: str,
    status_callback: Callable[[str], Coroutine] | None,
    service_settings: Settings,
    inicio: float,
) -> dict[str, Any]:
    """Rebuild and return a cached canonical document for this submission."""
    logger.info("Cache hit para {}", file_path.name)
    cached = _payload_for_source(cached, file_path)
    cached_metadata, cached_warnings = _canonical_details(cached)
    canonical_document = build_canonical_document(
        cached,
        toolbox=config.toolbox,
        title=Path(shown_name).stem,
        language="pt-BR",
        verbosity=verbosity_for_mode(mode),
        source_name=shown_name,
        source_path=str(file_path),
        audience=["reader"],
        metadata=cached_metadata,
        technical_warnings=cached_warnings,
    )
    if not external_task_id:
        state_manager.finalizar(
            task_id,
            json.dumps(canonical_document, ensure_ascii=False),
        )
        await finalizar_conversao(
            task_id=task_id,
            status="done",
            pipeline=f"{service_settings.ai_client}-{_normalized_engine()}",
            resultado_resumo=canonical_document["title"][:200],
            tempo_segundos=time.time() - inicio,
        )
    if status_callback:
        await status_callback("✅ Processamento finalizado com sucesso!")
    return canonical_document


def _cleanup_task_operations(task_id: str) -> None:
    """Release in-memory operations and forget durable rows unless unresolved (#639)."""
    if shutdown.shutting_down():
        return
    from backend.services import operation_journal

    try:
        keep_journal = operation_journal.has_unresolved_operations(task_id)
    except operation_journal.OperationJournalError as exc:
        logger.warning(
            "Could not inspect unresolved operations for task {}; preserving journal: {}",
            task_id,
            exc,
        )
        keep_journal = True
    if keep_journal:
        operation_registry.release_task(task_id)
        return
    try:
        operation_registry.clear(task_id)
    except operation_journal.OperationJournalError as exc:
        logger.warning("Could not clear operation journal for task {}: {}", task_id, exc)


async def _execute_pipeline(
    file_path: Path, status_callback: Callable[[str], Coroutine[Any, Any, None]] | None, mode: str,
    custom_prompt: str | None, thinking_mode: bool, config: CoreConfig,
    task_id: str, run_outcome: RunOutcome,
) -> str | dict[str, Any]:
    try:
        return await agente.execute(
            file_path,
            file_path.parent,
            status_callback,
            mode=mode,
            structured_output=True,
            custom_prompt=custom_prompt,
            thinking_mode=thinking_mode,
            config=config,
            model_calls=get_model_calls(),
            ports=service_run_ports(task_id, outcome=run_outcome),
        )
    except Exception:
        # A cancellation that arrives while the extraction thread is
        # running must win over the timeout/error it produces when it ends.
        state_manager.verificar_cancelamento(task_id)
        raise
    finally:
        if is_automatic_recovery():
            operation_registry.release_task(task_id)
        else:
            _cleanup_task_operations(task_id)


async def process(
    file_path: Path,
    status_callback: Callable[[str], Coroutine] | None = None,
    mode: str = "normal",
    custom_prompt: str | None = None,
    thinking_mode: bool = False,
    task_id: str | None = None,
    display_filename: str | None = None,
    resumed: bool = False,
    *,
    config: CoreConfig | None = None,
    settings_snapshot: Settings | None = None,
    outcome: RunOutcome | None = None,
) -> dict[str, Any]:
    """Process one document and return its canonical document.

    ``config`` is the job's ``CoreConfig``, built once by the caller at the
    job's start (ADR-0016, step 3): the pipeline, the canonical build and,
    in the worker, the exports and the audit read the same values.

    ``display_filename`` is the name the user uploaded. The API stores the
    upload under a random name (``<uuid>.pdf``), so without it a document
    with no heading would take that UUID as its title and source name, in
    every export (#333).

    ``resumed`` says the job continues from a checkpoint after a restart: the
    progress and stage the user already saw are kept instead of being reset to
    the start of the pipeline (#407).

    When config is omitted, settings are snapshotted for the legacy external
    benchmark adapter during its migration. Core callers should pass the
    CoreConfig built for their job.

    settings_snapshot is the service settings the caller captured at the
    job's start; the global settings are read by default. The cache variant
    and the history's ai_client read it, so they see the same values as
    the job's CoreConfig. The pipeline engine and its orchestrator remain
    process-level values fixed at import.

    outcome is the attempt's result record (#944): a cache hit sets its
    origin to cache, a run that reused checkpoints sets resumed and
    the phases, and a fresh run sets produced. A caller that omits it gets
    an object nobody reads.
    """
    config, service_settings = _resolve_processing_configuration(config, settings_snapshot)
    run_outcome = outcome if outcome is not None else RunOutcome()
    external_task_id = task_id is not None
    # Only the name, never a path the client sent.
    shown_name = (
        Path(display_filename.replace("\\", "/")).name if display_filename else ""
    ) or file_path.name
    if task_id is None:
        task_id = state_manager.criar_tarefa(file_path)
    elif state_manager.obter(task_id) is None:
        state_manager.criar_tarefa(file_path, task_id=task_id)
    state_manager.verificar_cancelamento(task_id)
    inicio = time.time()
    await registrar_conversao(
        task_id=task_id,
        arquivo=shown_name,
        extensao=file_path.suffix,
        tamanho_bytes=file_path.stat().st_size,
        modo=mode,
    )

    try:
        cache_variant = _cache_version(
            config, mode, custom_prompt, thinking_mode, settings_snapshot=service_settings
        )
        cached = _usable_cache(await get_cached(file_path, cache_variant), service_settings)
        if cached is not None:
            canonical_document = await _serve_cached(
                cached,
                file_path=file_path,
                config=config,
                shown_name=shown_name,
                mode=mode,
                external_task_id=external_task_id,
                task_id=task_id,
                status_callback=status_callback,
                service_settings=service_settings,
                inicio=inicio,
            )
            run_outcome.result_origin = "cache"
            run_outcome.reused_phases.clear()
            return canonical_document

        if not resumed:
            state_manager.atualizar(
                task_id,
                etapa=t(STAGE_PREPARING_FILE),
                progresso=0.1,
            )
        state_manager.verificar_cancelamento(task_id)

        if status_callback and not resumed:
            await status_callback(t(STAGE_ANALYZING_FILE))

        if not resumed:
            state_manager.atualizar(
                task_id,
                etapa=t(STAGE_PROCESSING_WITH_AI),
                progresso=0.3,
            )
        state_manager.verificar_cancelamento(task_id)

        resultado = await _execute_pipeline(
            file_path, status_callback, mode, custom_prompt, thinking_mode,
            config, task_id, run_outcome,
        )

        processed_result, raw_text, canonical_metadata, technical_warnings = (
            _prepare_processed_result(resultado)
        )

        state_manager.verificar_cancelamento(task_id)
        if not raw_text.strip():
            raise RuntimeError(t(LOG_ORCHESTRATOR_EMPTY_AGENT_RESPONSE))

        canonical_document = build_canonical_document(
            processed_result,
            toolbox=config.toolbox,
            title=Path(shown_name).stem,
            language="pt-BR",
            verbosity=verbosity_for_mode(mode),
            source_name=shown_name,
            source_path=str(file_path),
            audience=["reader"],
            metadata=canonical_metadata,
            technical_warnings=technical_warnings,
        )
        if run_outcome.result_origin == "unknown":
            run_outcome.result_origin = (
                "resumed" if resumed and run_outcome.reused_phases else "produced"
            )

        await _store_processed_result(processed_result, file_path, cache_variant)
        _salvar_json_canonico(canonical_document, file_path.name)

        if not external_task_id:
            state_manager.finalizar(
                task_id,
                json.dumps(canonical_document, ensure_ascii=False),
            )
            await finalizar_conversao(
                task_id=task_id,
                status="done",
                pipeline=f"{service_settings.ai_client}-{_normalized_engine()}",
                resultado_resumo=canonical_document["title"][:200],
                tempo_segundos=time.time() - inicio,
            )

        if status_callback:
            await status_callback(t(STAGE_PROCESSING_FINISHED))
        return canonical_document

    except ToolboxRecoveryRequired:
        # The worker persists suspension; neither failure cleanup nor physical
        # termination can be inferred from missing recovery evidence.
        raise

    except TaskCancelledError:
        logger.info(t(LOG_TASK_CANCELLED_BY_USER).format(task_id=task_id))
        await finalizar_conversao(
            task_id=task_id,
            status="cancelled",
            erro=t(STAGE_CANCELLED_BY_USER),
            tempo_segundos=time.time() - inicio,
        )
        raise

    except Exception as e:
        logger.error(t(LOG_PIPELINE_ERROR).format(error_type=type(e).__name__, error=e))
        erro = state_manager.errar(task_id, str(e) or type(e).__name__)

        await finalizar_conversao(
            task_id=task_id,
            status="error",
            erro=erro,
            tempo_segundos=time.time() - inicio,
        )

        if status_callback:
            await status_callback(t(STAGE_PROCESSING_FAILED_LABEL))
            await status_callback("❌ Nao foi possivel processar o arquivo.")
        raise
