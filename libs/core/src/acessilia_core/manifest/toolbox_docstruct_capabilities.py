"""Shared plumbing of the two docstruct Toolbox capabilities (#1135, C-10).

``document.visual.context@1`` and ``document.table.normalize@1`` publish the
same envelope rules (one flat, closed object per operation, every property
required unless stated otherwise) and the same binding shape
(``request_fingerprint``, ``input_digest`` and
``versions{composition, provider, docstruct}``). This module holds what both
Core seams
(:mod:`acessilia_core.manifest.toolbox_visual_context` and
:mod:`acessilia_core.manifest.toolbox_table_normalize`) verify and classify the
same way, so the two cannot drift:

- the request digest the capability echoes (``sha256`` of the canonical JSON of
  the request without ``contract`` and ``operation``), computed by the Core
  before the call, which is the key the durable record needs (H1, spec §9);
- the ``ToolboxProviderOutputInvalid`` conditions of the shared envelope;
- the error classes of spec §8.1 (always propagate) and §8.2.1 (deterministic
  rejection of the input, which a rerun would answer the same; anything else is
  transient or the capability's own side and may be retried by a new
  execution).

Neither seam falls back to a local computation: the docstruct functions these
capabilities replace left the Core with this migration (spec §7 of #1135).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, TypeVar

from acessilia_core.config import ToolboxConfig
from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.ports import (
    CallOperationSlot,
    RunPorts,
    answer_of,
    failed_call,
    remote_operation,
)
from acessilia_core.remote_call_correlation import (
    call_request_fingerprint,
    call_target_slot,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
    ToolboxUnsupportedMediaType,
    ToolboxUploadTooLarge,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

#: The Toolbox instance that answers is not, or may not be, the one that holds
#: the operation. Raised before the request is sent or on reading its answer.
AUTHORITY_ERRORS: tuple[type[Exception], ...] = (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
)

#: Errors whose outcome the Core cannot know, plus the ones it never converts
#: into a method failure (spec §8.1 of #1135; ADR-0040): an authority refusal, a
#: cancellation, a wait timeout, a pending recovery and an answer that violates
#: its own published contract all propagate. A cancellation and a contract
#: violation are decided outcomes, so their record is written before the error
#: leaves; a wait timeout and a recovery keep it unwritten, and an authority
#: refusal is decided only before the request is sent (:func:`outcome_unknown`).
PROPAGATING_ERRORS: tuple[type[Exception], ...] = (
    *AUTHORITY_ERRORS,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
    ToolboxRecoveryRequired,
)

#: Errors whose outcome the Core cannot know (spec §9): no durable state is
#: written for them, because the call may still be running or may have answered.
UNKNOWN_OUTCOME_ERRORS: tuple[type[Exception], ...] = (
    ToolboxOperationWaitTimeout,
    ToolboxRecoveryRequired,
)

#: Re-sending the same input would answer the same (spec §8.2.1): the input was
#: rejected, not the provider's availability. The order of the ``isinstance``
#: checks matters -- ``ToolboxInvalidInput`` is a ``ToolboxCapabilityError`` and
#: ``ToolboxProviderOutputInvalid`` a ``ToolboxContractViolation`` -- so the
#: contract violation is classified before this tuple is consulted.
DETERMINISTIC_ERRORS: tuple[type[Exception], ...] = (
    ToolboxInvalidInput,
    ToolboxUploadTooLarge,
    ToolboxUnsupportedMediaType,
    ValueError,
)

#: The keys every published ``binding.versions`` of the two capabilities names.
VERSION_KEYS: tuple[str, ...] = ("composition", "provider", "docstruct")


@asynccontextmanager
async def open_client(client_cls: type[Any], toolbox: Any) -> AsyncIterator[Any]:
    """One capability client for one logical operation, closed afterwards."""
    from acessilia_core.toolbox.toolbox_client import make_toolbox_client

    client = make_toolbox_client(client_cls, toolbox)
    try:
        yield client
    finally:
        await client.close()


class OutcomeMixin:
    """What both seams' outcomes share: the answer, the failure and ``ok``."""

    failure: Any
    answer: Any

    @property
    def ok(self) -> bool:
        """Whether the operation produced an answer the caller may adopt."""
        return self.failure is None and self.answer is not None


def invalid_answer(subject: str, message: str) -> ToolboxProviderOutputInvalid:
    """The error of an answer the Core refuses: ``subject`` names the call."""
    return ToolboxProviderOutputInvalid(f"The Toolbox {subject} {message}")


def digest(value: Any) -> str:
    """``sha256:`` over the Core's canonical JSON serialization of ``value``."""
    return "sha256:" + json_sha256(value)


def request_digest(request: Mapping[str, Any]) -> str:
    """The ``binding.input_digest`` the capability echoes for ``request`` (H1).

    The published rule: the digest of the request content without ``contract``
    and ``operation``. The Core computes it before the call, so a record of a
    failed call still has its key.
    """
    content = {
        key: value
        for key, value in request.items()
        if key not in ("contract", "operation")
    }
    return digest(content)


@dataclass(frozen=True)
class VerifiedBinding:
    """The evidence of one answer: what produced it (spec §4.1 of #1135)."""

    request_fingerprint: str
    input_digest: str
    versions: dict[str, str]


def verified_binding(
    document: Mapping[str, Any],
    request: Mapping[str, Any],
    *,
    composition: str,
    capability: str,
) -> VerifiedBinding:
    """The answer's ``binding``, verified against the request it answers.

    A binding that does not echo the request's digest, that omits a published
    version, or that was produced by another composition is a contract
    violation, never a result to apply (ADR-0032 item 6).
    """
    binding = document.get("binding")
    if not isinstance(binding, Mapping):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered without a binding"
        )
    versions = binding.get("versions")
    if not isinstance(versions, Mapping):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered without binding.versions"
        )
    checked = {key: versions.get(key) for key in VERSION_KEYS}
    if not all(isinstance(value, str) and value for value in checked.values()):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered without the published "
            f"binding.versions ({', '.join(VERSION_KEYS)})"
        )
    expected = request_digest(request)
    if binding.get("input_digest") != expected:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered a binding whose "
            f"input_digest {binding.get('input_digest')!r} is not the request's {expected!r}"
        )
    fingerprint = binding.get("request_fingerprint")
    if not isinstance(fingerprint, str) or not fingerprint.startswith("sha256:"):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered without a request "
            f"fingerprint ({fingerprint!r})"
        )
    if checked["composition"] != composition:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered composition "
            f"{checked['composition']!r}, not {composition!r}"
        )
    return VerifiedBinding(
        request_fingerprint=fingerprint,
        input_digest=expected,
        versions={key: str(value) for key, value in checked.items()},
    )


def verified_document(
    envelope: Any, *, contract: str, operation: str, capability: str
) -> dict[str, Any]:
    """The payload of one response envelope, verified as the expected answer."""
    document = envelope.get("document") if isinstance(envelope, Mapping) else None
    if not isinstance(document, dict):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered without a document object"
        )
    if document.get("contract") != contract:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered with contract "
            f"{document.get('contract')!r}, not {contract!r}"
        )
    if document.get("operation") != operation:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox {capability} capability answered operation "
            f"{document.get('operation')!r}, not {operation!r}"
        )
    return document


def outcome_unknown(error: BaseException) -> bool:
    """Whether the Toolbox may still hold a result for the call that failed.

    No state is recorded then: the journal keeps the row unresolved, and a
    decided state would contradict it (#1280).
    """
    return isinstance(error, UNKNOWN_OUTCOME_ERRORS) or (
        isinstance(error, AUTHORITY_ERRORS) and failed_call(error).maybe_admitted
    )


def retryable(error: BaseException) -> bool:
    """Whether the same call, sent again by a new execution, may succeed.

    A transient or capability-side failure may be retried; a deterministic
    rejection of the input, an answer that violates its own contract and an
    authority refusal may not (spec §8.2.1 of #1135).
    """
    if isinstance(error, (ToolboxProviderOutputInvalid, *AUTHORITY_ERRORS)):
        return False
    return not isinstance(error, DETERMINISTIC_ERRORS)


def terminal_state(error: BaseException) -> str:
    """The canonical record state of a failed call (spec §9 of #1135).

    A contract violation and an authority refusal are the Core's own failure to
    trust the answer -- ``failed``; a rejection or an outage that the processing
    continued past is ``degraded``, unless the caller decides the method refuses
    (then it passes ``failed`` itself).
    """
    untrusted = isinstance(error, (ToolboxProviderOutputInvalid, *AUTHORITY_ERRORS))
    return "failed" if untrusted else "degraded"


#: The typed answer a caller reads from a verified document.
ParsedT = TypeVar("ParsedT")


@dataclass(frozen=True)
class CapabilitySeam:
    """One docstruct capability's identity, and the call both seams share.

    The two seams verify and record their answers the same way, so the call is
    written once here instead of twice: the id, the contract, the composition
    and the label differ per capability, the journal correlation and the
    binding verification do not.
    """

    capability_id: str
    contract: str
    composition: str
    label: str

    async def answer(
        self,
        client: Any,
        request: dict[str, Any],
        *,
        manifest: ProcessingManifest,
        toolbox: ToolboxConfig,
        ports: RunPorts | None,
        target_id: str,
        parse: Callable[[dict[str, Any]], ParsedT],
    ) -> tuple[ParsedT, VerifiedBinding, str | None]:
        """One verified answer, with its binding and the journal's operation id.

        An error names its operation (:func:`acessilia_core.ports.failed_call`),
        whether the call or the reading of its answer raised it.
        """
        slot, fingerprint = journal_identity(
            capability=self.capability_id,
            operation=request["operation"],
            request=request,
            manifest_id=manifest.source.document_id,
            revision=manifest.revision,
            target_id=target_id,
        )
        operations = None if ports is None else ports.operations
        with remote_operation(
            operations,
            slot,
            capability=self.capability_id,
            request_fingerprint=fingerprint,
            verify_authority=toolbox.verify_authority,
            # Outside a job there is no journal, but the call still carries its
            # operation context; only a journaled call's id reaches the record.
            fallback_task_id=str(manifest.source.document_id),
        ) as identifier:
            envelope = await client.execute_document(
                request, use_remote_cache=toolbox.use_remote_cache
            )
        operation_id = None if operations is None else identifier
        with answer_of(operation_id):
            document = verified_document(
                envelope,
                contract=self.contract,
                operation=request["operation"],
                capability=self.label,
            )
            binding = verified_binding(
                document, request, composition=self.composition, capability=self.label
            )
            return parse(document), binding, operation_id


__all__ = [
    "AUTHORITY_ERRORS",
    "CapabilitySeam",
    "DETERMINISTIC_ERRORS",
    "PROPAGATING_ERRORS",
    "UNKNOWN_OUTCOME_ERRORS",
    "VERSION_KEYS",
    "VerifiedBinding",
    "digest",
    "invalid_answer",
    "journal_identity",
    "manifest_revision",
    "open_client",
    "OutcomeMixin",
    "outcome_unknown",
    "request_digest",
    "retryable",
    "terminal_state",
    "verified_binding",
    "verified_document",
]


def manifest_revision(raw: Any) -> int:
    """The manifest revision the journal needs: a positive integer."""
    try:
        revision = int(raw)
    except (TypeError, ValueError):
        return 1
    return revision if revision >= 1 else 1


def journal_identity(
    *,
    capability: str,
    operation: str,
    request: Mapping[str, Any],
    manifest_id: str,
    revision: Any,
    target_id: str,
) -> tuple[CallOperationSlot, str]:
    """The journal slot and the sealed binding of one call, known before it runs.

    The slot is deterministic per (call, request content, target), so a retry or
    a resume reuses the journal's row; the fingerprint is the Core's own seal of
    the command it is about to send (spec §9 of #1135). The SDK computes
    neither.
    """
    input_digest = request_digest(request)
    return (
        call_target_slot(f"{capability}:{target_id}", f"{operation}:{input_digest}"),
        call_request_fingerprint(
            capability=capability,
            request_fingerprint=digest(
                {"request": request, "operation": operation}
            ),
            input_fingerprint=input_digest,
            context_fingerprint=digest(
                {"capability": capability, "operation": operation}
            ),
            manifest_id=manifest_id,
            manifest_revision=manifest_revision(revision),
            target_id=target_id,
        ),
    )
