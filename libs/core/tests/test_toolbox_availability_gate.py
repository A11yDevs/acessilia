"""The Toolbox availability gate for planning methods.

Methods whose handlers call the Toolbox are checked against one catalogue
snapshot per document. The snapshot is the input: the planner only chooses
methods it marks runnable, so a missing catalogue fails closed. The gate logs
and records the decision; ``off`` is the emergency switch.
"""

from __future__ import annotations

import copy
import json
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path

import pytest
from core_config_support import core_config, toolbox_config
from pddl_support import (
    build_element as _element,
    build_manifest as _manifest,
    build_obligation as _obligation,
    build_orchestrator as _orchestrator,
)

from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.manifest.builder import DEFAULT_METHOD_COSTS
from acessilia_core.planning import toolbox_gate
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox import snapshot_from_payloads

CONTRACT_SNAPSHOT = Path(__file__).parent / "fixtures" / "toolbox-contract.json"
FUSE_METHODS = ["dual-provider-fusion", "single-provider", "human-review"]


def _staging_snapshot():
    """The captured staging catalogue (tests/fixtures/toolbox-contract.json)."""
    payload = json.loads(CONTRACT_SNAPSHOT.read_text(encoding="utf-8"))
    return snapshot_from_payloads(
        payload["capabilities"], payload["providers"], fetched_at=0.0
    )


def _staging_snapshot_without(capability_id):
    """The staging snapshot with one capability unpublished."""
    payload = json.loads(CONTRACT_SNAPSHOT.read_text(encoding="utf-8"))
    capabilities = [
        item for item in payload["capabilities"] if item["id"] != capability_id
    ]
    return snapshot_from_payloads(capabilities, payload["providers"], fetched_at=0.0)


def _staging_snapshot_with_added_version(capability_id, version):
    """The staging snapshot with an extra, coexisting published version of a capability."""
    payload = json.loads(CONTRACT_SNAPSHOT.read_text(encoding="utf-8"))
    base = next(item for item in payload["capabilities"] if item["id"] == capability_id)
    capabilities = [*payload["capabilities"], {**base, "version": version}]
    return snapshot_from_payloads(capabilities, payload["providers"], fetched_at=0.0)


def _fuse_manifest(methods=FUSE_METHODS):
    obligation = _obligation("fuse-providers", ["el-1"], methods)
    obligation.method_costs = {m: DEFAULT_METHOD_COSTS[m] for m in methods}
    return _manifest([_element("el-1", "paragraph", text="texto")], [obligation])


def _prefer_dual_manifest():
    """The fused extraction is cheaper, so only the catalogue can remove it."""
    manifest = _fuse_manifest()
    obligation = manifest.obligations[0]
    obligation.method_costs = {
        "dual-provider-fusion": 5,
        "single-provider": 20,
        "human-review": 100,
    }
    return manifest


def _config(*, secondary="mineru", gate="enforce"):
    """The default providers, whatever the environment says."""
    return replace(
        core_config(fusion={"secondary_provider": secondary}),
        toolbox=toolbox_config(
            providers={"toolbox_provider": "docling"}, availability_gate=gate
        ),
    )


def test_default_providers_pass_against_the_staging_catalogue() -> None:
    """Expects ``docling`` and ``mineru`` registered in the fixture.

    The fixture is shared with ``test_toolbox_contract_drift.py``: when
    regenerating it from a staging where either provider is not registered,
    this test fails for that reason, not because the gate regressed.
    """
    decision = toolbox_gate.evaluate(
        FUSE_METHODS, _staging_snapshot(), mode="enforce", config=_config()
    )

    assert decision.blocked == {}
    assert decision.unavailable_methods == []


def test_a_coexisting_newer_version_does_not_block_a_client_requiring_the_published_older_one() -> None:
    """``document.structure.extract`` needs v1; staging here also publishes v2 alongside it."""
    snapshot = _staging_snapshot_with_added_version("document.structure.extract", 2)
    decision = toolbox_gate.evaluate(FUSE_METHODS, snapshot, mode="enforce", config=_config())

    assert decision.blocked == {}
    assert decision.unavailable_methods == []


def test_unregistered_secondary_provider_blocks_only_dual_fusion() -> None:
    decision = toolbox_gate.evaluate(
        FUSE_METHODS, _staging_snapshot(), mode="enforce",
        config=_config(secondary="qwen3-vl-page"),
    )

    assert list(decision.blocked) == ["dual-provider-fusion"]
    assert "qwen3-vl-page não registrado" in decision.blocked["dual-provider-fusion"][0]


def test_methods_without_toolbox_requirements_are_never_blocked() -> None:
    """A validation method with no Toolbox call at all stays plannable (#1135
    moved ``pandoc-table`` to a requirement, so it is no longer one of these)."""
    decision = toolbox_gate.evaluate(
        ["vision-description", "human-review"],
        None,
        mode="enforce",
        config=_config(),
    )
    assert decision.blocked == {}


@pytest.mark.parametrize(
    "method",
    [
        "deterministic-heading-repair",
        "line-number-extractor",
        "tailjoin",
        "tailjoin-positioned",
        "verse-chunker",
        "xycut-order",
    ],
)
def test_the_structural_repairs_need_the_structure_repair_capability(method) -> None:
    """#1119: with no catalogue offering it, the method is ruled out.

    The Core no longer computes any of these repairs itself, so a Toolbox
    without ``document.structure.repair@1`` leaves nothing to plan instead.
    """
    decision = toolbox_gate.evaluate([method], None, mode="enforce", config=_config())

    assert list(decision.blocked) == [method]
    assert "document.structure.repair" in decision.blocked[method][0]
    assert decision.requirements[method] == [
        ("document.structure.repair@1", "docstruct-structure")
    ]


COMPARISON_METHODS = (
    "skeleton-order",
    "table-smart-fusion",
    "rescue-omitted",
    "vlm-pairwise-judge",
)


@pytest.mark.parametrize("method", COMPARISON_METHODS)
def test_the_comparisons_need_the_fusion_compare_capability(method) -> None:
    """#1130: with no catalogue offering it, the method is ruled out.

    The Core no longer compares the two extractions itself, so a Toolbox
    without ``document.fusion.compare@1`` leaves nothing to plan instead: the
    obligation escalates to ``human-review`` rather than silently confirming a
    page or keeping a table nobody ranked.
    """
    decision = toolbox_gate.evaluate([method], None, mode="enforce", config=_config())

    assert list(decision.blocked) == [method]
    # The judge's first requirement is its own capability; the comparison is
    # declared among the rest of what it calls.
    assert any(
        "document.fusion.compare" in reason for reason in decision.blocked[method]
    )
    assert ("document.fusion.compare@1", "docstruct-fusion") in decision.requirements[method]


@pytest.mark.parametrize(
    ("method", "capability", "provider"),
    [
        ("picture-description", "document.visual.context@1", "docstruct-visual"),
        ("pandoc-table", "document.table.normalize@1", "docstruct-tables"),
    ],
)
def test_the_c10_methods_need_the_docstruct_capabilities(
    method, capability, provider
) -> None:
    """#1135: the ownership and the table verdict are capability calls now.

    A Toolbox that does not publish them rules the method out: no local
    ``docstruct`` ownership or linearization is left to plan instead. The
    picture method's crop stays optional, so it is reported apart.
    """
    decision = toolbox_gate.evaluate([method], None, mode="enforce", config=_config())

    assert list(decision.blocked) == [method]
    assert any(capability.split("@")[0] in reason for reason in decision.blocked[method])
    assert (capability, provider) in decision.requirements[method]


def test_a_toolbox_without_the_comparison_leaves_only_review(tmp_path) -> None:
    """The plan of a document that needs a comparison falls back to review."""
    from pddl_support import build_element, build_manifest, build_obligation

    element = build_element("t-1", "table")
    manifest = build_manifest(
        [element],
        [build_obligation("select-table-source", ["t-1"], COMPARISON_METHODS)],
    )
    decision = toolbox_gate.evaluate(
        COMPARISON_METHODS, None, mode="enforce", config=_config(), manifest=manifest
    )

    assert set(decision.blocked) == set(COMPARISON_METHODS)
    facts = decision.catalogue_facts()
    assert facts.offered == frozenset()
    assert "human-review" not in facts.requirements


def test_the_removed_observe_mode_uses_the_snapshot() -> None:
    """A caller that still names ``observe`` gets the default: fail closed."""
    decision = toolbox_gate.evaluate(FUSE_METHODS, None, mode="observe", config=_config())

    assert set(decision.blocked) == {"dual-provider-fusion", "single-provider"}
    assert decision.mode == "enforce"
    assert decision.offered == []
    assert decision.to_metadata()["applied"] is True


def test_enforce_without_a_catalogue_fails_closed() -> None:
    decision = toolbox_gate.evaluate(
        FUSE_METHODS, None, mode="enforce", config=_config(),
        catalog_error="ToolboxTimeout: slow",
    )

    # Since domain 2.4 the restriction is a problem fact: nothing is offered.
    assert decision.unavailable_methods == []
    assert sorted(decision.blocked) == ["dual-provider-fusion", "single-provider"]
    assert set(decision.requirements) == {"dual-provider-fusion", "single-provider"}
    assert decision.offered == []
    metadata = decision.to_metadata()
    assert metadata["applied"] is True
    assert metadata["catalog_revision"] is None
    assert metadata["catalog_error"] == "ToolboxTimeout: slow"


def test_enforced_gate_moves_the_plan_to_the_next_method() -> None:
    orchestrator = _orchestrator()
    manifest = _fuse_manifest()

    plan, _ = orchestrator._build_plan(
        manifest, extra_unavailable=["dual-provider-fusion"]
    )
    assert [s.method for s in plan.steps if s.method] == ["single-provider"]

    plan, _ = orchestrator._build_plan(
        manifest, extra_unavailable=["dual-provider-fusion", "single-provider"]
    )
    assert [s.method for s in plan.steps if s.method] == ["human-review"]


class _CountingCache:
    def __init__(self, snapshot=None):
        self.snapshot = snapshot
        self.calls = 0
        self.last_error = None

    async def get(self):
        self.calls += 1
        return self.snapshot


@pytest.mark.asyncio
async def test_the_default_mode_plans_from_a_real_catalogue_end_to_end(monkeypatch) -> None:
    """#937: the production path (decide -> facts -> planner) decides the plan.

    The cache read and the Toolbox are stubbed; the gate, the problem compiler
    and the planner are real. Removing a required provider or capability, or
    the whole snapshot, must change the selected method.
    """
    orchestrator = _orchestrator()
    manifest = _prefer_dual_manifest()

    async def plan(config, snapshot, error=None):
        cache = _CountingCache(snapshot)
        cache.last_error = error
        monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: cache)
        decision = await toolbox_gate.decide(manifest, config)
        plan, _ = orchestrator._build_plan(
            manifest, catalogue=decision.catalogue_facts()
        )
        return decision, [step.method for step in plan.steps if step.method]

    decision, methods = await plan(_config(), _staging_snapshot())
    assert decision.offered
    assert methods == ["dual-provider-fusion"]

    # The secondary provider is not registered: dual fusion loses to single.
    decision, methods = await plan(
        _config(secondary="qwen3-vl-page"), _staging_snapshot()
    )
    assert "dual-provider-fusion" in decision.blocked
    assert methods == ["single-provider"]

    # The extraction capability is absent: no remote extraction method remains.
    decision, methods = await plan(
        _config(), _staging_snapshot_without("document.structure.extract")
    )
    assert "document.structure.extract" in " ".join(
        reason for reasons in decision.blocked.values() for reason in reasons
    )
    assert methods == ["human-review"]

    # No snapshot: fail closed, even though one existed before.
    decision, methods = await plan(
        _config(), None, error="ToolboxTimeout: catalogue unavailable"
    )
    assert decision.catalog_error == "ToolboxTimeout: catalogue unavailable"
    assert decision.offered == []
    assert methods == ["human-review"]


@pytest.mark.asyncio
async def test_decide_skips_the_catalogue_when_nothing_needs_it(monkeypatch) -> None:
    cache = _CountingCache()
    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: cache)
    manifest = _manifest(
        [_element("el-1", "picture")],
        [_obligation("describe-image", ["el-1"], ["vision-description", "human-review"])],
    )

    decision = await toolbox_gate.decide(manifest, _config(gate="enforce"))

    assert cache.calls == 0
    assert decision.blocked == {}


@pytest.mark.asyncio
async def test_decide_is_a_no_op_when_off(monkeypatch) -> None:
    cache = _CountingCache()
    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: cache)
    decision = await toolbox_gate.decide(_fuse_manifest(), _config(gate="off"))

    assert cache.calls == 0
    assert decision.mode == "off"
    assert decision.unavailable_methods == []


@pytest.mark.asyncio
async def test_decide_reads_the_cache_once(monkeypatch) -> None:
    cache = _CountingCache(_staging_snapshot())
    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: cache)
    decision = await toolbox_gate.decide(_fuse_manifest(), _config(gate="enforce"))

    assert cache.calls == 1
    assert decision.catalog_revision == _staging_snapshot().revision
    assert decision.blocked == {}


def test_unknown_and_removed_modes_fall_back_to_enforce() -> None:
    assert toolbox_gate.gate_mode(toolbox_config(availability_gate="strict")) == "enforce"
    assert toolbox_gate.gate_mode(toolbox_config(availability_gate="observe")) == "enforce"
    assert toolbox_gate.gate_mode(toolbox_config(availability_gate="off")) == "off"
    # The value is normalized: a direct CoreConfig caller may pass Off.
    assert toolbox_gate.gate_mode(toolbox_config(availability_gate=" Off ")) == "off"


def test_an_unknown_gate_value_warns_once_per_process(monkeypatch) -> None:
    monkeypatch.setattr(toolbox_gate, "_WARNED_GATE_MODES", set())
    warnings: list[str] = []
    monkeypatch.setattr(
        toolbox_gate.logger, "warning",
        lambda message, *args: warnings.append(message.format(*args)),
    )

    toolbox_gate._warn_unknown_gate_mode("strict")
    toolbox_gate._warn_unknown_gate_mode("STRICT")
    toolbox_gate._warn_unknown_gate_mode("observe")

    assert len(warnings) == 2
    assert "not a known mode" in warnings[0]
    assert "removed (#809)" in warnings[1]


def test_evaluate_refuses_the_off_mode() -> None:
    """``off`` means no catalogue facts; evaluate() cannot honour that."""
    with pytest.raises(ValueError, match="off mode"):
        toolbox_gate.evaluate(FUSE_METHODS, _staging_snapshot(), mode="off", config=_config())


def test_every_gated_method_has_a_handler() -> None:
    """A requirement for a method nobody runs would be dead configuration."""
    registered = set(_orchestrator().executor.registry.names())
    assert set(toolbox_gate.METHOD_TOOLBOX_REQUIREMENTS) <= registered


def test_runs_with_one_catalogue_source_share_its_cache(monkeypatch) -> None:
    monkeypatch.setattr(toolbox_gate, "_caches", OrderedDict())

    first = toolbox_gate.catalog_cache(toolbox_config(base_url="http://a.test"))
    again = toolbox_gate.catalog_cache(toolbox_config(base_url="http://a.test", retries=9))

    assert again is first


@pytest.mark.parametrize(
    "fields",
    [
        {"base_url": "http://b.test"},
        {"base_urls": "http://b.test,http://a.test"},
        {"api_key": "another-key"},
        {"catalog_refresh_seconds": 1},
        {"catalog_stale_seconds": 1},
    ],
)
def test_a_run_with_another_catalogue_source_gets_its_own_cache(monkeypatch, fields) -> None:
    """A snapshot is never read for a run that calls another deployment, or on other timings."""
    monkeypatch.setattr(toolbox_gate, "_caches", OrderedDict())
    base = {"base_url": "http://a.test", "base_urls": "", "api_key": "key",
            "catalog_refresh_seconds": 300, "catalog_stale_seconds": 900}

    first = toolbox_gate.catalog_cache(toolbox_config(**base))
    other = toolbox_gate.catalog_cache(toolbox_config(**(base | fields)))

    assert other is not first


@pytest.mark.asyncio
async def test_decide_reads_the_cache_of_the_run_config(monkeypatch) -> None:
    caches = []

    def cache_for(toolbox):
        caches.append(toolbox)
        return _CountingCache(_staging_snapshot())

    monkeypatch.setattr(toolbox_gate, "catalog_cache", cache_for)
    config = _config(gate="enforce")

    await toolbox_gate.decide(_fuse_manifest(), config)

    assert caches == [config.toolbox]


@pytest.mark.asyncio
async def test_a_run_takes_the_gate_decision_with_its_config(monkeypatch, tmp_path) -> None:
    """Through ``execute``: the gate gets the run's ``CoreConfig``, not the settings."""
    from types import SimpleNamespace

    from acessilia_core.pipeline import orchestrator as pddl
    from acessilia_core.pipeline.handlers import (
        formula_recognition as formula_method,
        formula_regions as regions_method,
        pictures as picture_method,
    )

    class Stop(Exception):
        pass

    received = []

    async def decide(manifest, config):
        received.append(config)
        raise Stop

    async def no_step(*_args, **_kwargs):
        return None

    async def no_media(*_args, **_kwargs):
        return None, {}

    monkeypatch.setattr(pddl, "_inspect_media", no_media)
    monkeypatch.setattr(regions_method, "_classify_formula_regions", no_step)
    monkeypatch.setattr(formula_method, "_enrich_formula_latex", no_step)
    monkeypatch.setattr(picture_method, "_enrich_picture_descriptions", no_step)
    monkeypatch.setattr(toolbox_gate, "decide", decide)
    orchestrator = _orchestrator()
    run_config = _config(gate="enforce")
    orchestrator.information_structural = SimpleNamespace(process=lambda *a, **k: _fuse_manifest())

    with pytest.raises(Stop):
        await orchestrator.execute(tmp_path / "doc.pdf", tmp_path, config=run_config, model_calls=current_model_calls(), ports=RunPorts.none())

    assert received == [run_config]


def test_a_checkpoint_without_the_mode_gets_the_mode_of_the_run() -> None:
    decision = toolbox_gate.AvailabilityDecision.from_metadata({}, toolbox_config(availability_gate="enforce"))

    assert decision.mode == "enforce"


@pytest.mark.parametrize(
    ("key", "method"),
    [
        ("toolbox_provider", "single-provider"),
        ("toolbox_pdf_provider", "vision-page-inspection"),
        ("toolbox_pdf_provider", "pymupdf-region"),
        ("toolbox_adjudicate_provider", "vlm-pairwise-judge"),
    ],
)
def test_the_providers_checked_are_the_run_config_ones(key, method) -> None:
    config = replace(
        _config(), toolbox=toolbox_config(providers={key: "not-registered-anywhere"})
    )

    decision = toolbox_gate.evaluate([method], _staging_snapshot(), mode="enforce", config=config)

    assert "not-registered-anywhere" in " ".join(decision.blocked[method])


def test_equivalent_spellings_of_the_primary_share_a_cache(monkeypatch) -> None:
    monkeypatch.setattr(toolbox_gate, "_caches", OrderedDict())

    first = toolbox_gate.catalog_cache(toolbox_config(base_url="http://a.test", base_urls=""))
    again = toolbox_gate.catalog_cache(
        toolbox_config(base_url="http://other.test", base_urls="http://a.test/,http://b.test")
    )

    assert again is first


def test_a_rotated_key_gets_its_own_cache_and_no_key_is_kept_in_the_table(monkeypatch) -> None:
    monkeypatch.setattr(toolbox_gate, "_caches", OrderedDict())

    old = toolbox_gate.catalog_cache(toolbox_config(base_url="http://a.test", api_key="old-secret"))
    new = toolbox_gate.catalog_cache(toolbox_config(base_url="http://a.test", api_key="new-secret"))

    assert new is not old
    assert not any("secret" in str(part) for key in toolbox_gate._caches for part in key)


def test_the_least_recently_used_cache_goes_past_the_bound(monkeypatch) -> None:
    monkeypatch.setattr(toolbox_gate, "_caches", OrderedDict())
    monkeypatch.setattr(toolbox_gate, "CATALOG_CACHES_MAX", 2)

    def cache(name):
        return toolbox_gate.catalog_cache(toolbox_config(base_url=f"http://{name}.test"))

    a, b = cache("a"), cache("b")
    assert cache("a") is a  # used again: "b" is now the oldest
    cache("c")

    assert len(toolbox_gate._caches) == 2
    assert cache("a") is a
    assert cache("b") is not b


def test_the_catalogue_facts_survive_the_checkpoint() -> None:
    decision = toolbox_gate.evaluate(
        FUSE_METHODS, None, mode="enforce", config=_config(), catalog_error="down"
    )
    restored = toolbox_gate.AvailabilityDecision.from_metadata(
        json.loads(json.dumps(decision.to_metadata())), toolbox_config()
    )

    assert restored.catalogue_facts() == decision.catalogue_facts()


def test_a_checkpoint_from_before_the_catalogue_facts_adds_none() -> None:
    restored = toolbox_gate.AvailabilityDecision.from_metadata(
        {"mode": "enforce", "blocked_methods": {"single-provider": ["x"]}}, toolbox_config()
    )

    assert restored.requirements == {}
    assert restored.catalogue_facts().requirements == {}


def test_a_checkpoint_built_under_observe_keeps_its_assumed_facts() -> None:
    """#809: the removed mode is not accepted for new runs, but a resumed plan
    keeps the decision it was built under and keeps offering every requirement.
    Deleting the plan checkpoint replans under the snapshot."""
    legacy = {
        "mode": "observe",
        "requirements": {
            "single-provider": [["document.structure.extract@1", "docling"]],
        },
        "offered": None,
        "blocked_methods": {"single-provider": ["document.structure.extract@1 not offered"]},
    }
    restored = toolbox_gate.AvailabilityDecision.from_metadata(legacy, toolbox_config())

    facts = restored.catalogue_facts()
    assert restored.mode == "observe"
    assert all(facts.offers(pair) for pairs in facts.requirements.values() for pair in pairs)
    metadata = restored.to_metadata()
    assert metadata["offered_source"] == "assumed"
    assert metadata["assumed_runnable_methods"] == ["single-provider"]
    assert metadata["applied"] is False


def test_a_new_decision_never_assumes_availability() -> None:
    decision = toolbox_gate.evaluate(FUSE_METHODS, None, mode="enforce", config=_config())

    metadata = decision.to_metadata()
    assert metadata["offered_source"] == "catalogue_snapshot"
    assert metadata["assumed_runnable_methods"] == []
    assert toolbox_gate.AvailabilityDecision(mode="off", catalog_revision=None).offered_source == "none"


@pytest.mark.asyncio
async def test_a_resumed_plan_keeps_the_snapshot_it_was_built_under(monkeypatch) -> None:
    """The current policy (review of #781): a resumed run reproduces the plan
    checkpoint's decision and does not read the catalogue again, so its
    replans see the same Toolbox even if the catalogue changed meanwhile.
    Revalidating on resume is #640, PR 3."""
    from types import SimpleNamespace

    from acessilia_core.pipeline.checkpointing import PHASE_PLAN, manifest_payload
    from acessilia_core.planning.planner_agent import PlannerAgent

    async def must_not_read(*_args, **_kwargs):
        raise AssertionError("a resumed plan read the catalogue again")

    monkeypatch.setattr(toolbox_gate, "decide", must_not_read)
    manifest = _fuse_manifest()
    built_under = toolbox_gate.evaluate(
        FUSE_METHODS, _staging_snapshot(), mode="enforce", config=_config()
    )
    _, plan = PlannerAgent().plan(manifest, catalogue=built_under.catalogue_facts())
    state = {
        "plan": plan.model_dump(mode="json", by_alias=True),
        "manifest": manifest_payload(manifest),
        "availability": json.loads(json.dumps(built_under.to_metadata())),
    }
    ctx = SimpleNamespace(
        checkpoints=SimpleNamespace(
            load=lambda phase: state if phase == PHASE_PLAN else None,
            accept=lambda phase: None,
        ),
        config=_config(gate="enforce"),
    )

    restored = await _orchestrator()._load_or_build_plan(ctx, manifest)

    assert restored.availability.catalogue_facts() == built_under.catalogue_facts()
    assert restored.availability.catalog_revision == built_under.catalog_revision


@pytest.mark.asyncio
async def test_a_resumed_observe_plan_keeps_its_assumed_facts(monkeypatch) -> None:
    """#809: a plan checkpoint built under the removed mode keeps its decision
    end to end, and its replans still offer every requirement."""
    from types import SimpleNamespace

    from acessilia_core.pipeline.checkpointing import PHASE_PLAN, manifest_payload
    from acessilia_core.planning.planner_agent import PlannerAgent

    async def must_not_read(*_args, **_kwargs):
        raise AssertionError("a resumed legacy plan read the catalogue again")

    monkeypatch.setattr(toolbox_gate, "decide", must_not_read)
    manifest = _fuse_manifest()
    legacy = {
        "mode": "observe",
        "requirements": {
            "dual-provider-fusion": [
                ["document.structure.extract@1", "docling"],
                ["document.structure.extract@1", "mineru"],
            ],
            "single-provider": [["document.structure.extract@1", "docling"]],
        },
        "offered": None,
        "blocked_methods": {
            "dual-provider-fusion": ["document.structure.extract@1 not offered"],
            "single-provider": ["document.structure.extract@1 not offered"],
        },
    }
    built_under = toolbox_gate.AvailabilityDecision.from_metadata(legacy, toolbox_config())
    _, plan = PlannerAgent().plan(manifest, catalogue=built_under.catalogue_facts())
    state = {
        "plan": plan.model_dump(mode="json", by_alias=True),
        "manifest": manifest_payload(manifest),
        "availability": legacy,
    }
    ctx = SimpleNamespace(
        checkpoints=SimpleNamespace(
            job_id="job-legacy",
            load=lambda phase: state if phase == PHASE_PLAN else None,
            accept=lambda phase: None,
        ),
        config=_config(gate="enforce"),
    )

    restored = await _orchestrator()._load_or_build_plan(ctx, manifest)

    assert restored.availability.mode == "observe"
    facts = restored.availability.catalogue_facts()
    assert all(facts.offers(pair) for pairs in facts.requirements.values() for pair in pairs)
    assert set(restored.availability.blocked) == {"dual-provider-fusion", "single-provider"}


# #937: the ambient enforce + snapshot path, not only gate-specific tests.

@pytest.mark.asyncio
async def test_the_ambient_enforce_path_projects_the_snapshot(monkeypatch) -> None:
    """A new document plans under ``enforce`` through ``decide``; a missing
    secondary provider changes the plan, proving the facts reach the planner,
    and the decision reaches the plan checkpoint."""
    from types import SimpleNamespace

    class Cache:
        last_error = None

        async def get(self):
            return _staging_snapshot()

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())
    saved = {}

    async def save_plan(plan, comparison, manifest, availability, gated, replans, **kwargs):
        saved["availability"] = availability

    ctx = SimpleNamespace(
        checkpoints=SimpleNamespace(load=lambda phase: None, save_plan=save_plan),
        # The staging catalogue does not register this secondary provider, so
        # dual fusion is blocked and single-provider must win; dual is cheaper,
        # so a plan built without the facts would still choose it.
        config=_config(secondary="qwen3-vl-page", gate="enforce"),
        status_callback=None,
    )

    planning = await _orchestrator()._load_or_build_plan(ctx, _prefer_dual_manifest())

    assert planning.availability.mode == "enforce"
    assert "dual-provider-fusion" in planning.availability.blocked
    assert planning.availability.requirements["dual-provider-fusion"]
    assert planning.availability.offered
    assert saved["availability"] is planning.availability
    assert [step.method for step in planning.plan.steps if step.method] == [
        "single-provider"
    ]


@pytest.mark.asyncio
async def test_a_missing_required_capability_changes_the_selected_method(monkeypatch) -> None:
    """Under ``enforce`` the snapshot changes the plan, not only the metadata."""
    from types import SimpleNamespace

    class Cache:
        last_error = None

        async def get(self):
            return _staging_snapshot_without("document.structure.extract")

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())

    async def save_plan(*_args, **_kwargs):
        return None

    ctx = SimpleNamespace(
        checkpoints=SimpleNamespace(load=lambda phase: None, save_plan=save_plan),
        config=_config(gate="enforce"),
        status_callback=None,
    )

    planning = await _orchestrator()._load_or_build_plan(ctx, _prefer_dual_manifest())

    assert set(planning.availability.blocked) == {
        "dual-provider-fusion",
        "single-provider",
    }
    assert [step.method for step in planning.plan.steps if step.method] == ["human-review"]


# #939: a legacy ``observe`` checkpoint survives a real replan.

class _MemoryCheckpoints:
    """A ``JobCheckpoints`` kept in memory, as the service's would be on disk."""

    job_id = "memory-job"
    options: dict = {}

    def __init__(self) -> None:
        self.phases: dict[str, dict] = {}

    def load(self, phase):
        return copy.deepcopy(self.phases.get(phase))

    def save(self, phase, payload):
        self.phases[phase] = copy.deepcopy(payload)

    def remove(self, phase):
        self.phases.pop(phase, None)


@pytest.mark.asyncio
async def test_a_legacy_observe_plan_survives_a_replan_and_the_next_plan_uses_the_snapshot(
    monkeypatch,
) -> None:
    """A resumed legacy plan keeps its assumed facts through a replan; a plan
    checkpoint written under ``observe`` is invalidated by the checkpoint
    identity, so the next plan uses the current ``enforce`` snapshot."""
    import asyncio
    from types import SimpleNamespace

    from acessilia_core.pipeline import orchestrator as pddl
    from acessilia_core.pipeline.checkpointing import (
        PHASE_PLAN,
        RunCheckpoints,
        manifest_payload,
    )
    from acessilia_core.planning.planner_agent import PlannerAgent

    manifest = _prefer_dual_manifest()
    manifest.obligations[0].selected = True
    # Enough prose that the document is not mostly visual, so the replan does
    # not add a document step for it.
    manifest.elements[0].text = (
        "A paragraph with enough words to make the document read as text, not as a picture."
    )
    legacy = {
        "mode": "observe",
        "requirements": {
            "dual-provider-fusion": [
                ["document.structure.extract@1", "docling"],
                ["document.structure.extract@1", "mineru"],
            ],
            "single-provider": [["document.structure.extract@1", "docling"]],
        },
        "offered": None,
        "blocked_methods": {
            "dual-provider-fusion": ["document.structure.extract@1 not offered"],
            "single-provider": ["document.structure.extract@1 not offered"],
        },
    }
    built_under = toolbox_gate.AvailabilityDecision.from_metadata(legacy, toolbox_config())
    _, plan = PlannerAgent().plan(manifest, catalogue=built_under.catalogue_facts())
    state = {
        "plan": plan.model_dump(mode="json", by_alias=True),
        "manifest": manifest_payload(manifest),
        "availability": legacy,
    }

    # The current snapshot blocks both fusion methods. Stub it before the
    # replan: a regression that re-reads the catalogue must fail here, not on
    # a real network call.
    class Cache:
        last_error = None

        async def get(self):
            return _staging_snapshot_without("document.structure.extract")

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())
    warnings: list[str] = []
    monkeypatch.setattr(
        pddl.logger,
        "warning",
        lambda message, *args: warnings.append(message.format(*args)),
    )
    config = _config(gate="enforce")
    store = _MemoryCheckpoints()
    # A legacy payload has no ``config_identity``; RunCheckpoints reuses it and
    # _load_or_build_plan restores the observe decision with a warning.
    store.save(PHASE_PLAN, state)
    checkpointing = RunCheckpoints(store, config)

    restored = await _orchestrator()._load_or_build_plan(
        SimpleNamespace(checkpoints=checkpointing, config=config, status_callback=None),
        manifest,
    )

    assert restored.availability.mode == "observe"
    mode_warnings = [
        message for message in warnings if "keeps Toolbox gate mode 'observe'" in message
    ]
    assert len(mode_warnings) == 1

    received: list = []
    received_catalogues: list = []

    async def run_plan(plan, *_args, **_kwargs):
        received.append(plan)
        return manifest, SimpleNamespace(
            replan_required=False, status="completed", steps=[]
        )

    orchestrator = _orchestrator(max_replans=1)
    monkeypatch.setattr(orchestrator, "_run_plan", run_plan)
    # The real planner still runs; this spy records the facts it receives.
    original_build_plan = orchestrator._build_plan

    def capture_build_plan(*args, **kwargs):
        received_catalogues.append(kwargs.get("catalogue"))
        return original_build_plan(*args, **kwargs)

    monkeypatch.setattr(orchestrator, "_build_plan", capture_build_plan)

    await orchestrator._replan_until_done(
        manifest,
        SimpleNamespace(
            replan_required=True,
            status="replan-required",
            steps=[SimpleNamespace(status="failed")],
        ),
        plan,
        None,
        [],
        None,
        asyncio.get_running_loop(),
        checkpoints=checkpointing,
        planning_manifest=manifest,
        availability=restored.availability,
        config=config,
        replans=0,
        executor=orchestrator._run_executor(config, RunPorts.none()),
    )

    assert received, "the run replanned"
    assert received_catalogues == [restored.availability.catalogue_facts()]
    assert [step.method for step in received[0].steps if step.method] == [
        "dual-provider-fusion"
    ]
    assert sum(
        "keeps Toolbox gate mode 'observe'" in message for message in warnings
    ) == 1
    replanned = store.phases[PHASE_PLAN]["availability"]
    assert replanned["mode"] == "observe"
    assert replanned["offered"] is None
    assert replanned["offered_source"] == "assumed"
    assert set(replanned["assumed_runnable_methods"]) == {
        "dual-provider-fusion",
        "single-provider",
    }

    # A checkpoint written under observe carries the planning identity with
    # that mode; resuming under enforce invalidates it through the existing
    # checkpoint-identity policy, and the next plan uses the current snapshot.
    stamped = _MemoryCheckpoints()
    await RunCheckpoints(stamped, _config(gate="observe")).save_plan(
        plan, None, manifest, built_under, [], 0
    )
    fresh = _prefer_dual_manifest()
    fresh.obligations[0].selected = True
    fresh.elements[0].text = (
        "A paragraph with enough words to make the document read as text, not as a picture."
    )
    current = await _orchestrator()._load_or_build_plan(
        SimpleNamespace(
            checkpoints=RunCheckpoints(stamped, config),
            config=config,
            status_callback=None,
        ),
        fresh,
    )

    assert current.availability.mode == "enforce"
    assert [step.method for step in current.plan.steps if step.method] == ["human-review"]
    assert any("written under another configuration" in message for message in warnings)


#: The transitional methods when #801 classified them. The set only shrinks
#: (ADR-0028, #804): a new local document method fails here unless this baseline
#: is edited in review, with the reason. A retired method leaves it, so it
#: cannot come back unreviewed (``latex-normalizer``, #804; ``rep-guard``, #986;
#: ``pandoc-code``, #993).
TRANSITIONAL_BASELINE = frozenset({
    "unicode-repair",
    # #1130: skeleton-order, table-smart-fusion and rescue-omitted left this set
    # when they started declaring document.fusion.compare@1, and agreement-rule
    # left the catalogue with them; reintroducing any of them as transitional
    # now needs the review this baseline exists to force.
    # #1119: deterministic-heading-repair, line-number-extractor, tailjoin,
    # tailjoin-positioned, verse-chunker and xycut-order left this set when they
    # started declaring document.structure.repair@1; reintroducing any of them
    # as transitional now needs the review this baseline exists to force.
    # #1135: table-enrichment left this set when it started declaring
    # document.table.normalize@1; reintroducing it as transitional now needs
    # the review this baseline exists to force.
    # #640 M1: the picture descriptions, moved the same way.
    "picture-description",
    # #640 M3: the formula LaTeX, moved the same way.
    "formula-recognizer",
    # #640 M4: the formula region classification, moved the same way.
    "formula-region-classifier",
    # #640 M4b: the prose's inline math, moved the same way.
    "inline-math-marker",
})


def _every_method() -> set[str]:
    from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS

    return set(DEFAULT_METHOD_COSTS) | set(METHOD_HANDLERS)


def test_every_method_is_declared_or_classified() -> None:
    """A method missing from the requirements table is runnable under
    ``enforce`` whatever the catalogue says, so each one must be classified.
    Every method counts, with a cost or with a handler: the planner gives an
    unknown method the default cost."""
    undeclared = _every_method() - set(toolbox_gate.METHOD_TOOLBOX_REQUIREMENTS)
    classified = set(toolbox_gate.LOCAL_METHODS) | set(toolbox_gate.NEVER_AVAILABLE_METHODS)

    assert undeclared == classified, (
        f"declare or classify: {sorted(undeclared - classified)}; "
        f"declared or gone, unclassify: {sorted(classified - undeclared)}"
    )
    assert not set(toolbox_gate.LOCAL_METHODS) & set(toolbox_gate.NEVER_AVAILABLE_METHODS)
    assert {role for role, _ in toolbox_gate.LOCAL_METHODS.values()} <= set(toolbox_gate.LOCAL_ROLES)


def test_costs_and_handlers_match_but_for_the_never_available() -> None:
    from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS

    assert set(METHOD_HANDLERS) - set(DEFAULT_METHOD_COSTS) == set()
    assert set(DEFAULT_METHOD_COSTS) - set(METHOD_HANDLERS) == set(toolbox_gate.NEVER_AVAILABLE_METHODS)


def test_the_transitional_methods_only_shrink() -> None:
    transitional = {
        method for method, (role, _) in toolbox_gate.LOCAL_METHODS.items() if role == "transitional"
    }

    assert transitional <= TRANSITIONAL_BASELINE, sorted(transitional - TRANSITIONAL_BASELINE)


def test_every_obligation_can_escalate_to_human_review() -> None:
    """Why ruling a method out never leaves an obligation unplannable: every
    kind admits ``human-review``, last. An observation-only kind (no method,
    such as ``normalize-formula`` since #804) never becomes an obligation."""
    from acessilia_core.manifest.builder import (
        OBLIGATION_BY_TYPE,
        V23_OBLIGATION_BY_KIND,
    )

    admissible = [methods for _, _, methods in OBLIGATION_BY_TYPE.values()]
    admissible += [methods for _, methods in V23_OBLIGATION_BY_KIND.values()]
    assert all(methods[-1] == "human-review" for methods in admissible if methods)


@pytest.mark.parametrize(
    ("method", "capability"),
    [("mathml", "math.convert"), ("latex-verbalizer", "math.verbalize")],
)
def test_the_formula_methods_need_the_math_transform_provider(method, capability) -> None:
    """#789: the formula handler calls the Toolbox, so enforce rules the
    methods out when the math provider does not offer the capability."""
    config = replace(
        _config(), toolbox=toolbox_config(providers={"toolbox_math_provider": "not-registered"})
    )

    offered = toolbox_gate.evaluate([method], _staging_snapshot(), mode="enforce", config=_config())
    missing = toolbox_gate.evaluate([method], _staging_snapshot(), mode="enforce", config=config)

    assert offered.requirements[method] == [(f"{capability}@2", "math-speech")]
    assert method not in offered.blocked
    assert "not-registered" in " ".join(missing.blocked[method])


@pytest.mark.parametrize(
    ("method", "capability"),
    [("mathml", "math.convert"), ("latex-verbalizer", "math.verbalize")],
)
def test_formula_methods_fail_closed_against_v1_only_toolbox_and_accept_coexistence(
    method, capability
) -> None:
    """#1112: Core requires math.convert@2 and math.verbalize@2; a v1-only
    Toolbox is blocked fail-closed, while coexisting v1 + v2 is accepted."""
    from acessilia_sdk.toolbox import CatalogSnapshot

    base = _staging_snapshot()
    v1_only = CatalogSnapshot(
        revision="rev-v1-only",
        capabilities={**base.capabilities, capability: frozenset({1})},
        bindings=base.bindings,
        fetched_at=base.fetched_at,
    )
    coexisting = CatalogSnapshot(
        revision="rev-v1-v2",
        capabilities={**base.capabilities, capability: frozenset({1, 2})},
        bindings=base.bindings,
        fetched_at=base.fetched_at,
    )

    blocked = toolbox_gate.evaluate([method], v1_only, mode="enforce", config=_config())
    accepted = toolbox_gate.evaluate([method], coexisting, mode="enforce", config=_config())

    assert method in blocked.blocked
    assert "publica v1, cliente espera v2" in " ".join(blocked.blocked[method])
    assert (f"{capability}@2", "math-speech") not in blocked.offered
    assert method not in accepted.blocked
    assert (f"{capability}@2", "math-speech") in accepted.offered


@pytest.mark.parametrize(
    ("kind", "methods", "fallback"),
    [
        ("verbalize-formula", ["mathml", "latex-verbalizer", "human-review"], "human-review"),
    ],
)
def test_enforce_without_the_math_provider_plans_the_fallback(kind, methods, fallback) -> None:
    """The formula methods need math-speech; without it each formula kind
    plans its fallback instead of becoming unplannable."""
    from acessilia_core.planning.planner_agent import PlannerAgent

    obligation = _obligation(f"{kind}-1", ["el-1"], methods)
    obligation.kind = kind
    obligation.method_costs = {m: DEFAULT_METHOD_COSTS[m] for m in methods}
    manifest = _manifest([_element("el-1", "formula", text="x^2")], [obligation])
    decision = toolbox_gate.evaluate(methods, None, mode="enforce", config=_config())

    _, plan = PlannerAgent().plan(manifest, catalogue=decision.catalogue_facts())

    assert [step.method for step in plan.steps if step.method] == [fallback]


def test_requirements_name_the_exact_capability_version() -> None:
    """#640 PR 2: each fact binds the capability at the contract version the
    SDK client calls, the one the catalogue check requires."""
    from acessilia_sdk.toolbox import TOOLBOX_CAPABILITIES

    decision = toolbox_gate.evaluate(FUSE_METHODS, _staging_snapshot(), mode="enforce", config=_config())

    pairs = {pair for pairs in decision.requirements.values() for pair in pairs}
    assert pairs
    for capability, _ in pairs:
        # Every capability these methods call is in the SDK allowlist; the
        # bare exception is pinned by the test below.
        assert "@" in capability, f"{capability} is not versioned"
        capability_id, version = capability.split("@")
        assert int(version) == TOOLBOX_CAPABILITIES[capability_id].contract_version
    assert set(decision.offered) == pairs


def test_a_capability_outside_the_allowlist_stays_bare_and_is_never_offered(monkeypatch) -> None:
    """The catalogue publishing a capability does not authorize the core to
    call it when the SDK does not know its contract: the requirement stays
    bare, the method is blocked, nothing is offered, and enforce never makes
    the method runnable."""
    from acessilia_core.planning.domain_bundle import DomainBundle
    from acessilia_core.planning.pddl_processor import PddlProblemCompiler
    from acessilia_sdk.toolbox import Requirement

    assert toolbox_gate.capability_ref("not.a.capability") == "not.a.capability"
    monkeypatch.setitem(
        toolbox_gate.METHOD_TOOLBOX_REQUIREMENTS,
        "single-provider",
        lambda config: [Requirement("not.a.capability", "docling")],
    )

    decision = toolbox_gate.evaluate(FUSE_METHODS, _staging_snapshot(), mode="enforce", config=_config())

    assert decision.requirements["single-provider"] == [("not.a.capability", "docling")]
    assert "fora da allowlist do SDK" in " ".join(decision.blocked["single-provider"])
    assert ("not.a.capability", "docling") not in decision.offered
    compiled = PddlProblemCompiler(DomainBundle.load()).compile(
        _fuse_manifest(), catalogue=decision.catalogue_facts()
    )
    assert "single-provider" not in compiled.projection.runnable_methods


def test_versioned_requirements_survive_the_checkpoint() -> None:
    """A plan made with versioned facts replans with the same facts after a
    restart: to_metadata and from_metadata keep the version."""
    decision = toolbox_gate.evaluate(FUSE_METHODS, _staging_snapshot(), mode="enforce", config=_config())
    restored = toolbox_gate.AvailabilityDecision.from_metadata(
        json.loads(json.dumps(decision.to_metadata())), toolbox_config()
    )

    assert restored.requirements == decision.requirements
    assert restored.offered == decision.offered
    assert restored.catalogue_facts() == decision.catalogue_facts()
    assert any("@" in capability for pairs in restored.requirements.values() for capability, _ in pairs)


def test_versioned_requirements_reach_the_problem() -> None:
    from acessilia_core.planning.planner_agent import PlannerAgent

    methods = ["mathml", "latex-verbalizer", "human-review"]
    obligation = _obligation("verbalize-formula-1", ["el-1"], methods)
    obligation.kind = "verbalize-formula"
    obligation.method_costs = {m: DEFAULT_METHOD_COSTS[m] for m in methods}
    manifest = _manifest([_element("el-1", "formula", text="x^2")], [obligation])
    decision = toolbox_gate.evaluate(methods, _staging_snapshot(), mode="enforce", config=_config())

    compiled = PlannerAgent().compile_problem(manifest, catalogue=decision.catalogue_facts())

    assert "(requires mathml math-convert-2 math-speech)" in compiled.text
    assert "(offered math-verbalize-2 math-speech)" in compiled.text


def test_a_checkpoint_with_unversioned_requirements_still_restores() -> None:
    """A 0.3.10 plan checkpoint stores bare ids; its replans keep them, so the
    restored facts stay consistent with the plan they explain."""
    restored = toolbox_gate.AvailabilityDecision.from_metadata(
        {"mode": "enforce", "requirements": {"mathml": [["math.convert", "math-speech"]]},
         "offered": [["math.convert", "math-speech"]]},
        toolbox_config(),
    )

    facts = restored.catalogue_facts()
    assert facts.requirements == {"mathml": frozenset({("math.convert", "math-speech")})}
    assert facts.offers(("math.convert", "math-speech"))


def test_the_log_keeps_the_whole_catalogue_error(monkeypatch):
    """The document delivers only its type, so an operator reads the rest here (#1258 review)."""
    lines: list[str] = []
    monkeypatch.setattr(toolbox_gate.logger, "warning", lambda message, *args: lines.append(message.format(*args)))
    toolbox_gate.log_decision(
        toolbox_gate.AvailabilityDecision(
            mode="enforce", catalog_revision=None, catalog_error="ToolboxTimeout: http://toolbox.internal:8000"
        )
    )
    assert lines == ["Toolbox gate (catalogue unavailable): ToolboxTimeout: http://toolbox.internal:8000"]
