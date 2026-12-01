"""Corrected output guarantees do not redefine SDK eligibility or safe retries."""

import json
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import client as client_module
from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITIES
from acessilia_sdk.toolbox.catalog import (
    Requirement,
    missing_requirements,
    snapshot_from_payloads,
)
from acessilia_sdk.toolbox.clients import ToolboxDatasetClient

SNAPSHOT = Path(__file__).parent / "fixtures" / "toolbox-contract.json"
CORRECTED = {
    "audio.synthesize", "dataset.get_item", "dataset.list_splits",
    "dataset.list_items", "dataset.get_artifact",
}


def test_corrected_flags_do_not_change_current_catalogue_eligibility():
    payload = json.loads(SNAPSHOT.read_text())
    entries = {entry["id"]: entry for entry in payload["capabilities"]}
    assert all(entries[name]["execution"]["deterministic"] is False for name in CORRECTED)
    assert entries["dataset.get_item"]["execution"]["cacheable"] is False
    previous = deepcopy(payload)
    for entry in previous["capabilities"]:
        if entry["id"] in CORRECTED:
            entry["execution"]["deterministic"] = True
        if entry["id"] == "dataset.get_item":
            entry["execution"]["cacheable"] = True
    before = snapshot_from_payloads(previous["capabilities"], previous["providers"], fetched_at=1)
    after = snapshot_from_payloads(payload["capabilities"], payload["providers"], fetched_at=2)
    assert after == before
    requirements = [Requirement("dataset.get_item", "dataset-github")]
    assert missing_requirements(before, requirements) == []
    assert missing_requirements(after, requirements) == []


@pytest.mark.asyncio
async def test_non_deterministic_item_queries_keep_their_idempotent_retry_policy(monkeypatch):
    payload = json.loads(SNAPSHOT.read_text())
    execution = next(entry["execution"] for entry in payload["capabilities"]
                     if entry["id"] == "dataset.get_item" and entry["version"] == 1)
    assert execution["deterministic"] is False and execution["cacheable"] is False
    assert execution["idempotent"] is TOOLBOX_CAPABILITIES["dataset.get_item"].idempotent is True
    delays = []

    async def no_wait(delay):
        delays.append(delay)

    monkeypatch.setattr(client_module, "_sleep", no_wait)
    client = ToolboxDatasetClient(base_url="http://toolbox.test", retries=1)
    try:
        with respx.mock() as router:
            route = router.get("http://toolbox.test/v1/datasets/demo/splits/test/items/page").mock(
                side_effect=[httpx.ReadTimeout("slow"), httpx.Response(200, json={"id": "page"})],
            )
            assert await client.get_item("demo", "test", "page") == {"id": "page"}
        assert route.call_count == 2 and len(delays) == 1
    finally:
        await client.close()
