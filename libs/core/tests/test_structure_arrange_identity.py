"""Work stored before the arrangement moved to the Toolbox stays valid (#804).

``document.structure.arrange@1`` gives the manifest the Core used to compute, so
its default provider does not change what a stored run depends on.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from core_config_support import core_config

from acessilia_core.run_identity import (
    STAGE_FIELDS,
    processing_identity,
    stage_identity,
)

KEY = "toolbox_structure_arrange_provider"

#: ``stage_identity`` of the deterministic test configuration at develop
#: ``f52b7055``, before the capability. Another field that takes part in the
#: identity changes these on purpose; this key alone must not.
BEFORE = {
    "media": "16f3d3b70e50d976",
    "extraction": "9619bbd470fa7a10",
    "enrichment": "835ad377d3cbdd9c",
    "planning": "5620b40dc523879b",
    "execution": "30debfa542026bd4",
}


def _with_provider(provider: str):
    config = core_config()
    providers = {**config.toolbox.providers, KEY: provider}
    return replace(config, toolbox=replace(config.toolbox, providers=providers))


def test_the_default_provider_keeps_the_identities_stored_before():
    assert {stage: stage_identity(core_config(), stage) for stage in STAGE_FIELDS} == BEFORE
    assert KEY not in processing_identity(core_config())["toolbox.providers"]


@pytest.mark.parametrize("stage", sorted(STAGE_FIELDS))
def test_another_provider_changes_every_stage(stage):
    assert stage_identity(_with_provider("another"), stage) != BEFORE[stage]
