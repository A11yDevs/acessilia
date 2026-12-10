"""Real cohort identities, evidence and coverage through retyping/rediscovery."""

import json
from functools import partial

import pytest
import unicode_repair_support
from core_config_support import core_config
from pddl_support import build_element, build_manifest, build_obligation
from test_remote_text_normalization import ENDPOINT, Probe

from acessilia_core.execution.executor import ExecutorAgent, MethodRegistry
from acessilia_core.i18n import reset_request_locale, set_request_locale
from acessilia_core.manifest.builder import (
    _append_processing_needs,
    inspect_document_needs,
)
from acessilia_core.manifest.models import ProcessingManifest, validate_obligation_graph
from acessilia_core.pipeline import document_obligations as steps
from acessilia_core.pipeline.enrichment.pictures import _retype_element
from acessilia_core.pipeline.handlers.structure import (
    remap_references,
    replace_elements,
)
from acessilia_core.pipeline.handlers.text import (
    _handle_tailjoin_method,
    _handle_unicode_repair_method,
)
from acessilia_core.pipeline.handlers.text_normalization import _handle_norm_fix_method
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient
from docstruct.text.norm_fix import norm_fix


@pytest.fixture(autouse=True)
def _fake_toolbox_unicode_repair(monkeypatch):
    """#1118 C-03: the handler now calls ``document.text.repair_unicode@1``."""
    monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", unicode_repair_support.fake_repair_client)


def _manifest(*texts):
    elements = [build_element(chr(97 + i), "paragraph", text=text, reading_order=i + 1)
                for i, text in enumerate(texts)]
    observations, obligations = inspect_document_needs(elements)
    manifest = build_manifest(elements, obligations)
    manifest.observations = observations
    manifest.summary.observation_count = len(observations)
    return manifest


def _rediscover(manifest, elements):
    observations, obligations = inspect_document_needs(elements)
    _append_processing_needs(manifest, observations, obligations)


@pytest.fixture
def provider(respx_mock):
    respx_mock.get("http://toolbox-render.test/v1/operations/authority").respond(
        200, json={"authority_id": "store-normalize"}
    )
    probe = Probe()
    respx_mock.post(ENDPOINT).mock(side_effect=probe.answer)
    return probe


def _normalize(manifest, goal):
    token = set_request_locale("en_US")
    try:
        return _handle_norm_fix_method(manifest, goal.id, config=core_config(), ports=RunPorts.none())
    finally:
        reset_request_locale(token)


def test_real_reclassification_keeps_identity_and_synchronizes_the_paired_observation(monkeypatch, provider):
    monkeypatch.setattr(steps, "DOCUMENT_STEPS", ())
    manifest = _manifest("ﬁ", "formula region", "ﬁ")
    [goal] = manifest.obligations
    original_id = goal.id
    _retype_element(manifest, manifest.elements[1], "formula")
    steps.reconcile_document_steps(manifest, replan=True)
    observation = next(item for item in manifest.observations if item.kind == "normalize-text-detected")
    assert goal.id == original_id
    assert goal.target_ids == observation.target_ids == ["a", "c"]
    assert observation.evidence["elements"] == 2
    validate_obligation_graph(manifest)
    ProcessingManifest.model_validate_json(manifest.model_dump_json())
    _, plan = PlannerAgent().plan(manifest, selected_roots=[goal.id])
    registry = MethodRegistry()
    registry.register("norm-fix", partial(_handle_norm_fix_method, config=core_config(), ports=RunPorts.none()))
    _, report = ExecutorAgent(registry).execute(plan, manifest)
    assert report.status == "completed"
    assert [target["id"] for target in json.loads(provider.requests[0][1])["targets"]] == ["a", "c"]


def test_reordered_page_targets_do_not_create_another_cohort():
    manifest = _manifest("first", "second", "third")
    initial_id = manifest.obligations[0].id
    _rediscover(manifest, list(reversed(manifest.elements)))
    assert [item.id for item in manifest.obligations] == [initial_id]


def test_partially_overlapping_open_discovery_only_adds_uncovered_targets():
    manifest = _manifest("first", "second")
    fresh = build_element("c", "paragraph", text="third", reading_order=3)
    manifest.elements.append(fresh)
    _rediscover(manifest, [manifest.elements[1], fresh])
    assert [item.target_ids for item in manifest.obligations] == [["a", "b"], ["c"]]


def test_satisfied_non_fixed_point_output_is_not_normalized_by_overlapping_discovery(provider):
    manifest = _manifest("clean", "a-\nb-\nc")
    first = manifest.obligations[0]
    provider.outputs = {"b": "ab-\nc"}
    assert _normalize(manifest, first).success
    first.status = "satisfied"
    manifest = ProcessingManifest.model_validate_json(manifest.model_dump_json())
    fresh = build_element("c", "paragraph", text="ﬁ", reading_order=3)
    manifest.elements.append(fresh)
    _rediscover(manifest, [manifest.elements[1], fresh])
    [new] = [item for item in manifest.obligations if item.status != "satisfied"]
    provider.outputs = {"b": "abc", "c": "fi"}
    assert _normalize(manifest, new).success
    assert new.target_ids == ["c"]
    assert manifest.elements[1].text == "ab-\nc"


def test_changed_text_after_a_clean_assessment_gets_a_fresh_identity(provider):
    manifest = _manifest("clean")
    first = manifest.obligations[0]
    assert _normalize(manifest, first).success
    first.status = "satisfied"
    manifest.elements[0].text = "ﬁ"
    _rediscover(manifest, manifest.elements)
    assert len(manifest.obligations) == 2
    second = manifest.obligations[1]
    assert second.id != first.id and second.target_ids == ["a"]
    assert first.status == "satisfied"


@pytest.mark.parametrize("status", ["satisfied", "failed"])
@pytest.mark.parametrize("all_targets", [False, True])
def test_real_structural_removal_keeps_only_valid_closed_history(monkeypatch, status, all_targets):
    monkeypatch.setattr(steps, "DOCUMENT_STEPS", ())
    manifest = _manifest("first", "second")
    goal = manifest.obligations[0]
    goal.status = status
    removed = [item.id for item in manifest.elements] if all_targets else ["b"]
    replace_elements(manifest, {target: [] for target in removed})
    remap_references(manifest, {target: [] for target in removed})
    steps.reconcile_document_steps(manifest, replan=True)
    if all_targets:
        assert manifest.obligations == manifest.observations == []
    else:
        assert goal.status == status and goal.target_ids == ["a"]
        assert manifest.observations[0].target_ids == ["a"]
    validate_obligation_graph(manifest)
    ProcessingManifest.model_validate_json(manifest.model_dump_json())


def test_every_retyped_target_removes_the_cohort_its_observation_and_dependencies(monkeypatch):
    monkeypatch.setattr(steps, "DOCUMENT_STEPS", ())
    manifest = _manifest("first", "second")
    cohort_id = manifest.obligations[0].id
    for element in manifest.elements:
        _retype_element(manifest, element, "formula")
    dependent = next(item for item in manifest.obligations if item.kind == "verbalize-formula")
    dependent.dependencies.append(cohort_id)
    steps.reconcile_document_steps(manifest, replan=True)
    assert all(item.kind != "normalize-text" for item in manifest.obligations)
    assert all(item.kind != "normalize-text-detected" for item in manifest.observations)
    assert dependent.dependencies == []
    validate_obligation_graph(manifest)
    ProcessingManifest.model_validate_json(manifest.model_dump_json())


@pytest.mark.parametrize("changes", [{}, {"b": "fi"}, {"a": "fi", "b": "fi"}])
def test_assessment_message_separates_all_clean_mixed_and_changed_counts(provider, changes):
    manifest = _manifest("ﬁ", "ﬁ")
    provider.outputs = changes
    result = _normalize(manifest, manifest.obligations[0])
    assert result.success
    assert result.message == f"Normalization assessed 2 elements; {len(changes)} changed"
    assert sum(bool(item.metadata.get("norm_fixed")) for item in manifest.elements) == len(changes)


def test_invalid_target_refuses_the_whole_real_cohort_before_any_rpc(provider):
    manifest = _manifest("ﬁ", "x" * 1_048_576)
    original = [item.model_dump() for item in manifest.elements]
    result = _normalize(manifest, manifest.obligations[0])
    assert not result.success and not provider.requests
    assert [item.model_dump() for item in manifest.elements] == original
    evidence = manifest.observations[0].evidence
    assert len(evidence["attempted_text_revisions"]) == 2
    assert "assessed_text_revisions" not in evidence


def test_failed_input_is_not_rediscovered_until_the_text_version_changes(provider):
    manifest = _manifest("x" * 1_048_576)
    original = manifest.obligations[0]
    assert not _normalize(manifest, original).success
    original.status = "failed"
    _rediscover(manifest, manifest.elements)
    assert len(manifest.obligations) == 1
    manifest.elements[0].text = "valid new text"
    _rediscover(manifest, manifest.elements)
    assert len(manifest.obligations) == 2
    assert original.status == "failed"
    assert _normalize(manifest, manifest.obligations[1]).success


@pytest.mark.parametrize("status", ["satisfied", "failed"])
def test_legacy_closed_coverage_without_revision_evidence_survives_serialization(status):
    manifest = _manifest("ab-\nc")
    manifest.obligations[0].status = status
    manifest = ProcessingManifest.model_validate_json(manifest.model_dump_json())
    _rediscover(manifest, manifest.elements)
    assert len(manifest.obligations) == 1
    assert manifest.obligations[0].status == status


@pytest.mark.parametrize("operation", ["unicode", "tailjoin"])
def test_text_operation_orders_preserve_content_in_qualified_examples(
    provider, operation, structure_repair
):
    results = []
    for normalization_first in (True, False):
        handler_kwargs = {}
        if operation == "unicode":
            manifest = _manifest("Bras\u0131\u0301lia ﬁ")
            other = build_obligation("repair-legacy-unicode", ["a"], ["unicode-repair"])
            handler = _handle_unicode_repair_method
            handler_kwargs = {"config": core_config()}
            expected = ["Bras\u00edlia fi"]
        else:
            manifest = _manifest("Long body. " * 30, "Chapter ﬁ", "42")
            other = build_obligation("join-tail-blocks", ["b", "c"], ["tailjoin"])
            handler = _handle_tailjoin_method
            handler_kwargs = {"config": core_config()}
            expected = ["Long body. " * 30, "Chapter fi 42"]
        other.id = "other"
        manifest.obligations.append(other)
        manifest.summary.obligation_count = len(manifest.obligations)
        goal = manifest.obligations[0]

        def normalize_current():
            # Test-only remote oracle; production Core never imports this algorithm.
            provider.outputs = {item.id: norm_fix(item.text) for item in manifest.elements}
            assert _normalize(manifest, goal).success
            goal.status = "satisfied"

        if normalization_first:
            normalize_current()
        assert handler(manifest, other.id, **handler_kwargs).success
        if not normalization_first:
            normalize_current()
        results.append([item.text for item in manifest.elements])
        validate_obligation_graph(manifest)
        ProcessingManifest.model_validate_json(manifest.model_dump_json())
    assert results == [expected, expected]
