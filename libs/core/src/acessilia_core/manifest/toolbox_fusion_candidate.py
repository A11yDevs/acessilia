"""Core-side consumer of the Toolbox ``fusion-candidate@1`` contract (#804 F1b).

This is the **preparatory** half of F1b. It parses, verifies and describes the
result the Toolbox's private ``operations.fusion_candidate`` composition
publishes (Toolbox PR #266, merged at
``27919d2b7178442fe04b4fb8df1f1887a52767fc``). It does not compose a candidate,
route pages, adopt a candidate or retire the Core's current local fusion. No
shipped Toolbox capability returns this result yet: PR #266 exposes only internal
Python entry points and registers no REST, MCP, capability, provider, executor
or public output schema. The real cross-process binding needs a maintainer-
authorized Toolbox capability; until then the producer injected into
:class:`~acessilia_core.manifest.toolbox_extractor.ToolboxManifestExtractor` is
absent in production and the existing local fusion stays the explicit
transitional fallback.

The definitions below mirror PR #266 rather than extending them:

- a single supported strategy name, ``"default"``;
- ``mode`` ``"mono"`` or ``"dual"``, with candidate ``status``
  ``"single-source"`` or ``"fused"``;
- candidate and adoption are distinct: nothing here replaces the primary (or
  already page-routed) result;
- typed failures with the contract's codes, so a caller can tell a malformed
  result, a corrupt source, a missing or incompatible source, an unsupported
  strategy and a stale binding apart.

The parser is deliberately strict: it rejects unknown keys, duplicate JSON
keys, non-finite numbers, excessive size or depth, a mismatched inner digest, a
candidate whose shape contradicts its mode, and a request that does not bind
the result to the sources it names. A recorded result that fails these checks
must be refused, not silently replaced by a local fusion run (MG-07).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from acessilia_core.manifest.models import ManifestElement, PageDescriptor
from acessilia_sdk.toolbox.text_normalization import fingerprint as _fingerprint
from docstruct.manifest import document_invariant_findings

#: Wire contract name and revision this reader accepts.
CONTRACT = "fusion-candidate@1"
REVISION = "fusion-candidate/1.0.1"

#: Docstruct versions a published composition may be pinned to. The set is
#: closed: each entry was checked to compose the same candidate, so Core and
#: the Toolbox can move between them in separate deployments. A result naming
#: another version is an unsupported combination, not a cache miss; the
#: composition itself refuses a stale runtime the same way (PR #266).
SUPPORTED_DOCSTRUCT_VERSIONS = ("0.6.3", "0.6.4")

#: Named presets the contract currently supports. Core never chooses or sees
#: an individual ``FusionPolicy`` field; ``"default"`` is an opaque name.
SUPPORTED_STRATEGIES = frozenset({"default"})

MODES = frozenset({"mono", "dual"})
STATUS_BY_MODE = {"mono": "single-source", "dual": "fused"}

#: The same bounded shapes the composition enforces (PR #266). The composition
#: also bounds its own request payload at 8 MiB; Core never parses a request
#: payload (it only ever holds one as an already-decoded mapping), so that
#: bound has no corresponding constant here.
MAX_RESULT_BYTES = 16 * 1024 * 1024
MAX_DEPTH = 32
MAX_ELEMENTS = 20_000
MAX_PAGES = 2_000

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


class FusionCandidateError(ValueError):
    """A result outside the published contract or an unsupported runtime."""

    code = "fusion_candidate_invalid"
    http_status = 422


class FusionCandidateBindingError(FusionCandidateError):
    """A retained result does not describe the current request/sources."""

    code = "fusion_candidate_binding_mismatch"
    http_status = 409


class FusionCandidateSourceCorruptError(FusionCandidateError):
    """A source's structural payload is malformed or violates its invariants."""

    code = "fusion_candidate_source_corrupt"
    http_status = 422


class FusionCandidateSourceMissingError(FusionCandidateError):
    """A dual request or result declares a secondary source but has none."""

    code = "fusion_candidate_source_missing"
    http_status = 422


class FusionCandidateSourceIncompatibleError(FusionCandidateError):
    """Both sides name the same provider, so they cannot be fused."""

    code = "fusion_candidate_source_incompatible"
    http_status = 422


class FusionCandidateStrategyUnsupportedError(FusionCandidateError):
    """A strategy name the contract does not publish."""

    code = "fusion_candidate_strategy_unsupported"
    http_status = 422


@dataclass(frozen=True)
class FusionCandidateSource:
    provider: str
    digest: str


@dataclass(frozen=True)
class FusionCandidateSources:
    primary: FusionCandidateSource
    secondary: FusionCandidateSource | None


@dataclass(frozen=True)
class FusionCandidateBinding:
    request_fingerprint: str
    sources_digest: str
    candidate_digest: str
    versions: dict[str, str]


@dataclass(frozen=True)
class FusionCandidateDocument:
    status: str
    document: dict[str, Any]
    fusion_stats: dict[str, Any]
    fusion_evidence: dict[str, Any]


@dataclass(frozen=True)
class FusionCandidateResult:
    """A verified result. Holding it does not adopt it."""

    mode: str
    sources: FusionCandidateSources
    candidate: FusionCandidateDocument
    binding: FusionCandidateBinding
    raw: dict[str, Any]


@dataclass(frozen=True)
class FusionCandidateRequest:
    """The request a result must be bound to, parsed from its wire shape."""

    raw: dict[str, Any]
    mode: str
    strategy: str
    primary_source: dict[str, Any]
    secondary_source: dict[str, Any] | None

    @property
    def page_numbers(self) -> set[int]:
        numbers = {
            int(page["page_number"])
            for page in self.primary_source["structure"]["pages"]
        }
        if self.secondary_source is not None:
            numbers.update(
                int(page["page_number"])
                for page in self.secondary_source["structure"]["pages"]
            )
        return numbers


def canonical_json(value: Any) -> str:
    """The contract's deterministic encoding (PR #266 ``digest``/``encode``)."""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value: Any) -> str:
    """``sha256:`` of the contract's canonical JSON, as the Toolbox computes it."""
    encoded = canonical_json(value).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def fingerprint_bytes(data: bytes) -> str:
    """``sha256:`` of raw result bytes, the retained-cache identity.

    Delegates to the published ``text-normalization@1`` fingerprint helper:
    same ``sha256:`` digest shape, so the two contracts' retained identities
    stay comparable and the hashing is not duplicated.
    """
    return _fingerprint(data)


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _depth(value: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise ValueError("JSON depth exceeded")
    if isinstance(value, dict):
        for item in value.values():
            _depth(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _depth(item, depth + 1)


def _parse_json(payload: str, *, limit: int, error: type[FusionCandidateError]):
    try:
        encoded = payload.encode("utf-8")
        if len(encoded) > limit:
            raise error("Fusion payload exceeds the byte limit.")
        value = json.loads(payload, object_pairs_hook=_pairs)
        _depth(value)
        canonical_json(value)
    except FusionCandidateError:
        raise
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise error("Fusion payload must be bounded strict UTF-8 JSON.") from None
    return value


def _value_and_bytes(
    result: bytes | str | Mapping[str, Any], *, limit: int
) -> tuple[dict[str, Any], bytes]:
    if isinstance(result, Mapping):
        try:
            text = canonical_json(dict(result))
        except (TypeError, ValueError, RecursionError, UnicodeError):
            raise FusionCandidateError(
                "Fusion result must be bounded strict UTF-8 JSON."
            ) from None
        # Route through the same byte-limit and depth checks as the bytes/text
        # forms: a Mapping input must not accept what those forms refuse.
        return (
            _parse_json(text, limit=limit, error=FusionCandidateError),
            text.encode("utf-8"),
        )
    if isinstance(result, (bytes, bytearray)):
        raw = bytes(result)
        if len(raw) > limit:
            raise FusionCandidateError("Fusion result exceeds the byte limit.")
        try:
            text = raw.decode("utf-8")
        except UnicodeError:
            raise FusionCandidateError("Fusion result must be UTF-8 JSON.") from None
        return _parse_json(text, limit=limit, error=FusionCandidateError), raw
    if isinstance(result, str):
        return (
            _parse_json(result, limit=limit, error=FusionCandidateError),
            result.encode("utf-8"),
        )
    raise FusionCandidateError("Fusion result must be JSON bytes, text or an object.")


def _exact_keys(value: Any, keys: set[str], error: type[FusionCandidateError]) -> dict:
    if not isinstance(value, Mapping) or set(value) != keys:
        raise error("Unexpected fusion payload fields.")
    return dict(value)


def _text(value: Any, *, error: type[FusionCandidateError], name: str) -> str:
    if not isinstance(value, str) or not value:
        raise error(f"{name} must be a non-empty string.")
    return value


def _digest_string(value: Any, *, error: type[FusionCandidateError], name: str) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise error(f"{name} must be a sha256 digest.")
    return value


def _parse_binding(raw: Any) -> FusionCandidateBinding:
    binding = _exact_keys(
        raw,
        {"request_fingerprint", "sources_digest", "candidate_digest", "versions"},
        FusionCandidateError,
    )
    for name in ("request_fingerprint", "sources_digest", "candidate_digest"):
        _digest_string(binding[name], error=FusionCandidateError, name=name)
    versions = _exact_keys(
        binding["versions"], {"composition", "docstruct"}, FusionCandidateError
    )
    if versions["composition"] != REVISION:
        raise FusionCandidateError("Unsupported fusion composition revision.")
    if versions["docstruct"] not in SUPPORTED_DOCSTRUCT_VERSIONS:
        raise FusionCandidateError("Unsupported Docstruct runtime version.")
    return FusionCandidateBinding(
        request_fingerprint=binding["request_fingerprint"],
        sources_digest=binding["sources_digest"],
        candidate_digest=binding["candidate_digest"],
        versions={"composition": versions["composition"], "docstruct": versions["docstruct"]},
    )


def _parse_source(raw: Any) -> FusionCandidateSource:
    source = _exact_keys(raw, {"provider", "digest"}, FusionCandidateSourceCorruptError)
    return FusionCandidateSource(
        provider=_text(source["provider"], error=FusionCandidateSourceCorruptError, name="provider"),
        digest=_digest_string(
            source["digest"], error=FusionCandidateSourceCorruptError, name="digest"
        ),
    )


def _parse_sources(mode: str, raw: Any) -> FusionCandidateSources:
    sources = _exact_keys(raw, {"primary", "secondary"}, FusionCandidateError)
    primary = _parse_source(sources["primary"])
    secondary = None if sources["secondary"] is None else _parse_source(sources["secondary"])
    if mode == "mono" and secondary is not None:
        raise FusionCandidateError("A mono result must not carry a secondary source.")
    if mode == "dual" and secondary is None:
        raise FusionCandidateSourceMissingError("A dual result requires a secondary source.")
    if secondary is not None and secondary.provider == primary.provider:
        raise FusionCandidateSourceIncompatibleError(
            "Primary and secondary sources must be distinct providers."
        )
    return FusionCandidateSources(primary=primary, secondary=secondary)


def _sources_as_dict(sources: FusionCandidateSources) -> dict[str, Any]:
    return {
        "primary": {"provider": sources.primary.provider, "digest": sources.primary.digest},
        "secondary": (
            {"provider": sources.secondary.provider, "digest": sources.secondary.digest}
            if sources.secondary is not None
            else None
        ),
    }


def _validate_structure(structure: Any) -> None:
    """Validate a ``{pages, elements}`` source, mirroring PR #266's checks."""
    document = _exact_keys(
        structure, {"pages", "elements"}, FusionCandidateSourceCorruptError
    )
    pages_raw = document["pages"]
    elements_raw = document["elements"]
    if not isinstance(pages_raw, list) or not isinstance(elements_raw, list):
        raise FusionCandidateSourceCorruptError("Source containers must be lists.")
    if len(pages_raw) > MAX_PAGES or len(elements_raw) > MAX_ELEMENTS:
        raise FusionCandidateSourceCorruptError("Source exceeds the published limits.")
    if any(not isinstance(item, dict) for item in pages_raw + elements_raw):
        raise FusionCandidateSourceCorruptError("Source entries must be objects.")
    try:
        pages = [
            PageDescriptor.model_validate(page, strict=True) for page in pages_raw
        ]
        elements = [
            ManifestElement.model_validate(element, strict=True)
            for element in elements_raw
        ]
    except ValueError:
        raise FusionCandidateSourceCorruptError("Invalid source structural fields.") from None
    if document_invariant_findings(pages, elements):
        raise FusionCandidateSourceCorruptError(
            "Invalid source structural identity or references."
        )
    by_page: dict[int, list[str]] = {}
    for element in elements:
        if element.page_number is not None:
            by_page.setdefault(element.page_number, []).append(element.id)
    if any(page.element_ids != by_page.get(page.page_number, []) for page in pages):
        raise FusionCandidateSourceCorruptError(
            "Page membership does not match the source elements."
        )


def _validate_fused_element(
    element: Any, expected_order: int, page_numbers: set[int] | None
) -> None:
    if not isinstance(element, dict) or set(element) != {
        "type", "text", "reading_order", "page", "page_number"
    }:
        raise FusionCandidateSourceCorruptError("Unsupported fused element shape.")
    if not isinstance(element["type"], str) or not element["type"]:
        raise FusionCandidateSourceCorruptError("Unsupported fused element type.")
    if not isinstance(element["text"], str):
        raise FusionCandidateSourceCorruptError("Unsupported fused element text.")
    if element["reading_order"] != expected_order:
        raise FusionCandidateSourceCorruptError("Fused reading order is not sequential.")
    if type(element["page_number"]) is not int or element["page_number"] < 1:
        raise FusionCandidateSourceCorruptError("Invalid fused page number.")
    if element["page"] != element["page_number"] - 1:
        raise FusionCandidateSourceCorruptError("Fused page index disagrees with its number.")
    if page_numbers is not None and element["page_number"] not in page_numbers:
        raise FusionCandidateSourceCorruptError(
            "Fused element names a page the sources do not have."
        )


def _validate_fused_document(document: Any, page_numbers: set[int] | None) -> None:
    """Validate a fused ``{elements}`` candidate, including the empty case.

    The composition publishes an empty ``elements`` list when both sources
    share pages but carry no elements, and its own verifier accepts an empty
    list; refusing it here would make Core reject a result the contract
    permits.
    """
    value = _exact_keys(document, {"elements"}, FusionCandidateSourceCorruptError)
    elements = value["elements"]
    if not isinstance(elements, list) or len(elements) > MAX_ELEMENTS:
        raise FusionCandidateSourceCorruptError("Unsupported fused element container.")
    for expected_order, element in enumerate(elements, start=1):
        _validate_fused_element(element, expected_order, page_numbers)


def _parse_candidate(
    mode: str, raw: Any, *, page_numbers: set[int] | None = None
) -> FusionCandidateDocument:
    candidate = _exact_keys(
        raw,
        {"status", "document", "fusion_stats", "fusion_evidence"},
        FusionCandidateError,
    )
    status = candidate["status"]
    if status != STATUS_BY_MODE[mode]:
        raise FusionCandidateError("Candidate status does not match its mode.")
    if not isinstance(candidate["fusion_stats"], dict):
        raise FusionCandidateError("fusion_stats must be an object.")
    evidence = _exact_keys(
        candidate["fusion_evidence"], {"pages"}, FusionCandidateError
    )
    if not isinstance(evidence["pages"], list):
        raise FusionCandidateError("fusion_evidence.pages must be a list.")
    if mode == "mono":
        if candidate["fusion_stats"] != {} or evidence["pages"] != []:
            raise FusionCandidateError("A mono candidate carries no comparative evidence.")
        _validate_structure(candidate["document"])
    else:
        _validate_fused_document(candidate["document"], page_numbers)
    return FusionCandidateDocument(
        status=status,
        document=candidate["document"],
        fusion_stats=candidate["fusion_stats"],
        fusion_evidence=candidate["fusion_evidence"],
    )


def _parse_result(value: dict[str, Any]) -> FusionCandidateResult:
    payload = _exact_keys(
        value,
        {"contract", "binding", "mode", "sources", "candidate"},
        FusionCandidateError,
    )
    if payload["contract"] != CONTRACT:
        raise FusionCandidateError("Unsupported fusion candidate contract.")
    mode = payload["mode"]
    if mode not in MODES:
        raise FusionCandidateError("Unsupported fusion candidate mode.")
    binding = _parse_binding(payload["binding"])
    sources = _parse_sources(mode, payload["sources"])
    candidate = _parse_candidate(mode, payload["candidate"])
    if binding.sources_digest != digest(_sources_as_dict(sources)):
        raise FusionCandidateBindingError("The sources do not match their digest.")
    if binding.candidate_digest != digest(payload["candidate"]):
        raise FusionCandidateBindingError("The candidate does not match its digest.")
    return FusionCandidateResult(
        mode=mode,
        sources=sources,
        candidate=candidate,
        binding=binding,
        raw=payload,
    )


def parse_fusion_candidate(result: bytes | str | Mapping[str, Any]) -> FusionCandidateResult:
    """Parse and verify the result's own shape, without a request or cache digest.

    A corrupt source, an inconsistent inner digest or a candidate whose shape
    contradicts its mode is refused with the matching typed failure. This does
    not establish that the result belongs to any particular input; use
    :func:`verify_fusion_candidate` for that.
    """
    value, _ = _value_and_bytes(result, limit=MAX_RESULT_BYTES)
    return _parse_result(value)


def _parse_request_source(raw: Any) -> dict[str, Any]:
    source = _exact_keys(
        raw, {"provider", "structure"}, FusionCandidateSourceCorruptError
    )
    _text(source["provider"], error=FusionCandidateSourceCorruptError, name="provider")
    _validate_structure(source["structure"])
    return {"provider": source["provider"], "structure": source["structure"]}


def _parse_request(request: Mapping[str, Any] | None) -> FusionCandidateRequest:
    if not isinstance(request, Mapping):
        raise FusionCandidateError("The fusion request must be an object.")
    value = _exact_keys(
        request,
        {"contract", "context", "primary", "secondary"},
        FusionCandidateError,
    )
    if value["contract"] != CONTRACT:
        raise FusionCandidateError("Unsupported fusion candidate contract.")
    context = _exact_keys(
        value["context"],
        {"document_id", "revision", "mode", "strategy", "input_digest"},
        FusionCandidateError,
    )
    _text(context["document_id"], error=FusionCandidateError, name="document_id")
    _text(context["revision"], error=FusionCandidateError, name="revision")
    mode = context["mode"]
    if mode not in MODES:
        raise FusionCandidateError("Unsupported fusion candidate mode.")
    strategy = _text(context["strategy"], error=FusionCandidateError, name="strategy")
    if strategy not in SUPPORTED_STRATEGIES:
        raise FusionCandidateStrategyUnsupportedError(
            f"Unsupported fusion strategy: {strategy!r}"
        )
    input_digest = _digest_string(
        context["input_digest"], error=FusionCandidateError, name="input_digest"
    )
    primary = _parse_request_source(value["primary"])
    secondary = (
        None if value["secondary"] is None else _parse_request_source(value["secondary"])
    )
    if mode == "mono" and secondary is not None:
        raise FusionCandidateError("A mono request must not carry a secondary source.")
    if mode == "dual" and secondary is None:
        raise FusionCandidateSourceMissingError("A dual request requires a secondary source.")
    if secondary is not None and secondary["provider"] == primary["provider"]:
        raise FusionCandidateSourceIncompatibleError(
            "Primary and secondary sources must be distinct providers."
        )
    if input_digest != digest({"primary": primary, "secondary": secondary}):
        raise FusionCandidateBindingError("Input sources do not match their context digest.")
    return FusionCandidateRequest(
        raw=value,
        mode=mode,
        strategy=strategy,
        primary_source=primary,
        secondary_source=secondary,
    )


def _check_request_linkage(
    result: FusionCandidateResult, request: FusionCandidateRequest
) -> None:
    if result.mode != request.mode:
        raise FusionCandidateBindingError("The result's mode does not match the request.")
    expected_primary = {
        "provider": request.primary_source["provider"],
        "digest": digest(request.primary_source["structure"]),
    }
    actual_primary = {
        "provider": result.sources.primary.provider,
        "digest": result.sources.primary.digest,
    }
    if actual_primary != expected_primary:
        raise FusionCandidateBindingError("The primary source does not match the request.")
    expected_secondary = (
        None
        if request.secondary_source is None
        else {
            "provider": request.secondary_source["provider"],
            "digest": digest(request.secondary_source["structure"]),
        }
    )
    actual_secondary = (
        None
        if result.sources.secondary is None
        else {
            "provider": result.sources.secondary.provider,
            "digest": result.sources.secondary.digest,
        }
    )
    if actual_secondary != expected_secondary:
        raise FusionCandidateBindingError("The secondary source does not match the request.")
    expected = digest({"request": request.raw, "versions": result.binding.versions})
    if result.binding.request_fingerprint != expected:
        raise FusionCandidateBindingError("The result does not belong to this request.")
    if result.mode == "dual":
        _validate_fused_document(result.candidate.document, request.page_numbers)


def verify_fusion_candidate(
    result: bytes | str | Mapping[str, Any],
    *,
    request: Mapping[str, Any] | None,
    trusted_result_digest: str | None = None,
) -> FusionCandidateResult:
    """Verify a retained result against the request it must belong to.

    ``trusted_result_digest`` is the caller's independently retained
    :func:`fingerprint_bytes` of the result; when present it is checked before
    anything else. Verification never recomputes fusion: it only checks the
    retained identities and the result's own invariants. A result that fails is
    refused with a typed failure; the caller must not fall back to a local
    fusion run for that logical consumption (MG-07).
    """
    value, raw = _value_and_bytes(result, limit=MAX_RESULT_BYTES)
    if trusted_result_digest is not None and fingerprint_bytes(raw) != trusted_result_digest:
        raise FusionCandidateBindingError("Retained fusion candidate digest mismatch.")
    parsed_request = _parse_request(request)
    try:
        parsed_result = _parse_result(value)
    except FusionCandidateBindingError:
        raise
    except FusionCandidateError as exc:
        # PR #266's warm path classifies a result that does not hold together
        # as a binding failure: the retained bytes do not describe the request.
        # Request-side errors (strategy, missing/incompatible/corrupt source)
        # keep their own type above.
        raise FusionCandidateBindingError(str(exc)) from exc
    _check_request_linkage(parsed_result, parsed_request)
    return parsed_result


def fusion_candidate_evidence(result: FusionCandidateResult) -> dict[str, Any]:
    """Publishable identity/evidence, without the candidate's document content."""
    document = result.candidate.document
    elements = document.get("elements") or []
    if result.mode == "mono":
        page_count = len(document.get("pages") or [])
    else:
        page_count = len({element["page_number"] for element in elements})
    return {
        "contract": CONTRACT,
        "mode": result.mode,
        "status": result.candidate.status,
        "sources": _sources_as_dict(result.sources),
        "binding": {
            "request_fingerprint": result.binding.request_fingerprint,
            "sources_digest": result.binding.sources_digest,
            "candidate_digest": result.binding.candidate_digest,
            "versions": dict(result.binding.versions),
        },
        "document": {"page_count": page_count, "element_count": len(elements)},
    }


def fusion_candidate_payload(result: FusionCandidateResult) -> dict[str, Any]:
    """The candidate in the payload shape the Core fusion consumers already read.

    The candidate is still not adopted: the caller decides whether and when to
    consume it. ``status`` here is the Core consumer payload's completion marker;
    the contract's own ``status`` stays in :func:`fusion_candidate_evidence`.
    """
    provider = result.sources.primary.provider
    if result.sources.secondary is not None:
        provider = f"{provider}+{result.sources.secondary.provider}"
    return {
        "status": "succeeded",
        "provider": provider,
        "document": result.candidate.document,
        "fusion_stats": result.candidate.fusion_stats,
        "fusion_evidence": result.candidate.fusion_evidence,
    }


__all__ = [
    "CONTRACT",
    "FusionCandidateBinding",
    "FusionCandidateBindingError",
    "FusionCandidateDocument",
    "FusionCandidateError",
    "FusionCandidateRequest",
    "FusionCandidateResult",
    "FusionCandidateSource",
    "FusionCandidateSourceCorruptError",
    "FusionCandidateSourceIncompatibleError",
    "FusionCandidateSourceMissingError",
    "FusionCandidateSources",
    "FusionCandidateStrategyUnsupportedError",
    "MODES",
    "REVISION",
    "STATUS_BY_MODE",
    "SUPPORTED_STRATEGIES",
    "canonical_json",
    "digest",
    "fingerprint_bytes",
    "fusion_candidate_evidence",
    "fusion_candidate_payload",
    "parse_fusion_candidate",
    "verify_fusion_candidate",
]
