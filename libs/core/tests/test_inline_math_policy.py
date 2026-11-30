"""The inline-math selector reads the policy recorded in the manifest (#873)."""

from __future__ import annotations

from pddl_support import build_element, build_manifest

from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.pipeline.enrichment.inline_math import inline_math_pending


def _boxed(element):
    element.provenance = [
        Provenance(
            page_number=1,
            bbox=BoundingBox(left=0.0, top=0.0, right=10.0, bottom=10.0),
        )
    ]
    return element


def _manifest(policy: str | None):
    elements = [
        _boxed(build_element("plain", "paragraph", text="plain prose")),
        build_element("evidence", "paragraph", text="a sentence with $x$"),
        _boxed(build_element("boxed-evidence", "paragraph", text="a sentence with $y$")),
    ]
    manifest = build_manifest(elements, [])
    if policy is not None:
        manifest.extractor.configuration["inline_math_detection_policy"] = policy
    return manifest


def test_the_detection_off_targets_only_the_blocks_that_carry_evidence() -> None:
    """With the typographic detection off, a plain prose block is not a
    candidate; prose that already carries ``$…$`` still is, because the
    handler weighs that evidence for the formula conversions."""
    assert inline_math_pending(_manifest("off")) == ["evidence", "boxed-evidence"]


def test_the_detection_on_keeps_the_typographic_candidates() -> None:
    assert inline_math_pending(_manifest("fonts")) == [
        "plain",
        "evidence",
        "boxed-evidence",
    ]


def test_a_manifest_without_the_policy_keeps_the_old_selection() -> None:
    """A manifest from before #873 has no policy; the selector defaults to
    ``fonts``, the behaviour it had before the field existed."""
    assert inline_math_pending(_manifest(None)) == [
        "plain",
        "evidence",
        "boxed-evidence",
    ]


def test_the_detection_off_keeps_a_stale_table() -> None:
    """A stale table is re-marked even with the typographic detection off."""
    table = _boxed(
        build_element(
            "table",
            "table",
            metadata={"table_ast": {"body": [{"cells": [{"text": "a"}]}]}},
        )
    )
    table.metadata["inline_math_stale"] = True
    manifest = build_manifest([table], [])
    manifest.extractor.configuration["inline_math_detection_policy"] = "off"

    assert inline_math_pending(manifest) == ["table"]
