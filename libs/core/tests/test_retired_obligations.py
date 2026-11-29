"""Retired obligation kinds leave older manifests before planning (#804)."""

from __future__ import annotations

import pytest
from pddl_support import build_element, build_manifest, build_obligation

from acessilia_core.manifest.builder import (
    DEFAULT_METHOD_COSTS,
    V23_OBLIGATION_BY_KIND,
    inspect_document_needs,
)
from acessilia_core.manifest.detectors.types import NeedCandidate, materialize_needs
from acessilia_core.manifest.models import ProcessingManifest, validate_obligation_graph
from acessilia_core.manifest.retired import (
    RETIRED_OBLIGATION_KINDS,
    plans_retired_kinds,
    retire_obligations,
)
from acessilia_core.pipeline.document_obligations import reconcile_document_steps
from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS
from acessilia_core.planning.toolbox_gate import LOCAL_METHODS


def _legacy_manifest(status: str = "candidate") -> ProcessingManifest:
    """A Core 0.3.36 manifest: a delimited formula with ``normalize-formula``."""
    formula = build_element("f1", "formula", text="$ x + y $")
    paragraph = build_element("p1", "paragraph", text="Text.", reading_order=2)
    legacy = build_obligation("normalize-formula", ["f1"], ["latex-normalizer", "mathml", "human-review"])
    legacy.id = "normalize-f1"
    legacy.status = status
    other = build_obligation("guard-repetition", ["p1"], ["rep-guard", "human-review"])
    other.id = "guard-p1"
    other.dependencies = ["normalize-f1"]
    return build_manifest([formula, paragraph], [legacy, other])


@pytest.mark.parametrize("status", ["candidate", "satisfied", "failed"])
def test_retire_removes_every_status_and_its_edges(status) -> None:
    manifest = _legacy_manifest(status)

    removed = retire_obligations(manifest)

    assert removed == ["normalize-f1"]
    assert [item.id for item in manifest.obligations] == ["guard-p1"]
    assert manifest.obligations[0].dependencies == []
    assert manifest.summary.obligation_count == 1
    validate_obligation_graph(manifest)


def test_retire_keeps_observations_and_written_metadata() -> None:
    manifest = _legacy_manifest()
    manifest.elements[0].metadata["latex_normalized"] = "x + y"
    observations = list(manifest.observations)

    retire_obligations(manifest)

    assert manifest.observations == observations
    assert manifest.elements[0].metadata["latex_normalized"] == "x + y"


def test_retire_is_a_no_op_without_retired_kinds() -> None:
    manifest = _legacy_manifest()
    retire_obligations(manifest)
    before = manifest.model_dump()

    assert retire_obligations(manifest) == []
    assert manifest.model_dump() == before


def test_the_reconciliation_retires_before_planning() -> None:
    manifest = _legacy_manifest()

    reconcile_document_steps(manifest)

    assert all(item.kind not in RETIRED_OBLIGATION_KINDS for item in manifest.obligations)
    validate_obligation_graph(manifest)


def test_the_retired_method_is_gone_from_every_catalogue() -> None:
    assert "latex-normalizer" not in METHOD_HANDLERS
    assert "latex-normalizer" not in DEFAULT_METHOD_COSTS
    assert "latex-normalizer" not in LOCAL_METHODS
    for kind in RETIRED_OBLIGATION_KINDS:
        assert V23_OBLIGATION_BY_KIND[kind][1] == []


def test_a_delimited_formula_is_observed_but_not_planned() -> None:
    formula = build_element("f1", "formula", text="$ x + y $")

    observations, obligations = inspect_document_needs([formula])

    assert [item.kind for item in observations] == ["normalize-formula-detected"]
    assert observations[0].evidence == {"before": "$ x + y $", "after": "x + y"}
    assert obligations == []


def test_an_observation_only_kind_refuses_to_plan() -> None:
    formula = build_element("f1", "formula", text="$x$")
    candidate = NeedCandidate("normalize-formula", [formula], {})

    with pytest.raises(ValueError, match="no admissible method"):
        materialize_needs(
            [candidate], obligation_specs=V23_OBLIGATION_BY_KIND, method_costs=DEFAULT_METHOD_COSTS
        )


def test_a_plan_checkpoint_with_a_retired_kind_is_not_reused() -> None:
    legacy = {"manifest": _legacy_manifest().model_dump(mode="json")}
    current = _legacy_manifest()
    retire_obligations(current)

    assert plans_retired_kinds(legacy) is True
    assert plans_retired_kinds({"manifest": current.model_dump(mode="json")}) is False
    assert plans_retired_kinds({}) is False
