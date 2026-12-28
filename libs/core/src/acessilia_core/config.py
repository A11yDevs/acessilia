"""The core's configuration, passed explicitly (ADR-0016, step 3).

The core receives a :class:`CoreConfig` built by its caller instead of reading
the service's ``settings``. The service builds it from its environment
(``backend/config/core_config.py``), as it builds the SDK's
``ToolboxClientConfig``. The groups follow the core's responsibilities, and a
stage receives only the group it reads.

No field has a default: a value the core uses comes from the caller, so the
service's settings stay the one place where defaults live. Tests build a
config from those settings and replace the fields they exercise.

Step 3 moved the stages group by group. A run requires its config, its
model-call runner and its ports (``PddlAccessibilityOrchestrator.execute(...,
config=, model_calls=, ports=)``; ``ports`` since step 4), the service builds
one per job, and an Agno tool without a run takes the config its agent was
built with: nothing in a run falls back to ``settings``. The logger's and the
catalogs' settings (``LOG_LEVEL``, ``LOGS_DIR``, ``I18N_LOCALES_ACTIVE``) are
process setup, not part of a run; a later step-3 pull request passes them at
process start.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

#: The providers a run may extract the document with, primary or secondary. The
#: extraction comes before the first plan, when content may be obtained but not
#: recognized (constitution, section 4.7). Their OCR of a scanned page gives the
#: original text. MinerU recognizes formulas inside its own run, an accepted
#: exception (``docs/architecture/bootstrap-facts-f1a.md``). A provider that
#: transcribes the page with a model (``nougat``, ``teleocr``, ``mineru-hyb``)
#: needs a plan. Adding one is an architecture decision
#: (``planning.preparation``).
EXTRACTION_PROVIDERS: tuple[str, ...] = ("docling", "mineru")


def check_extraction_provider(setting: str, provider: str | None) -> None:
    """Refuse a provider outside :data:`EXTRACTION_PROVIDERS` (#1262).

    ``setting`` names where the choice was made, for the message. An empty
    value names no provider: the SDK's default, an accepted one, applies.
    """
    if provider and provider not in EXTRACTION_PROVIDERS:
        raise ValueError(
            f"{setting} must be one of {', '.join(EXTRACTION_PROVIDERS)}, got "
            f"{provider!r}: the extraction runs before the first plan, when "
            "content may not be recognized by a model"
        )


@dataclass(frozen=True)
class ToolboxConfig:
    """How the core reaches the Toolbox, and which of its capabilities it uses.

    ``providers`` and ``timeouts`` are keyed by the SDK clients'
    ``provider_key`` and ``timeout_key`` (for example ``toolbox_pdf_provider``,
    ``toolbox_docx_timeout_seconds``), and are read-only copies of the
    mappings given.
    """

    base_url: str
    base_urls: str
    api_key: str
    timeout_seconds: int
    retries: int
    retry_backoff_seconds: float
    extraction_timeout_seconds: int
    providers: Mapping[str, str]
    timeouts: Mapping[str, int]
    use_remote_cache: bool
    use_artifact_store: bool
    availability_gate: str
    catalog_refresh_seconds: int
    catalog_stale_seconds: int
    media_inspect_enabled: bool
    pdf_validate_enabled: bool
    # Enable only after Toolbox #259's identity surface is deployed.
    verify_authority: bool = False

    def __post_init__(self) -> None:
        # Read-only whatever the caller passes: a frozen dataclass alone would
        # keep a caller's dict, which it could still change.
        object.__setattr__(self, "providers", MappingProxyType(dict(self.providers)))
        object.__setattr__(self, "timeouts", MappingProxyType(dict(self.timeouts)))


@dataclass(frozen=True)
class ModelConfig:
    """The model the agents chat with, and the limits of each call."""

    ai_client: str
    ollama_base_url: str
    ollama_model: str
    ollama_api_key: str
    openrouter_base_url: str
    openrouter_model: str
    openrouter_api_key: str
    openrouter_site_url: str
    openrouter_app_name: str
    openrouter_max_tokens: int
    toolbox_vlm_provider: str
    model_call_timeout_seconds: int
    vision_region_max_tokens: int
    formula_check_max_tokens: int
    data_agent_max_tokens: int
    data_agent_timeout_seconds: int


@dataclass(frozen=True)
class VisionConfig:
    """How the enrichment stages call the vision model.

    ``concurrency`` bounds the calls of one stage of one run: each stage
    builds its own semaphore, so runs at once add up. What bounds the calls
    across runs is the ``ModelCallRunner`` the caller passes to ``execute``.
    The service's is one per process, with ``MODEL_CALL_WORKERS`` workers,
    and the service process talks to one provider (its ``AI_CLIENT``), so
    there it is the bound per provider across runs (ADR-0021, #547). A
    caller that runs several ``ModelConfig`` in one process with one runner
    shares that bound among their providers: stricter, never looser.
    """

    concurrency: int
    breaker_threshold: int
    region_cache_enabled: bool
    retry_pass_delay_seconds: int
    table_visual_review: bool
    pdf_split_dpi: int


@dataclass(frozen=True)
class FusionConfig:
    """Whether a second extraction provider runs, and how its result is used."""

    mode: str
    secondary_provider: str
    apply_page_routes: bool
    judge_max_pages: int
    # Deprecated, without effect: in dual mode the Toolbox always fuses (#804).
    # Outside dual mode the run identities still record it, so that what was
    # stored before keeps matching (``run_identity._toolbox_fusion``).
    candidate_enabled: bool = False


@dataclass(frozen=True)
class DocumentConfig:
    """Limits and choices about the document itself."""

    max_pages: int
    legacy_unicode_repair: str
    inline_math_detection: str
    formula_text_agreement_min: float
    slide_visual_coverage: float
    slide_fold_figure_labels: bool
    #: A job that starts now writes its planning manifest under the Core's own
    #: contract, ``core-planning-manifest:1.0.0`` (#908). A job that already
    #: has a manifest keeps its own, whatever this says.
    core_planning_manifest: bool = True


@dataclass(frozen=True)
class ExportConfig:
    """The exporters' choices."""

    #: A voice of the run's audio provider; empty for that provider's default.
    tts_voice: str
    object_markers_enabled: bool
    toolbox_docx_enabled: bool
    toolbox_pdf_ua_enabled: bool
    toolbox_pdf_ua_math_bisect_budget: int


@dataclass(frozen=True)
class PathsConfig:
    """Where the core keeps the files of a run."""

    data_dir: Path


@dataclass(frozen=True)
class CoreConfig:
    """Everything the core reads from its caller, by responsibility."""

    toolbox: ToolboxConfig
    models: ModelConfig
    vision: VisionConfig
    fusion: FusionConfig
    document: DocumentConfig
    export: ExportConfig
    paths: PathsConfig


__all__ = [
    "CoreConfig",
    "DocumentConfig",
    "EXTRACTION_PROVIDERS",
    "ExportConfig",
    "FusionConfig",
    "ModelConfig",
    "PathsConfig",
    "ToolboxConfig",
    "check_extraction_provider",
    "VisionConfig",
]
