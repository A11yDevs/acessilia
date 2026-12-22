"""Canonical English msgids for the deterministic method results and the VLM judge.

These strings are user-facing: the executor persists ``MethodResult.message`` in
the obligation attempts (``ExecutionStepResult.message`` and the manifest), and
the orchestrator publishes the last attempt as ``last_message`` in the
open-obligations summary. Handlers must resolve them with :func:`acessilia_core.i18n.t`
or :func:`acessilia_core.i18n.n` when the step runs, never at import time, so the
request locale applies.

Entries whose text depends on a count are ``(singular, plural)`` pairs and must
also be registered in ``scripts/gen_locale_catalogs.PLURAL_MESSAGES``.
"""

from __future__ import annotations

MSG_HANDLER_OBLIGATION_NOT_FOUND = "Obligation not found: {obligation_id}"

MSG_VISION_NO_PICTURE = "No picture found for the obligation"
MSG_VISION_UNDESCRIBED = "Picture without a textual description: {ids}"
MSG_VISION_CONTEXT_UNAVAILABLE = (
    "The visual-text context could not be computed for this document"
)
MSG_TABLE_LIMITS_EXCEEDED = "Table over the published limits, so it cannot be validated: {ids}"
MSG_TABLE_NORMALIZE_UNAVAILABLE = (
    "The table normalization capability could not validate these tables: {ids}"
)
MSG_TABLE_NOT_ASSESSED = (
    "The tables could not be assessed for misreading, so they were left unread: {ids}"
)
MSG_VISION_VALIDATED = (
    "Picture description validated for {count} picture",
    "Picture descriptions validated for {count} pictures",
)
MSG_PICTURES_DESCRIBED = (
    "Picture description ran for {count} picture: {described} described, {formulas} read as "
    "formulas, {already} already described; left undescribed: {left}",
    "Picture description ran for {count} pictures: {described} described, {formulas} read as "
    "formulas, {already} already described; left undescribed: {left}",
)
MSG_INLINE_MATH_MARKED = (
    "Inline math ran for {count} element: {marked} runs marked in {elements} elements, "
    "{unmatched} left unmatched; detection: {detection}",
    "Inline math ran for {count} elements: {marked} runs marked in {elements} elements, "
    "{unmatched} left unmatched; detection: {detection}",
)
MSG_FORMULA_REGIONS_CLASSIFIED = (
    "Formula region classification ran for {count} formula: {math} mathematical, {pictures} "
    "drawings described as pictures, {unresolved} sent to human review, {already} decided "
    "before this attempt; left unclassified: {left}",
    "Formula region classification ran for {count} formulas: {math} mathematical, {pictures} "
    "drawings described as pictures, {unresolved} sent to human review, {already} decided "
    "before this attempt; left unclassified: {left}",
)
MSG_FORMULAS_RECOGNIZED = (
    "Formula recognition ran for {count} formula: {recognized} recognized ({methods}), "
    "{numbered} equation numbers separated, {pictures} read as pictures; left as they were: {left}",
    "Formula recognition ran for {count} formulas: {recognized} recognized ({methods}), "
    "{numbered} equation numbers separated, {pictures} read as pictures; left as they were: {left}",
)

MSG_TABLE_NO_TABLE = "No table found for the obligation"
MSG_TABLE_NO_STRUCTURE = "Table without tabular structure: {ids}"
MSG_TABLES_ENRICHED = (
    "Table enrichment ran for {count} table: {needing} needed a reading, {structured} got a "
    "structure; left as they were: {left}; inline math: {inline} ({marked} runs marked)",
    "Table enrichment ran for {count} tables: {needing} needed a reading, {structured} got a "
    "structure; left as they were: {left}; inline math: {inline} ({marked} runs marked)",
)
MSG_TABLE_VALIDATED = (
    "Table structure validated for {count} table",
    "Table structures validated for {count} tables",
)

MSG_NORMALIZE_NO_TEXT = "No text eligible for normalization"
MSG_NORMALIZE_FAILED = "Text normalization failed ({reason}); no targets were updated"
MSG_NORMALIZE_STALE = "Text normalization response is stale; no targets were updated"
MSG_NORMALIZE_APPLIED = (
    "Normalization assessed {count} element; {changed} changed",
    "Normalization assessed {count} elements; {changed} changed",
)

MSG_UNICODE_REPAIR_NO_TEXT = "No text eligible for Unicode repair"
MSG_UNICODE_REPAIR_FAILED = "Unicode repair failed ({reason}); no targets were updated"
MSG_UNICODE_REPAIR_OVERSIZED = (
    "Unicode repair skipped: page(s) {pages} exceed the request limit ({limits}); "
    "no targets were updated"
)
MSG_UNICODE_REPAIR_APPLIED = (
    "Unicode repair applied to {done}/{total} element; {review} for review",
    "Unicode repair applied to {done}/{total} elements; {review} for review",
)
MSG_UNICODE_REPAIR_APPLIED_PARTIAL = (
    "Unicode repair applied to {done}/{total} element; {review} for review "
    "(excluded oversized page(s): {pages})",
    "Unicode repair applied to {done}/{total} elements; {review} for review "
    "(excluded oversized page(s): {pages})",
)

MSG_LINE_NUMBERS_NONE = "No marginal line number found"
MSG_LINE_NUMBERS_EXTRACTED = (
    "{count} marginal line number extracted from {blocks}",
    "{count} marginal line numbers extracted from {blocks}",
)

MSG_VERSE_NONE = "No verse block eligible for splitting"
MSG_VERSE_SPLIT = (
    "Verse split into {count} chunk from {blocks}",
    "Verse split into {count} chunks from {blocks}",
)

MSG_BLOCK_COUNT = ("{count} block", "{count} blocks")

MSG_TAILJOIN_NONE = "No tail block eligible for joining"
MSG_TAILJOIN_MISMATCH = (
    "The join does not match the obligation targets: survivor {survivor}, "
    "removed {removed}"
)
MSG_TAILJOIN_JOINED = (
    "Tail blocks joined: {before} -> {after} block on {pages} page(s)",
    "Tail blocks joined: {before} -> {after} blocks on {pages} page(s)",
)

MSG_HEADING_NONE = "No heading found for the obligation"
MSG_HEADING_REPAIRED = (
    "Heading hierarchy checked; {count} heading repaired",
    "Heading hierarchy checked; {count} headings repaired",
)

MSG_HUMAN_REVIEW = (
    "Escalated to human review: no automated method satisfied {kind} "
    "({obligation_id})"
)

#: The causal formula stage (#934 PR 3c-3c-1): a formula delivered only as its LaTeX.
MSG_CAUSAL_DEGRADED = "Causal profile: the formula was delivered only as its LaTeX ({outcome})"
#: The causal formula stage: a formula the loop did not deliver before it ended.
MSG_CAUSAL_UNDELIVERED = "Causal profile: the formula was not delivered ({status}; the loop ended {outcome})"

MSG_SKELETON_NO_MATCH = "The secondary provider's skeleton did not match the page"
MSG_SKELETON_APPLIED = "Skeleton order applied on pages {pages}"
MSG_SKELETON_CONFIRMED = "Skeleton order confirmed on pages {pages}"
MSG_XYCUT_NONE = "XY-cut found no reading-order change"
MSG_XYCUT_APPLIED = "XY-cut reading order applied on pages {pages}"

MSG_RESCUE_RESTORED = (
    "Blocks restored from the primary provider: {count} (pages {pages})"
)
MSG_RESCUE_ROUTED_COMPLETE = (
    "Pages {pages}, taken from the secondary provider, already carry the "
    "primary provider's text"
)
MSG_RESCUE_PRIMARY_KEPT = (
    "Pages {pages} keep the primary provider's extraction; no block is missing"
)
MSG_RESCUE_FUSED_PAGES = (
    "Pages {pages} were rewritten by the text fusion; the primary provider's "
    "blocks are no longer available"
)
MSG_RESCUE_REPLACED_UNKNOWN = (
    "Pages {pages} came from {provider}, but the extraction does not keep the "
    "primary page they replaced"
)
MSG_RESCUE_PRIMARY_UNREADABLE = (
    "Rescue-omitted found {count} unreadable primary row(s); no pages were changed"
)

MSG_SECONDARY_MISSING = "Secondary provider extraction missing from the manifest"
MSG_PROVIDER_PAIR_UNCALIBRATED = (
    "Rule calibrated for {expected}; current pair: {primary}+{secondary}"
)
MSG_SECONDARY_UNAVAILABLE = "Secondary provider extraction unavailable: {path}"
MSG_SECONDARY_CHANGED = (
    "Secondary provider extraction changed: sha256 differs from the artifact "
    "recorded in the manifest ({path})"
)
MSG_SECONDARY_UNREADABLE = "Secondary provider extraction unreadable: {path}"

MSG_TABLE_SOURCE = "Table source chosen: {reasons}"
MSG_ROUTER_NO_PAGE = "Obligation has no page for the router"
MSG_ROUTER_SECONDARY = (
    "Page router chose the secondary provider ({routes}); the page swap is "
    "not applied automatically"
)
MSG_ROUTER_PRIMARY = "Page router keeps the primary provider on pages {pages}"
MSG_SINGLE_PROVIDER_ONLY = "single-provider is only valid for fuse-providers"
MSG_DUAL_FUSION_FAILED = "Dual-provider fusion failed: {error_type}: {error}"
MSG_DUAL_FUSION_UNSUCCESSFUL = "Dual-provider fusion did not complete successfully"
MSG_DUAL_FUSION_SINGLE_PROVIDER = (
    "Dual-provider fusion ran with a single provider ({provider}); "
    "replanning required"
)
MSG_DUAL_FUSION_DONE = "Dual-provider fusion completed successfully"

MSG_MATH_NO_FORMULA = "No formula found for the obligation"
MSG_FORMULA_DELIVERY_PENDING = "Logical consumption of formula observations is pending"
MSG_MATHML_GENERATED = (
    "MathML generated for {count} formula",
    "MathML generated for {count} formulas",
)
MSG_MATHML_GENERATED_PARTIAL = (
    "MathML generated for {done}/{total} formula",
    "MathML generated for {done}/{total} formulas",
)
MSG_VERBALIZATION_GENERATED = (
    "Verbalization generated for {count} formula",
    "Verbalization generated for {count} formulas",
)
MSG_VERBALIZATION_GENERATED_PARTIAL = (
    "Verbalization generated for {done}/{total} formula",
    "Verbalization generated for {done}/{total} formulas",
)

MSG_JUDGE_RENDER_FAILED = "Page {page_number} could not be rendered: {error}"
MSG_JUDGE_REFUSED = "VLM judge refused the call: {error_type}: {error}"
MSG_JUDGE_UNAVAILABLE = "VLM judge unavailable: {error_type}: {error}"
MSG_JUDGE_INVALID_PB = (
    "VLM judge returned no valid pB for page {page_number}: {p_b}"
)
MSG_JUDGE_NO_PAGES = "No page has both transcriptions for the VLM judge"
MSG_JUDGE_PREFERS_OTHER = (
    "VLM judge prefers the other provider ({routes}); the page swap is not "
    "applied automatically"
)
MSG_JUDGE_AGREES = "agree"
MSG_JUDGE_CONFIRMS = "VLM judge confirms the applied page: {pages}"

#: The one message of the Toolbox comparisons (#1130). A capability that
#: refused, was unavailable or answered outside its contract is a failure of the
#: method, never an empty recommendation and never a local computation: the
#: pages and the typed reason say which obligation degraded and why.
MSG_COMPARE_FAILED = (
    "The Toolbox comparison {operation} produced no applicable answer "
    "({error_type}: {error}); nothing was applied"
)

MSG_TABLES: tuple[tuple[str, str], ...] = (
    MSG_VISION_VALIDATED,
    MSG_PICTURES_DESCRIBED,
    MSG_INLINE_MATH_MARKED,
    MSG_FORMULA_REGIONS_CLASSIFIED,
    MSG_FORMULAS_RECOGNIZED,
    MSG_TABLES_ENRICHED,
    MSG_TABLE_VALIDATED,
    MSG_NORMALIZE_APPLIED,
    MSG_UNICODE_REPAIR_APPLIED,
    MSG_UNICODE_REPAIR_APPLIED_PARTIAL,
    MSG_LINE_NUMBERS_EXTRACTED,
    MSG_VERSE_SPLIT,
    MSG_BLOCK_COUNT,
    MSG_TAILJOIN_JOINED,
    MSG_HEADING_REPAIRED,
    MSG_MATHML_GENERATED,
    MSG_MATHML_GENERATED_PARTIAL,
    MSG_VERBALIZATION_GENERATED,
    MSG_VERBALIZATION_GENERATED_PARTIAL,
)

#: Every single-form msgid this module exports, for the catalog generator.
SINGLE_MESSAGES: tuple[str, ...] = (
    MSG_HANDLER_OBLIGATION_NOT_FOUND,
    MSG_VISION_CONTEXT_UNAVAILABLE,
    MSG_VISION_NO_PICTURE,
    MSG_VISION_UNDESCRIBED,
    MSG_TABLE_NO_TABLE,
    MSG_TABLE_LIMITS_EXCEEDED,
    MSG_TABLE_NORMALIZE_UNAVAILABLE,
    MSG_TABLE_NOT_ASSESSED,
    MSG_TABLE_NO_STRUCTURE,
    MSG_NORMALIZE_NO_TEXT,
    MSG_NORMALIZE_FAILED,
    MSG_NORMALIZE_STALE,
    MSG_UNICODE_REPAIR_NO_TEXT,
    MSG_UNICODE_REPAIR_FAILED,
    MSG_UNICODE_REPAIR_OVERSIZED,
    MSG_LINE_NUMBERS_NONE,
    MSG_VERSE_NONE,
    MSG_TAILJOIN_NONE,
    MSG_TAILJOIN_MISMATCH,
    MSG_HEADING_NONE,
    MSG_HUMAN_REVIEW,
    MSG_CAUSAL_DEGRADED,
    MSG_CAUSAL_UNDELIVERED,
    MSG_SKELETON_NO_MATCH,
    MSG_SKELETON_APPLIED,
    MSG_SKELETON_CONFIRMED,
    MSG_XYCUT_NONE,
    MSG_XYCUT_APPLIED,
    MSG_RESCUE_RESTORED,
    MSG_RESCUE_ROUTED_COMPLETE,
    MSG_RESCUE_PRIMARY_KEPT,
    MSG_RESCUE_FUSED_PAGES,
    MSG_RESCUE_REPLACED_UNKNOWN,
    MSG_RESCUE_PRIMARY_UNREADABLE,
    MSG_SECONDARY_MISSING,
    MSG_PROVIDER_PAIR_UNCALIBRATED,
    MSG_SECONDARY_UNAVAILABLE,
    MSG_SECONDARY_CHANGED,
    MSG_SECONDARY_UNREADABLE,
    MSG_TABLE_SOURCE,
    MSG_ROUTER_NO_PAGE,
    MSG_ROUTER_SECONDARY,
    MSG_ROUTER_PRIMARY,
    MSG_SINGLE_PROVIDER_ONLY,
    MSG_DUAL_FUSION_FAILED,
    MSG_DUAL_FUSION_UNSUCCESSFUL,
    MSG_DUAL_FUSION_SINGLE_PROVIDER,
    MSG_DUAL_FUSION_DONE,
    MSG_MATH_NO_FORMULA,
    MSG_FORMULA_DELIVERY_PENDING,
    MSG_JUDGE_RENDER_FAILED,
    MSG_JUDGE_REFUSED,
    MSG_JUDGE_UNAVAILABLE,
    MSG_JUDGE_INVALID_PB,
    MSG_JUDGE_NO_PAGES,
    MSG_JUDGE_PREFERS_OTHER,
    MSG_COMPARE_FAILED,
    MSG_JUDGE_AGREES,
    MSG_JUDGE_CONFIRMS,
)

__all__ = [
    "MSG_TAILJOIN_JOINED",
    "MSG_TAILJOIN_MISMATCH",
    "MSG_TABLES",
    "SINGLE_MESSAGES",
    *[name for name in globals() if name.startswith("MSG_")],
]
