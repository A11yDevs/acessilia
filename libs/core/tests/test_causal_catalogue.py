"""The causal pilot's catalogue snapshot, fail-closed (#934 PR 3c-3c-1, #1012)."""

from __future__ import annotations

import pytest
from core_config_support import default_core_config

from acessilia_core.planning.causal_catalogue import (
    NO_VISION_READER,
    CausalCatalogueUnavailable,
    causal_catalogue,
    causal_pilot_requirements,
)
from acessilia_core.planning.causal_formulas import refs_digest
from acessilia_sdk.toolbox import CatalogSnapshot

REMOTE = {"pdf.render@3", "math.recognize@2", "math.convert@2", "math.verbalize@2"}


def pilot_snapshot(config, *, without=(), version=None, unbound=()):
    """A catalogue publishing the pilot's capabilities on the providers ``config`` calls.

    Each capability is published at the version the pilot's own fragments bind,
    unless ``version`` names another one (#1131).
    """
    requirements = causal_pilot_requirements(config)
    capabilities: dict[str, set[int]] = {}
    for capability_id, bound, _provider in requirements:
        if capability_id in without:
            continue
        capabilities.setdefault(capability_id, set()).add(
            (version or {}).get(capability_id, bound)
        )
    bindings: dict[str, set[str]] = {}
    for capability_id, _bound, provider in requirements:
        if capability_id not in unbound:
            bindings.setdefault(provider, set()).add(capability_id)
    return CatalogSnapshot(
        revision="rev-1",
        capabilities={
            capability_id: frozenset(versions)
            for capability_id, versions in capabilities.items()
        },
                           bindings={provider: frozenset(ids) for provider, ids in bindings.items()}, fetched_at=0.0)


def test_every_published_capability_is_offered_at_its_version():
    config = default_core_config()
    catalogue = causal_catalogue(pilot_snapshot(config), config, vision_reader=False)
    assert catalogue.offered == REMOTE
    assert catalogue.withheld == {"vision.formula@1": (NO_VISION_READER,)}
    assert catalogue.revision == "rev-1" and catalogue.sha256 == refs_digest(REMOTE)


def test_the_core_vision_reader_is_offered_only_with_a_reader():
    config = default_core_config()
    catalogue = causal_catalogue(pilot_snapshot(config), config, vision_reader=True)
    assert catalogue.offered == REMOTE | {"vision.formula@1"} and catalogue.withheld == {}


@pytest.mark.parametrize(
    ("kwargs", "ref", "reason"),
    [
        pytest.param({"without": ("math.recognize",)}, "math.recognize@2", "math.recognize:", id="missing"),
        pytest.param({"version": {"pdf.render": 1}}, "pdf.render@3", "v1", id="other-version"),
        pytest.param({"version": {"math.convert": 1}}, "math.convert@2", "v1", id="math-convert-v1-only"),
        pytest.param({"version": {"math.verbalize": 1}}, "math.verbalize@2", "v1", id="math-verbalize-v1-only"),
        pytest.param({"unbound": ("math.convert",)}, "math.convert@2", "provider", id="provider-lacks-it"),
    ],
)
def test_a_capability_the_snapshot_cannot_serve_is_withheld_with_its_reason(kwargs, ref, reason):
    config = default_core_config()
    catalogue = causal_catalogue(pilot_snapshot(config, **kwargs), config, vision_reader=False)
    assert ref not in catalogue.offered
    assert any(reason in why for why in catalogue.withheld[ref])
    assert catalogue.offered == REMOTE - {ref}


def test_without_a_snapshot_the_pilot_does_not_run():
    with pytest.raises(CausalCatalogueUnavailable, match="catalogue snapshot"):
        causal_catalogue(None, default_core_config(), vision_reader=True)


def test_the_metadata_names_what_was_offered_and_withheld():
    config = default_core_config()
    metadata = causal_catalogue(pilot_snapshot(config), config, vision_reader=False).to_metadata()
    assert metadata["offered"] == sorted(REMOTE)
    assert metadata["withheld"] == {"vision.formula@1": [NO_VISION_READER]}
    assert metadata["revision"] == "rev-1" and len(metadata["sha256"]) == 64
