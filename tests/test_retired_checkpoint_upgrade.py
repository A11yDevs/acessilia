"""A job interrupted under Core 0.3.36 resumes after ``latex-normalizer`` was retired (#804).

The 0.3.36 run is the current core with the retirement undone (the detector
plans ``normalize-formula``, the method is registered again and nothing is
retired), as ``test_differential_resume`` freezes older detectors. It dies in
the picture descriptions, after its plan, with the retired method in it, was
saved by ``FileJobCheckpoints``. The resume, with the current core and the
same checkpoint files, must migrate that plan (#977 review): no retired
obligation or step, the recovery budgets kept and saved, the old plan and
execution not recorded as reused, a second interruption resumed normally, and
the document of a run that never had the retired kind.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

import pytest

from tests.differential import build_cases
from tests.differential.math_v2_fake import use_math_v2_fake
from tests.differential.runner import run_case
from tests.test_differential_resume import _case, _dies, job_checkpoints  # noqa: F401 - fixture

E = build_cases.element
PROSE = build_cases.PROSE


@pytest.fixture(autouse=True)
def _math_v2_toolbox():
    """Serve math.convert@2 and math.verbalize@2 via a FakeToolbox subclass
    outside runner.HARNESS_FILES so historical references keep their hash (#1112)."""
    with use_math_v2_fake():
        yield

#: A delimited formula, which 0.3.36 normalized, and two pictures to die in.
UPGRADE = {
    "description": "A delimited formula and two pictures, for the 0.3.36 upgrade (#804).",
    "environment": {"VISION_CONCURRENCY": "1"},
    "elements": [
        E("p1", "paragraph", PROSE * 3, 60, 170, 1),
        E("f1", "formula", "$ x + y $", 180, 200, 2),
        E("pic1", "picture", "", 210, 330, 3),
        E("pic2", "picture", "", 340, 460, 4),
        E("p2", "paragraph", PROSE * 2, 480, 600, 5),
    ],
    "vision": {
        "pic1": {"description": "A bench with an oscilloscope."},
        "pic2": {"description": "A cart on a ramp."},
    },
}

RETIRED_METHOD = "latex-normalizer"


def _legacy_latex_normalizer(manifest, obligation_id):
    """The 0.3.36 handler's effect: the stripped LaTeX nothing read."""
    from acessilia_core.execution.models import MethodResult

    [obligation] = [item for item in manifest.obligations if item.id == obligation_id]
    for element in manifest.elements:
        if element.id in obligation.target_ids:
            element.metadata["latex_normalized"] = (element.text or "").strip("$ ")
    return MethodResult(success=True, validated=True, message="normalized")


@contextmanager
def _core_0_3_36():
    from acessilia_core.manifest import detectors
    from acessilia_core.manifest.builder import (
        DEFAULT_METHOD_COSTS,
        V23_OBLIGATION_BY_KIND,
    )
    from acessilia_core.manifest.detectors.types import NeedCandidate
    from acessilia_core.manifest.retired import RETIRED_OBLIGATION_KINDS
    from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS
    from acessilia_core.planning.toolbox_gate import LOCAL_METHODS
    from docstruct.text.latex import normalize_latex

    rationale, _ = V23_OBLIGATION_BY_KIND["normalize-formula"]
    detect = detectors.detect_text_and_formula_normalizations

    def planned(elements):
        candidates = list(detect(elements))
        for element in elements:
            text = element.text or ""
            if element.type == "formula" and text:
                normalized = normalize_latex(text)
                if normalized != text:
                    candidates.append(
                        NeedCandidate(
                            "normalize-formula",
                            [element],
                            {"before": text, "after": normalized},
                            emit_obligation=True,
                        )
                    )
        return candidates

    with (
        patch.dict(RETIRED_OBLIGATION_KINDS, clear=True),
        patch.dict(V23_OBLIGATION_BY_KIND, {"normalize-formula": (rationale, [RETIRED_METHOD, "mathml", "human-review"])}),
        patch.dict(DEFAULT_METHOD_COSTS, {RETIRED_METHOD: 10}),
        patch.dict(METHOD_HANDLERS, {RETIRED_METHOD: _legacy_latex_normalizer}),
        patch.dict(LOCAL_METHODS, {RETIRED_METHOD: ("transitional", "deterministic text rule")}),
        patch.object(detectors, "detect_text_and_formula_normalizations", planned),
    ):
        yield


@contextmanager
def _recorded(outcome):
    """The runner's job ports, with ``outcome`` to read the reused phases."""
    from acessilia_core.ports import NoRegionCache

    def ports(cls: Any, checkpoints: Any) -> Any:
        return cls(region_cache=NoRegionCache(), checkpoints=checkpoints, operations=None, outcome=outcome)

    with patch("tests.differential.runner._ports", ports):
        yield


def _kinds(payload: dict[str, Any]) -> set[str]:
    return {item["kind"] for item in payload["manifest"]["obligations"]}


def _methods(payload: dict[str, Any]) -> set[str]:
    return {step.get("method") for step in payload["plan"]["steps"]}


def test_a_0_3_36_job_migrates_its_plan_and_keeps_its_budgets(tmp_path, job_checkpoints) -> None:  # noqa: F811
    from acessilia_core.manifest.retired import RETIREMENT_POLICY_VERSION
    from acessilia_core.ports import RunOutcome

    case = _case(tmp_path, "upgrade", UPGRADE)
    fresh = RunOutcome()
    with _recorded(fresh):
        whole = run_case(case)
    assert fresh.retired_obligations is None
    store: dict[str, Any] = {}
    with _core_0_3_36():
        legacy_run = _dies(case, checkpoints=job_checkpoints(), interrupt=("vlm", 2), toolbox_store=store)

    legacy = job_checkpoints().load("plan")
    assert "normalize-formula" in _kinds(legacy) and RETIRED_METHOD in _methods(legacy)
    assert job_checkpoints().load("execution") is not None
    retired_id = next(
        item["id"] for item in legacy["manifest"]["obligations"] if item["kind"] == "normalize-formula"
    )
    # As if the saved plan were a replan that had spent part of each budget.
    job_checkpoints().save("plan", {
        **legacy,
        "replans": 1,
        "discoveries": 1,
        "previous_signature": "the graph before the removal",
        "admission_deferred_ids": sorted([retired_id, "obligation-deferred-by-admission"]),
    })

    # The migrated run dies too, at its first description.
    migrating = RunOutcome()
    with _recorded(migrating):
        migrated_run = _dies(case, checkpoints=job_checkpoints(), interrupt=("vlm", 1), toolbox_store=store)

    migrated = job_checkpoints().load("plan")
    assert "normalize-formula" not in _kinds(migrated) and RETIRED_METHOD not in _methods(migrated)
    assert migrated["plan"]["plan_id"] != legacy["plan"]["plan_id"]
    assert retired_id not in migrated["plan"]["selected_obligations"]
    assert (migrated["replans"], migrated["discoveries"]) == (1, 1)
    assert migrated["previous_signature"] is None
    assert migrated["admission_deferred_ids"] == ["obligation-deferred-by-admission"]
    # Replaced, not reused: neither the old plan nor its execution is provenance.
    assert "plan" not in migrating.reused_phases and "execution" not in migrating.reused_phases
    assert "enriched" in migrating.reused_phases
    assert migrating.retired_obligations is not None
    assert migrating.retired_obligations["policy_version"] == RETIREMENT_POLICY_VERSION
    assert migrating.retired_obligations["removed_ids"] == [retired_id]
    assert {entry["phase"] for entry in migrating.retired_obligations["obligations"]} == {
        "enriched",
        "plan",
    }
    # The old plan's progress follows its own steps, so it is not resumed:
    # the description the 0.3.36 run had is asked for again.
    assert legacy_run.served == [("vlm", "pic1")] and migrated_run.served == []

    resuming = RunOutcome()
    with _recorded(resuming):
        resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=store)

    assert "plan" in resuming.reused_phases
    # The untouched 0.3.36 enriched checkpoint still retires on load, while the
    # migrated plan checkpoint no longer holds any retired obligation.
    assert resuming.retired_obligations is not None
    assert resuming.retired_obligations["policy_version"] == RETIREMENT_POLICY_VERSION
    assert resuming.retired_obligations["removed_ids"] == [retired_id]
    assert {entry["phase"] for entry in resuming.retired_obligations["obligations"]} == {
        "enriched",
    }
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert [element for kind, element in resumed["served"] if kind == "vlm"] == ["pic1", "pic2"]


def _without_latex_normalized(document: Any) -> Any:
    """``document`` without the field the retired method wrote."""
    if isinstance(document, dict):
        return {
            key: _without_latex_normalized(value)
            for key, value in document.items()
            if key != "latex_normalized"
        }
    if isinstance(document, list):
        return [_without_latex_normalized(item) for item in document]
    return document


@pytest.mark.parametrize(
    "failures", [[], ["math.convert", "math.verbalize"]], ids=["conversions", "no-conversion"]
)
def test_delimited_formulas_deliver_what_0_3_36_did(tmp_path, failures) -> None:
    """#977 review, 2.5: with the conversions or without them, a delimited
    formula gets the same text, MathML, verbalization, unsatisfied
    obligations and Toolbox calls as when ``latex-normalizer`` ran; only the
    field it wrote, which passed through to the block metadata, is gone."""
    spec = {
        "description": "Delimited formulas, with and without the formula conversions (#804).",
        "elements": [
            E("p1", "paragraph", PROSE * 3, 60, 170, 1),
            E("f1", "formula", "$ x + y $", 180, 200, 2),
            E("f2", "formula", "$$ \\frac{a}{b} $$", 210, 240, 3),
            E("p2", "paragraph", PROSE * 2, 260, 380, 4),
        ],
    }
    if failures:
        spec["failures"] = {"capabilities": failures}
    case = _case(tmp_path, "delimited", spec)

    current = run_case(case)
    with _core_0_3_36():
        legacy = run_case(case)

    assert "latex_normalized" in str(legacy["canonical"])
    assert "latex_normalized" not in str(current["canonical"])
    assert current["canonical"] == _without_latex_normalized(legacy["canonical"])
    assert (current["calls"], current["converted"]) == (legacy["calls"], legacy["converted"])
    assert current["unhandled"] == legacy["unhandled"] == []
    # The conversions strip the delimiters themselves.
    assert all("$" not in latex for latex in current["converted"])


def test_retired_closed_obligations_and_attempts_reach_audit_boundary(tmp_path, job_checkpoints) -> None:  # noqa: F811
    """#979: when a legacy checkpoint carries satisfied and failed retired
    obligations with recorded attempts, migration records policy version, ids,
    statuses and attempt outcomes on RunOutcome without altering canonical output."""
    from acessilia_core.manifest.retired import RETIREMENT_POLICY_VERSION
    from acessilia_core.ports import RunOutcome

    case = _case(tmp_path, "closed-retired", UPGRADE)
    whole = run_case(case)
    store: dict[str, Any] = {}
    with _core_0_3_36():
        _dies(case, checkpoints=job_checkpoints(), interrupt=("vlm", 2), toolbox_store=store)

    legacy_plan = job_checkpoints().load("plan")
    assert legacy_plan is not None
    retired_item = next(
        item for item in legacy_plan["manifest"]["obligations"] if item["kind"] == "normalize-formula"
    )
    retired_id = retired_item["id"]
    # Simulate a replanned 0.3.36 checkpoint holding a satisfied retired
    # obligation and a failed retired obligation with recorded attempts.
    retired_item["status"] = "satisfied"
    retired_item["attempts"] = [
        {
            "method": RETIRED_METHOD,
            "status": "succeeded",
            "started_at": "2026-11-27T10:00:00+00:00",
            "completed_at": "2026-11-27T10:00:01+00:00",
            "message": "internal normalizer output",
            "artifact_ids": [],
        }
    ]
    failed_retired_id = "legacy-guard-p1"
    legacy_plan["manifest"]["obligations"].append(
        {
            "id": failed_retired_id,
            "kind": "guard-repetition",
            "status": "failed",
            "selected": False,
            "target_ids": ["p1"],
            "dependencies": [],
            "admissible_methods": ["rep-guard", "human-review"],
            "method_costs": {"rep-guard": 10, "human-review": 100},
            "attempts": [
                {
                    "method": "rep-guard",
                    "status": "failed",
                    "started_at": "2026-11-27T10:00:02+00:00",
                    "completed_at": "2026-11-27T10:00:03+00:00",
                    "message": "sensitive failure detail",
                    "artifact_ids": [],
                }
            ],
            "rationale": "legacy repetition guard",
        }
    )
    legacy_plan["manifest"]["summary"]["obligation_count"] = len(
        legacy_plan["manifest"]["obligations"]
    )
    job_checkpoints().save("plan", legacy_plan)

    outcome = RunOutcome()
    with _recorded(outcome):
        resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=store)

    assert resumed["canonical"] == whole["canonical"]
    assert outcome.retired_obligations is not None
    assert outcome.retired_obligations["policy_version"] == RETIREMENT_POLICY_VERSION
    assert outcome.retired_obligations["removed_ids"] == [retired_id, failed_retired_id]
    plan_entries = [
        entry
        for entry in outcome.retired_obligations["obligations"]
        if entry["phase"] == "plan"
    ]
    assert plan_entries == [
        {
            "id": retired_id,
            "kind": "normalize-formula",
            "status": "satisfied",
            "attempts": [{"method": RETIRED_METHOD, "status": "succeeded"}],
            "phase": "plan",
        },
        {
            "id": failed_retired_id,
            "kind": "guard-repetition",
            "status": "failed",
            "attempts": [{"method": "rep-guard", "status": "failed"}],
            "phase": "plan",
        },
    ]
    assert "internal normalizer output" not in str(outcome.retired_obligations)
    assert "sensitive failure detail" not in str(outcome.retired_obligations)
