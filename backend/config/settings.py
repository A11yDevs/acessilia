import os
import tempfile
import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from acessilia_core.config import check_extraction_provider
from acessilia_sdk.i18n import parse_locales
from acessilia_sdk.toolbox.capabilities import provider_default

load_dotenv()


BASE_DIR = Path(__file__).resolve().parent.parent.parent

#: Additional pending model calls kept even when the configured jobs would fit
#: in the workers alone. It is the historical default and leaves room for the
#: pipeline's inspection calls and scheduling jitter.
DEFAULT_MODEL_CALL_MAX_PENDING = 4

#: Operator-facing reason for the multi-job gate. Shared by the settings
#: validation and the queue constructor so a mutated ``Settings`` cannot start
#: a multi-job queue without the same explicit opt-in.
MULTI_JOB_GATE_MESSAGE = (
    "QUEUE_MAX_CONCURRENT greater than 1 requires "
    "QUEUE_MULTI_JOB_EXPERIMENTAL=true: multi-job execution stays "
    "experimental until #238 W1 adds per-source fairness, a public "
    "cancellation API and the memory/failure-isolation decisions. "
    "Keep QUEUE_MAX_CONCURRENT=1 in production."
)


def multi_job_execution_authorized(max_concurrent: int, opt_in: object) -> bool:
    """Whether the explicit boolean opt-in authorizes more than one job.

    The environment parser produces a bool, but programmatic callers can pass
    any object. For more than one job, only the singleton ``True`` authorizes
    the experimental mode; strings such as ``"false"`` and even ``"true"``
    belong to the environment boundary and must not enable it by truthiness.
    """
    return max_concurrent <= 1 or opt_in is True


@dataclass
class Settings:
    bot_token: str = field(default_factory=lambda: os.getenv("BOT_TOKEN", ""))
    max_file_size_mb: int = field(
        default_factory=lambda: int(os.getenv("MAX_FILE_SIZE_MB", "50"))
    )
    # Documents with more pages are refused after structural extraction,
    # before planning and the vision-model calls. The limit is always enforced,
    # so it must be positive.
    max_pages: int = field(default_factory=lambda: int(os.getenv("MAX_PAGES", "50")))
    temp_dir: Path = field(
        default_factory=lambda: _path_from_env(
            "TEMP_DIR",
            Path(tempfile.gettempdir()) / "a11y-devs-describer" / "temp",
        )
    )
    data_dir: Path = field(
        default_factory=lambda: _path_from_env("DATA_DIR", BASE_DIR / "var" / "data")
    )
    # A job interrupted by a restart continues from its durable pipeline
    # checkpoint. The flag allows a deployment to keep the old behaviour
    # (mark it failed) without a code revert (#407).
    job_resume_on_restart: bool = field(
        default_factory=lambda: (
            os.getenv("JOB_RESUME_ON_RESTART", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        )
    )
    logs_dir: Path = field(
        default_factory=lambda: _path_from_env("LOGS_DIR", BASE_DIR / "var" / "logs")
    )
    request_timeout: int = field(
        default_factory=lambda: int(os.getenv("REQUEST_TIMEOUT", "3600"))
    )
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    observability_api_token: str = field(
        default_factory=lambda: os.getenv("OBSERVABILITY_API_TOKEN", "")
    )
    #: Bearer token for privileged operations on the API. Empty disables them.
    operations_api_token: str = field(
        default_factory=lambda: os.getenv("OPERATIONS_API_TOKEN", "")
    )
    #: Bearer token for the read-only audit routes. Empty disables them; it is
    #: separate from OPERATIONS_API_TOKEN so a researcher can read the record
    #: without the write-capable cache route (#946).
    audit_api_token: str = field(
        default_factory=lambda: os.getenv("AUDIT_API_TOKEN", "")
    )
    #: Telegram user ids allowed to run the operator commands. Empty denies all.
    telegram_admin_ids: frozenset[int] = field(
        default_factory=lambda: _int_set_from_env("TELEGRAM_ADMIN_IDS")
    )
    allowed_extensions: set[str] = field(default_factory=lambda: _default_extensions())
    pdf_split_dpi: int = field(
        default_factory=lambda: int(os.getenv("PDF_SPLIT_DPI", "150"))
    )
    ai_client: str = field(default_factory=lambda: os.getenv("AI_CLIENT", "ollama"))
    ollama_api_key: str = field(default_factory=lambda: os.getenv("OLLAMA_API_KEY", ""))
    ollama_model: str = field(
        default_factory=lambda: os.getenv(
            "OLLAMA_MODEL",
            "nvidia/nemotron-nano-12b-v2-vl:free",
        )
    )
    ollama_base_url: str = field(
        default_factory=lambda: os.getenv(
            "OLLAMA_BASE_URL",
            "http://172.16.109.33:11434/api/chat",
        )
    )
    openrouter_api_key: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_API_KEY", "")
    )
    openrouter_model: str = field(
        default_factory=lambda: os.getenv(
            "OPENROUTER_MODEL",
            "nvidia/nemotron-nano-12b-v2-vl:free",
        )
    )
    openrouter_max_tokens: int = field(
        default_factory=lambda: int(os.getenv("OPENROUTER_MAX_TOKENS", "4096"))
    )
    data_agent_max_tokens: int = field(
        default_factory=lambda: int(os.getenv("DATA_AGENT_MAX_TOKENS", "8192"))
    )
    # Table transcription on a local Ollama can run long with the 8192-token
    # budget, so the DataAgent keeps the historical 1h ceiling instead of the
    # tighter MODEL_CALL_TIMEOUT_SECONDS: long but legitimate generations
    # survive there, while vision regions degrade fast.
    data_agent_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("DATA_AGENT_TIMEOUT_SECONDS", "3600"))
    )
    # How many jobs the UnifiedQueue may run at once. Production keeps one;
    # raising it is what makes the model-call admission capacity below matter
    # (#590). Multi-job execution is experimental and gated: a value above 1 is
    # refused unless ``queue_multi_job_experimental`` is set, because #238 W1
    # still owes per-source fairness, a public cancellation API and the
    # memory/failure-isolation decisions. The opt-in is separate from this size
    # so changing one sizing value cannot enable multi-job mode. The model-call
    # floor is checked at startup.
    queue_max_concurrent: int = field(
        default_factory=lambda: int(os.getenv("QUEUE_MAX_CONCURRENT", "1"))
    )
    # Explicit acknowledgement for the gate above (default false).
    queue_multi_job_experimental: bool = field(
        default_factory=lambda: (
            os.getenv("QUEUE_MULTI_JOB_EXPERIMENTAL", "false").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        )
    )
    # Process-wide model execution capacity, independent of transient loops.
    model_call_workers: int = field(
        default_factory=lambda: int(os.getenv("MODEL_CALL_WORKERS", "4"))
    )
    # -1 (the default when the variable is absent) derives the pending floor
    # from the queue's concurrency and VISION_CONCURRENCY, so a configured burst
    # fits instead of being rejected. A non-negative explicit value is honoured;
    # startup warns when it is too small for the configured jobs. -1 is the
    # explicit derive sentinel, consumed once, at construction: a value this
    # instance derived is kept in sync by revalidate() as its inputs change,
    # but resetting the field to -1 afterwards is rejected, not re-derived
    # (#935).
    model_call_max_pending: int = field(
        default_factory=lambda: int(os.getenv("MODEL_CALL_MAX_PENDING", "-1"))
    )
    vision_region_max_tokens: int = field(
        default_factory=lambda: int(os.getenv("VISION_REGION_MAX_TOKENS", "2000"))
    )
    # Output cap of one try at checking whether a formula region holds
    # mathematics. The check gets at most two answer tries, so a model stuck
    # repeating itself costs a region at most twice this.
    formula_check_max_tokens: int = field(
        default_factory=lambda: int(os.getenv("FORMULA_CHECK_MAX_TOKENS", "1000"))
    )
    # How many picture descriptions run concurrently inside one job. It bounds
    # the load on the model provider: 2 is safe for rate-limited hosted APIs
    # and for a local Ollama (whose server queues anything beyond its own
    # parallelism). The formula recognition stage shares the bound because its
    # fallback is the same vision model. Jobs at once multiply this bound, so
    # MODEL_CALL_MAX_PENDING must cover the product (#590) under sequential
    # enrichment (ADR-0021/#831): one stage bound applies per job at a time, and
    # cancellation overlap can temporarily admit one extra job.
    vision_concurrency: int = field(
        default_factory=lambda: int(os.getenv("VISION_CONCURRENCY", "2"))
    )
    # Vision calls that fail in a row before the rest of the job's vision
    # calls (pictures and tables) are skipped and degrade at once, so a
    # provider that went down does not cost every remaining object up to two
    # call deadlines. 0 never skips.
    vision_breaker_threshold: int = field(
        default_factory=lambda: int(os.getenv("VISION_BREAKER_THRESHOLD", "3"))
    )
    # Seconds a vision stage waits before trying once more, one at a time,
    # the pictures or tables left without a usable description or reading.
    # The first of those calls tests the provider: when it fails again, the
    # rest are skipped.
    vision_retry_pass_delay_seconds: int = field(
        default_factory=lambda: int(os.getenv("VISION_RETRY_PASS_DELAY_SECONDS", "60"))
    )
    # Minimum agreement (0-1 F1 of letters, digits and math symbols) between
    # a recognized formula and the text-layer text it replaces. Below it the
    # recognition is taken as a misread and the formula keeps its text; the
    # correct LaTeX of the reference case scores 0.87-1.0 against its text
    # layer, a formula read from the wrong crop around 0.3.
    formula_text_agreement_min: float = field(
        default_factory=lambda: float(os.getenv("FORMULA_TEXT_AGREEMENT_MIN", "0.75"))
    )
    # Per-call HTTP timeout for the model clients (OpenRouter/Ollama), far
    # below REQUEST_TIMEOUT: a normal region answer takes 45-90s and a
    # legitimate full-budget generation stays under ~7 minutes, so a call
    # still running after this bound is hung, and the region degrades instead
    # of stalling the job for up to REQUEST_TIMEOUT. Callers with longer
    # legitimate answers override it (DATA_AGENT_TIMEOUT_SECONDS for tables).
    model_call_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("MODEL_CALL_TIMEOUT_SECONDS", "600"))
    )
    # Reuse a stored vision answer for identical region content (same image
    # bytes, prompt, model and budget), so retries and restarted jobs do not
    # pay for descriptions again. Keyed on content, so it also deduplicates
    # identical images across pages.
    vision_region_cache_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("VISION_REGION_CACHE_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        ),
    )
    openrouter_base_url: str = field(
        default_factory=lambda: os.getenv(
            "OPENROUTER_BASE_URL",
            "https://openrouter.ai/api/v1/chat/completions",
        )
    )
    openrouter_site_url: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_SITE_URL", "")
    )
    openrouter_app_name: str = field(
        default_factory=lambda: os.getenv(
            "OPENROUTER_APP_NAME",
            "a11y-devs-describer",
        )
    )
    pipeline_engine: str = field(
        default_factory=lambda: os.getenv("PIPELINE_ENGINE", "pddl")
    )
    # Legacy PDF Unicode repair (phase B): "off", "detect" or "repair".
    # "detect" only records the observation and the warning; "repair" applies
    # NFC, the dotless-i rule and spacing diacritics to prose, headers/footers
    # and table cells. The default preserves the previous behavior.
    legacy_unicode_repair: str = field(
        default_factory=lambda: os.getenv("LEGACY_UNICODE_REPAIR", "off").strip().lower()
    )
    # Inline math in the prose of a PDF (#265, ADR 0011): "fonts" reads the text
    # layer's math fonts and baselines through the Toolbox's document.text.spans
    # and writes each expression as $…$; "off" leaves the text as extracted.
    inline_math_detection: str = field(
        default_factory=lambda: os.getenv("INLINE_MATH_DETECTION", "fonts").strip().lower()
    )

    # Bump on remote model/provider configuration changes retaining URL/id/version.
    processing_model_revision: str = field(
        default_factory=lambda: os.getenv("PROCESSING_MODEL_REVISION", "")
    )

    # Fusão multi-provider (Fase 4 do plano docstruct)
    # "single": comportamento atual (um provider, fallback PyMuPDF).
    # "dual": extrai com dois providers e funde via docstruct.fusion.
    fusion_mode: str = field(default_factory=lambda: os.getenv("FUSION_MODE", "single"))
    fusion_secondary_provider: str = field(
        default_factory=lambda: os.getenv("FUSION_SECONDARY_PROVIDER", "mineru")
    )
    # Pages per document the VLM judge may adjudicate in dual fusion: the
    # deterministic router settles the rest, and 0 turns the judge off.
    fusion_judge_max_pages: int = field(
        default_factory=lambda: int(os.getenv("FUSION_JUDGE_MAX_PAGES", "5"))
    )
    # Take the secondary provider's page where the deterministic router prefers
    # it (tables, formulas, a nearly empty primary page); false keeps every page
    # from the primary provider, as before.
    fusion_apply_page_routes: bool = field(
        default_factory=lambda: (
            os.getenv("FUSION_APPLY_PAGE_ROUTES", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        )
    )
    # Deprecated, without effect: with FUSION_MODE=dual the Toolbox's
    # document.fusion.candidate@1 always fuses (#804). Read only so that the
    # identities of runs stored before keep matching; it will be removed.
    fusion_candidate_toolbox_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("FUSION_CANDIDATE_TOOLBOX_ENABLED", "false").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        )
    )
    toolbox_fusion_candidate_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_FUSION_CANDIDATE_PROVIDER",
            provider_default("toolbox_fusion_candidate_provider"),
        )
    )

    # Acessilia Toolbox settings
    toolbox_base_url: str = field(
        default_factory=lambda: os.getenv("TOOLBOX_BASE_URL", "http://localhost:8002")
    )
    # Comma-separated URLs of *independent* Toolbox deployments, tried in order
    # by the capability clients (docs/adr/0006). Empty means TOOLBOX_BASE_URL
    # only, which should point at the load balancer in front of the replicas.
    toolbox_base_urls: str = field(
        default_factory=lambda: os.getenv("TOOLBOX_BASE_URLS", "")
    )
    # With AI_CLIENT=toolbox, the Toolbox VLM provider that serves the agents'
    # chats through the Toolbox VLM gateway (docs/adr/0012).
    toolbox_vlm_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_VLM_PROVIDER", provider_default("toolbox_vlm_provider")
        )
    )
    # Structural extraction keeps the historical TOOLBOX_PROVIDER variable for
    # backward compatibility. Specialized capabilities use providers bound to
    # their own contracts in the Toolbox registry. Every default comes from
    # libs/sdk/src/acessilia_sdk/toolbox/capabilities.py.
    toolbox_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_PROVIDER", provider_default("toolbox_provider")
        )
    )
    toolbox_layout_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_LAYOUT_PROVIDER", provider_default("toolbox_layout_provider")
        )
    )
    toolbox_pdf_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_PDF_PROVIDER", provider_default("toolbox_pdf_provider")
        )
    )
    toolbox_math_recognize_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_MATH_RECOGNIZE_PROVIDER",
            provider_default("toolbox_math_recognize_provider"),
        )
    )
    # ``math.recognize@2`` has its own key, so choosing its provider never moves
    # the ``@1`` default above (#1131, C-08).
    toolbox_math_recognize_v2_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER",
            provider_default("toolbox_math_recognize_v2_provider"),
        )
    )
    toolbox_math_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_MATH_PROVIDER", provider_default("toolbox_math_provider")
        )
    )
    toolbox_ocr_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_OCR_PROVIDER", provider_default("toolbox_ocr_provider")
        )
    )
    toolbox_page_ocr_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_PAGE_OCR_PROVIDER", provider_default("toolbox_page_ocr_provider")
        )
    )
    toolbox_adjudicate_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_ADJUDICATE_PROVIDER", provider_default("toolbox_adjudicate_provider")
        )
    )
    toolbox_table_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_TABLE_PROVIDER", provider_default("toolbox_table_provider")
        )
    )
    toolbox_orientation_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_ORIENTATION_PROVIDER", provider_default("toolbox_orientation_provider")
        )
    )
    toolbox_media_inspect_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_MEDIA_INSPECT_PROVIDER",
            provider_default("toolbox_media_inspect_provider"),
        )
    )
    toolbox_text_normalize_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_TEXT_NORMALIZE_PROVIDER",
            provider_default("toolbox_text_normalize_provider"),
        )
    )
    toolbox_unicode_repair_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_UNICODE_REPAIR_PROVIDER",
            provider_default("toolbox_unicode_repair_provider"),
        )
    )
    # The dual-source comparisons (#1130, document.fusion.compare@1). Its own
    # key, not the extraction's: the capability compares what the extractors
    # produced and is never the source of either side.
    toolbox_fusion_compare_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_FUSION_COMPARE_PROVIDER",
            provider_default("toolbox_fusion_compare_provider"),
        )
    )
    toolbox_structure_repair_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_STRUCTURE_REPAIR_PROVIDER",
            provider_default("toolbox_structure_repair_provider"),
        )
    )
    # The arrangement of the extracted structure before planning (#804 F1a).
    toolbox_structure_arrange_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_STRUCTURE_ARRANGE_PROVIDER",
            provider_default("toolbox_structure_arrange_provider"),
        )
    )
    # The visual-text analysis and the table computations the Core used to run
    # locally (#1135, document.visual.context@1 and document.table.normalize@1).
    # Their own keys: the docstruct compositions are not the extraction's.
    toolbox_visual_context_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_VISUAL_CONTEXT_PROVIDER",
            provider_default("toolbox_visual_context_provider"),
        )
    )
    toolbox_table_normalize_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_TABLE_NORMALIZE_PROVIDER",
            provider_default("toolbox_table_normalize_provider"),
        )
    )
    # The inline math marking the Core used to run locally (#1132,
    # document.math.mark_inline@1), served by the docstruct-math composition.
    # Its own key: it is neither the extraction's nor the formula OCR's.
    toolbox_inline_math_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_INLINE_MATH_PROVIDER",
            provider_default("toolbox_inline_math_provider"),
        )
    )
    toolbox_pdf_ua_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_PDF_UA_PROVIDER", provider_default("toolbox_pdf_ua_provider")
        )
    )
    # Spoken audio (MP3) is synthesized only by the Toolbox
    # (audio.synthesize@1); there is no local fallback (docs/adr/0003).
    toolbox_audio_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_AUDIO_PROVIDER", provider_default("toolbox_audio_provider")
        )
    )
    # PDF/UA is rendered only by the Toolbox (pinned Pandoc + TeX Live); there
    # is no local fallback (docs/adr/0003). When false, the format is skipped.
    toolbox_pdf_ua_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("TOOLBOX_PDF_UA_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        ),
    )
    # One request covers every render of the PDF, which share 600 s on the
    # Toolbox; giving up earlier would lose a file it is about to deliver.
    toolbox_pdf_ua_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_PDF_UA_TIMEOUT_SECONDS", "660"))
    )
    # Matches the audio capability's timeout_hint_seconds (300): a hung
    # synthesis is reported as an optional export error instead of waiting
    # for the shared timeout.
    toolbox_audio_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_AUDIO_TIMEOUT_SECONDS", "300"))
    )
    # Renders the Toolbox may spend, after the first one, to show as text only
    # the formulas LaTeX refuses (#258). 8 is the most it accepts, and a larger
    # value counts as 8; it isolates one bad formula among 16-32. Set to 1 to
    # go straight to every formula as text, or 0 to fail on a refused formula.
    toolbox_pdf_ua_math_bisect_budget: int = field(
        default_factory=lambda: max(
            0, int(os.getenv("TOOLBOX_PDF_UA_MATH_BISECT_BUDGET", "8"))
        )
    )
    toolbox_pdf_validate_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_PDF_VALIDATE_PROVIDER",
            provider_default("toolbox_pdf_validate_provider"),
        )
    )
    # The PDF/UA is audited with veraPDF on the Toolbox (pdf.validate.pdf_ua)
    # and the result e-mail summarizes it. When false, no audit is made.
    toolbox_pdf_validate_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("TOOLBOX_PDF_VALIDATE_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        ),
    )
    # Above the capability's timeout_hint_seconds (300), like the exports.
    toolbox_pdf_validate_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_PDF_VALIDATE_TIMEOUT_SECONDS", "330"))
    )
    # Failed rules the result e-mail lists; the rest are in the report packaged
    # with the files.
    pdf_ua_audit_max_rules: int = field(
        default_factory=lambda: int(os.getenv("PDF_UA_AUDIT_MAX_RULES", "10"))
    )
    # Share of a slide its pictures must cover for a presentation slide to be
    # described by the vision model as one image instead of read as text.
    slide_visual_coverage: float = field(
        default_factory=lambda: float(os.getenv("SLIDE_VISUAL_COVERAGE", "0.5"))
    )
    # On a slide read as text, fold the short text lying on or just around a
    # picture (its labels) into that picture, whose description transcribes
    # them in place, and merge the pictures a caption row spans.
    slide_fold_figure_labels: bool = field(
        default_factory=lambda: (
            os.getenv("SLIDE_FOLD_FIGURE_LABELS", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        )
    )
    # Enclose each described picture, table and formula of the delivered
    # formats in "[label]" … "[/label]" paragraphs; a job may override it.
    object_markers_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("OBJECT_MARKERS_ENABLED", "false").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        )
    )
    # Read again from its image a table that came back in the wrong shape
    # (rows collapsed into one, cells doubled), and use the new reading when it
    # is the same table read better.
    table_visual_review: bool = field(
        default_factory=lambda: (
            os.getenv("TABLE_VISUAL_REVIEW", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        )
    )
    # TXT and HTML are rendered only by the Toolbox and every job delivers them,
    # so there is no switch: without the capability the job fails.
    toolbox_canonical_export_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_CANONICAL_EXPORT_PROVIDER",
            provider_default("toolbox_canonical_export_provider"),
        )
    )
    # Twice the capability's timeout_hint_seconds (60).
    toolbox_canonical_export_timeout_seconds: int = field(
        default_factory=lambda: int(
            os.getenv("TOOLBOX_CANONICAL_EXPORT_TIMEOUT_SECONDS", "120")
        )
    )
    # Every document is assembled by the Toolbox, so there is no switch here either.
    toolbox_canonical_prepare_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_CANONICAL_PREPARE_PROVIDER",
            provider_default("toolbox_canonical_prepare_provider"),
        )
    )
    # Twice the capability's timeout_hint_seconds (30).
    toolbox_canonical_prepare_timeout_seconds: int = field(
        default_factory=lambda: int(
            os.getenv("TOOLBOX_CANONICAL_PREPARE_TIMEOUT_SECONDS", "60")
        )
    )
    toolbox_docx_provider: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_DOCX_PROVIDER", provider_default("toolbox_docx_provider")
        )
    )
    # DOCX is rendered only by the Toolbox (pinned Pandoc); there is no local
    # fallback (docs/adr/0003). When false, the format is skipped.
    toolbox_docx_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("TOOLBOX_DOCX_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        ),
    )
    # Same margin over the capability's timeout_hint_seconds (180) as PDF/UA.
    toolbox_docx_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_DOCX_TIMEOUT_SECONDS", "300"))
    )
    # media.inspect runs only on the Toolbox (docs/adr/0003). When false, the
    # step is skipped; a Toolbox failure degrades the run visibly.
    toolbox_media_inspect_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("TOOLBOX_MEDIA_INSPECT_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        ),
    )
    toolbox_api_key: str = field(
        default_factory=lambda: os.getenv("TOOLBOX_API_KEY", "")
    )
    # The structural extraction runs through run_blocking, which waits for the
    # thread on cancellation. This per-attempt HTTP timeout follows the
    # Toolbox providers' 600 s timeout; the extraction-wide deadline below is
    # what bounds a cancelled job.
    toolbox_structure_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_STRUCTURE_TIMEOUT_SECONDS", "600"))
    )
    # Total wall-clock budget for the remote extraction step: upload, retries,
    # failover and the primary/secondary providers. Two providers at 600 s plus
    # upload and network margin; retries and failover cannot extend it.
    toolbox_extraction_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_EXTRACTION_TIMEOUT_SECONDS", "1500"))
    )
    # A cancel request is best-effort and must never delay the API: the whole
    # batch of active operations, including closing its HTTP client, gets this
    # short wall-clock budget (ADR-0019).
    toolbox_cancel_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("TOOLBOX_CANCEL_TIMEOUT_SECONDS", "5"))
    )
    toolbox_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_TIMEOUT_SECONDS", "3600"))
    )
    # Bounded retries after a timeout or an unavailable instance, on the same
    # endpoint, with exponential backoff and jitter (docs/adr/0006). They apply
    # only to capabilities the SDK registry marks idempotent, as the Toolbox
    # contract publishes them (#406); a call to any other capability gets one
    # attempt and no failover. 0 disables retries. A timeout
    # is retried too, so a hung call can take up to
    # TOOLBOX_TIMEOUT_SECONDS * (TOOLBOX_RETRIES + 1) per endpoint.
    toolbox_retries: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_RETRIES", "1"))
    )
    toolbox_retry_backoff_seconds: float = field(
        default_factory=lambda: float(os.getenv("TOOLBOX_RETRY_BACKOFF_SECONDS", "0.5"))
    )
    # Availability gate for planning methods that call the Toolbox: "enforce"
    # (default) reads the live catalogue and makes what it publishes the
    # planning problem's input, failing closed without a usable catalogue;
    # "off" skips the check. The former "observe" mode was removed (#809) and
    # now falls back to "enforce".
    toolbox_availability_gate: str = field(
        default_factory=lambda: os.getenv(
            "TOOLBOX_AVAILABILITY_GATE", "enforce"
        ).strip().lower()
    )
    toolbox_catalog_refresh_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_CATALOG_REFRESH_SECONDS", "60"))
    )
    toolbox_catalog_stale_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOOLBOX_CATALOG_STALE_SECONDS", "900"))
    )
    toolbox_verify_authority: bool = field(
        default_factory=lambda: _bool_from_env_alias(("TOOLBOX_VERIFY_AUTHORITY",), False)
    )
    toolbox_use_artifact_store: bool = field(
        default_factory=lambda: (
            os.getenv("TOOLBOX_USE_ARTIFACT_STORE", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        ),
    )
    toolbox_use_remote_cache: bool = field(
        default_factory=lambda: (
            os.getenv("TOOLBOX_USE_REMOTE_CACHE", "true").strip().lower()
            in {"1", "true", "yes", "on", "sim"}
        ),
    )
    # TTS voice for the MP3 export, sent to the Toolbox's audio.synthesize.
    # A voice belongs to one provider, so the default is empty: the Toolbox then
    # uses the default voice of the provider in use.
    tts_voice: str = field(default_factory=lambda: os.getenv("TTS_VOICE", "").strip())
    pddl_execute_dry_run: bool = field(
        default_factory=lambda: _strict_bool_from_env_alias(
            ("PDDL_EXECUTE_DRY_RUN", "PMV_EXECUTE_DRY_RUN"),
            True,
        )
    )
    pddl_planner_backend: str = field(
        default_factory=lambda: _str_from_env_alias(
            ("PDDL_PLANNER_BACKEND", "PMV_PLANNER_BACKEND"),
            "internal",
        )
    )
    pddl_preferred_plan: str = field(
        default_factory=lambda: _str_from_env_alias(
            ("PDDL_PREFERRED_PLAN", "PMV_PREFERRED_PLAN"),
            "internal",
        )
    )
    pddl_fast_downward: str = field(
        default_factory=lambda: _str_from_env_alias(
            ("PDDL_FAST_DOWNWARD", "PMV_FAST_DOWNWARD"),
            "",
        )
    )
    pddl_max_replans: int = int(
        os.getenv("PDDL_MAX_REPLANS", os.getenv("PMV_MAX_REPLANS", "2"))
    )
    # Replans after a run that changed the obligations without failing (#832).
    pddl_max_discovery_replans: int = int(os.getenv("PDDL_MAX_DISCOVERY_REPLANS", "3"))
    pddl_fast_downward_alias: str = field(
        default_factory=lambda: _str_from_env_alias(
            ("PDDL_FAST_DOWNWARD_ALIAS", "PMV_FAST_DOWNWARD_ALIAS"),
            "",
        )
    )
    pddl_fast_downward_search: str = field(
        default_factory=lambda: _str_from_env_alias(
            ("PDDL_FAST_DOWNWARD_SEARCH", "PMV_FAST_DOWNWARD_SEARCH"),
            "astar(blind())",
        )
    )
    # The planning profile (ADR-0037, #934 PR 3c-3c-2): ``obligations@2.4`` (the
    # default) or ``causal@1``, which runs the causal formula stage after the
    # 2.4 execution. Opt-in; it needs ``PDDL_FAST_DOWNWARD``. A blank value
    # (a template's empty key) means the default. No ``PMV_`` alias: those are
    # deprecated (``test_deprecated_configuration``), so a new setting has none.
    pddl_planning_profile: str = field(
        default_factory=lambda: os.getenv("PDDL_PLANNING_PROFILE", "").strip() or "obligations@2.4"
    )

    # The logical commitment pilot (ADR-0041, #1068), read only when a job is
    # created. See docs/logical-commitment-pilot.md before turning it on.
    logical_commitment_pilot: bool = field(
        default_factory=lambda: _bool_from_env_alias(("LOGICAL_COMMITMENT_PILOT",), False)
    )

    # New jobs write their planning manifest as core-planning-manifest:1.0.0
    # (#908). Turn it off before going back to a version that does not read it:
    # see docs/core-planning-manifest.md.
    core_planning_manifest_writes: bool = field(
        default_factory=lambda: _bool_from_env_alias(("CORE_PLANNING_MANIFEST_WRITES",), True)
    )

    # Interface Settings
    enabled_interfaces: str = field(
        default_factory=lambda: os.getenv("ENABLED_INTERFACES", "api,telegram,web")
    )

    # API Settings (lazy defaults: environment state at instantiation, not import time)
    api_host: str = field(
        default_factory=lambda: os.getenv("API_HOST", "0.0.0.0"),
    )
    api_port: int = field(
        default_factory=lambda: int(os.getenv("API_PORT", "8000")),
    )
    api_base_url: str = field(
        default_factory=lambda: os.getenv("API_BASE_URL", "http://localhost:8000"),
    )
    web_base_url: str = field(
        default_factory=lambda: os.getenv("WEB_BASE_URL", "http://localhost:8001"),
    )
    web_port: int = field(
        default_factory=lambda: int(os.getenv("WEB_PORT", "8001")),
    )

    # Build info (injected via Docker build --build-arg or environment variables)
    git_commit: str = field(default_factory=lambda: os.getenv("GIT_COMMIT", ""))
    image_tag: str = field(default_factory=lambda: os.getenv("IMAGE_TAG", ""))
    image_digest: str = field(default_factory=lambda: os.getenv("IMAGE_DIGEST", ""))

    # I18N Settings
    # Preferred runtime locale. Blank means "negotiate from the process
    # environment (LOCALE/LANGUAGE) and, failing that, fall back to the
    # default en_US locale."
    locale: str = field(default_factory=lambda: os.getenv("LOCALE", "").strip())
    # Comma-separated list of locales the software makes available to remote
    # users. Anything outside this list is not offered as a bot-facing locale.
    i18n_locales_active: tuple[str, ...] = field(
        default_factory=lambda: parse_locales(
            os.getenv("I18N_LOCALES_ACTIVE", "en_US,pt_BR")
        )
    )

    # SMTP Settings
    smtp_server: str = field(
        default_factory=lambda: os.getenv("SMTP_SERVER", "smtp.gmail.com")
    )
    smtp_port: int = field(default_factory=lambda: int(os.getenv("SMTP_PORT", "587")))
    smtp_user: str = field(default_factory=lambda: os.getenv("SMTP_USER", ""))
    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", ""))
    smtp_from: str = field(default_factory=lambda: os.getenv("SMTP_FROM", ""))
    smtp_name: str = field(default_factory=lambda: os.getenv("SMTP_NAME", "Bot Acess"))

    def __setattr__(self, name: str, value: object) -> None:
        """Clear the derived-pending marker on an assignment to that field (#935).

        ``_model_call_max_pending_derived`` is a plain instance attribute, not
        a declared dataclass field: it is bookkeeping about this instance's
        own derivation, not a configuration value, so it must stay out of
        ``dataclasses.fields(Settings)`` and the settings classification the
        effective-configuration record requires every field to have
        (``tests/test_effective_configuration.py``). It comes into existence
        here, the first time ``model_call_max_pending`` is assigned (always
        true after ``__init__``). ``_rederive_model_call_max_pending``
        restores it as its own last step when it is the one doing the
        writing, so only an external, explicit assignment ends up clearing
        it.
        """
        if name == "model_call_max_pending":
            object.__setattr__(self, "_model_call_max_pending_derived", False)
        object.__setattr__(self, name, value)

    def __post_init__(self) -> None:
        """Derive the unset pending capacity, validate, then create the dirs."""
        if self.model_call_max_pending == -1:
            self.model_call_max_pending = max(
                DEFAULT_MODEL_CALL_MAX_PENDING,
                self.model_call_admission_floor(),
            )
            self._model_call_max_pending_derived = True
        self.validate()
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def validate(self) -> None:
        """Check the configuration invariants (#935).

        ``Settings`` stays mutable because tests override individual fields.
        A caller that consumes process configuration calls ``revalidate()``
        — which also refreshes a stale construction-derived pending capacity
        before checking — rather than this method directly; the model-call
        executor's path is covered independently by ``ModelCallLimits``'s own
        construction check. Either way, an ordinary assignment cannot
        silently start a component with an invalid value. Raises
        ``ValueError``; unlike at construction, a post-construction ``-1``
        for ``MODEL_CALL_MAX_PENDING`` is rejected here, not re-derived,
        since the sentinel is consumed only once, at construction.
        """
        if self.max_pages < 1:
            raise ValueError(f"MAX_PAGES must be positive, got {self.max_pages}")
        self._validate_pilot()
        self._validate_extraction_providers()
        if self.toolbox_retries < 0:
            raise ValueError(f"TOOLBOX_RETRIES must be zero or positive, got {self.toolbox_retries}")
        if self.toolbox_retry_backoff_seconds < 0:
            raise ValueError(
                "TOOLBOX_RETRY_BACKOFF_SECONDS must be zero or positive, "
                f"got {self.toolbox_retry_backoff_seconds}"
            )
        if self.pdf_ua_audit_max_rules < 0:
            raise ValueError(
                f"PDF_UA_AUDIT_MAX_RULES must be zero or positive, got {self.pdf_ua_audit_max_rules}"
            )
        if not 0 < self.slide_visual_coverage <= 1:
            raise ValueError(
                "SLIDE_VISUAL_COVERAGE must be greater than 0 and at most 1, "
                f"got {self.slide_visual_coverage}"
            )
        if self.queue_max_concurrent < 1:
            raise ValueError(
                f"QUEUE_MAX_CONCURRENT must be positive, got {self.queue_max_concurrent}"
            )
        self.validate_queue_concurrency()
        if self.audit_api_token and self.audit_api_token == self.operations_api_token:
            raise ValueError(
                "AUDIT_API_TOKEN must differ from OPERATIONS_API_TOKEN"
            )
        if self.audit_api_token and self.audit_api_token == self.observability_api_token:
            raise ValueError(
                "AUDIT_API_TOKEN must differ from OBSERVABILITY_API_TOKEN"
            )
        if self.model_call_workers < 1:
            raise ValueError(
                f"MODEL_CALL_WORKERS must be positive, got {self.model_call_workers}"
            )
        if self.formula_check_max_tokens < 1:
            raise ValueError(
                f"FORMULA_CHECK_MAX_TOKENS must be positive, got {self.formula_check_max_tokens}"
            )
        if self.vision_concurrency < 1:
            raise ValueError(
                f"VISION_CONCURRENCY must be positive, got {self.vision_concurrency}"
            )
        if self.model_call_max_pending < 0:
            raise ValueError(
                "MODEL_CALL_MAX_PENDING must be zero or positive, "
                f"got {self.model_call_max_pending}"
            )

    def _rederive_model_call_max_pending(self) -> None:
        """Refresh a construction-derived pending capacity after its inputs change.

        Only the value this instance itself derived from the ``-1`` sentinel
        is kept in sync; an explicit value — the sentinel was never used, or
        a later assignment replaced the derived number — is left untouched
        (#935, RV-01). Not folded into ``validate()``: this is derivation
        (it mutates), ``validate()`` is a pure check.
        """
        if not self._model_call_max_pending_derived:
            return
        self.model_call_max_pending = max(
            DEFAULT_MODEL_CALL_MAX_PENDING, self.model_call_admission_floor()
        )
        self._model_call_max_pending_derived = True

    def revalidate(self) -> None:
        """Refresh a stale derivation, then validate (#935).

        Consumption boundaries call this instead of ``validate()`` directly,
        so a mutation to ``QUEUE_MAX_CONCURRENT``, ``VISION_CONCURRENCY`` or
        ``MODEL_CALL_WORKERS`` cannot leave a construction-derived pending
        capacity stale and only checked for being nonnegative.
        """
        self._rederive_model_call_max_pending()
        self.validate()

    def _validate_pilot(self) -> None:
        if self.logical_commitment_pilot and self.pddl_planning_profile != "obligations@2.4":
            raise ValueError("LOGICAL_COMMITMENT_PILOT requires PDDL_PLANNING_PROFILE=obligations@2.4")
        if self.logical_commitment_pilot and self.pddl_execute_dry_run:
            raise ValueError(
                "LOGICAL_COMMITMENT_PILOT requires PDDL_EXECUTE_DRY_RUN=false: "
                "a dry run only simulates the plan, so no formula would be recognized"
            )
        if self.logical_commitment_pilot and not self.toolbox_verify_authority:
            raise ValueError(
                "LOGICAL_COMMITMENT_PILOT requires TOOLBOX_VERIFY_AUTHORITY=true: "
                "without it, a call sent before an interruption can never be read"
            )

    def _validate_extraction_providers(self) -> None:
        """Refuse a provider that recognizes content before the first plan (#1262).

        The secondary is checked in every ``FUSION_MODE``, so turning the fusion
        on never reveals a refused one. The Core refuses it again when it runs.
        """
        for variable, provider in (
            ("TOOLBOX_PROVIDER", self.toolbox_provider),
            ("FUSION_SECONDARY_PROVIDER", self.fusion_secondary_provider),
        ):
            check_extraction_provider(variable, provider)

    def validate_queue_concurrency(self) -> None:
        """Refuse multi-job queue execution without the explicit opt-in.

        Called by ``__post_init__`` and by ``create_unified_queue`` so a
        ``Settings`` mutated after construction is revalidated before it can
        start a queue (#830).
        """
        if not multi_job_execution_authorized(
            self.queue_max_concurrent, self.queue_multi_job_experimental
        ):
            raise ValueError(MULTI_JOB_GATE_MESSAGE)

    def model_call_admission_floor(self, jobs_at_once: int | None = None) -> int:
        """Pending calls implied by the nominal ``jobs × VISION_CONCURRENCY`` demand.

        Each job may have up to ``VISION_CONCURRENCY`` calls in flight at one
        stage; the workers run them and the pending FIFO holds the rest. The
        value is the additional capacity beyond the workers (never negative),
        not the total. It sizes the default setting and the warning's
        recommendation; it is not a startup gate, and cancellation overlap can
        still reject calls when the nominal value is met.
        """
        jobs = self.queue_max_concurrent if jobs_at_once is None else jobs_at_once
        jobs = max(1, jobs)
        return max(0, jobs * self.vision_concurrency - self.model_call_workers)

    def model_call_capacity_warning(self, jobs_at_once: int | None = None) -> str | None:
        """Why the model-call capacity cannot admit every configured job, if so.

        The check is deliberately **nominal**: it compares the configured jobs'
        ``QUEUE_MAX_CONCURRENT × VISION_CONCURRENCY`` with the workers and
        pending slots. It does not cover the queue's cancellation overlap,
        which can present up to ``(QUEUE_MAX_CONCURRENT + 1) ×
        VISION_CONCURRENCY`` calls while a cancelled job's blocking work is
        still joining. Over capacity remains a degraded mode, not an unsafe
        one, so the caller warns instead of refusing startup.

        A conservative ``(J + 1) × V`` check was evaluated and explicitly not
        adopted (#968): it would raise the recommended pending capacity for a
        transient window without evidence that the extra memory and wait are
        recovered as throughput. #238 W1 owns that evidence. The message names
        the nominal pending capacity that removes the configured-jobs gap and
        the overlap it does not cover.

        ``(J + 1) × V`` estimates demand from the queue's counted jobs under
        sequential enrichment. It is not a guarantee of runner occupancy:
        abandoned calls from earlier jobs can retain reservations, and the
        runner still bounds admitted work.
        """
        jobs = self.queue_max_concurrent if jobs_at_once is None else jobs_at_once
        jobs = max(1, jobs)
        required = jobs * self.vision_concurrency
        admitted = self.model_call_workers + self.model_call_max_pending
        if required <= admitted:
            return None
        overlap = (jobs + 1) * self.vision_concurrency
        return (
            "nominal model-call admission capacity is below the configured job concurrency: "
            f"{jobs} job(s) x VISION_CONCURRENCY={self.vision_concurrency} = {required} calls, "
            f"but MODEL_CALL_WORKERS + MODEL_CALL_MAX_PENDING = {admitted}. "
            f"Raise MODEL_CALL_MAX_PENDING to at least {self.model_call_admission_floor(jobs)} "
            "or lower QUEUE_MAX_CONCURRENT/VISION_CONCURRENCY. This check is nominal: "
            f"cancellation overlap can present up to {overlap} calls from the queue's "
            "counted jobs under sequential enrichment, and is not covered; abandoned "
            "calls may also retain reservations. Excess calls are rejected, not queued "
            "(#590, #968)."
        )

    # Deprecated aliases for the old PMV-prefixed configuration: they warn,
    # and will be removed (see ``deprecated_configuration``).
    @property
    def pmv_execute_dry_run(self) -> bool:
        _warn_deprecated_property("pmv_execute_dry_run", "pddl_execute_dry_run")
        return self.pddl_execute_dry_run

    @property
    def pmv_planner_backend(self) -> str:
        _warn_deprecated_property("pmv_planner_backend", "pddl_planner_backend")
        return self.pddl_planner_backend

    @property
    def pmv_preferred_plan(self) -> str:
        _warn_deprecated_property("pmv_preferred_plan", "pddl_preferred_plan")
        return self.pddl_preferred_plan

    @property
    def pmv_fast_downward(self) -> str:
        _warn_deprecated_property("pmv_fast_downward", "pddl_fast_downward")
        return self.pddl_fast_downward

    @property
    def pmv_fast_downward_alias(self) -> str:
        _warn_deprecated_property("pmv_fast_downward_alias", "pddl_fast_downward_alias")
        return self.pddl_fast_downward_alias

    @property
    def pmv_fast_downward_search(self) -> str:
        _warn_deprecated_property("pmv_fast_downward_search", "pddl_fast_downward_search")
        return self.pddl_fast_downward_search

    @property
    def bot_token_valid(self) -> bool:
        return bool(self.bot_token)

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def db_path(self) -> Path:
        return self.data_dir / "history.db"


def _default_extensions() -> set[str]:
    return {
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".tiff",
        ".tif",
        ".docx",
        ".html",
    }


def _path_from_env(env_var: str, default: Path) -> Path:
    raw_value = os.getenv(env_var)
    path = Path(raw_value).expanduser() if raw_value else default
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


#: The deprecated PMV-prefixed environment variables and their replacements.
#: "PMV" (a minimum viable product) named the first iterations of the PDDL
#: pipeline; these aliases are still read, with a warning, and will be removed.
DEPRECATED_ENV_ALIASES: dict[str, str] = {
    "PMV_EXECUTE_DRY_RUN": "PDDL_EXECUTE_DRY_RUN",
    "PMV_PLANNER_BACKEND": "PDDL_PLANNER_BACKEND",
    "PMV_PREFERRED_PLAN": "PDDL_PREFERRED_PLAN",
    "PMV_FAST_DOWNWARD": "PDDL_FAST_DOWNWARD",
    "PMV_MAX_REPLANS": "PDDL_MAX_REPLANS",
    "PMV_FAST_DOWNWARD_ALIAS": "PDDL_FAST_DOWNWARD_ALIAS",
    "PMV_FAST_DOWNWARD_SEARCH": "PDDL_FAST_DOWNWARD_SEARCH",
}


_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "sim"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off", "nao", "n\u00e3o"})


def _is_off(value: str | None) -> bool:
    """Whether a switch is set, and to anything the settings do not read as on."""
    switch = (value or "").strip().lower()
    return bool(switch) and switch not in _TRUE_VALUES


def deprecated_configuration(environ: Mapping[str, str], pipeline_engine: str) -> list[str]:
    """One message per deprecated name the configuration still uses.

    ``setup_process`` logs them at startup, so an operator sees what to
    rename before the aliases are removed.
    """
    messages = []
    for old, new in DEPRECATED_ENV_ALIASES.items():
        if old not in environ:
            continue
        if new in environ:
            messages.append(f"{old} is deprecated and ignored, since {new} is set: remove {old}")
        else:
            messages.append(f"{old} is deprecated: rename it to {new}")
    if _is_off(environ.get("FUSION_CANDIDATE_TOOLBOX_ENABLED")):
        messages.append(
            "FUSION_CANDIDATE_TOOLBOX_ENABLED=false is deprecated and ignored, since the "
            "Toolbox always fuses with FUSION_MODE=dual: remove "
            "FUSION_CANDIDATE_TOOLBOX_ENABLED"
        )
    if pipeline_engine.strip().lower() == "pmv":
        messages.append("PIPELINE_ENGINE=pmv is deprecated: set PIPELINE_ENGINE=pddl")
    return messages


def _warn_deprecated_property(old: str, new: str) -> None:
    warnings.warn(
        f"Settings.{old} is deprecated: use Settings.{new}", DeprecationWarning, stacklevel=3
    )


def _str_from_env_alias(env_vars: tuple[str, ...], default: str) -> str:
    for env_var in env_vars:
        raw_value = os.getenv(env_var)
        if raw_value is not None:
            return raw_value
    return default


def _int_set_from_env(env_var: str) -> frozenset[int]:
    """Parse a comma-separated list of numeric ids, ignoring malformed entries.

    A malformed entry is never allowed to become an operator: the result only
    holds the values that parsed, so a typo locks that id out instead of
    matching it or opening the command to everyone.
    """
    values: set[int] = set()
    for entry in os.getenv(env_var, "").split(","):
        value = entry.strip()
        if not value:
            continue
        try:
            values.add(int(value))
        except ValueError:
            continue
    return frozenset(values)


def _bool_from_env_alias(env_vars: tuple[str, ...], default: bool) -> bool:
    for env_var in env_vars:
        raw_value = os.getenv(env_var)
        if raw_value is not None:
            return raw_value.strip().lower() in _TRUE_VALUES
    return default


def _strict_bool_from_env_alias(env_vars: tuple[str, ...], default: bool) -> bool:
    """Read a switch whose misspelling must not count as ``false``.

    The first variable that is set decides, as in ``_bool_from_env_alias``; an
    empty or unknown value there is refused instead of read as off.
    """
    for env_var in env_vars:
        raw_value = os.getenv(env_var)
        if raw_value is None:
            continue
        value = raw_value.strip().lower()
        if value in _TRUE_VALUES:
            return True
        if value in _FALSE_VALUES:
            return False
        raise ValueError(f"{env_var} must be true or false, not {raw_value!r}")
    return default


settings = Settings()
