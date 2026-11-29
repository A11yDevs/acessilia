"""The media facts the picture method reads from the manifest (#847)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from acessilia_core.manifest.models import MediaFacts


def test_a_manifest_from_before_the_facts_gets_the_all_false_default() -> None:
    assert MediaFacts.from_configuration({}) == MediaFacts()
    assert MediaFacts.from_configuration(None) == MediaFacts()


@pytest.mark.parametrize("raw", ["not a mapping", [1], 1])
def test_an_unusable_entry_falls_back_to_the_default(raw: object) -> None:
    assert MediaFacts.from_configuration({"media_facts": raw}) == MediaFacts()


def test_the_recorded_facts_round_trip_through_the_configuration() -> None:
    facts = MediaFacts(
        document_artifact=True,
        artifact_nature="scanned_page",
    )

    assert MediaFacts.from_configuration(facts.to_configuration()) == facts


def test_a_field_from_a_future_core_is_ignored_on_resume() -> None:
    configuration = {
        "media_facts": {
            "document_artifact": False,
            "scene_artifact": True,
            "a_fact_from_a_later_version": "x",
        }
    }

    assert MediaFacts.from_configuration(configuration) == MediaFacts(scene_artifact=True)


def test_a_document_artifact_needs_its_nature() -> None:
    with pytest.raises(ValidationError, match="artifact nature"):
        MediaFacts(document_artifact=True)


def test_a_media_artifact_cannot_be_both_a_document_page_and_a_scene() -> None:
    with pytest.raises(ValidationError, match="cannot be both"):
        MediaFacts(
            document_artifact=True,
            scene_artifact=True,
            artifact_nature="scanned_page",
        )
