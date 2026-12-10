"""The Core's only seam to ``document.fusion.compare@1`` (#1130, C-05).

The Toolbox computes the four dual-source comparisons the Core used to run in
process (``docstruct.fusion.{skeleton,similarity,noise,judge}``,
``docstruct.fusion.adjudication``, ``docstruct.tables.ast``); this module sends
what :mod:`acessilia_core.pipeline.fusion_compare_wire` projects, verifies the
answers it parses, and hands the plan-method handlers typed values. It never
compares anything itself and never falls back to a local comparison.

Division of work (ADR-0032, ``D-F2-3``):

- **The capability compares.** One operation per request, an opaque calibrated
  strategy, and a strict element projection in.
- **The Core adopts.** What a recommendation changes, the ids it generates, the
  splice, the renumbering, the obligation it replans for and the
  calibrated-pair guard all stay in the Core
  (``pipeline/handlers/{order,fusion,rescue,judge}.py``).
- **Nothing local replaces it.** A refused or unavailable capability is the
  method's own explicit failure, which replans or escalates to review; a
  cancellation, an authority refusal and an answer that violates its own
  published contract propagate unconverted (ADR-0040, #1003). Neither an empty
  result nor a local computation ever stands in for an answer.

Batching. A logical operation is carried by one request per whole-page batch,
in reading order, within the published bounds (12 MiB, 2,000 pages, 2,000
elements per side). A batch the transport refuses with ``413
upload_too_large`` is retried in halves down to a single page; a single page
that still does not fit fails its obligation explicitly, because the Core will
not split one page's decision. Every batch is verified before its pages are
applied, and the caller applies nothing unless the whole operation was
validated (atomicity): a failed attempt must leave the manifest as it found it,
and the executor does not roll back.

Observability (maintainer decision of 2026-12-10, option A). The correlation of
each call is recorded in the existing operational journal in ``history.db``
(:func:`acessilia_core.ports.remote_operation`): the capability and the sealed
``request_fingerprint`` of the request it ran, with the operation's terminal
state. What the Core did with the answer is recorded next to the method's own
evidence as a :func:`compare_evidence` artifact, which names the same
fingerprint, digest, binding versions and journal operation id -- so a later
reader can tell which binding produced each result and whether the Core adopted
it, without either record becoming a second authority. No primary or secondary
text is written to either record.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from acessilia_core.config import ToolboxConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.hashing import canonical_json
from acessilia_core.i18n import t
from acessilia_core.logger import logger
from acessilia_core.manifest.models import Artifact, ProcessingManifest
from acessilia_core.pipeline.fusion_compare_answers import (
    PARSERS,
    CompareBinding,
    verified_binding,
    verified_document,
)
from acessilia_core.pipeline.fusion_compare_wire import (
    MAX_ELEMENTS_PER_SIDE,
    MAX_PAGES,
    MAX_REQUEST_BYTES,
    OPERATIONS,
    CompareRequestTooLarge,
    Operation,
    PageInput,
    build_request,
    request_bytes,
    unique_ids,
)
from acessilia_core.pipeline.handlers.common import write_atomic_artifact
from acessilia_core.pipeline.handlers.messages import MSG_COMPARE_FAILED
from acessilia_core.ports import RunPorts, remote_operation
from acessilia_core.remote_call_correlation import (
    call_request_fingerprint,
    call_target_slot,
)
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxFusionCompareClient
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
    ToolboxUploadTooLarge,
)

#: The capability id, at the version the SDK allowlist binds.
CAPABILITY = "document.fusion.compare@1"

#: Errors the seam never converts into a method failure: an authority refusal
#: cannot authorize another method under another authority, a cancellation is a
#: terminal outcome rather than a quality gap, and an answer that violates its
#: own published contract is a defect (ADR-0040, #1003). The executor already
#: gives them their own terminal handling.
PROPAGATING_ERRORS: tuple[type[Exception], ...] = (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)


@dataclass(frozen=True)
class CompareContext:
    """The request's ``context``: identity, revision and provenance."""

    document_id: str
    revision: str
    primary_provider: str
    secondary_provider: str

    def payload(self) -> dict[str, str]:
        return {
            "document_id": self.document_id,
            "revision": self.revision,
            "primary_provider": self.primary_provider,
            "secondary_provider": self.secondary_provider,
        }


@dataclass(frozen=True)
class CompareBatch:
    """What one request carried and which binding answered it.

    ``operation_id`` is the existing journal's row for this call (``None``
    outside a job, where no call is registered); ``request_fingerprint`` is the
    seal that row holds. Together with the evidence artifact they are the
    correlation the maintainer decision asks for.
    """

    page_numbers: tuple[int, ...]
    primary_elements: int
    secondary_elements: int
    bytes: int
    request_fingerprint: str
    input_digest: str
    versions: dict[str, str]
    operation_id: str | None = None
    retried: bool = False

    def to_evidence(self) -> dict[str, Any]:
        return {
            "pages": list(self.page_numbers),
            "primary_elements": self.primary_elements,
            "secondary_elements": self.secondary_elements,
            "bytes": self.bytes,
            "request_fingerprint": self.request_fingerprint,
            "input_digest": self.input_digest,
            "versions": dict(self.versions),
            "operation_id": self.operation_id,
            "retried_for_size": self.retried,
        }


@dataclass(frozen=True)
class CompareFailure:
    """Why a logical operation produced no applicable answer.

    ``pages`` names the batch whose answer is missing, so the record says which
    obligation degraded and why; a failure never becomes an empty recommendation
    or a confirmation.
    """

    state: Literal["failed", "too_large"]
    reason: str
    pages: tuple[int, ...] = ()
    error_type: str = ""

    def to_evidence(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "reason": self.reason,
            "pages": list(self.pages),
            "error_type": self.error_type,
        }


@dataclass(frozen=True)
class CompareOutcome:
    """One logical operation: its batches, its typed pages and its failure."""

    operation: Operation
    context: CompareContext
    batches: tuple[CompareBatch, ...] = ()
    pages: tuple[Any, ...] = ()
    failure: CompareFailure | None = None

    @property
    def ok(self) -> bool:
        return self.failure is None

    def to_evidence(self, *, state: str, applied: dict[str, Any]) -> dict[str, Any]:
        """The applied-state record of this operation (no document content)."""
        evidence: dict[str, Any] = {
            "capability": CAPABILITY,
            "operation": self.operation,
            "document_id": self.context.document_id,
            "revision": self.context.revision,
            "primary_provider": self.context.primary_provider,
            "secondary_provider": self.context.secondary_provider,
            "state": state,
            "batches": [batch.to_evidence() for batch in self.batches],
            "applied": applied,
        }
        if self.failure is not None:
            evidence["failure"] = self.failure.to_evidence()
        return evidence


def compare_context(
    manifest: ProcessingManifest, *, primary_provider: str, secondary_provider: str
) -> CompareContext:
    """The request context of one operation over ``manifest``.

    The two providers are provenance: the capability never decides a direction
    from them, and the Core's calibrated-pair guard has already run.
    """
    return CompareContext(
        document_id=manifest.source.document_id,
        revision=str(manifest.revision),
        primary_provider=primary_provider or "unknown",
        secondary_provider=secondary_provider or "unknown",
    )


class _BatchFailure(Exception):
    """One batch's own failure, with the pages whose answer is missing.

    A retry in halves reports the half that failed, not the whole batch, so the
    record names what actually degraded.
    """

    def __init__(self, pages: tuple[int, ...], error: BaseException) -> None:
        super().__init__(str(error))
        self.pages = pages
        self.error = error


def _counts(pages: Sequence[PageInput]) -> tuple[int, int]:
    return (
        sum(len(page.primary_ids) for page in pages),
        sum(len(page.secondary_ids) for page in pages),
    )


def _excess(pages: Sequence[PageInput]) -> str | None:
    """The published element/page bound ``pages`` exceeds, if any."""
    if len(pages) > MAX_PAGES:
        return f"{len(pages)} pages (max {MAX_PAGES})"
    primary, secondary = _counts(pages)
    page = pages[0].page_number
    if primary > MAX_ELEMENTS_PER_SIDE:
        return f"page {page} with {primary} primary elements (max {MAX_ELEMENTS_PER_SIDE})"
    if secondary > MAX_ELEMENTS_PER_SIDE:
        return (
            f"page {page} with {secondary} secondary elements (max {MAX_ELEMENTS_PER_SIDE})"
        )
    return None


def _request(
    pages: Sequence[PageInput], *, operation: Operation, context: CompareContext
) -> dict[str, Any]:
    return build_request(operation, context.payload(), [page.payload for page in pages])


def batches_for(
    pages: Sequence[PageInput], *, operation: Operation, context: CompareContext
) -> tuple[tuple[PageInput, ...], ...]:
    """``pages`` split into whole-page batches inside the published bounds.

    Deterministic: the pages keep their reading order, and a batch is closed
    when adding the next page would exceed the page, element or byte bound. A
    single page outside the bounds raises
    :class:`~acessilia_core.pipeline.fusion_compare_wire.CompareRequestTooLarge`:
    its obligation degrades explicitly instead of being split mid-decision.
    """
    batches: list[tuple[PageInput, ...]] = []
    current: list[PageInput] = []
    for page in pages:
        excess = _excess([page])
        if excess is not None:
            raise CompareRequestTooLarge(excess)
        candidate = [*current, page]
        if current and (
            _excess(candidate) is not None
            or request_bytes(_request(candidate, operation=operation, context=context))
            > MAX_REQUEST_BYTES
        ):
            batches.append(tuple(current))
            current = [page]
            continue
        current = candidate
    if current:
        batches.append(tuple(current))
    return tuple(batches)


def _revision(raw: Any) -> int:
    """The manifest revision the journal needs: a positive integer."""
    try:
        revision = int(raw)
    except (TypeError, ValueError):
        return 1
    return revision if revision >= 1 else 1


def _journal_fingerprint(request: dict[str, Any], *, target_id: str) -> str:
    """The sealed binding the journal holds for this request.

    It is the Core's own identity for the command: the capability, the request
    and input digests, the document and revision, and the target. The SDK does
    not compute it, so a retry or a resume reuses the same journal row.
    """
    context = request["context"]
    digest = hashlib.sha256(canonical_json(request).encode("utf-8")).hexdigest()
    context_digest = hashlib.sha256(
        canonical_json(
            {key: value for key, value in context.items() if key != "input_digest"}
        ).encode("utf-8")
    ).hexdigest()
    return call_request_fingerprint(
        capability=CAPABILITY,
        request_fingerprint=f"sha256:{digest}",
        input_fingerprint=str(context["input_digest"]),
        context_fingerprint=f"sha256:{context_digest}",
        manifest_id=str(context["document_id"]),
        manifest_revision=_revision(context["revision"]),
        target_id=target_id,
    )


def _answer(
    request: dict[str, Any],
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
    target_id: str,
) -> tuple[dict[str, Any], CompareBinding, str | None]:
    """One verified answer, with its binding and the journal's operation id."""
    client = make_toolbox_client(ToolboxFusionCompareClient, toolbox)
    fingerprint = _journal_fingerprint(request, target_id=target_id)
    slot = call_target_slot(
        f"{CAPABILITY}:{target_id}",
        f"{request['operation']}:{request['context']['input_digest']}",
    )
    try:
        with remote_operation(
            None if ports is None else ports.operations,
            slot,
            capability=CAPABILITY,
            request_fingerprint=fingerprint,
            fallback_task_id=str(request["context"]["document_id"]),
        ) as operation_id:
            envelope = run_sync(
                client.compare(request, use_remote_cache=toolbox.use_remote_cache)
            )
    finally:
        run_sync(client.close())
    document = verified_document(envelope, request["operation"])
    return document, verified_binding(document, request), operation_id


def _run_batch(
    pages: Sequence[PageInput],
    *,
    operation: Operation,
    context: CompareContext,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
    target_id: str,
) -> tuple[list[Any], CompareBatch]:
    """One batch: send it, verify the answer and parse its typed pages.

    A request the transport refuses as too large is retried in halves, down to
    a single page, and recorded as retried.
    """
    request = _request(pages, operation=operation, context=context)
    try:
        document, binding, operation_id = _answer(
            request, toolbox=toolbox, ports=ports, target_id=target_id
        )
    except ToolboxUploadTooLarge as exc:
        if len(pages) == 1:
            raise _BatchFailure(tuple(page.page_number for page in pages), exc) from exc
        logger.warning(
            "fusion compare {}: the transport refused {} pages ({}); retrying in halves",
            operation,
            len(pages),
            exc,
        )
        return _retry_in_halves(
            pages,
            operation=operation,
            context=context,
            toolbox=toolbox,
            ports=ports,
            target_id=target_id,
        )
    except PROPAGATING_ERRORS:
        raise
    except Exception as exc:  # noqa: BLE001 - classified by the caller
        raise _BatchFailure(tuple(page.page_number for page in pages), exc) from exc
    return list(PARSERS[operation](document, pages)), _record(request, binding, operation_id)


def _record(
    request: dict[str, Any], binding: CompareBinding, operation_id: str | None, *, retried: bool = False
) -> CompareBatch:
    """The batch record of one validated answer."""
    numbers = tuple(
        int(page["page_number"]) for page in request["pages"]
    )
    return CompareBatch(
        page_numbers=numbers,
        primary_elements=sum(
            len(page["primary_elements"]) for page in request["pages"]
        ),
        secondary_elements=sum(
            len(page["secondary_elements"]) for page in request["pages"]
        ),
        bytes=request_bytes(request),
        request_fingerprint=binding.request_fingerprint,
        input_digest=binding.input_digest,
        versions=binding.versions,
        operation_id=operation_id,
        retried=retried,
    )


def _retry_in_halves(
    pages: Sequence[PageInput],
    *,
    operation: Operation,
    context: CompareContext,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
    target_id: str,
) -> tuple[list[Any], CompareBatch]:
    """Two half-batches of a refused request, in reading order, as one record."""
    middle = len(pages) // 2
    results: list[Any] = []
    halves: list[CompareBatch] = []
    for half in (pages[:middle], pages[middle:]):
        parsed, record = _run_batch(
            half,
            operation=operation,
            context=context,
            toolbox=toolbox,
            ports=ports,
            target_id=target_id,
        )
        results.extend(parsed)
        halves.append(record)
    merged = CompareBatch(
        page_numbers=tuple(page.page_number for page in pages),
        primary_elements=sum(record.primary_elements for record in halves),
        secondary_elements=sum(record.secondary_elements for record in halves),
        bytes=sum(record.bytes for record in halves),
        request_fingerprint="+".join(record.request_fingerprint for record in halves),
        input_digest=halves[0].input_digest,
        versions=halves[0].versions,
        operation_id=halves[0].operation_id,
        retried=True,
    )
    return results, merged


def compare_operation(
    pages: Sequence[PageInput],
    *,
    operation: Operation,
    context: CompareContext,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
    target_id: str,
) -> CompareOutcome:
    """Run one logical ``operation`` over ``pages``, or report why it could not.

    ``target_id`` names the obligation the operation runs for: it is part of the
    call identity the journal holds, so it is required.

    Nothing is applied here: the outcome carries the typed answer for the caller
    to verify against its own manifest state and apply at once. A failed batch
    leaves the whole operation without an answer, so the caller never applies
    part of it.
    """
    if operation not in OPERATIONS:  # pragma: no cover - the callers are typed
        raise ValueError(f"unsupported fusion-compare operation: {operation!r}")
    pages = unique_ids(pages)
    try:
        batches = batches_for(pages, operation=operation, context=context)
    except CompareRequestTooLarge as exc:
        return CompareOutcome(
            operation=operation,
            context=context,
            failure=CompareFailure(
                state="too_large",
                reason=str(exc),
                pages=tuple(page.page_number for page in pages),
                error_type=type(exc).__name__,
            ),
        )
    results: list[Any] = []
    executed: list[CompareBatch] = []
    for batch in batches:
        try:
            parsed, record = _run_batch(
                batch,
                operation=operation,
                context=context,
                toolbox=toolbox,
                ports=ports,
                target_id=target_id,
            )
        except _BatchFailure as failure:
            logger.warning("fusion compare {} refused: {}", operation, failure.error)
            return CompareOutcome(
                operation=operation,
                context=context,
                batches=tuple(executed),
                failure=CompareFailure(
                    state="failed",
                    reason=str(failure.error),
                    pages=failure.pages,
                    error_type=type(failure.error).__name__,
                ),
            )
        results.extend(parsed)
        executed.append(replace(record))
    return CompareOutcome(
        operation=operation,
        context=context,
        batches=tuple(executed),
        pages=tuple(results),
    )


def compare_evidence(
    manifest: ProcessingManifest,
    obligation_id: str,
    outcome: CompareOutcome,
    *,
    state: str,
    applied: dict[str, Any],
    data_dir: Path,
) -> Artifact:
    """Write the applied-state record of one comparison as method evidence.

    The record carries the binding that produced the answer, the journal
    operation id (the correlation) and what the Core did with it; no primary or
    secondary text, no markdown, no OCR.
    """
    payload = {
        "obligation_id": obligation_id,
        **outcome.to_evidence(state=state, applied=applied),
    }
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    scope = hashlib.sha256(
        json.dumps([manifest.manifest_id, obligation_id, outcome.operation]).encode()
    ).hexdigest()
    return write_atomic_artifact(
        content,
        category="fusion-compare",
        scope=scope,
        kind="fusion-compare-evidence",
        suffix="json",
        media_type="application/json",
        data_dir=data_dir,
        id_prefix="fusion-compare",
    )


def failure_result(
    manifest: ProcessingManifest,
    obligation_id: str,
    outcome: CompareOutcome,
    *,
    data_dir: Path,
) -> MethodResult:
    """The method result of a comparison that produced no applicable answer.

    It is a failure, never an empty recommendation or a confirmation: the
    executor replans or escalates the obligation to review, and the evidence
    artifact keeps the typed reason and the pages whose answer is missing. It
    is shared by the four consumers so the policy cannot drift between them.
    """
    artifact = compare_evidence(
        manifest, obligation_id, outcome, state="failed", applied={}, data_dir=data_dir
    )
    failure = outcome.failure
    return MethodResult(
        success=False,
        validated=False,
        message=t(MSG_COMPARE_FAILED).format(
            operation=outcome.operation,
            error_type="" if failure is None else failure.error_type,
            error="" if failure is None else failure.reason,
        ),
        artifacts=[artifact],
    )


__all__ = [
    "CAPABILITY",
    "PROPAGATING_ERRORS",
    "CompareBatch",
    "CompareContext",
    "CompareFailure",
    "CompareOutcome",
    "batches_for",
    "compare_context",
    "compare_evidence",
    "compare_operation",
    "failure_result",
]
