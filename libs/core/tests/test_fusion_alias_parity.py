"""Parity of the deprecated ``extract_dual_fused`` alias with the local fusion (#1136).

The alias maps the published ``document.fusion.candidate@1`` answer onto the
payload ``fuse_extraction_payloads`` returns. The candidate here is the
Toolbox's authoritative ``expected_candidate`` for each dual fixture (the
#992 repetition cases included), served by a fake client: no Toolbox is
called. The alias must reproduce the local payload's document, stats and
evidence.
"""

from __future__ import annotations

import warnings

import pytest
from fusion_candidate_support import load_positive, result_for, request_for

from acessilia_sdk.operations.fusion import extract_dual_fused
from docstruct.fusion.payload import fuse_extraction_payloads

DUAL_CASES = [item for item in load_positive() if item["mode"] == "dual"]
REPETITION_CUTS = {
    "dual-repetition-primary-only": 24,
    "dual-repetition-secondary-only": 9,
}


class _Structure:
    def __init__(self, provider: str, structure: dict) -> None:
        self.provider = provider
        self._payload = {"status": "succeeded", "document": structure}

    async def extract_structure(self, *args, **kwargs) -> dict:
        return self._payload


class _Candidate:
    provider = None

    def __init__(self, item: dict) -> None:
        self._item = item
        self.requests: list[dict] = []

    async def candidate(self, request: dict, *, use_remote_cache: bool = True) -> dict:
        self.requests.append(request)
        return {
            "status": "succeeded",
            "document": result_for(self._item, request=request_for(self._item)),
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("item", DUAL_CASES, ids=lambda item: item["name"])
async def test_the_alias_reproduces_the_local_fused_payload(item) -> None:
    primary = _Structure(item["primary"]["provider"], item["primary"]["structure"])
    secondary = _Structure(item["secondary"]["provider"], item["secondary"]["structure"])
    candidate = _Candidate(item)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        result = await extract_dual_fused(
            primary, secondary, "doc.pdf", candidate=candidate
        )
    local = fuse_extraction_payloads(
        primary._payload,
        secondary._payload,
        primary_provider=primary.provider,
        secondary_provider=secondary.provider,
    )
    assert result.fused is True
    assert result.payload == local
    (request,) = candidate.requests
    assert request["primary"]["structure"]["elements"] == item["primary"]["structure"]["elements"]
    if item["name"] in REPETITION_CUTS:
        assert (
            result.payload["fusion_stats"]["repetition_tokens_cut"]
            == REPETITION_CUTS[item["name"]]
        )
