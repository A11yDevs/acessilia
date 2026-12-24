"""Formula recognition as identified, recoverable calls (#1068, ADR-0041).

``math.recognize@2`` ordinarily runs without an identity in the operation
journal, so its answer cannot become a ``CorrelatedObservation`` and no logical
decision can be taken from it. This module defines the calls that can, and the
port the hosting service implements to submit and recover them
(``RunPorts.identified_recognitions``, absent by default). Nothing here
imports the service, reads its journal or applies an effect (ADR-0016).

The obligation's calls are **prepared** together, then submitted:

1. every crop is obtained and retained with its original ``CallBinding``, and
   a formula that has none is retained with the reason;
2. every identity is reserved in the journal;
3. only then is the first one submitted.

An automatic recovery uses what was retained. A call that was not prepared before
the interruption suspends the run (``ToolboxRecoveryRequired``), because absence
never authorizes admission, unless the service proved that it was never sent and
gave the recovery a permission (``acessilia_sdk.toolbox.recovery``).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Protocol, TypeVar

from acessilia_core.blocking import run_blocking
from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.derived import content_revision
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.observations import CallBinding, CorrelatedObservation, PlanBinding
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_CAPABILITY,
    RECOGNIZE_V2_VERSION,
)
from acessilia_sdk.toolbox.clients.pdf import raster_suffix
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
    recovery_permission,
)

_Item = TypeVar("_Item")
_Answer = TypeVar("_Answer")

_MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg"}

#: Suspension reason when recovery finds no retained input for a call: the run
#: stopped before the preparation finished, and nothing proves that it was not
#: sent, or its command was lost after its identity was reserved.
RECOGNITION_NOT_PREPARED = "recognition_not_prepared"


class RecognitionInputMismatch(ValueError):
    """The crop's bytes are not the ones its call declares; nothing is sent."""


class IdentifiedRecognitionUnsupported(RuntimeError):
    """The Toolbox does not accept these durable submissions; nothing was written."""


@dataclass(frozen=True)
class RecognitionInput:
    """A crop and what its call declares about it: size, type and digest."""

    content: bytes = field(repr=False)
    media_type: str
    byte_size: int
    sha256: str

    @classmethod
    def declare(cls, content: bytes) -> RecognitionInput:
        """Declare ``content`` as it is; raises for anything but a PNG or JPEG."""
        return cls(content, _media_type(content), len(content), hashlib.sha256(content).hexdigest())

    @property
    def artifact_id(self) -> str:
        """The content-addressed id the Toolbox's artifact store gives these bytes."""
        return f"sha256:{self.sha256}"

    def verify(self) -> None:
        """Raise unless the bytes still have the declared size, type and digest."""
        if self != RecognitionInput.declare(self.content):
            raise RecognitionInputMismatch("the formula crop differs from its declared input")


def _media_type(content: bytes) -> str:
    suffix = raster_suffix(content)
    if suffix is None:
        raise RecognitionInputMismatch("a formula crop must be a PNG or a JPEG image")
    return _MEDIA_TYPES[suffix]


@dataclass(frozen=True)
class IdentifiedRecognition:
    """One immutable ``math.recognize@2`` command with its original binding.

    ``provider``, ``parameters`` and ``language`` are the ones the call was
    prepared with: a recovery sends these, whatever the configuration says now.
    """

    call: CallBinding
    input: RecognitionInput
    provider: str
    parameters: Mapping[str, Any]
    language: str

    def verify(self) -> None:
        """Raise unless the crop and the command are the ones ``call`` binds."""
        self.input.verify()
        if (
            self.call.input_fingerprint != self.input.artifact_id
            or self.call.request_fingerprint != _request_fingerprint(
                self.input, self.provider, self.parameters, self.language
            )
        ):
            raise RecognitionInputMismatch("the recognition command differs from its call binding")

    def as_payload(self) -> dict[str, Any]:
        """The JSON-ready form the service retains; :meth:`from_payload` reads it."""
        return {
            "call": self.call.model_dump(mode="json"),
            "input": {
                "content": base64.b64encode(self.input.content).decode("ascii"),
                "media_type": self.input.media_type,
                "byte_size": self.input.byte_size,
                "sha256": self.input.sha256,
            },
            "provider": self.provider,
            "parameters": dict(self.parameters),
            "language": self.language,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> IdentifiedRecognition:
        """Read a retained command, verified; raises ``ValueError`` otherwise."""
        try:
            stored = payload["input"]
            request = cls(
                call=CallBinding.model_validate(payload["call"]),
                input=RecognitionInput(
                    base64.b64decode(stored["content"], validate=True),
                    stored["media_type"], stored["byte_size"], stored["sha256"],
                ),
                provider=payload["provider"],
                parameters=payload["parameters"],
                language=payload["language"],
            )
        except (KeyError, TypeError, binascii.Error) as exc:
            raise RecognitionInputMismatch(f"unreadable retained recognition: {exc}") from exc
        request.verify()
        return request


@dataclass(frozen=True)
class RecognitionUnavailable:
    """A formula that has no crop, so it has no call; ``reason`` says why.

    It is retained like a command, so a resumed run knows that the preparation
    decided this formula and goes on without reading it.
    """

    call_id: str
    target_id: str
    reason: str

    def as_payload(self) -> dict[str, Any]:
        """The JSON-ready form the service retains; :meth:`from_payload` reads it."""
        return {"unavailable": asdict(self)}

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> RecognitionUnavailable:
        """Read a retained reason; raises ``ValueError`` when it is not one."""
        stored = payload.get("unavailable")
        names = {item.name for item in fields(cls)}
        if (
            not isinstance(stored, Mapping) or set(stored) != names
            or not all(isinstance(value, str) and value for value in stored.values())
        ):
            raise RecognitionInputMismatch("unreadable retained reason")
        return cls(**stored)


def retained_preparation(
    payload: Mapping[str, Any],
) -> IdentifiedRecognition | RecognitionUnavailable:
    """What a preparation retained for one formula; raises ``ValueError`` if unreadable."""
    if "unavailable" in payload:
        return RecognitionUnavailable.from_payload(payload)
    return IdentifiedRecognition.from_payload(payload)


class IdentifiedRecognitions(Protocol):
    """Submits and recovers one job's identified recognitions. Blocking.

    ``ToolboxRecoveryRequired`` suspends the run with the same identity: an
    unreadable or missing correlation, an uncertain admission and an exhausted
    local wait are not failures of the remote operation.
    """

    def retained(
        self, call_id: str, target_id: str
    ) -> IdentifiedRecognition | RecognitionUnavailable | None:
        """What was retained for this call, ``None`` only when there is nothing."""

    def prepare(
        self, requests: Sequence[IdentifiedRecognition],
        unavailable: Sequence[RecognitionUnavailable] = (),
    ) -> None:
        """Retain every command and every new reason, then reserve every identity.

        Submits nothing. ``unavailable`` holds only reasons not retained yet.

        Raises ``IdentifiedRecognitionUnsupported`` before writing anything
        when the Toolbox does not accept durable submissions or does not serve
        the version with the provider a request names.
        """

    def recognize(
        self, request: IdentifiedRecognition, *, plan_binding: PlanBinding | None = None
    ) -> CorrelatedObservation:
        """Submit a prepared command once, or recover it, and wait for its outcome."""


def _region(element: ManifestElement) -> dict[str, Any] | None:
    return element.provenance[0].model_dump(mode="json") if element.provenance else None


def recognition_generation(manifest: ProcessingManifest, element: ManifestElement) -> str:
    """The generation of the formula a recognition reads: source, content and region."""
    return json_sha256({
        "source_sha256": manifest.source.sha256,
        "content_revision": content_revision(element),
        "region": _region(element),
    })


def recognition_call_id(element: ManifestElement) -> str:
    """The stable identity of recognizing this formula as it is now.

    The content revision and the region are part of it: an accepted reading
    changes the content, so recognizing the result would be another call, while
    a resumed run that has not applied it finds the original one.
    """
    return "formula-recognition:v1:" + json_sha256({
        "target_id": element.id,
        "content_revision": content_revision(element),
        "region": _region(element),
    })


def _request_fingerprint(
    crop: RecognitionInput, provider: str, parameters: Mapping[str, Any], language: str
) -> str:
    return json_sha256({
        "capability": f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION}",
        "artifact_id": crop.artifact_id, "media_type": crop.media_type,
        "byte_size": crop.byte_size, "provider": provider,
        "parameters": dict(parameters), "language": language,
    })


def identified_recognition(
    manifest: ProcessingManifest,
    element: ManifestElement,
    image: bytes,
    *,
    provider: str,
    text_layer_hint: str | None,
    language: str = "pt-BR",
) -> IdentifiedRecognition:
    """The identified command that recognizes ``element`` from its crop ``image``."""
    crop = RecognitionInput.declare(image)
    parameters: dict[str, Any] = {"separate_equation_number": True}
    if text_layer_hint is not None:
        parameters["text_layer_hint"] = text_layer_hint
    call = CallBinding(
        call_id=recognition_call_id(element),
        target_id=element.id,
        manifest_id=manifest.manifest_id,
        manifest_revision=manifest.revision,
        context_fingerprint=recognition_generation(manifest, element),
        input_fingerprint=crop.artifact_id,
        capability_id=RECOGNIZE_CAPABILITY,
        capability_version=RECOGNIZE_V2_VERSION,
        request_fingerprint=_request_fingerprint(crop, provider, parameters, language),
    )
    return IdentifiedRecognition(call, crop, provider, parameters, language)


async def _bounded(
    items: Sequence[_Item], work: Callable[[_Item], Awaitable[_Answer]], concurrency: int
) -> list[_Answer]:
    """``work`` on every item; raises only after all of them ended.

    A suspension is raised as itself, never inside an ``ExceptionGroup``, so it
    reaches the worker; it wins over the other failures.
    """
    slots = asyncio.Semaphore(max(1, concurrency))

    async def one(item: _Item) -> _Answer:
        async with slots:
            return await work(item)

    answers = await asyncio.gather(*(one(item) for item in items), return_exceptions=True)
    failures = [answer for answer in answers if isinstance(answer, BaseException)]
    for failure in failures:
        if isinstance(failure, ToolboxRecoveryRequired):
            raise failure
    if failures:
        raise failures[0]
    return [answer for answer in answers if not isinstance(answer, BaseException)]


async def prepare_recognitions(
    port: IdentifiedRecognitions,
    elements: Sequence[ManifestElement],
    build: Callable[[ManifestElement], IdentifiedRecognition | RecognitionUnavailable],
    *,
    concurrency: int,
) -> tuple[list[IdentifiedRecognition], list[RecognitionUnavailable]]:
    """Prepare the calls of one obligation, before any of them is submitted.

    ``build`` renders the crop and returns the command, or the reason why the
    formula has none. It is blocking and runs only for a call with nothing
    retained; an automatic recovery needs a permission for it. Returns the commands and the
    formulas without one, each in the order of ``elements``.
    """
    built: list[RecognitionUnavailable] = []

    async def obtain(element: ManifestElement) -> IdentifiedRecognition | RecognitionUnavailable:
        retained = await run_blocking(port.retained, recognition_call_id(element), element.id)
        if retained is not None:
            return retained
        if is_automatic_recovery() and recovery_permission() is None:
            raise ToolboxRecoveryRequired(RECOGNITION_NOT_PREPARED)
        answer = await run_blocking(build, element)
        if isinstance(answer, RecognitionUnavailable):
            built.append(answer)
        return answer

    prepared = await _bounded(elements, obtain, concurrency)
    requests = [item for item in prepared if isinstance(item, IdentifiedRecognition)]
    if requests or built:
        await run_blocking(port.prepare, requests, built)
    return requests, [item for item in prepared if isinstance(item, RecognitionUnavailable)]


async def recognize_prepared(
    port: IdentifiedRecognitions,
    requests: Sequence[IdentifiedRecognition],
    *,
    concurrency: int,
    plan_binding: PlanBinding | None = None,
    on_observation: Callable[
        [IdentifiedRecognition, CorrelatedObservation], Awaitable[None]
    ] | None = None,
) -> list[CorrelatedObservation]:
    """The observation of every prepared call, in order.

    ``on_observation`` receives each one as soon as it arrives, whatever happens
    to the others.
    """
    async def recognize(request: IdentifiedRecognition) -> CorrelatedObservation:
        observation = await run_blocking(port.recognize, request, plan_binding=plan_binding)
        if on_observation is not None:
            await on_observation(request, observation)
        return observation

    return await _bounded(requests, recognize, concurrency)


__all__ = [
    "RECOGNITION_NOT_PREPARED",
    "IdentifiedRecognition",
    "IdentifiedRecognitionUnsupported",
    "IdentifiedRecognitions",
    "RecognitionInput",
    "RecognitionInputMismatch",
    "RecognitionUnavailable",
    "identified_recognition",
    "prepare_recognitions",
    "recognition_call_id",
    "recognition_generation",
    "recognize_prepared",
    "retained_preparation",
]
