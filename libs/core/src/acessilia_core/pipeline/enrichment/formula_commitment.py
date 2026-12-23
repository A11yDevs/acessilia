"""Formula LaTeX as committed logical effects, for a job of the pilot (ADR-0041).

``recognize_with_commitment`` replaces ``_enrich_formula_latex`` when the job is
enrolled (``RunPorts.logical_commitments``). Each formula is one consumption
unit, and the manifest receives only what the store holds:

1. a unit already decided is projected from its recorded effect, with no
   remote call;
2. a unit proven absent is recognized through an identified call
   (``acessilia_core.identified_recognition``), only if the remaining work fits
   in the recovery window;
3. the effect is derived on a copy, with the same text-layer and numbering
   rules as every other reading, and committed;
4. the **recorded** effect is projected, and the step's progress is saved.

So a checkpoint may be behind the store and never ahead of it. Submissions run
in parallel; decisions are taken one at a time, each against the revision read
just before it.

The provider and the agreement threshold are evidence, not identity: changing
either between a commit and a resumption replays the recorded effect. The
vision model is **not** a fallback here, because its answer has no identified
operation; a formula without a committed reading keeps its text and the reason.

What cannot go on never falls back to the uncommitted step: an unknown state
suspends the run (``ToolboxRecoveryRequired``) and a refusal fails the step
(``CommitmentRefused``).
"""

from __future__ import annotations

import asyncio
import copy
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from acessilia_core.blocking import run_blocking
from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import StepContext
from acessilia_core.hashing import json_sha256
from acessilia_core.identified_recognition import (
    IdentifiedRecognition,
    IdentifiedRecognitions,
    IdentifiedRecognitionUnsupported,
    RecognitionUnavailable,
    identified_recognition,
    prepare_recognitions,
    recognition_call_id,
    recognition_generation,
    recognize_prepared,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import (
    content_revision,
    derived_write_log,
    invalidate_derived_results,
    record_derived,
)
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.observations import (
    CallBinding,
    CorrelatedObservation,
    DeliveredResult,
    PlanBinding,
)
from acessilia_core.pipeline.enrichment.formula_recording import (
    _first_agreeing_candidate,
    _record_formula_recognition,
    _TextLayerGate,
)
from acessilia_core.pipeline.enrichment.formulas import (
    _formula_recognition_crop,
    _recognize_provider,
    _separate_equation_numbers,
    formulas_needing_recognition,
    normalize_latex,
)
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.planning.commitment import (
    CapabilityRef,
    CommitmentLookup,
    CommitmentProfileError,
    CommitmentRefused,
    CommitmentStoreUnavailable,
    CommittedConsumption,
    ConsumptionRequest,
    ConsumptionResult,
    ConsumptionUnit,
    CurrentContext,
    JobCommitments,
    LineageState,
    PlanAuthorization,
    TargetState,
    admission_problem,
    consume_observation,
    decide_continuation,
)
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_CAPABILITY,
    RECOGNIZE_LEGITIMATE_ABSENCE,
    RECOGNIZE_V2_VERSION,
    recognition_payload,
)
from acessilia_sdk.toolbox.errors import ToolboxOperationCancelled
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

#: The one effect slot of the pilot. A new kind is a new decision (ADR-0041).
EFFECT_KIND = "formula.latex"
#: The update itself: what :func:`_derive` computes and :func:`_project` applies.
EFFECT_CONTRACT = "set-formula-latex@1"
#: This contract's result depends on nothing outside the target.
DECLARED_CONTEXT = "formula-latex-context:none@1"
#: Element metadata a projection leaves: the generation its unit was decided
#: on and the content it produced (:func:`_target_state`).
PROJECTION_KEY = "formula_commitment"
#: Why a formula without a box is not read: its place would have no stable name.
REGION_UNAVAILABLE = "region_unavailable"
#: How many times the same request is decided again after another decision of
#: the lineage advanced the revision.
MAX_REVISION_RETRIES = 3

_SATISFIED_BY = frozenset({
    CapabilityRef(capability_id=RECOGNIZE_CAPABILITY, capability_version=RECOGNIZE_V2_VERSION)
})


def work_seconds(formulas: int, config: CoreConfig) -> float:
    """The longest time ``formulas`` still undecided may take, from the configured limits.

    ``VISION_CONCURRENCY`` formulas run at a time. Each one may use, in
    sequence, every attempt to render its crop, every attempt to store it and
    one local wait for its operation, each ``TOOLBOX_TIMEOUT_SECONDS`` long.
    The local wait already covers storing the crop, so this is an upper bound.
    """
    rounds = math.ceil(formulas / max(1, config.vision.concurrency))
    calls = 2 * (config.toolbox.retries + 1) + 1
    return float(rounds * calls * config.toolbox.timeout_seconds)


@dataclass(frozen=True)
class _Reading:
    """An accepted reading, split by what decides equivalence (S1, #1068).

    ``result`` is the accepted LaTeX as it was read and the separated equation
    number, before any rule of this contract; ``effect`` is the content the
    formula gets. Another operation that differs in either conflicts.
    ``provenance`` is how it was read (provider, cache, confidence, rank and
    agreement) and the text it replaced. It is recorded with the progress, and
    a difference in it alone is a replay.
    """

    result: dict[str, Any]
    effect: dict[str, Any]
    provenance: dict[str, Any]


def _derive(
    element: ManifestElement, payload: dict[str, Any] | None, *, agreement_min: float
) -> _Reading | None:
    """What the reading gives ``element``; ``None`` when it has no LaTeX to apply.

    The effect is computed on a copy, so nothing reaches the manifest before it
    is committed. Without one, ``element`` keeps the reason it has today.
    """
    recognition = recognition_payload(payload)
    if recognition.outcome == RECOGNIZE_LEGITIMATE_ABSENCE:
        element.metadata["formula_recognition_failure"] = "no_formula_in_region"
        return None
    original = element.text or ""
    gate = _TextLayerGate(normalize_latex(original), agreement_min)
    latex, confidence, rank = _first_agreeing_candidate(
        recognition.candidates, gate, "math.recognize"
    )
    target = element.model_copy(deep=True) if latex else element
    # A log of its own: what the copy records must not reach the step's log.
    with derived_write_log():
        _record_formula_recognition(
            target, latex=latex, method="math.recognize", confidence=confidence, rank=rank,
            original_text=original, gate=gate, page_number=element.page_number or 0,
            recognition=recognition,
        )
    if not latex:
        return None
    return _Reading(
        result={
            "outcome": recognition.outcome, "latex": latex,
            "equation_number": dict(recognition.equation_number),
        },
        effect={
            "contract": EFFECT_CONTRACT, "text": target.text,
            "equation_number": target.metadata.get("equation_number"),
        },
        provenance={
            key: target.metadata[key] for key in ("formula_recognition", "formula_text_layer")
            if key in target.metadata
        },
    )


def _content_generation(manifest: ProcessingManifest, element: ManifestElement) -> str:
    return json_sha256({
        "source_sha256": manifest.source.sha256, "content_revision": content_revision(element),
    })


def _has_place(element: ManifestElement) -> bool:
    """Whether the formula has the box that names its slot."""
    return bool(element.provenance) and element.provenance[0].bbox is not None


def _target_state(manifest: ProcessingManifest, element: ManifestElement) -> TargetState:
    """The formula's slot and generation, read from the manifest at this moment.

    The slot is the box in the source, never the element's ID or its reading
    order, which another routing may change. A committed effect does not make a
    generation of its own: while the content is still the one the projection
    left, the generation is the original.
    """
    slot = json_sha256({
        "source_sha256": manifest.source.sha256,
        "region": element.provenance[0].model_dump(mode="json"),
    })
    if _is_projected(element):
        return TargetState(slot=slot, generation=element.metadata[PROJECTION_KEY]["generation"])
    return TargetState(slot=slot, generation=_content_generation(manifest, element))


def _is_projected(element: ManifestElement) -> bool:
    """Whether the element still has the content a committed effect gave it."""
    projected = element.metadata.get(PROJECTION_KEY)
    return projected is not None and projected["content_revision"] == content_revision(element)


def _project(element: ManifestElement, record: CommittedConsumption) -> None:
    """Apply a recorded effect. Applying it again leaves the same element.

    It depends only on the record and on the element as it is now: an older
    checkpoint may still hold a failure, or results of the replaced text.
    """
    effect: dict[str, Any] = record.effect
    if effect.get("contract") != EFFECT_CONTRACT:
        raise CommitmentRefused(f"unsupported effect contract {effect.get('contract')!r}")
    before, metadata = content_revision(element), element.metadata
    element.text = effect["text"]
    invalidate_derived_results(element, before=before)
    metadata.pop("formula_recognition_failure", None)
    number = effect["equation_number"]
    provenance = cast(dict[str, Any], record.progress["recognition"])
    for key, value in {
        "formula_text_layer": provenance.get("formula_text_layer"),
        "equation_number": number,
        "formula_recognition": provenance["formula_recognition"],
    }.items():
        if value is None:
            metadata.pop(key, None)
        else:
            metadata[key] = copy.deepcopy(value)
    record_derived(element, "formula_recognition")
    if number is not None:
        record_derived(element, "equation_number")
    metadata[PROJECTION_KEY] = {
        "generation": _decided_unit(record)["target_generation"],
        "content_revision": content_revision(element),
    }


def _decided_unit(record: CommittedConsumption) -> dict[str, Any]:
    return cast(dict[str, Any], record.decision["unit"])


@dataclass
class _FormulaCommitments:
    """One execution of the step: the obligation's units, plan and lineage."""

    manifest: ProcessingManifest
    source: Path
    config: CoreConfig
    commitments: JobCommitments
    recognitions: IdentifiedRecognitions
    step: StepContext
    obligation_id: str
    lineage: LineageState
    formulas: dict[str, ManifestElement]
    units: dict[str, ConsumptionUnit]
    plan: PlanAuthorization
    on_progress: Callable[[], Awaitable[None]] | None

    def __post_init__(self) -> None:
        #: Serializes the decisions of this lineage, revision read included.
        self.decision = asyncio.Lock()
        self.undecided: set[str] = set()
        self.replan = False

    # -- lookup ----------------------------------------------------------------

    async def replay_committed(self) -> list[ManifestElement]:
        """Project every unit already decided; return the ones proven absent.

        A unit this same plan decided was accepted by an attempt that stopped
        before the step ended, so its request for a new plan is made again.
        One decided under another plan asks for nothing.
        """
        absent = []
        for target_id, element in self.formulas.items():
            found = await self._find(self.units[target_id])
            if found.record is not None:
                _project(element, found.record)
                if found.record.decision["plan_id"] == self.step.plan_id:
                    self._continue_after(element, found.record, ConsumptionResult("accepted"))
            elif _is_projected(element):
                raise ToolboxRecoveryRequired("commitment_record_missing")
            else:
                absent.append(element)
        if len(absent) < len(self.formulas):
            await self._save_progress()
        return absent

    async def _find(self, unit: ConsumptionUnit) -> CommitmentLookup:
        found = await _on_store(
            self.commitments.store.find, unit.lineage_id, "semantic_key", unit.semantic_key()
        )
        if found.status == "unknown":
            raise ToolboxRecoveryRequired("commitment_lookup_unknown")
        if found.status == "expired":
            raise CommitmentRefused("recovery_window_expired")
        return found

    # -- recognition -------------------------------------------------------------

    def _command(self, element: ManifestElement) -> IdentifiedRecognition | RecognitionUnavailable:
        crop, page = _formula_recognition_crop(
            self.source, element, artifact_id=_source_artifact_id(self.manifest),
            media_type=self.manifest.source.media_type, toolbox=self.config.toolbox,
        )
        if crop is None or not crop.image:
            return RecognitionUnavailable(
                recognition_call_id(element), element.id, "crop_unavailable" if page >= 1 else "no_page"
            )
        return identified_recognition(
            self.manifest, element, crop.image, provider=_recognize_provider(self.config.toolbox),
            text_layer_hint=normalize_latex(element.text or "") or None,
        )

    async def recognize(self, absent: list[ManifestElement]) -> None:
        """Recognize and decide the units proven absent."""
        problem = admission_problem(self.lineage, work_seconds(len(absent), self.config))
        if problem is not None:
            raise CommitmentRefused(problem)
        for element in absent:
            element.metadata.pop("formula_recognition_failure", None)
        concurrency = self.config.vision.concurrency
        try:
            requests, unavailable = await prepare_recognitions(
                self.recognitions, absent, self._command, concurrency=concurrency
            )
        except IdentifiedRecognitionUnsupported as exc:
            raise CommitmentRefused(str(exc)) from exc
        for item in unavailable:
            self.formulas[item.target_id].metadata["formula_recognition_failure"] = item.reason
        self.undecided = {request.call.target_id for request in requests}
        await recognize_prepared(
            self.recognitions, requests, concurrency=concurrency,
            plan_binding=PlanBinding(plan_id=self.step.plan_id, step_index=self.step.step_index),
            on_observation=self._decide,
        )

    async def _decide(
        self, request: IdentifiedRecognition, observation: CorrelatedObservation
    ) -> None:
        async with self.decision:
            target_id = request.call.target_id
            self.undecided.discard(target_id)
            await self._consume(self.formulas[target_id], request, observation)
        await self._save_progress()

    # -- decision ------------------------------------------------------------------

    def _reading(
        self, element: ManifestElement, observation: CorrelatedObservation
    ) -> _Reading | None:
        outcome = observation.outcome
        if outcome.kind == "cancelled":
            raise ToolboxOperationCancelled("the formula recognition was cancelled")
        if outcome.kind == "failure":
            logger.warning("Formula {}: recognition failed ({})", element.id, outcome.code)
            element.metadata["formula_recognition_failure"] = "recognizer_unavailable"
            return None
        if not isinstance(outcome, DeliveredResult):
            raise ToolboxRecoveryRequired("unconfirmed_result")
        return _derive(
            element, outcome.payload, agreement_min=self.config.document.formula_text_agreement_min
        )

    def _current_call(self, element: ManifestElement, call: CallBinding) -> CallBinding:
        """The binding a call for this formula would have now. The manifest's own
        revision is not part of it: another step's work does not make a reading
        of an unchanged formula stale."""
        return call.model_copy(update={
            "manifest_id": self.manifest.manifest_id,
            "call_id": recognition_call_id(element),
            "context_fingerprint": recognition_generation(self.manifest, element),
        })

    async def _consume(
        self, element: ManifestElement, request: IdentifiedRecognition,
        observation: CorrelatedObservation,
    ) -> None:
        reading = self._reading(element, observation)
        if reading is None:
            return
        unit = self.units[element.id]
        proposed = ConsumptionRequest(
            consumption_id="formula-latex:v1:" + json_sha256({"unit": unit.semantic_key()}),
            unit=unit, observation=observation, result=reading.result, effect=reading.effect,
            progress={"obligation_id": self.obligation_id, "target_slot": unit.target_slot, "status": "recognized",
                      "recognition": reading.provenance},
        )
        result = await self._commit(element, request, proposed)
        if result.kind == "suspended":
            raise ToolboxRecoveryRequired(f"commitment_{result.reason}")
        if result.kind not in {"accepted", "replay"}:
            raise CommitmentRefused(f"{element.id}: {result.kind} ({result.reason})")
        found = await self._find(unit)
        if found.record is None:
            raise ToolboxRecoveryRequired("commitment_record_missing")
        _project(element, found.record)
        self._continue_after(element, found.record, result)

    def _continue_after(
        self, element: ManifestElement, record: CommittedConsumption, result: ConsumptionResult
    ) -> None:
        """Ask for a new plan when the decided effect changed the formula's content."""
        continuation = decide_continuation(
            result,
            state_changed=(
                _content_generation(self.manifest, element) != _decided_unit(record)["target_generation"]
            ),
            replans=self.step.replans, max_replans=self.step.max_replans,
        )
        self.replan = self.replan or continuation.kind == "replan"

    async def _commit(
        self, element: ManifestElement, request: IdentifiedRecognition, proposed: ConsumptionRequest
    ) -> ConsumptionResult:
        """Decide the same request until no other decision came in between."""
        store, task_id = self.commitments.store, self.commitments.task_id
        for _attempt in range(1 + MAX_REVISION_RETRIES):
            state = await _on_store(store.lineage, task_id)
            result = await run_blocking(consume_observation, store, proposed, CurrentContext(
                task_id=task_id, revision=state.revision, plan=self.plan,
                calls={element.id: self._current_call(element, request.call)},
                targets={element.id: _target_state(self.manifest, element)},
                work_seconds=work_seconds(len(self.undecided), self.config),
            ))
            if result.reason != "revision_conflict":
                return result
        return ConsumptionResult("suspended", reason="revision_conflict")

    async def _save_progress(self) -> None:
        if self.on_progress is not None:
            await self.on_progress()


async def _on_store(read: Callable[..., Any], *args: Any) -> Any:
    """A store read: an unknown state suspends, and a refused profile is a refusal."""
    try:
        return await run_blocking(read, *args)
    except CommitmentStoreUnavailable as exc:
        raise ToolboxRecoveryRequired("commitment_store_unavailable") from exc
    except CommitmentProfileError as exc:
        raise CommitmentRefused(str(exc)) from exc


def _formulas_to_decide(
    manifest: ProcessingManifest, targets: frozenset[str]
) -> dict[str, ManifestElement]:
    """The obligation's formulas that have a unit, by ID.

    One that already shows its committed effect is among them: repeating the
    obligation reads the store again and is a replay. One without a box is not,
    because nothing names its slot for good; it keeps the reason.
    """
    needing = {element.id for element in formulas_needing_recognition(manifest)}
    formulas = {}
    for element in manifest.elements:
        if element.id not in targets or not (element.id in needing or _is_projected(element)):
            continue
        if _has_place(element):
            formulas[element.id] = element
        else:
            element.metadata["formula_recognition_failure"] = REGION_UNAVAILABLE
    return formulas


async def recognize_with_commitment(
    manifest: ProcessingManifest,
    source: Path,
    *,
    config: CoreConfig,
    commitments: JobCommitments,
    recognitions: IdentifiedRecognitions | None,
    step: StepContext | None,
    targets: frozenset[str],
    obligation_id: str,
    on_progress: Callable[[], Awaitable[None]] | None = None,
) -> bool:
    """Give the obligation's formulas their committed LaTeX; whether to plan again.

    ``True`` when an accepted effect changed a formula and the discovery budget
    allows one more plan. ``basis_revision`` is the lineage's revision when the
    plan's first decision was taken: only this step commits, so it is the one
    the plan was made from. A resumed step, or another step of the same plan,
    reads it from what the plan already recorded.
    """
    if step is None or recognitions is None:
        raise CommitmentRefused("a logical decision requires a plan step and identified calls")
    _separate_equation_numbers(manifest, targets)
    formulas = _formulas_to_decide(manifest, targets)
    if not formulas:
        return False
    lineage = await _on_store(commitments.store.lineage, commitments.task_id)
    if lineage.expired:
        raise CommitmentRefused("recovery_window_expired")
    basis = await _on_store(commitments.store.plan_basis, lineage.lineage_id, step.plan_id)
    states = {target_id: _target_state(manifest, element) for target_id, element in formulas.items()}
    units = {
        target_id: ConsumptionUnit(
            lineage_id=lineage.lineage_id, access_scope=lineage.access_scope,
            effect_kind=EFFECT_KIND, effect_contract=EFFECT_CONTRACT, target_id=target_id,
            target_slot=state.slot, target_generation=state.generation,
            declared_context=DECLARED_CONTEXT, satisfied_by=_SATISFIED_BY,
            obligation_id=obligation_id,
        )
        for target_id, state in states.items()
    }
    run = _FormulaCommitments(
        manifest=manifest, source=source, config=config, commitments=commitments,
        recognitions=recognitions, step=step, obligation_id=obligation_id, lineage=lineage,
        formulas=formulas, units=units, on_progress=on_progress,
        plan=PlanAuthorization(
            plan_id=step.plan_id, step_index=step.step_index,
            basis_revision=lineage.revision if basis is None else basis,
            units=frozenset(unit.semantic_key() for unit in units.values()),
        ),
    )
    absent = await run.replay_committed()
    if absent:
        await run.recognize(absent)
    return run.replan


__all__ = [
    "DECLARED_CONTEXT",
    "EFFECT_CONTRACT",
    "EFFECT_KIND",
    "recognize_with_commitment",
    "work_seconds",
]
