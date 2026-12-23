"""The dual-provider structure extraction: two providers, one decision (#804, G04).

:func:`extract_dual_payloads` asks two
:class:`~acessilia_sdk.toolbox.clients.structure.ToolboxStructureClient` for
the same document in parallel (reusing ``artifact_id`` when present and falling
back to uploading ``file_path`` on
:class:`~acessilia_sdk.toolbox.errors.ToolboxResourceNotFound`) and returns both
payloads unfused. Which providers to ask and what to do when one of them fails
is coordination, so it lives in the Core and not in the SDK, which only calls
capabilities (ADR-0017, #639).

It does not log, read settings, or close caller-owned clients: it reports any
single-provider failure and any artifact fallback.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.clients.structure import (
    CAPABILITY as STRUCTURE_CAPABILITY,
    ToolboxStructureClient,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxContractViolation,
    ToolboxError,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    ToolboxResourceNotFound,
)

_UNAVAILABLE_PREFIX = "No provider available for extraction"


def _failure_details(failures: dict[str, ToolboxError]) -> str:
    """``provider: ExceptionType`` for each failure, in recording order."""
    return "; ".join(
        f"{provider}: {type(exc).__name__}" for provider, exc in failures.items()
    )


class DualFusionUnavailable(ToolboxProviderUnavailable):
    """Both structure providers failed during :func:`extract_dual_payloads`.

    Preserves each provider's :class:`~acessilia_sdk.toolbox.errors.ToolboxError`
    in ``failures`` and any ``artifact_id`` upload fallbacks in
    ``artifact_fallbacks``, so the caller that logs can record per-provider
    diagnostics.

    Without an explicit ``message``, the message names every recorded failure:
    ``No provider available for extraction (docling: ToolboxContractViolation;
    mineru: ToolboxProviderUnavailable)``. The prefix stays stable, so callers
    matching it keep working, and the details name each failure's type so a
    provider that answered outside the envelope is not misdescribed as
    unavailable. ``failures`` never holds a
    :class:`~acessilia_sdk.toolbox.errors.ToolboxOperationCancelled`: a
    cancellation from either provider raises on its own instead of being
    combined here, even when both providers are cancelled (#1003). It never
    holds a :class:`~acessilia_sdk.toolbox.errors.ToolboxProviderOutputInvalid`
    either, for the same reason: folding it in here would misdescribe a
    contract violation on the provider's output as mere unavailability
    (ADR-0040).
    """

    def __init__(
        self,
        failures: dict[str, ToolboxError],
        artifact_fallbacks: tuple[str, ...] = (),
        message: str | None = None,
    ) -> None:
        self.failures = dict(failures)
        self.artifact_fallbacks = tuple(artifact_fallbacks)
        if message is None:
            details = _failure_details(self.failures)
            message = (
                f"{_UNAVAILABLE_PREFIX} ({details})" if details else _UNAVAILABLE_PREFIX
            )
        super().__init__(message)

    def __reduce__(self) -> tuple[Any, ...]:
        # ``args`` holds the formatted message; rebuild from it so the error
        # survives pickling (process pools, multiprocessing queues).
        return (
            type(self),
            (self.failures, self.artifact_fallbacks, str(self)),
        )


def _validated_payload(payload: Any) -> dict[str, Any]:
    """The extraction envelope, refusing an answer outside the contract.

    ``extract_structure`` is typed to return a ``dict``, but a fake client or a
    caller's implementation may still answer ``None`` or a bare payload. The
    envelope must have a ``succeeded`` status and hold the ``document`` object
    the fusion reads. Taking an invalid answer for a payload would
    hide the provider's failure: ``_collect_outcomes`` would see no payload and
    no error, and ``DualFusionUnavailable`` would raise with an empty
    ``failures`` map (or the fusion would fail later on an unexpected
    exception). A contract violation keeps the provider's error.
    """
    if not isinstance(payload, dict):
        raise ToolboxContractViolation(
            f"{STRUCTURE_CAPABILITY} returned {type(payload).__name__}, not an object"
        )
    status = payload.get("status")
    if status != "succeeded":
        raise ToolboxContractViolation(
            f"{STRUCTURE_CAPABILITY} answered with status={status!r}, not 'succeeded'"
        )
    document = payload.get("document")
    if not isinstance(document, dict):
        raise ToolboxContractViolation(
            f"{STRUCTURE_CAPABILITY} answered without a document object: "
            f"{type(document).__name__}"
        )
    return payload


@dataclass(frozen=True)
class DualExtraction:
    """Both providers' extraction outcomes of :func:`extract_dual_payloads`.

    ``primary`` and ``secondary`` are each provider's payload, or ``None`` when
    that provider failed with a :class:`~acessilia_sdk.toolbox.errors.ToolboxError`
    (at least one is set: both failing raises :class:`DualFusionUnavailable`).
    ``failures`` maps each failed provider to its error, never a
    :class:`~acessilia_sdk.toolbox.errors.ToolboxOperationCancelled` or a
    :class:`~acessilia_sdk.toolbox.errors.ToolboxProviderOutputInvalid`, which
    are raised instead (ADR-0040, #1003); ``artifact_fallbacks`` lists the
    providers for which ``artifact_id`` was missing in the Toolbox and
    ``file_path`` was uploaded instead.
    """

    primary: dict[str, Any] | None
    secondary: dict[str, Any] | None
    primary_provider: str
    secondary_provider: str
    failures: dict[str, ToolboxError]
    artifact_fallbacks: tuple[str, ...]


#: One provider's payload or error, and whether it uploaded a missing artifact.
_Outcome = tuple[dict[str, Any] | None, ToolboxError | None, bool]


async def _extract_with_fallback(
    client: ToolboxStructureClient,
    source: Path | None,
    *,
    artifact_id: str | None,
    language: str,
    use_remote_cache: bool | None,
) -> _Outcome:
    fell_back = False
    try:
        if artifact_id:
            try:
                payload = _validated_payload(
                    await client.extract_structure(
                        artifact_id=artifact_id,
                        language=language,
                        use_remote_cache=use_remote_cache,
                    )
                )
                return payload, None, False
            except ToolboxResourceNotFound:
                if source is None:
                    raise
                fell_back = True
        payload = _validated_payload(
            await client.extract_structure(
                source,
                language=language,
                use_remote_cache=use_remote_cache,
            )
        )
        return payload, None, fell_back
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        # A cancellation is a terminal outcome, not a per-provider failure the
        # other provider could offset: it must reach extract_dual_payloads as a
        # raised exception, not as a recorded failure (#1003). A provider's
        # output failing its own published schema is a contract violation on
        # the answer, not availability: it gets the same treatment so it never
        # gains an implicit failover to the other provider's payload, kept a
        # distinct type from the cancellation above (ADR-0040).
        raise
    except ToolboxError as exc:
        return None, exc, fell_back


def _collect_outcomes(
    primary_name: str,
    secondary_name: str,
    primary_out: _Outcome,
    secondary_out: _Outcome,
) -> DualExtraction:
    primary_res, primary_err, primary_fb = primary_out
    secondary_res, secondary_err, secondary_fb = secondary_out

    failures: dict[str, ToolboxError] = {}
    if primary_err is not None:
        failures[primary_name] = primary_err
    if secondary_err is not None:
        failures[secondary_name] = secondary_err

    fallbacks = tuple(
        name
        for name, flag in ((primary_name, primary_fb), (secondary_name, secondary_fb))
        if flag
    )

    if primary_res is None and secondary_res is None:
        raise DualFusionUnavailable(failures, fallbacks)
    return DualExtraction(
        primary=primary_res,
        secondary=secondary_res,
        primary_provider=primary_name,
        secondary_provider=secondary_name,
        failures=failures,
        artifact_fallbacks=fallbacks,
    )


async def extract_dual_payloads(
    primary: ToolboxStructureClient,
    secondary: ToolboxStructureClient,
    file_path: Path | str | None = None,
    *,
    artifact_id: str | None = None,
    language: str = "pt-BR",
    use_remote_cache: bool | None = None,
) -> DualExtraction:
    """Extract with ``primary`` and ``secondary`` in parallel, without fusing.

    Requires at least one of ``file_path`` or ``artifact_id``. When
    ``artifact_id`` is given and a provider answers with
    :class:`~acessilia_sdk.toolbox.errors.ToolboxResourceNotFound`, falls back
    to uploading ``file_path`` (when provided) and records that provider in
    :attr:`DualExtraction.artifact_fallbacks`.

    If one provider raises a :class:`~acessilia_sdk.toolbox.errors.ToolboxError`,
    that side of the result is ``None`` and the error is recorded in
    :attr:`DualExtraction.failures`. An answer outside the envelope
    (not a JSON object, one whose ``status`` is not ``succeeded``, or without
    its ``document`` object) counts as a
    :class:`~acessilia_sdk.toolbox.errors.ToolboxContractViolation`, so its
    error is recorded too instead of passing for a payload. Every
    :class:`~acessilia_sdk.toolbox.errors.ToolboxError` degrades here except
    the two below, a contract violation included, whether the transport or
    the envelope validation raised it. The bootstrap extractor classifies a
    contract violation the same way in dual mode (#699), while its permanent
    document rejections still fail the job from the primary. If both fail
    with ``ToolboxError``, raises :class:`DualFusionUnavailable` (a subclass
    of :class:`~acessilia_sdk.toolbox.errors.ToolboxProviderUnavailable`)
    carrying ``failures`` and ``artifact_fallbacks``. Unexpected
    (non-``ToolboxError``) exceptions propagate unchanged.

    A :class:`~acessilia_sdk.toolbox.errors.ToolboxOperationCancelled` and a
    :class:`~acessilia_sdk.toolbox.errors.ToolboxProviderOutputInvalid` never
    degrade here, from either provider: a cancellation is terminal, and an
    output contract violation is a defect in the answer, not availability
    (ADR-0040) -- neither is a per-provider failure the other's payload could
    offset, so neither is folded into a survivor payload, counted towards
    ``failures``, or combined into ``DualFusionUnavailable``. Each propagates
    unchanged, as its own type, and the sibling's local ``asyncio`` task is
    cancelled (if running) or awaited for its discarded result (if done)
    first -- a purely local cleanup, no claim about its remote operation
    (#1003).
    """
    if file_path is None and not artifact_id:
        raise ValueError("Provide file_path or artifact_id")

    source = Path(file_path) if file_path is not None else None
    primary_name = str(primary.provider or "primary")
    secondary_name = str(secondary.provider or "secondary")

    primary_task = asyncio.ensure_future(
        _extract_with_fallback(
            primary,
            source,
            artifact_id=artifact_id,
            language=language,
            use_remote_cache=use_remote_cache,
        )
    )
    secondary_task = asyncio.ensure_future(
        _extract_with_fallback(
            secondary,
            source,
            artifact_id=artifact_id,
            language=language,
            use_remote_cache=use_remote_cache,
        )
    )
    try:
        primary_out, secondary_out = await asyncio.gather(primary_task, secondary_task)
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        # A cancellation is terminal: never worth waiting out the sibling to
        # degrade to its answer or combine both into DualFusionUnavailable.
        # A provider-output-invalid is not terminal in that sense, but
        # ADR-0040 forbids the same implicit failover/combination, so it
        # takes the identical path -- raised, not degraded, kept a type
        # distinct from the cancellation. Cancelling the sibling's local
        # asyncio task is client-side cleanup only -- it does not ask the
        # Toolbox to stop its own remote operation, which runs until the
        # Toolbox's own terminal transition decides it (ADR-0035).
        for task in (primary_task, secondary_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(primary_task, secondary_task, return_exceptions=True)
        raise
    return _collect_outcomes(primary_name, secondary_name, primary_out, secondary_out)


__all__ = ["DualExtraction", "DualFusionUnavailable", "extract_dual_payloads"]
