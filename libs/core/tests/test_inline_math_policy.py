"""The inline-math selector reads the policy recorded in the manifest (#873)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from core_config_support import core_config
from pddl_support import build_element, build_manifest

from acessilia_core.logger import logger
from acessilia_core.manifest.inline_math_policy import record_inline_math_policy
from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.pipeline.enrichment.inline_math import (
    inline_math_calls_capability,
    inline_math_detection_status,
    inline_math_pending,
    inline_math_policy,
    inline_math_renewed,
    table_enrichment_calls_capability,
)
from acessilia_core.pipeline.replanning import replan_needed


def _boxed(element):
    element.provenance = [
        Provenance(
            page_number=1,
            bbox=BoundingBox(left=0.0, top=0.0, right=10.0, bottom=10.0),
        )
    ]
    return element


def _table(element_id: str = "table", *, stale: bool = False):
    table = _boxed(
        build_element(
            element_id,
            "table",
            metadata={"table_ast": {"body": [{"cells": [{"text": "a"}]}]}},
        )
    )
    if stale:
        table.metadata["inline_math_stale"] = True
    return table


def _manifest(policy: str | None):
    plain = _boxed(build_element("plain", "paragraph", text="plain prose"))
    evidence = build_element("evidence", "paragraph", text="a sentence with $x$")
    boxed_evidence = _boxed(
        build_element("boxed-evidence", "paragraph", text="a sentence with $y$")
    )
    manifest = build_manifest([plain, evidence, boxed_evidence, _table()], [])
    if policy is not None:
        manifest.extractor.configuration["inline_math_detection_policy"] = policy
    return manifest


def test_the_detection_off_has_no_targets() -> None:
    """With the typographic detection off the step cannot mark anything, and
    the payload projection owns the conversion invalidation (ADR-0036)."""
    manifest = _manifest("off")
    prose = build_element("stale-prose", "paragraph", text="plain prose")
    _boxed(prose).metadata["inline_math_stale"] = True
    manifest.elements.append(prose)
    manifest.elements.append(_table("stale-table", stale=True))

    assert inline_math_pending(manifest) == []
    assert inline_math_renewed(manifest) == set()


def test_the_detection_on_keeps_the_typographic_candidates() -> None:
    """Prose with boxes is a candidate; evidence without boxes is not: the
    handler cannot mark it, and the projection reads it at delivery."""
    assert inline_math_pending(_manifest("fonts")) == ["plain", "boxed-evidence"]


def test_a_manifest_without_the_policy_keeps_the_fonts_selection() -> None:
    """A manifest from before #873 has no policy; the selector defaults to
    ``fonts``, the behaviour it had before the field existed."""
    assert inline_math_pending(_manifest(None)) == ["plain", "boxed-evidence"]


def test_the_detection_on_renews_stale_prose_and_tables() -> None:
    manifest = _manifest("fonts")
    prose = build_element("stale-prose", "paragraph", text="plain prose")
    _boxed(prose).metadata["inline_math_stale"] = True
    manifest.elements.extend([prose, _table("stale-table", stale=True)])

    assert inline_math_renewed(manifest) == {"stale-prose", "stale-table"}
    assert inline_math_pending(manifest)[-2:] == ["stale-prose", "stale-table"]


def test_an_invalid_recorded_policy_warns_and_falls_back_to_fonts() -> None:
    manifest = _manifest(None)
    manifest.extractor.configuration["inline_math_detection_policy"] = "font"
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        assert inline_math_policy(manifest) == "fonts"
        assert inline_math_pending(manifest) == ["plain", "boxed-evidence"]
    finally:
        logger.remove(sink)

    assert any("invalid inline_math_detection_policy" in message for message in messages)


def test_the_job_configuration_is_authoritative_for_execution_paths() -> None:
    """A recovered, divergent (or invalid) recorded value cannot enable or
    disable spans behind the job's back (R19)."""
    for job in ("off", "fonts"):
        document = core_config(document={"inline_math_detection": job}).document
        for recorded in (None, "fonts", "off", "invalid"):
            manifest = _manifest(recorded)
            expected = job == "fonts"
            assert inline_math_detection_status(manifest, document) == (
                "fonts" if expected else "off"
            )
            assert inline_math_calls_capability(manifest, document) is expected
            assert table_enrichment_calls_capability(manifest, document) is expected


def test_recording_the_job_policy_replaces_a_divergent_value() -> None:
    manifest = _manifest("off")
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        assert record_inline_math_policy(manifest, "fonts") == "fonts"
    finally:
        logger.remove(sink)

    assert manifest.extractor.configuration["inline_math_detection_policy"] == "fonts"
    assert any("differs from the job policy" in message for message in messages)


def test_recording_rejects_an_invalid_job_policy() -> None:
    with pytest.raises(ValueError, match="inline_math_detection must be one of"):
        record_inline_math_policy(_manifest(None), "font")


@pytest.mark.parametrize("status", ["candidate", "failed", "satisfied"])
def test_a_legacy_obligation_is_preserved_but_not_extended_under_off(status) -> None:
    """An admitted plan keeps its history; a new element under `off` gets no
    new typographic obligation and the old targets are not reopened, whatever
    the legacy obligation's state."""
    from pddl_support import build_obligation

    from acessilia_core.pipeline.document_obligations import reconcile_document_steps

    manifest = _manifest("off")
    legacy = build_obligation(
        "mark-inline-math", ["plain"], ["inline-math-marker", "human-review"]
    )
    legacy.id = "obligation-mark-inline-math"
    legacy.status = status
    manifest.obligations.append(legacy)
    added = _boxed(build_element("added", "paragraph", text="new prose"))

    manifest.elements.append(added)
    reconcile_document_steps(manifest, replan=True)

    assert legacy.target_ids == ["plain"]
    assert [
        item.id for item in manifest.obligations if item.kind == "mark-inline-math"
    ] == [legacy.id]


def test_the_discovery_check_records_the_policy_before_reconciling() -> None:
    """The policy is recorded before `_document_work_found` reconciles, so a
    legacy manifest under `off` does not create a typographic obligation and
    a replan is not needed."""
    manifest = build_manifest(
        [_boxed(build_element("plain", "paragraph", text="plain prose"))], []
    )
    config = core_config(document={"inline_math_detection": "off"})

    # Without recording the policy, the remaining boxed prose would reconcile
    # into a `mark-inline-math` obligation and ask for a replan.
    assert replan_needed(
        False, SimpleNamespace(replan_required=False), manifest, config
    ) is False
    assert inline_math_policy(manifest) == "off"
