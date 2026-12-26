"""The document's formula LaTeX as a planned method (#640, M3, #846).

Until 0.3.14 the orchestrator read the formulas' LaTeX before planning.
``formula-recognizer`` runs the same step as the method of the document's
``recognize-formulas`` obligation, so the plan chooses, orders and accounts it
(``docs/architecture/workflow-actions.md``): ``_enrich_formula_latex``
separates the equation labels of the obligation's formulas, then reads the
LaTeX of the ones without it, ``math.recognize`` first and the vision model as
the fallback, with its concurrency. The formulas' ``verbalize-formula``
depends on it, so it works on the recognized LaTeX.

A formula the descriptions find while the plan runs (a picture the vision
model reads as a formula) gets the step on the replan, through the
reconciliation, as it did before planning until 0.3.14 (#846).

The model call of the fallback is the core's ``VisionAgent``, so the method
is ``transitional`` in ``LOCAL_METHODS`` until that call becomes a Toolbox
capability (#804, #735). Its Toolbox calls (``math.recognize@2``, and
``pdf.render@3`` for the crop) degrade per formula, so they are not
requirements that could rule it out (#848): the availability gate keeps
reporting them as optional calls of ``formula-recognizer``, now at the
versions this handler calls.

The breaker, the region cache and the progress reporter are the run's
(``RunPorts``), the ones the steps before planning use. The mode is the one
the run recorded in the manifest (``region_inspection_mode``).

**The step can change obligations.** A formula the vision fallback reads as
a picture becomes one: its formula obligations are replaced by a
``describe-image``, which the executor skips and the replan plans (M0). A
formula left without a reading keeps only ``human-review``
(``unread_formulas.send_unread_to_review``): its text is not LaTeX to convert.

**What the result means.** ``success`` and ``validated`` say that the step
ran for every formula of the obligation, not that each one now has LaTeX: a
formula left without keeps its text and its reason
(``formula_recognition_failure``), and its own obligations validate it. The
message reports what happened to each formula. The method fails when the
step raises, when the local model-call runner rejected a target
(``failure_kind="admission_rejected"``, #828), and when none of its targets
is in the manifest any more (``MSG_MATH_NO_FORMULA``).

**Inside the step the strategy stays fixed:** ``math.recognize@2`` first, the
vision model as the fallback, each reading scored against the text layer by
the capability itself. The plan chooses, orders and accounts the step, not
that strategy. ``legitimate_absence`` -- the provider stating that a region
holds no formula -- is a successful answer for that formula: it keeps its
text, records ``no_formula_in_region`` and is not sent to the vision model.
Cancellation and an answer outside the provider's contract propagate as they
are (ADR-0035, ADR-0040): the step fails closed, with no local, secondary or
vision fallback (#1131, C-08).

**One probe per obligation.** ``math.recognize``'s outage is paid once per
call of the method; a second obligation, for formulas found while the plan
ran, probes again (``_MathRecognizer``).

An explicit ``RunPorts.formula_recognition_delivery`` selects the separate
read-only #639 adapter instead. It delivers already retained outcomes through
the existing journal correlation and returns an unvalidated, unsuccessful
method result. It never runs this enrichment step or decides logical
consumption (#640); ``None`` preserves the legacy method described above.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, cast

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import MethodResult, StepContext
from acessilia_core.i18n import n, t
from acessilia_core.i18n.stage_messages import STAGE_ENRICHING_FORMULAS
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.observations import ObservationBindingMismatch
from acessilia_core.operation_delivery import (
    CallCorrelationUnavailable,
    deliver_operation_outcome,
)
from acessilia_core.pipeline.enrichment.common import run_breaker
from acessilia_core.pipeline.enrichment.formula_commitment import (
    recognize_with_commitment,
)
from acessilia_core.pipeline.enrichment.formulas import _enrich_formula_latex
from acessilia_core.pipeline.handlers.common import (
    record_deferred_step,
    run_status,
    step_checkpoint,
)
from acessilia_core.pipeline.handlers.messages import (
    MSG_FORMULA_DELIVERY_PENDING,
    MSG_FORMULAS_RECOGNIZED,
    MSG_MATH_NO_FORMULA,
)
from acessilia_core.pipeline.unread_formulas import send_unread_to_review
from acessilia_core.ports import (
    FormulaRecognitionDelivery,
    RemoteOperations,
    RunPorts,
    region_cache_for,
)
from acessilia_core.remote_call_correlation import CorrelatedOperations
from acessilia_sdk.runtime import run_sync


async def _recognize_formulas(
    manifest: ProcessingManifest,
    source: Path,
    config: CoreConfig,
    ports: RunPorts,
    targets: frozenset[str],
    obligation_id: str,
    step: StepContext | None,
) -> bool:
    """Recognize the obligation's ``targets``: a second obligation
    (``obligation-recognize-formulas-2``, #832) never reads again a formula
    an earlier one owns. A job enrolled in the commitment pilot applies only
    committed readings (ADR-0041); returns whether they ask for a new plan."""
    status = run_status(ports)
    if status is not None:
        await status(t(STAGE_ENRICHING_FORMULAS))
    if ports.logical_commitments is not None:
        return await recognize_with_commitment(
            manifest, source, config=config, commitments=ports.logical_commitments,
            recognitions=ports.identified_recognitions, step=step, targets=targets,
            obligation_id=obligation_id,
            on_progress=step_checkpoint(ports, manifest, obligation_id),
        )
    await _enrich_formula_latex(
        manifest,
        source,
        mode=str(manifest.extractor.configuration.get("region_inspection_mode", "medio")),
        document=config.document,
        vision=config.vision,
        toolbox=config.toolbox,
        models=config.models,
        region_cache=region_cache_for(ports, config.vision),
        ports=ports,
        status_callback=status,
        breaker=run_breaker(ports, config.vision),
        targets=targets,
        # Each finished object is saved into the execution checkpoint (#836).
        on_progress=step_checkpoint(ports, manifest, obligation_id),
    )
    return False


def _snapshot(element: ManifestElement) -> tuple[Any, Any]:
    return element.metadata.get("formula_recognition"), element.metadata.get("equation_number")


def _outcome(element: ManifestElement, before: tuple[Any, Any]) -> str:
    """What the step left on a formula it worked on: ``picture`` (the
    fallback read it as one), the recognition method of a new reading,
    ``text-layer`` (no reading agreed with the text layer, so it kept it),
    the failure reason, ``not_formula`` (another step's element now, not
    tried) or ``unchanged`` (nothing to read: its label, at most, moved)."""
    if element.type == "picture":
        return "picture"
    if element.type != "formula":
        return "not_formula"
    recognition = element.metadata.get("formula_recognition")
    if recognition != before[0] and isinstance(recognition, dict):
        return str(recognition.get("method"))
    failure = element.metadata.get("formula_recognition_failure")
    return str(failure) if failure else "unchanged"


#: The recognition versions whose retained outcomes this adapter delivers:
#: ``@1`` for the runs recorded before the ``@2`` migration and ``@2`` after
#: it, so a journal written on either side stays readable during the
#: transition (#1131, C-08).
DELIVERABLE_RECOGNITION_VERSIONS = frozenset({1, 2})


def _deliver_formula_observations(
    delivery: FormulaRecognitionDelivery,
    operations: RemoteOperations | None,
    obligation_id: str,
) -> MethodResult:
    """Deliver retained data without enrichment, effects or progress (#639).

    Historical delivery does not check current targets or manifest revisions;
    #640 owns those checks for NEW consumption.
    """
    if operations is None or not callable(getattr(operations, "lookup_call", None)):
        raise CallCorrelationUnavailable("formula delivery requires the existing journal read port")
    correlated = cast(CorrelatedOperations, operations)
    for retained in delivery.read(obligation_id):
        if (
            retained.call.capability_id != "math.recognize"
            or retained.call.capability_version not in DELIVERABLE_RECOGNITION_VERSIONS
        ):
            raise ObservationBindingMismatch(
                "formula delivery requires math.recognize@1 or math.recognize@2"
            )
        delivery.deliver(deliver_operation_outcome(
            correlated, retained.call, retained.outcome,
            attempt_id=retained.attempt_id, plan_binding=retained.plan_binding,
        ))
    return MethodResult(
        success=False, validated=False,
        message=t(MSG_FORMULA_DELIVERY_PENDING),
    )


def _handle_formula_recognizer_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig, ports: RunPorts,
    step: StepContext | None = None,
) -> MethodResult:
    """Run legacy recognition, or opt into read-only retained-outcome delivery."""
    delivery = ports.formula_recognition_delivery
    if delivery is not None:
        return _deliver_formula_observations(delivery, ports.operations, obligation_id)
    result = _recognize_formula_obligation(manifest, obligation_id, config=config, ports=ports, step=step)
    if result.validated:
        # A formula the step left without a reading gets none in this run. When
        # it asks for a replan, only those whose recognition is recorded: the
        # others are read by the next plan.
        targets = set(next(item for item in manifest.obligations if item.id == obligation_id).target_ids)
        send_unread_to_review(manifest, frozenset(
            element.id for element in manifest.elements
            if element.id in targets and (not result.replan or "formula_recognition" in element.metadata)
        ))
    return result


def _recognize_formula_obligation(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig, ports: RunPorts,
    step: StepContext | None = None,
) -> MethodResult:
    """Run the formula recognition step for the obligation's targets."""
    obligation = next((item for item in manifest.obligations if item.id == obligation_id), None)
    targets = frozenset(obligation.target_ids) if obligation is not None else frozenset()
    formulas = [element for element in manifest.elements if element.id in targets]
    if not formulas:
        return MethodResult(success=False, validated=False, message=t(MSG_MATH_NO_FORMULA))
    before = {element.id: _snapshot(element) for element in formulas}
    replan = run_sync(
        _recognize_formulas(manifest, Path(manifest.source.path), config, ports, targets, obligation_id, step)
    )
    outcomes = Counter(_outcome(element, before[element.id]) for element in formulas)
    numbered = sum(
        element.metadata.get("equation_number") is not None and before[element.id][1] is None
        for element in formulas
    )
    pictures = outcomes.pop("picture", 0)
    outcomes.pop("unchanged", None)
    recognized = {method: outcomes.pop(method) for method in ("math.recognize", "vision") if method in outcomes}
    rejected = outcomes.get("admission_rejected", 0)
    record_deferred_step(
        ports, method="formula-recognizer", kind="formulas", targets=rejected
    )
    return MethodResult(
        # The formulas the local runner rejected were not read: keep the
        # method available and let the replan retry it (#828).
        success=not rejected,
        validated=not rejected,
        replan=bool(replan),
        failure_kind="admission_rejected" if rejected else None,
        message=n(*MSG_FORMULAS_RECOGNIZED, len(formulas)).format(
            count=len(formulas),
            recognized=sum(recognized.values()),
            methods=", ".join(f"{method}: {count}" for method, count in recognized.items()) or "-",
            numbered=numbered,
            pictures=pictures,
            left=", ".join(f"{reason}: {count}" for reason, count in sorted(outcomes.items())) or "-",
        ),
    )


__all__ = ["_handle_formula_recognizer_method"]
