"""The causal inventory binds real symbols and profiling preserves pipeline results."""

from __future__ import annotations

import json

import pytest

from scripts.bench import causal_planning as baseline


def test_curated_inventory_binds_existing_sources_without_duplicate_concerns():
    inventory = json.loads(baseline.INVENTORY.read_text())
    measured = baseline.static_baseline(baseline.revision_of("HEAD"), inventory)
    assert measured["curated_concerns"] == len(inventory["rules"])
    assert measured["referenced_symbols"]
    assert all(item["sha256"] for item in measured["modules"].values())


@pytest.mark.parametrize("reference", [
    "libs/core/src/acessilia_core/planning/engine.py::MissingPlanner",
    "/etc/passwd::not_a_source",
])
def test_invented_symbols_and_out_of_scope_paths_are_rejected(reference):
    inventory = {"scope_note": "Test.", "rules": [{
        "id": "invalid", "classification": "projection", "sources": [reference],
    }]}
    with pytest.raises(ValueError):
        baseline.static_baseline(baseline.revision_of("HEAD"), inventory)


def test_identical_method_names_and_lengths_keep_their_qualified_source_lines():
    source = "class First:\n    def solve(self):\n        pass\n\nclass Second:\n    def solve(self):\n        pass\n"
    symbols, _ = baseline.source_symbols(source, "fixture.py")
    assert symbols["First.solve"]["line"] == 2
    assert symbols["Second.solve"]["line"] == 6


def test_runtime_drift_is_rejected_instead_of_mixing_revisions(monkeypatch):
    monkeypatch.setattr(baseline, "git", lambda *args: "changed.py\n" if args[0] == "diff" else "")
    with pytest.raises(ValueError, match="Runtime does not match measured revision"):
        baseline.require_matching_runtime("pinned-revision")


def test_profiling_patches_are_restored_when_a_pipeline_fails():
    from acessilia_core.planning.pddl_processor import PddlProblemCompiler
    from tests.differential.fake_toolbox import FakeToolbox

    def fail_inside_installed_meter():
        with baseline.PipelineMeter().installed():
            raise RuntimeError("controlled failure")

    compile_original, request_original = PddlProblemCompiler.compile, FakeToolbox.handle
    with pytest.raises(RuntimeError, match="controlled failure"):
        fail_inside_installed_meter()
    assert PddlProblemCompiler.compile is compile_original
    assert FakeToolbox.handle is request_original


def test_profiling_keeps_canonical_output_and_accounts_for_every_capability_call():
    from tests.differential.runner import run_case

    case = baseline.ROOT / "tests/differential/cases/text-normalization/case.json"
    original = run_case(case)
    profile = baseline.profile_case(case, 1)
    canonical = json.dumps(original["canonical"], sort_keys=True, ensure_ascii=False).encode()
    assert profile["canonical_sha256"] == baseline.digest(canonical)
    assert profile["calls"] == original["calls"]
    run = profile["runs"][0]
    assert sum(run["capability_calls_by_phase"].values()) == sum(original["calls"].values())
    assert run["compilations"] and run["searches"] and run["executions"]
