"""The order of the document steps that share a vision breaker (#853).

The picture descriptions and the table enrichment share no element with the
other steps. The formula region classification shares its target with the
formula LaTeX recognition, its declared predecessor (the recognition reads
the formula the classification labels); beyond that one edge, no dependency
orders the free steps. They share the run's provider breaker, though: under
a partial provider outage the step the plan runs first spends the breaker's
budget first, and the later ones degrade to their documented fallback. That
is an operational effect, not a data dependency, so the order stays free:
these tests run every order a plan may choose with the same failing provider
and pin what each one delivers. They also pin that only the classification's
legitimate precedence appears as an edge.
"""

from __future__ import annotations

import itertools

import pytest
from core_config_support import core_config
from pddl_support import (
    build_element,
    build_manifest,
    build_orchestrator,
    install_formula_recognizer,
)

from acessilia_core.agents.output_schemas import DataOutput, VisionOutput
from acessilia_core.pipeline.document_obligations import reconcile_document_steps
from acessilia_core.pipeline.handlers.registry import bind_run, build_method_registry
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts

CONFIG = core_config(
    vision={"concurrency": 1, "breaker_threshold": 2, "retry_pass_delay_seconds": 0}
)

#: One failure opens this breaker, instead of two: used to pin that a step
#: blocked by it never reaches the provider (AR-03, #1067 review).
CONFIG_SINGLE_FAILURE = core_config(
    vision={"concurrency": 1, "breaker_threshold": 1, "retry_pass_delay_seconds": 0}
)

CLASSIFY = "classify-formula-regions"
DESCRIBE = "describe-images"
RECOGNIZE = "recognize-formulas"
ENRICH_TABLES = "enrich-tables"

#: The document steps the breaker orders. The four share the run's breaker;
#: the classification goes before the recognition whatever the order, because
#: the recognition reads the formulas it classifies.
BREAKER_STEPS = (CLASSIFY, DESCRIBE, RECOGNIZE, ENRICH_TABLES)

#: The method each step runs, to read the execution report back.
METHODS = {
    CLASSIFY: "formula-region-classifier",
    DESCRIBE: "picture-description",
    RECOGNIZE: "formula-recognizer",
    ENRICH_TABLES: "table-enrichment",
}

#: Every order the planner may choose: the classification before the
#: recognition, the descriptions and the tables anywhere.
ORDERS = tuple(
    order
    for order in itertools.permutations(BREAKER_STEPS)
    if order.index(CLASSIFY) < order.index(RECOGNIZE)
)

_MATH = VisionOutput(
    kind="formula",
    formula_latex=r"\frac{a}{b}",
    language="pt-BR",
    confidence=0.9,
)
_DESCRIPTION = VisionOutput(
    kind="description",
    description="An illustrated periodic table.",
    language="pt-BR",
    confidence=0.9,
)
_TABLE = DataOutput(
    kind="table",
    rows=[
        {"cells": [{"text": "Element", "scope": "col"}, {"text": "Mass", "scope": "col"}]},
        {"cells": [{"text": "H"}, {"text": "1"}]},
    ],
    language="pt-BR",
    confidence=0.9,
)


def _manifest():
    """One document with the element each breaker step works on, and no other."""
    return build_manifest(
        [
            build_element("picture-1", "picture"),
            build_element("formula-1", "formula", text=""),
            build_element("table-1", "table", text=""),
        ],
        [],
    )


def _provider(monkeypatch, answered: int = 2) -> list[str]:
    """A provider that answers ``answered`` calls and then fails every one.

    Vision and table calls share the count, as they share the breaker: the
    first ``answered`` steps that reach the provider get an answer, and the
    ones after the outage degrade. ``math.recognize`` answers without LaTeX
    (not an outage), so the formula LaTeX falls back to the vision call and is
    on the shared breaker too. Returns the call log: a step the breaker
    blocks outright never reaches this provider, so it never appends to it
    (AR-03, #1067 review).
    """
    calls: list[str] = []

    class FakeVision:
        def __init__(self, mode: str, *, region_cache, toolbox, models) -> None:
            self.mode = mode

        async def describe_region(self, *, errors=None, **kwargs):
            calls.append(kwargs["classification"])
            if len(calls) > answered:
                if errors is not None:
                    errors.append("TimeoutError: no answer")
                return None
            if kwargs["classification"] == "embedded_image":
                return _DESCRIPTION
            return _MATH

    class FakeDataAgent:
        def __init__(self, **_kwargs) -> None:
            pass

        async def process_region(self, **_kwargs):
            calls.append("table")
            return _TABLE if len(calls) <= answered else None

    monkeypatch.setattr("acessilia_core.pipeline.enrichment.formulas.VisionAgent", FakeVision)
    monkeypatch.setattr("acessilia_core.pipeline.enrichment.pictures.VisionAgent", FakeVision)
    monkeypatch.setattr("acessilia_core.pipeline.enrichment.tables.DataAgent", FakeDataAgent)
    for crop_user in (
        "acessilia_core.pipeline.enrichment.tables._extract_picture_bytes",
        "acessilia_core.pipeline.enrichment.pictures._extract_picture_bytes",
    ):
        monkeypatch.setattr(crop_user, lambda *_args, **_kwargs: (b"image-bytes", 1))
    from acessilia_core.pipeline.formula_crop import FormulaCrop

    monkeypatch.setattr(
        "acessilia_core.pipeline.enrichment.formulas._formula_recognition_crop",
        lambda *_args, **_kwargs: (
            FormulaCrop(
                b"formula-bytes", 1, (0.0, 0.0, 100.0, 40.0),
                artifact_id="sha256:" + "a" * 64,
            ),
            1,
        ),
    )
    install_formula_recognizer(monkeypatch, lambda _image, **_kwargs: [])
    return calls


def _execute(manifest, order: tuple[str, ...], config=CONFIG):
    """Run the plan with its four document steps in ``order``.

    The planner chooses the order; a different admissible one is the same plan
    with the steps sorted. The dependency check of the executor still applies:
    only the classification-before-recognition edge is one.
    """
    reconcile_document_steps(manifest)
    executor = build_orchestrator().executor
    executor.registry = bind_run(build_method_registry(), config, RunPorts.none())
    _, plan = PlannerAgent().plan(manifest)
    by_kind = {
        step.obligation_kind: step
        for step in plan.steps
        if step.action == "execute-obligation"
    }
    assert set(by_kind) == set(BREAKER_STEPS)
    head = next(step for step in plan.steps if step.action == "start-job")
    tail = next(step for step in plan.steps if step.action == "complete-job")
    steps = [head, *(by_kind[kind] for kind in order), tail]
    steps = [step.model_copy(update={"index": index}) for index, step in enumerate(steps)]
    chosen = plan.model_copy(
        update={
            "steps": steps,
            "expected_total_cost": sum(step.expected_cost for step in steps),
        }
    )
    return executor.execute(chosen, manifest)


def _delivered(manifest) -> set[str]:
    """What the run delivered, read from the elements' results."""
    by_id = {element.id: element for element in manifest.elements}
    picture = by_id["picture-1"]
    formula = by_id["formula-1"]
    table = by_id["table-1"]
    delivered = set()
    if (formula.metadata.get("formula_classification") or {}).get("status") == "math":
        delivered.add(CLASSIFY)
    if picture.metadata.get("vision_description_complete"):
        delivered.add(DESCRIBE)
    if (formula.metadata.get("formula_recognition") or {}).get("method") == "vision":
        delivered.add(RECOGNIZE)
    if table.metadata.get("table_ast") and "table_read_failure" not in table.metadata:
        delivered.add(ENRICH_TABLES)
    return delivered


def _degraded(manifest) -> dict[str, str]:
    """Why each breaker step left no result, for the steps that left none."""
    by_id = {element.id: element for element in manifest.elements}
    reasons = {
        CLASSIFY: (by_id["formula-1"].metadata.get("formula_classification") or {}).get("reason"),
        DESCRIBE: by_id["picture-1"].metadata.get("vision_failure_reason"),
        RECOGNIZE: by_id["formula-1"].metadata.get("formula_recognition_failure"),
        ENRICH_TABLES: by_id["table-1"].metadata.get("table_read_failure"),
    }
    return {kind: reason for kind, reason in reasons.items() if reason}


def test_only_the_classification_orders_the_recognition() -> None:
    """The decision of #853: no priority or cost difference, no edge but the declared one."""
    manifest = _manifest()
    reconcile_document_steps(manifest)

    steps = {
        item.kind: item for item in manifest.obligations if item.kind in BREAKER_STEPS
    }

    assert {kind: item.dependencies for kind, item in steps.items()} == {
        CLASSIFY: [],
        DESCRIBE: [],
        RECOGNIZE: ["obligation-classify-formula-regions"],
        ENRICH_TABLES: [],
    }
    # The internal planner picks the next ready obligation by its
    # identifier, not by its method's cost (InternalReferencePlanner.solve):
    # cost only chooses a method within an obligation already picked, so a
    # cost difference between these four obligations would not order them
    # either. Their equality is pinned for its own sake, not as the reason
    # the order is free; positivity, not today's DEFAULT_METHOD_COSTS of 15,
    # so a uniform cost change elsewhere does not turn this into a false
    # regression (AR-01, AR-04, #1067 review).
    costs = {
        kind: item.method_costs[item.admissible_methods[0]]
        for kind, item in steps.items()
    }
    assert len(set(costs.values())) == 1
    assert next(iter(costs.values())) > 0


@pytest.mark.parametrize("order", ORDERS, ids=lambda order: "-".join(order))
def test_the_first_two_steps_reach_the_provider_and_the_rest_degrade(
    monkeypatch, order: tuple[str, ...]
) -> None:
    """With two answers and then an outage, the delivered set is the order's first two.

    A document step is one batch over one element here, so each step that the
    provider answers delivers exactly once. The breaker opens after two
    consecutive failures, which are the order's third and fourth calls here,
    not the first two: steps 3 and 4 both still run, but get no answer. This
    fixture's formula and table start with no text layer and no extracted
    structure (AR-02, #1067 review), so what they "keep" when they degrade is
    that absence, recorded with its reason; it does not demonstrate that a
    document with pre-existing content would keep it.
    """
    _provider(monkeypatch)
    manifest = _manifest()

    updated, report = _execute(manifest, order)

    assert _delivered(updated) == set(order[:2])
    assert set(_degraded(updated)) == set(order[2:])
    # A per-element degradation is not a step failure: every ordered step ran,
    # and none was blocked by an edge the registry does not declare.
    steps = [step for step in report.steps if step.method is not None]
    assert {step.method for step in steps} == set(METHODS.values())
    assert all(step.status == "succeeded" for step in steps)


def test_a_step_the_breaker_blocks_never_reaches_the_provider_again(
    monkeypatch,
) -> None:
    """A step a shared breaker blocks is not merely answered late: it never
    calls the provider at all (AR-03, #1067 review).

    This is a different provider shape than the other test's (not "answers
    twice, then always fails"): with a one-failure breaker, the table's
    first call fails and opens it; its own retry pass gets one legitimate
    probe through (#590) and fails again, so the provider sees exactly those
    three calls. The classification and the recognition that come after are
    then both blocked before reaching it, with ``provider_blocked`` as their
    reason. A handler wired to its own breaker instead of the run's shared
    one (``acessilia_core.pipeline.enrichment.common.run_breaker``) would not
    see the table's failure, so it would call the provider a fourth and
    fifth time and record ``model_failed`` instead: both the call count and
    the failure reason would then disagree with this test.
    """
    calls = _provider(monkeypatch, answered=1)
    manifest = _manifest()
    order = (DESCRIBE, ENRICH_TABLES, CLASSIFY, RECOGNIZE)

    updated, report = _execute(manifest, order, config=CONFIG_SINGLE_FAILURE)

    assert _delivered(updated) == {DESCRIBE}
    degraded = _degraded(updated)
    assert set(degraded) == {ENRICH_TABLES, CLASSIFY, RECOGNIZE}
    assert degraded[CLASSIFY] == "provider_blocked"
    assert degraded[RECOGNIZE] == "provider_blocked"
    # The table's failed call and its one allowed retry probe are the only
    # calls after the one that answers; the classification and the
    # recognition the open breaker blocks never add to this log.
    assert len(calls) == 3
    steps = [step for step in report.steps if step.method is not None]
    assert all(step.status == "succeeded" for step in steps)
