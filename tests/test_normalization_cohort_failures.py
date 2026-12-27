"""Permanent page-assessment failures preserve targets and report degradation."""

from __future__ import annotations

import httpx
import pytest

from acessilia_core.manifest.contracts import ManifestOrigin, read_planning_manifest
from acessilia_core.manifest.models import validate_obligation_graph
from acessilia_core.pipeline.obligations import _blocks_delivery
from tests.differential import build_cases
from tests.differential.fake_toolbox import FakeToolbox
from tests.differential.runner import run_case
from tests.test_differential_resume import _case, job_checkpoints as checkpoint_fixture

job_checkpoints = checkpoint_fixture


@pytest.mark.parametrize("failure", ["oversized", "second-failure", "second-observation", "unavailable-clean"])
def test_permanent_cohort_failure_has_no_accepted_prefix_and_delivers_a_warning(
    tmp_path, monkeypatch, job_checkpoints, failure
):
    count = 257 if failure.startswith("second-") else 2
    texts = [f"Line {i}. ﬁ {build_cases.PROSE}" for i in range(count)]
    if failure == "oversized":
        texts[1] = "x" * 1_048_576
    elif failure == "unavailable-clean":
        texts = [f"Clean line {i}. {build_cases.PROSE}" for i in range(count)]
    spec = {"description": "Permanent normalization failure.", "elements": [
        build_cases.element(f"p{i}", "paragraph", text, 60, 200, i + 1)
        for i, text in enumerate(texts)
    ]}
    if failure == "unavailable-clean":
        spec["failures"] = {"capabilities": ["document.text.normalize"]}
    original = FakeToolbox._normalization

    def response(fake, form, files):
        second = fake._requests["document.text.normalize"] == 2
        if second and failure == "second-failure":
            return httpx.Response(422, json={"error": {"code": "invalid_input", "message": "Permanent second-batch refusal"}})
        result = original(fake, form, files)
        if second and failure == "second-observation":
            payload = result.json()
            payload["document"]["results"][0]["input_fingerprint"] = "sha256:" + "0" * 64
            return httpx.Response(200, json=payload)
        return result

    monkeypatch.setattr(FakeToolbox, "_normalization", response)
    case = _case(tmp_path, failure, spec)
    result = run_case(case, checkpoints=job_checkpoints())
    assert result["unhandled"] == []
    assert result["cacheable"] is False
    snapshot = job_checkpoints().load("execution")
    manifest = read_planning_manifest(snapshot["manifest"], origin=ManifestOrigin.CORE_CHECKPOINT)
    assert [item.text for item in manifest.elements] == texts
    assert all(not item.metadata.get("norm_fixed") for item in manifest.elements)
    [goal] = [item for item in manifest.obligations if item.kind == "normalize-text"]
    assert goal.status == "failed" and not _blocks_delivery(goal, manifest)
    assert "norm-fix" in {attempt.method for attempt in goal.attempts}
    warnings = result["canonical"]["metadata"]["pddl_unsatisfied_obligations"]
    assert any(item["id"] == goal.id and item["status"] == "failed" for item in warnings)
    calls = result["calls"].get("document.text.normalize", 0)
    if failure == "oversized":
        assert calls == 0
    elif failure.startswith("second-"):
        assert calls == 2
    else:
        assert calls > 0
    validate_obligation_graph(manifest)
    type(manifest).model_validate_json(manifest.model_dump_json())
