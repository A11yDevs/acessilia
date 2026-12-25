"""Builders shared by the PDDL planning and execution tests.

Kept out of the test modules so a suite can be renamed or reorganized without
breaking the others that build manifests and orchestrators the same way.
"""

from __future__ import annotations

from datetime import datetime, timezone

from core_config_support import core_config

from acessilia_core.manifest.models import (
    ExtractorRun,
    ManifestElement,
    ManifestSummary,
    Obligation,
    PageDescriptor,
    ProcessingManifest,
    SourceDocument,
)
from acessilia_core.pipeline.handlers.registry import bind_run
from acessilia_core.pipeline.orchestrator import PddlAccessibilityOrchestrator
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts

NOW = datetime(2026, 10, 14, tzinfo=timezone.utc)


def build_manifest(
    elements: list[ManifestElement],
    obligations: list[Obligation],
) -> ProcessingManifest:
    page_numbers = sorted(
        {element.page_number for element in elements if element.page_number is not None}
        | {
            provenance.page_number
            for element in elements
            for provenance in element.provenance
        }
    ) or [1]
    return ProcessingManifest(
        manifest_id="manifest-actionability",
        created_at=NOW,
        source=SourceDocument(
            document_id="doc-actionability",
            filename="amostra.pdf",
            path="/tmp/amostra.pdf",
            media_type="application/pdf",
            byte_size=1,
            sha256="a" * 64,
        ),
        extractor=ExtractorRun(
            version="2.0.0",
            started_at=NOW,
            completed_at=NOW,
            duration_ms=1,
            configuration={},
        ),
        title="Actionability",
        language="pt-BR",
        pages=[
            PageDescriptor(
                page_number=page_number,
                element_ids=[
                    element.id
                    for element in elements
                    if (element.page_number or 1) == page_number
                ],
            )
            for page_number in page_numbers
        ],
        elements=elements,
        obligations=obligations,
        summary=ManifestSummary(
            page_count=len(page_numbers),
            element_count=len(elements),
            observation_count=0,
            obligation_count=len(obligations),
            element_types={},
        ),
    )


def build_element(
    element_id: str,
    element_type: str,
    *,
    text: str | None = None,
    metadata: dict | None = None,
    reading_order: int = 1,
) -> ManifestElement:
    return ManifestElement(
        id=element_id,
        type=element_type,
        raw_label=element_type,
        reading_order=reading_order,
        hierarchy_level=1,
        text=text,
        page_number=1,
        metadata=metadata or {},
    )


#: The record of an accepted reading: the formula's text is LaTeX whatever its
#: markup (``unread_formulas.formula_latex_is_known``).
READ = {"formula_recognition": {"method": "math.recognize", "confidence": 0.9}}


def build_obligation(
    kind: str, targets: list[str], methods: list[str]
) -> Obligation:
    return Obligation(
        id="o-1",
        kind=kind,
        target_ids=targets,
        admissible_methods=methods,
        method_costs={method: 5 for method in methods},
        rationale="test",
    )


def build_orchestrator(*, max_replans: int = 0) -> PddlAccessibilityOrchestrator:
    """Orchestrator with the real registry, without running its constructor.

    The constructor builds a Toolbox-backed extractor; these tests only exercise
    planning and execution, so the extractor is irrelevant.
    """
    orchestrator = PddlAccessibilityOrchestrator.__new__(PddlAccessibilityOrchestrator)
    # The test's executor has the handlers bound to the service's config, so
    # a test that calls it directly runs them; a run binds its own again.
    executor = PddlAccessibilityOrchestrator._build_executor()
    executor.registry = bind_run(executor.registry, core_config(), RunPorts.none())
    orchestrator.executor = executor
    orchestrator.planner_backend = "internal"
    orchestrator.preferred_plan = "internal"
    orchestrator.fast_downward = None
    orchestrator.fast_downward_alias = None
    orchestrator.fast_downward_search = "astar(blind())"
    orchestrator.execute_dry_run = False
    orchestrator.max_replans = max_replans
    orchestrator.planner = PlannerAgent()
    return orchestrator


def install_formula_recognizer(monkeypatch, answer, *, outcome=None) -> None:
    """Stand in for ``toolbox_recognize_formula`` with a provider ``answer(image, **kwargs)``.

    The real function reads the published ``artifact/math-recognition-result@2``
    document: ranked candidates in bare LaTeX with the equation number already
    separated, each scored against the ``text_layer_hint`` the request sent,
    and the provenance that produced them. The Toolbox does that work, so the
    stand-in reproduces it here -- with the same shared ``docstruct`` helpers --
    and a test only states what the provider said.

    ``answer`` returns the provider's readings, best first, as
    ``{"latex", "confidence"}``. ``outcome`` states the published outcome
    explicitly and defaults to ``recognized``; a test that wants the provider
    to state that the region holds no formula passes
    ``outcome="legitimate_absence"``.

    A ``recognized`` document with no candidate is outside the published
    contract -- the Toolbox answers one with a 502 (ADR-0040), which the seam
    raises as ``ToolboxProviderOutputInvalid`` -- so the double only produces
    it for a test that reads nothing, and never as an inferred absence.
    """
    from acessilia_core.pipeline.enrichment import formulas as formula_stage
    from acessilia_sdk.toolbox.clients.math import (
        MathRecognition,
        RecognitionCandidate,
        RecognitionProvenance,
    )
    from docstruct.text.equations import split_equation_number
    from docstruct.text.latex import bare_latex, latex_text_agreement

    def describe(said, text_layer_hint):
        candidates = []
        number: dict[str, str] = {"label": "", "stripped_latex": ""}
        for entry in said:
            reading = str(entry.get("latex") or "")
            if not reading.strip():
                continue  # the contract has no empty reading
            expression, label = split_equation_number(bare_latex(reading))
            agreement = (
                None
                if text_layer_hint is None
                else latex_text_agreement(expression, text_layer_hint)
            )
            candidates.append(
                RecognitionCandidate(
                    latex=expression,
                    confidence=entry.get("confidence"),
                    text_layer_agreement=agreement,
                )
            )
            if label and not number["label"]:
                number = {"label": label, "stripped_latex": expression}
        resolved = outcome or "recognized"
        if resolved == "legitimate_absence":
            candidates, number = [], {"label": "", "stripped_latex": ""}
        return MathRecognition(
            outcome=resolved,
            candidates=tuple(candidates),
            equation_number=number,
            provenance=RecognitionProvenance(
                capability="math.recognize",
                capability_version=2,
                provider="rapid-latex-ocr",
                provider_version="1.0.4",
                docstruct_version="0.6.2",
                cache_hit=False,
                recognition_mode="remote_ocr",
            ),
        )

    def recognize(image, *, artifact_id=None, text_layer_hint=None, toolbox, **kwargs):
        # The stand-in requires the run's ToolboxConfig, as the real function does.
        said = answer(image, **kwargs)
        # ``None`` is the seam's answer when the Toolbox refused the image: no
        # recognition document to read, and no outage either.
        return None if said is None else describe(said, text_layer_hint)

    monkeypatch.setattr(formula_stage, "toolbox_recognize_formula", recognize)
