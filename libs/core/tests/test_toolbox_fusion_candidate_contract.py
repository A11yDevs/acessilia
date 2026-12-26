"""Core's preparatory consumer of the Toolbox ``fusion-candidate@1`` contract.

The positive cases are the published PR #266 fixtures; the differential test
also runs the current Core local producer on the same sources and asserts it
still agrees with the published candidate. The negative cases mutate a result
and must be refused, not silently replaced by a local fusion run.
"""

from __future__ import annotations

import copy
import json

import pytest
from fusion_candidate_support import (
    case as fixture_case,
    exchange_for,
    independent_exchange_for,
    load_negative,
    load_positive,
    result_for,
)

from acessilia_core.manifest import toolbox_fusion_candidate as fc
from docstruct.fusion.payload import fuse_extraction_payloads

CASES = load_positive()
DUAL_CASE = fixture_case("dual-two-page-auto-pick")
DUAL_CASES = [item for item in CASES if item["mode"] == "dual"]


def _altered_dual_result() -> tuple[dict, dict, dict]:
    request, encoded = exchange_for(DUAL_CASE)
    return request, encoded, json.loads(encoded)


@pytest.mark.parametrize("item", CASES, ids=lambda item: item["name"])
def test_positive_results_parse_and_verify(item):
    request, encoded = exchange_for(item)
    parsed = fc.parse_fusion_candidate(encoded)
    verified = fc.verify_fusion_candidate(
        encoded,
        request=request,
        trusted_result_digest=fc.fingerprint_bytes(encoded),
    )
    assert parsed.mode == item["mode"]
    assert parsed.candidate.status == fc.STATUS_BY_MODE[item["mode"]]
    assert parsed.candidate.document == item["expected_candidate"]["document"]
    assert parsed.candidate.fusion_stats == item["expected_candidate"]["fusion_stats"]
    assert (
        parsed.candidate.fusion_evidence
        == item["expected_candidate"]["fusion_evidence"]
    )
    assert verified.binding.candidate_digest == fc.digest(item["expected_candidate"])
    assert verified.sources.primary.provider == item["primary"]["provider"]


@pytest.mark.parametrize("item", DUAL_CASES, ids=lambda item: item["name"])
def test_current_local_producer_matches_the_published_candidate(item):
    """Differential: the displaced local producer still agrees with PR #266."""
    fused = fuse_extraction_payloads(
        {"document": {"elements": item["primary"]["structure"]["elements"]}},
        {"document": {"elements": item["secondary"]["structure"]["elements"]}},
        primary_provider=item["primary"]["provider"],
        secondary_provider=item["secondary"]["provider"],
    )
    expected = item["expected_candidate"]
    assert fused["document"] == expected["document"]
    assert fused["fusion_stats"] == expected["fusion_stats"]
    assert fused["fusion_evidence"] == expected["fusion_evidence"]


@pytest.mark.parametrize("item", load_negative(), ids=lambda item: item["name"])
def test_negative_result_substitutions_are_refused(item):
    request, original, changed = _altered_dual_result()
    target = changed
    for part in item["path"][:-1]:
        target = target[part]
    target[item["path"][-1]] = item["value"]
    altered = fc.canonical_json(changed).encode("utf-8")
    with pytest.raises(fc.FusionCandidateBindingError):
        fc.verify_fusion_candidate(
            altered,
            request=request,
            trusted_result_digest=fc.fingerprint_bytes(original),
        )
    # A digest recomputed from the altered bytes must not launder the result:
    # the inner source/candidate digests still catch an inconsistent tamper.
    with pytest.raises(fc.FusionCandidateBindingError):
        fc.verify_fusion_candidate(
            altered,
            request=request,
            trusted_result_digest=fc.fingerprint_bytes(altered),
        )


def test_parse_refuses_a_tampered_candidate_without_recomputing_inner_digests():
    _, _, changed = _altered_dual_result()
    changed["candidate"]["document"]["elements"][0]["text"] = "Tampered"
    altered = fc.canonical_json(changed).encode("utf-8")
    with pytest.raises(fc.FusionCandidateBindingError):
        fc.parse_fusion_candidate(altered)


def test_trusted_digest_mismatch_is_a_binding_error():
    request, encoded = exchange_for(DUAL_CASE)
    with pytest.raises(fc.FusionCandidateBindingError):
        fc.verify_fusion_candidate(
            encoded,
            request=request,
            trusted_result_digest=fc.fingerprint_bytes(b"not the result"),
        )


def test_unsupported_strategy_is_refused():
    request, encoded = exchange_for(DUAL_CASE)
    request["context"]["strategy"] = "drbench_v15"
    with pytest.raises(fc.FusionCandidateStrategyUnsupportedError):
        fc.verify_fusion_candidate(encoded, request=request)


def test_mono_request_must_not_carry_a_secondary_source():
    item = fixture_case("mono-single-source")
    request = copy.deepcopy(
        {
            "contract": fc.CONTRACT,
            "context": {
                "document_id": "fixture-document",
                "revision": "r1",
                "mode": "mono",
                "strategy": "default",
                "input_digest": "",
            },
            "primary": copy.deepcopy(item["primary"]),
            "secondary": copy.deepcopy(DUAL_CASE["secondary"]),
        }
    )
    request["context"]["input_digest"] = fc.digest(
        {"primary": request["primary"], "secondary": request["secondary"]}
    )
    encoded = fc.canonical_json(result_for(item, request=request)).encode("utf-8")
    with pytest.raises(fc.FusionCandidateError):
        fc.verify_fusion_candidate(encoded, request=request)


def test_dual_request_requires_a_secondary_source():
    request = copy.deepcopy(
        {
            "contract": fc.CONTRACT,
            "context": {
                "document_id": "fixture-document",
                "revision": "r1",
                "mode": "dual",
                "strategy": "default",
                "input_digest": "",
            },
            "primary": copy.deepcopy(DUAL_CASE["primary"]),
            "secondary": None,
        }
    )
    request["context"]["input_digest"] = fc.digest(
        {"primary": request["primary"], "secondary": None}
    )
    _, encoded = exchange_for(DUAL_CASE)
    with pytest.raises(fc.FusionCandidateSourceMissingError):
        fc.verify_fusion_candidate(encoded, request=request)


def test_same_provider_on_both_sides_is_incompatible():
    request, encoded = exchange_for(DUAL_CASE)
    request["secondary"]["provider"] = request["primary"]["provider"]
    request["context"]["input_digest"] = fc.digest(
        {"primary": request["primary"], "secondary": request["secondary"]}
    )
    with pytest.raises(fc.FusionCandidateSourceIncompatibleError):
        fc.verify_fusion_candidate(encoded, request=request)


def test_corrupt_source_structure_is_refused():
    request, encoded = exchange_for(DUAL_CASE)
    del request["primary"]["structure"]["elements"][0]["raw_label"]
    with pytest.raises(fc.FusionCandidateSourceCorruptError):
        fc.verify_fusion_candidate(encoded, request=request)


@pytest.mark.parametrize("docstruct", ["0.6.3", "0.6.4", "0.6.5", "0.6.6", "0.6.7", "0.6.8"])
@pytest.mark.parametrize("item", CASES, ids=lambda item: item["name"])
def test_supported_docstruct_versions_are_accepted_and_recorded(item, docstruct):
    request, encoded = exchange_for(item, docstruct=docstruct)
    verified = fc.verify_fusion_candidate(encoded, request=request)
    assert verified.binding.versions == {"composition": fc.REVISION, "docstruct": docstruct}
    assert fc.fusion_candidate_evidence(verified)["binding"]["versions"]["docstruct"] == docstruct


@pytest.mark.parametrize("docstruct", ["0.5.0", "0.6.2", "0.6.8", "0.6", "", None, []])
def test_other_docstruct_versions_are_refused(docstruct):
    request, encoded = exchange_for(DUAL_CASE, docstruct=docstruct)
    with pytest.raises(fc.FusionCandidateError, match="Unsupported Docstruct runtime version"):
        fc.verify_fusion_candidate(encoded, request=request)


def test_duplicate_json_keys_are_refused():
    request, encoded = exchange_for(DUAL_CASE)
    text = encoded.decode("utf-8")
    duplicated = '{"contract":"duplicate",' + text[1:]
    with pytest.raises(fc.FusionCandidateError):
        fc.parse_fusion_candidate(duplicated)
    with pytest.raises(fc.FusionCandidateError):
        fc.verify_fusion_candidate(duplicated, request=request)


def test_non_finite_numbers_and_excessive_depth_are_refused():
    _, _, changed = _altered_dual_result()
    changed["candidate"]["fusion_stats"] = {"nan": float("nan")}
    with pytest.raises(fc.FusionCandidateError):
        fc.parse_fusion_candidate(json.dumps(changed))
    deep = {"contract": fc.CONTRACT, "payload": []}
    cursor = deep["payload"]
    for _ in range(fc.MAX_DEPTH + 2):
        child: list = []
        cursor.append(child)
        cursor = child
    with pytest.raises(fc.FusionCandidateError):
        fc.parse_fusion_candidate(json.dumps(deep))


def test_element_limit_is_refused(monkeypatch):
    request, encoded = exchange_for(DUAL_CASE)
    monkeypatch.setattr(fc, "MAX_ELEMENTS", 1)
    with pytest.raises(fc.FusionCandidateSourceCorruptError):
        fc.verify_fusion_candidate(encoded, request=request)


def test_fused_pages_are_checked_against_the_request_sources():
    request, _, changed = _altered_dual_result()
    element = changed["candidate"]["document"]["elements"][0]
    element["page_number"] = 99
    element["page"] = 98
    changed["binding"]["candidate_digest"] = fc.digest(changed["candidate"])
    altered = fc.canonical_json(changed).encode("utf-8")
    with pytest.raises(fc.FusionCandidateSourceCorruptError):
        fc.verify_fusion_candidate(altered, request=request)


def test_parser_does_not_adopt_and_leaves_its_input_unchanged():
    request, encoded = exchange_for(DUAL_CASE)
    original = json.loads(encoded)
    before = copy.deepcopy(original)
    parsed = fc.parse_fusion_candidate(original)
    assert original == before
    assert parsed.candidate.document == before["candidate"]["document"]
    for forbidden in ("apply_page_routes", "route_pages", "adopt_elements"):
        assert not hasattr(fc, forbidden)


def test_evidence_omits_the_candidate_document_text():
    request, encoded = exchange_for(DUAL_CASE)
    parsed = fc.verify_fusion_candidate(encoded, request=request)
    evidence = fc.fusion_candidate_evidence(parsed)
    assert "elements" not in evidence["document"]
    assert "Hello world from mineru" not in json.dumps(evidence)
    assert evidence["status"] == "fused"
    assert evidence["binding"]["candidate_digest"] == fc.digest(
        DUAL_CASE["expected_candidate"]
    )


def test_core_payload_shape_is_distinct_from_the_contract_status():
    request, encoded = exchange_for(DUAL_CASE)
    parsed = fc.verify_fusion_candidate(encoded, request=request)
    payload = fc.fusion_candidate_payload(parsed)
    assert payload["status"] == "succeeded"
    assert payload["provider"] == "docling+mineru"
    assert payload["document"] == DUAL_CASE["expected_candidate"]["document"]
    assert fc.fusion_candidate_evidence(parsed)["status"] == "fused"


def _empty_dual_result() -> tuple[dict, bytes]:
    request, _, changed = _altered_dual_result()
    changed["candidate"]["document"] = {"elements": []}
    changed["binding"]["candidate_digest"] = fc.digest(changed["candidate"])
    return request, fc.canonical_json(changed).encode("utf-8")


def test_empty_dual_candidate_is_accepted():
    """RV-01: the published composition and its own verifier accept an empty
    fused document when both sources share pages but carry no elements; Core
    must accept the same result instead of refusing it as corrupt."""
    request, encoded = _empty_dual_result()
    verified = fc.verify_fusion_candidate(
        encoded, request=request, trusted_result_digest=fc.fingerprint_bytes(encoded)
    )
    assert verified.candidate.document == {"elements": []}
    assert fc.parse_fusion_candidate(encoded).candidate.document == {"elements": []}


def test_non_list_fused_container_is_still_refused():
    """The empty-list acceptance must not loosen the container-type check."""
    _, _, changed = _altered_dual_result()
    changed["candidate"]["document"] = {"elements": "not-a-list"}
    changed["binding"]["candidate_digest"] = fc.digest(changed["candidate"])
    altered = fc.canonical_json(changed).encode("utf-8")
    with pytest.raises(fc.FusionCandidateSourceCorruptError):
        fc.parse_fusion_candidate(altered)


def test_independent_envelope_construction_is_verified():
    """RV-02: build the wire envelope with a standalone reimplementation of the
    Toolbox encoding (``toolbox_fingerprint_reference``, copied from
    ``acessilia_toolbox.core.fingerprint`` rather than imported from
    ``toolbox_fusion_candidate``), so a divergence in Core's canonical
    encoding or fingerprint formula would fail this test even though every
    self-referential fixture test still passed.
    """
    request, encoded = independent_exchange_for(DUAL_CASE)
    verified = fc.verify_fusion_candidate(
        encoded, request=request, trusted_result_digest=fc.fingerprint_bytes(encoded)
    )
    assert verified.candidate.document == DUAL_CASE["expected_candidate"]["document"]
    assert verified.candidate.fusion_stats == DUAL_CASE["expected_candidate"]["fusion_stats"]
    assert (
        verified.candidate.fusion_evidence
        == DUAL_CASE["expected_candidate"]["fusion_evidence"]
    )


def test_strict_validation_refuses_a_numeric_string_page_number():
    """RV-03: the contract validates sources with ``strict=True``; a value
    pydantic would otherwise coerce (a string page number) must be refused
    the same way Core's own composition reader would refuse it.
    """
    request, _ = exchange_for(DUAL_CASE)
    request["primary"]["structure"]["pages"][0]["page_number"] = "1"
    request["context"]["input_digest"] = fc.digest(
        {"primary": request["primary"], "secondary": request["secondary"]}
    )
    _, encoded = exchange_for(DUAL_CASE)
    with pytest.raises(fc.FusionCandidateSourceCorruptError):
        fc.verify_fusion_candidate(encoded, request=request)


def test_well_formed_tampered_secondary_digest_is_refused():
    """RV-05: a Core-side case with a well-formed but wrong 64-hex digest,
    exercising the source-digest binding path. The copied
    ``tampered-secondary-digest`` case in ``negative.json`` stays
    byte-identical to the Toolbox original; it has 61 hex characters, so it
    is refused by digest syntax before reaching this check, which this test
    covers separately without touching the copied fixture.
    """
    request, _, changed = _altered_dual_result()
    changed["sources"]["secondary"]["digest"] = (
        "sha256:" + "0" * 63 + "1"
    )
    changed["binding"]["sources_digest"] = fc.digest(changed["sources"])
    altered = fc.canonical_json(changed).encode("utf-8")
    with pytest.raises(
        fc.FusionCandidateBindingError, match="secondary source does not match"
    ):
        fc.verify_fusion_candidate(altered, request=request)


def test_mapping_input_is_bound_by_the_same_limits_as_bytes(monkeypatch):
    """RV-08: parse_fusion_candidate must apply the same byte and depth
    limits whether the result arrives as a Mapping or as encoded bytes.
    """
    deep = {"contract": fc.CONTRACT, "payload": []}
    cursor = deep["payload"]
    for _ in range(fc.MAX_DEPTH + 2):
        child: list = []
        cursor.append(child)
        cursor = child
    with pytest.raises(fc.FusionCandidateError):
        fc.parse_fusion_candidate(deep)
    with pytest.raises(fc.FusionCandidateError):
        fc.parse_fusion_candidate(fc.canonical_json(deep))

    _, encoded = exchange_for(DUAL_CASE)
    value = json.loads(encoded)
    monkeypatch.setattr(fc, "MAX_RESULT_BYTES", 10)
    with pytest.raises(fc.FusionCandidateError):
        fc.parse_fusion_candidate(value)
    with pytest.raises(fc.FusionCandidateError):
        fc.parse_fusion_candidate(encoded)
