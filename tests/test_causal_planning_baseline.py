"""The causal inventory binds real symbols and profiling preserves pipeline results."""

from __future__ import annotations

import contextlib
import json
import sys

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


ARCHITECTURE = baseline.ROOT / "docs/architecture"
ARCHIVED = sorted(
    ARCHITECTURE.glob("causal-planning-baseline-*.json"),
    key=lambda path: tuple(int(part) for part in path.stem.rsplit("-", 1)[1].split(".")),
)


def test_roles_must_be_known_classifications():
    inventory = {"scope_note": "Test.", "rules": [{
        "id": "invalid", "classification": "mixed", "roles": {"magic": "?"},
        "sources": ["libs/core/src/acessilia_core/planning/engine.py::PddlPlanningEngine.plan"],
    }]}
    with pytest.raises(ValueError, match="Invalid roles"):
        baseline.static_baseline(baseline.revision_of("HEAD"), inventory)


@pytest.mark.parametrize("changed, untracked", [("changed.py\n", ""), ("", "libs/core/src/new.py\n")])
def test_runtime_drift_is_rejected_instead_of_mixing_revisions(monkeypatch, changed, untracked):
    outputs = {"diff": changed, "ls-files": untracked}
    monkeypatch.setattr(baseline, "git", lambda *args: outputs[args[0]])
    with pytest.raises(ValueError, match="Runtime does not match measured revision"):
        baseline.require_matching_runtime("pinned-revision")


def test_runtime_loaded_from_another_installation_is_rejected(monkeypatch, tmp_path):
    import types

    elsewhere = tmp_path / "site-packages/acessilia_sdk/__init__.py"
    monkeypatch.setitem(sys.modules, "acessilia_sdk", types.SimpleNamespace(__file__=str(elsewhere)))
    with pytest.raises(ValueError, match="acessilia_sdk from"):
        baseline.require_runtime_provenance()


def test_runtime_of_this_checkout_is_accepted():
    origins = baseline.require_runtime_provenance()
    assert set(origins) == set(baseline.RUNTIME_MODULES)


def test_fast_downward_pin_is_read_from_the_measured_revision(monkeypatch):
    monkeypatch.setattr(baseline, "git", lambda *args: "FD=pinned\n" if args == (
        "show", f"rev:{baseline.FAST_DOWNWARD_PIN}") else pytest.fail(f"unexpected {args}"))
    pin = baseline.fast_downward_pin("rev")
    assert pin["text"] == "FD=pinned\n" and pin["sha256"] == baseline.digest(b"FD=pinned\n")


@pytest.mark.parametrize("path", ARCHIVED, ids=lambda path: path.stem)
def test_archived_baselines_are_bound_to_their_frozen_inputs_and_add_up(path):
    payload = json.loads(path.read_text())
    version = path.stem.removeprefix("causal-planning-baseline-")
    snapshot = ARCHITECTURE / f"causal-planning-inventory-{version}.json"
    assert payload["inventory_sha256"] == baseline.digest(snapshot.read_bytes())
    assert payload["core_version"] == version
    assert payload["static"]["curated_concerns"] == len(json.loads(snapshot.read_text())["rules"])
    for profile in payload["profiles"]:
        for run in profile["runs"]:
            by_phase = run["capability_calls_by_phase"]
            assert sum(by_phase.values()) == sum(profile["calls"].values())
            assert run["calls_outside_executor"] == sum(
                count for key, count in by_phase.items() if not key.startswith("executor:"))
            assert len(run["compilations"]) == len(run["searches"])


def _patch_points():
    from acessilia_core.execution.executor import ExecutorAgent
    from acessilia_core.pipeline import canonical_builder
    from acessilia_core.planning.pddl_processor import (
        InternalReferencePlanner,
        PddlProblemCompiler,
    )
    from tests.differential.fake_toolbox import FakeToolbox

    return (PddlProblemCompiler.compile, InternalReferencePlanner.solve, ExecutorAgent.execute,
            canonical_builder.build_canonical_document, FakeToolbox.handle)


@pytest.mark.parametrize("nested", [False, True], ids=["single", "nested"])
def test_profiling_patches_are_restored_when_a_pipeline_fails(nested):
    def fail_inside_installed_meters():
        with contextlib.ExitStack() as meters:
            for _ in range(2 if nested else 1):
                meters.enter_context(baseline.PipelineMeter().installed())
            assert _patch_points() != originals
            raise RuntimeError("controlled failure")

    originals = _patch_points()
    with pytest.raises(RuntimeError, match="controlled failure"):
        fail_inside_installed_meters()
    assert _patch_points() == originals


@pytest.mark.parametrize("case_name", ["formulas", "inline-math", "dual-provider"])
def test_profiling_keeps_pipeline_results_and_accounts_for_every_capability_call(case_name):
    from tests.differential.runner import run_case

    case = baseline.ROOT / "tests/differential/cases" / case_name / "case.json"
    original = run_case(case)
    profile = baseline.profile_case(case, 1)
    canonical = json.dumps(original["canonical"], sort_keys=True, ensure_ascii=False).encode()
    assert profile["canonical_sha256"] == baseline.digest(canonical)
    assert profile["calls"] == original["calls"]
    assert profile["cacheable"] == original["cacheable"] and profile["refused"] == original["refused"]
    run = profile["runs"][0]
    by_phase = run["capability_calls_by_phase"]
    assert sum(by_phase.values()) == sum(original["calls"].values())
    assert run["calls_outside_executor"] == sum(
        count for key, count in by_phase.items() if not key.startswith("executor:"))
    assert run["compilations"] and len(run["compilations"]) == len(run["searches"]) == len(run["executions"])
