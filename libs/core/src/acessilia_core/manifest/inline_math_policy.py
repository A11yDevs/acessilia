"""The inline math detection policy a work manifest records (#873, #1054).

The job's ``DocumentConfig`` is the authority; the manifest records the
effective value so the pure selector (``inline_math_policy``) never reads the
ambient configuration. The functions live at the manifest level, below the
pipeline stages and the executor, so execution can apply the policy to its
working copy without importing a handler or an enrichment module.
"""

from __future__ import annotations

from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest

#: The manifest field that records the run's inline-math detection policy
#: (#873), the values it accepts, and the legacy default. The job configuration
#: owns the value; a work manifest carries it so the selector never reads the
#: ambient configuration.
INLINE_MATH_POLICY_KEY = "inline_math_detection_policy"
INLINE_MATH_POLICIES = frozenset({"fonts", "off"})
INLINE_MATH_LEGACY_POLICY = "fonts"


def record_inline_math_policy(manifest: ProcessingManifest, policy: str) -> str:
    """Record the run's effective policy in a work manifest (#873).

    The job's configuration is authoritative at every composition point (a new
    run, a recovered checkpoint, a migration seed). A different value already
    recorded is replaced, with a warning, so the selector and the plan/replan
    reconciliation agree with the job. Execution paths that receive the job's
    ``DocumentConfig`` use it directly (``_inline_math_enabled``) and are
    never governed by a divergent recorded value. An invalid job policy is
    refused instead of silently disabling the step."""
    if policy not in INLINE_MATH_POLICIES:
        raise ValueError(
            "inline_math_detection must be one of "
            + ", ".join(sorted(INLINE_MATH_POLICIES))
            + f"; got {policy!r}"
        )
    recorded = manifest.extractor.configuration.get(INLINE_MATH_POLICY_KEY)
    if recorded is not None and recorded != policy:
        logger.warning(
            "Manifest {}: {} {!r} differs from the job policy {!r}; using the "
            "job policy",
            manifest.manifest_id,
            INLINE_MATH_POLICY_KEY,
            recorded,
            policy,
        )
    manifest.extractor.configuration[INLINE_MATH_POLICY_KEY] = policy
    return policy
