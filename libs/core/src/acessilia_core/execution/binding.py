"""The binding between a nominal plan and the manifest it was planned from.

The plan stores the manifest's identity and the SHA-256 of its canonical
payload; the executor refuses to run when the manifest it receives is not the
one the plan was built from (#1054). The validation lives here, outside the
executor module, so ``execution/executor.py`` keeps its size budget with room
for the execution logic (D4, #402, #365).
"""

from __future__ import annotations

from acessilia_core.execution.messages import (
    EXE_DOMAIN_DESCRIPTION_CHANGED,
    EXE_DOMAIN_PDDL_CHANGED,
    EXE_MANIFEST_CHANGED_AFTER_PLANNING,
    EXE_PLAN_DIFFERENT_DOMAIN,
    EXE_PLAN_DOMAIN_VERSION_INCOMPATIBLE,
    EXE_PLAN_OTHER_MANIFEST,
    EXE_PLAN_REVISION_MISMATCH,
    EXE_PLAN_UNKNOWN_OBLIGATIONS,
)
from acessilia_core.hashing import json_sha256
from acessilia_core.i18n import t
from acessilia_core.manifest.contracts import require_same_contract
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.domain_bundle import DomainBundle
from acessilia_core.planning.models import NominalPlan


def validate_binding(
    domain: DomainBundle,
    plan: NominalPlan,
    manifest: ProcessingManifest,
    *,
    resumed: ProcessingManifest | None = None,
) -> None:
    """Validate that the plan is bound to this manifest, domain, and revision.

    The manifest must be byte-identical to the planning manifest: only the
    executor's internal working copy may carry the job's inline-math policy,
    and it is never the object validated here (#1054).

    Args:
        domain (DomainBundle): Execution domain the plan's domain identity
            must match.
        plan (NominalPlan): Plan whose domain name/version/hashes and manifest
            id/revision/sha are checked against the domain and manifest.
        manifest (ProcessingManifest): Manifest whose identity and payload
            hash must match what the plan captured at planning time.
        resumed (ProcessingManifest | None): Working manifest a resumed
            execution starts from. Its content has moved on, so it is not
            hashed, but it must keep the planning manifest's contract (#908).

    Raises:
        ValueError: When any binding check fails, carrying the localized
            message.
    """
    if plan.domain.name != domain.name:
        raise ValueError(t(EXE_PLAN_DIFFERENT_DOMAIN))
    if plan.domain.version != domain.version:
        raise ValueError(t(EXE_PLAN_DOMAIN_VERSION_INCOMPATIBLE))
    if plan.domain.domain_sha256 != domain.domain_sha256:
        raise ValueError(t(EXE_DOMAIN_PDDL_CHANGED))
    if plan.domain.description_sha256 != domain.description_sha256:
        raise ValueError(t(EXE_DOMAIN_DESCRIPTION_CHANGED))
    if plan.manifest_id != manifest.manifest_id:
        raise ValueError(t(EXE_PLAN_OTHER_MANIFEST))
    if plan.manifest_revision != manifest.revision:
        raise ValueError(
            t(EXE_PLAN_REVISION_MISMATCH).format(
                plan_revision=plan.manifest_revision,
                manifest_revision=manifest.revision,
            )
        )
    payload = manifest.model_dump(mode="json", by_alias=True)
    if plan.manifest_sha256 != json_sha256(payload):
        raise ValueError(t(EXE_MANIFEST_CHANGED_AFTER_PLANNING))
    if resumed is not None:
        require_same_contract(manifest, resumed)
    known = {item.id for item in manifest.obligations}
    unknown = set(plan.selected_obligations) - known
    if unknown:
        raise ValueError(
            t(EXE_PLAN_UNKNOWN_OBLIGATIONS).format(unknown=sorted(unknown))
        )
    # Revalidate unchecked copies/mutations, including each step's declared scope.
    NominalPlan.model_validate(plan.model_dump())
