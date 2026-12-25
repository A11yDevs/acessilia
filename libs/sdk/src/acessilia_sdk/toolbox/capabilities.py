"""Capabilities of the Acessilia Toolbox that SDK clients are allowed to call.

This module is the single place where the Toolbox contracts consumed through the
SDK are declared. Everything else is derived from it:

- ``execute_capability`` refuses a capability that is not listed here, so a
  capability id cannot reach the wire by accident;
- the core's ``Settings`` take the default provider of each
  ``TOOLBOX_*_PROVIDER`` variable from ``PROVIDER_DEFAULTS``;
- ``scripts/check_capability_contract.py`` (in the core) compares this registry
  with the Toolbox catalogue.

A capability id may be selected at several contract versions, because the
Toolbox publishes additive revisions and the older version keeps serving its
callers (``pdf.render@2``/``@3``, ``math.recognize@1``/``@2``). Every call names
the version it was written against; the entry in ``TOOLBOX_CAPABILITIES`` is
only the default a call reaches when it names none.

It is pure data on purpose: it must stay importable on its own, without the
HTTP client or anything else.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Transport = Literal["execute", "rest"]


@dataclass(frozen=True)
class ToolboxCapability:
    #: Capability id published by the Toolbox (``capabilities/<id>.yaml``).
    id: str
    #: Manifest ``version`` the core was written against. Compatibility is exact.
    contract_version: int
    #: Human label used in error messages ("<label> falhou na Toolbox").
    label: str
    #: ``execute`` capabilities go through ``POST /v1/capabilities/{id}:execute``;
    #: ``rest`` ones are reached through dedicated routes (datasets, artifacts).
    transport: Transport = "execute"
    #: Configuration key holding the provider id (the core's ``Settings``
    #: attribute; its env var is the upper-case name). ``None`` when the Toolbox
    #: resolves the provider on its own.
    provider_key: str | None = None
    #: Output schema reference from the manifest (``schemas/<ref>.json``), or
    #: ``None`` while the Toolbox does not publish the capability.
    output_schema: str | None = None
    #: The manifest's ``execution.idempotent`` at ``contract_version``:
    #: repeating the same operation has no effect beyond the first execution.
    #: Required, with no default, so the retry policy of ADR-0006 (applied
    #: by the client in #406) can never treat a capability as idempotent by
    #: omission. ``scripts/check_capability_contract.py`` compares it with the
    #: published contract.
    idempotent: bool = field(kw_only=True)


#: Default provider for each provider key. Several
#: capabilities may share one attribute (e.g. ``pdf.split`` and ``pdf.render``).
PROVIDER_DEFAULTS: dict[str, str] = {
    "toolbox_provider": "docling",
    "toolbox_layout_provider": "docling-layout",
    "toolbox_pdf_provider": "pymupdf-pdf",
    "toolbox_math_recognize_provider": "pp-formulanet",
    # ``math.recognize@2`` is served by pp-formulanet and rapid-latex-ocr. Its own
    # key keeps the ``@1`` default above independent (#1131, C-08). On the 16
    # display formulas of the math reference case, pp-formulanet read all of them
    # and rapid-latex-ocr read 10 (#1068, D5).
    "toolbox_math_recognize_v2_provider": "pp-formulanet",
    "toolbox_math_provider": "math-speech",
    # ``document.math.mark_inline@1`` is served by the docstruct-math
    # composition, not by the formula OCR/convert providers (#1132, C-09).
    "toolbox_inline_math_provider": "docstruct-math",
    "toolbox_ocr_provider": "docling-ocr",
    "toolbox_page_ocr_provider": "qwen3-vl-8b",
    "toolbox_adjudicate_provider": "qwen3-vl-8b",
    "toolbox_table_provider": "qwen3-vl-8b",
    "toolbox_orientation_provider": "rapidocr-orient",
    "toolbox_media_inspect_provider": "pure-media-inspect",
    "toolbox_text_normalize_provider": "docstruct-text",
    "toolbox_unicode_repair_provider": "docstruct-text",
    "toolbox_pdf_ua_provider": "pandoc-pdf-ua",
    "toolbox_audio_provider": "piper-tts",
    "toolbox_pdf_validate_provider": "verapdf",
    "toolbox_docx_provider": "pandoc-docx",
    "toolbox_canonical_export_provider": "docstruct-export",
    "toolbox_canonical_prepare_provider": "docstruct-canonical",
    "toolbox_fusion_candidate_provider": "docstruct-fusion",
    "toolbox_fusion_compare_provider": "docstruct-fusion",
    "toolbox_structure_repair_provider": "docstruct-structure",
    "toolbox_structure_arrange_provider": "docstruct-arrange",
    "toolbox_visual_context_provider": "docstruct-visual",
    "toolbox_table_normalize_provider": "docstruct-tables",
}

#: Default provider for each provider key of a Toolbox route that is not a
#: capability: the VLM chat gateway (:mod:`acessilia_sdk.toolbox.vlm`). The
#: core's contract check verifies these ids like ``PROVIDER_DEFAULTS``.
ROUTE_PROVIDER_DEFAULTS: dict[str, str] = {
    "toolbox_vlm_provider": "qwen3-vl-8b",
}


# Generated: do not edit by hand.
# What the Toolbox's published contract says about each selected capability
# version: (output schema, idempotent). Written by
# scripts/generate_sdk_bindings.py from tests/fixtures/toolbox-contract.json
# (ADR-0004, #213); a test fails while it is out of date.
# BEGIN GENERATED BINDINGS
_BINDINGS: dict[tuple[str, int], tuple[str | None, bool]] = {
    ('artifact.retrieve', 1): (None, True),
    ('artifact.store', 1): (None, True),
    ('audio.synthesize', 1): ('audio-export@1', True),
    ('dataset.describe', 1): (None, True),
    ('dataset.get_artifact', 1): (None, True),
    ('dataset.get_item', 1): (None, True),
    ('dataset.list', 1): (None, True),
    ('dataset.list_items', 1): (None, True),
    ('dataset.list_splits', 1): (None, True),
    ('dataset.sample', 1): (None, False),
    ('dataset.sync', 1): (None, True),
    ('document.adjudicate.page', 1): ('page-judgement@1', True),
    ('document.adjudicate.region', 1): ('region-transcription@1', True),
    ('document.canonical.prepare', 1): ('canonical-prepare-result@1', True),
    ('document.export.canonical', 1): ('canonical-export-result@1', True),
    ('document.export.docx', 2): ('canonical-export-result@2', True),
    ('document.export.pdf_ua', 2): ('canonical-export-result@2', True),
    ('document.fusion.candidate', 1): ('fusion-candidate-result@1', True),
    ('document.fusion.compare', 1): ('fusion-compare-result@1', True),
    ('document.layout.analyze', 1): ('layout-analysis@1', True),
    ('document.math.mark_inline', 1): ('inline-math-result@1', True),
    ('document.ocr', 1): ('ocr-result@1', True),
    ('document.ocr.page', 1): ('page-transcription@1', True),
    ('document.structure.arrange', 1): ('structure-arrange-result@1', True),
    ('document.structure.extract', 1): ('structured-document@1', True),
    ('document.structure.repair', 1): ('structure-repair-result@1', True),
    ('document.table.normalize', 1): ('table-normalize-result@1', True),
    ('document.text.normalize', 1): ('text-normalization-result@1', True),
    ('document.text.repair_unicode', 1): ('unicode-repair-result@1', True),
    ('document.text.spans', 1): ('text-spans@1', True),
    ('document.visual.context', 1): ('visual-context-result@1', True),
    ('image.page.orient', 1): ('page-orientation@1', True),
    ('math.convert', 2): ('mathml@1', True),
    ('math.recognize', 1): ('latex@1', True),
    ('math.recognize', 2): ('math-recognition-result@2', True),
    ('math.verbalize', 2): ('verbalized@1', True),
    ('media.inspect', 1): ('media-inspection@1', True),
    ('pdf.render', 2): ('image@2', True),
    ('pdf.render', 3): ('image@3', True),
    ('pdf.split', 1): ('page-collection@1', True),
    ('pdf.validate.pdf_ua', 1): ('pdf-validation-report@1', True),
    ('table.recognize', 1): ('table-candidates@1', True),
}
# END GENERATED BINDINGS


def _selected(
    capability_id: str,
    contract_version: int,
    label: str,
    *,
    transport: Transport = "execute",
    provider_key: str | None = None,
) -> ToolboxCapability:
    """A capability the SDK allows, with its contract data from ``_BINDINGS``.

    The arguments are the SDK's own choices, written by hand: which ids it may
    call, at which exact version, through which transport, with which provider
    key and error label. ``output_schema`` and ``idempotent`` come from the
    published contract, never from here.
    """
    output_schema, idempotent = _BINDINGS[(capability_id, contract_version)]
    return ToolboxCapability(
        capability_id,
        contract_version,
        label,
        transport=transport,
        provider_key=provider_key,
        output_schema=output_schema,
        idempotent=idempotent,
    )


#: The capabilities SDK clients may call (the allowlist). Adding one here and
#: running scripts/generate_sdk_bindings.py is all the registry needs.
_CAPABILITIES: tuple[ToolboxCapability, ...] = (
    _selected("document.structure.extract", 1, "Extração", provider_key="toolbox_provider"),
    # Structural detection/repair over headings, text blocks and page boxes
    # (#804 F2, C-04, issue #1119). The Core detects and applies; the
    # capability only computes, so nothing here is adopted by the SDK.
    _selected(
        "document.structure.repair", 1, "Reparação estrutural",
        provider_key="toolbox_structure_repair_provider",
    ),
    # The arrangement of an extracted structure (#804 F1a, G02/G03): page
    # routing, ids, equation numbers, slides, reading order and the facts of
    # the final result, in one call. No obligation or observation comes back.
    _selected(
        "document.structure.arrange", 1, "Structure arrangement",
        provider_key="toolbox_structure_arrange_provider",
    ),
    _selected(
        "document.layout.analyze", 1, "Análise de layout", provider_key="toolbox_layout_provider"
    ),
    # The visual-text analysis the Core used to compute locally (#804 F2/F3,
    # C-10 of the accepted design, #1135): ownership, picture context and the
    # description deduplication. Evidence only; the Core adopts and mutates.
    _selected(
        "document.visual.context", 1, "Visual context",
        provider_key="toolbox_visual_context_provider",
    ),
    # The table computations the Core used to run locally (#804 F2/F3, C-10 of
    # the accepted design, #1135): garble, backfill, normalization and the
    # reread comparison. Evidence only; the Core keeps, replaces or reviews.
    _selected(
        "document.table.normalize", 1, "Table normalization",
        provider_key="toolbox_table_normalize_provider",
    ),
    _selected("pdf.split", 1, "Divisão de PDF", provider_key="toolbox_pdf_provider"),
    # Version 2: clip, size bound, raster inputs, PNG by reference.
    _selected("pdf.render", 2, "Renderização de PDF", provider_key="toolbox_pdf_provider"),
    # Version 3: an additive revision of version 2 -- ``shrink_to`` bounds the
    # render proportionally, ``raw_clip`` asks for a best-effort crop, and the
    # result (``artifact/image@3``) reports whether anything was applied.
    # Callers that send neither keep calling version 2 (#1131, C-08).
    _selected("pdf.render", 3, "Renderização de PDF", provider_key="toolbox_pdf_provider"),
    # The text layer with fonts and baselines, read for inline math (#265).
    _selected("document.text.spans", 1, "Text spans", provider_key="toolbox_pdf_provider"),
    # Inline math marking in prose and table cells (#1132, C-09): the
    # detection and the splice the Core used to run in process, now behind the
    # docstruct-math provider. Evidence only; the Core adopts and mutates.
    _selected(
        "document.math.mark_inline", 1, "Inline math marking",
        provider_key="toolbox_inline_math_provider",
    ),
    _selected(
        "document.text.normalize", 1, "Text normalization",
        provider_key="toolbox_text_normalize_provider",
    ),
    # Legacy-Unicode detection/repair and detached negation-overlay
    # composition (#804 F2/F3, C-03, issue #1118); never adopted by the SDK
    # itself, only verified and consumed by an authorized Core caller, same
    # as document.fusion.candidate.
    _selected(
        "document.text.repair_unicode", 1, "Unicode repair",
        provider_key="toolbox_unicode_repair_provider",
    ),
    _selected(
        "math.recognize", 1, "Reconhecimento de fórmula",
        provider_key="toolbox_math_recognize_provider",
    ),
    # Version 2: the image by artifact reference, ranked candidates with their
    # text-layer agreement, an explicit outcome (``recognized`` or
    # ``legitimate_absence``) and the provenance that produced them. Its own
    # provider key and call sites, so nothing of version 1 moves (#1131).
    _selected(
        "math.recognize", 2, "Reconhecimento de fórmula",
        provider_key="toolbox_math_recognize_v2_provider",
    ),
    # Version 2: Toolbox absorbs bare_latex and named_operators (#980, Lot 2a/2b).
    _selected("math.convert", 2, "Conversão de fórmula", provider_key="toolbox_math_provider"),
    _selected(
        "math.verbalize", 2, "Verbalização de fórmula", provider_key="toolbox_math_provider"
    ),
    _selected("document.ocr", 1, "OCR", provider_key="toolbox_ocr_provider"),
    _selected(
        "image.page.orient", 1, "Detecção de orientação",
        provider_key="toolbox_orientation_provider",
    ),
    _selected(
        "media.inspect", 1, "Inspeção de mídia", provider_key="toolbox_media_inspect_provider"
    ),
    # Version 2 takes the canonical document; version 1 takes a Pandoc AST the
    # caller built. The PDF comes back as a stored artifact, by its id.
    _selected(
        "document.export.pdf_ua", 2, "Exportação PDF/UA", provider_key="toolbox_pdf_ua_provider"
    ),
    # veraPDF; a non-compliant PDF is a successful result listing failed rules.
    _selected(
        "pdf.validate.pdf_ua", 1, "PDF/UA validation",
        provider_key="toolbox_pdf_validate_provider",
    ),
    # The DOCX also comes back as a stored artifact.
    _selected("document.export.docx", 2, "Exportação DOCX", provider_key="toolbox_docx_provider"),
    # TXT and HTML of a canonical document, stored as an artifact next to the
    # receipt that binds it to the source (#804).
    _selected(
        "document.export.canonical", 1, "Canonical export",
        provider_key="toolbox_canonical_export_provider",
    ),
    # The accepted elements assembled into pages and a canonical document (#804).
    # It calls no other capability: the caller converts the formulas.
    _selected(
        "document.canonical.prepare", 1, "Canonical document assembly",
        provider_key="toolbox_canonical_prepare_provider",
    ),
    # Spoken audio (MP3) for the audio description: the Toolbox synthesizes it
    # and stores it as an artifact (#643, acessilia-toolbox#73).
    _selected("audio.synthesize", 1, "Síntese de áudio", provider_key="toolbox_audio_provider"),
    # Mono/dual fusion candidate composition (#804 F1b/C-01); never adopted by
    # the SDK itself, only verified and consumed by an authorized Core caller.
    _selected(
        "document.fusion.candidate", 1, "Fusão (candidato)",
        provider_key="toolbox_fusion_candidate_provider",
    ),
    # The dual-source comparisons the Core used to compute locally (#804 F2/F3,
    # C-05 of the accepted design, #1130): a strict projection in, evidence out.
    # The Core keeps adoption, splice, ids, renumbering and replanning, so the
    # capability is never authoritative over the manifest.
    _selected(
        "document.fusion.compare", 1, "Comparação de fusão",
        provider_key="toolbox_fusion_compare_provider",
    ),
    # Vision-language capabilities (Dr.DocBench, PR #125), served by the
    # Toolbox's OpenAI-compatible VLM provider.
    _selected("document.ocr.page", 1, "OCR de página", provider_key="toolbox_page_ocr_provider"),
    _selected(
        "document.adjudicate.page", 1, "Adjudicação", provider_key="toolbox_adjudicate_provider"
    ),
    _selected(
        "document.adjudicate.region", 1, "Adjudicação", provider_key="toolbox_adjudicate_provider"
    ),
    _selected(
        "table.recognize", 1, "Reconhecimento de tabela", provider_key="toolbox_table_provider"
    ),
    # Reached through dedicated REST routes, not ":execute".
    _selected("dataset.list", 1, "Dataset", transport="rest"),
    _selected("dataset.describe", 1, "Dataset", transport="rest"),
    _selected("dataset.list_splits", 1, "Dataset", transport="rest"),
    _selected("dataset.list_items", 1, "Dataset", transport="rest"),
    _selected("dataset.get_item", 1, "Dataset", transport="rest"),
    _selected("dataset.get_artifact", 1, "Dataset", transport="rest"),
    _selected("dataset.sample", 1, "Dataset", transport="rest"),
    _selected("dataset.sync", 1, "Dataset", transport="rest"),
    _selected("artifact.store", 1, "Armazenamento de artefato", transport="rest"),
    _selected("artifact.retrieve", 1, "Recuperação de artefato", transport="rest"),
)

#: Every selected ``(capability id, contract version)`` the SDK may call: the
#: allowlist itself. A capability id may be selected at more than one version
#: when a published revision is additive and the older one keeps serving its
#: callers (``pdf.render@2``/``@3``, ``math.recognize@1``/``@2``, #1131). A
#: call names the version it was written against; nothing is upgraded silently.
TOOLBOX_CAPABILITY_VERSIONS: dict[tuple[str, int], ToolboxCapability] = {
    (capability.id, capability.contract_version): capability
    for capability in _CAPABILITIES
}

#: One entry per capability id: the version a call reaches when it names none,
#: which is the first ``_selected`` entry written for that id above.
TOOLBOX_CAPABILITIES: dict[str, ToolboxCapability] = {}
for _capability in _CAPABILITIES:
    TOOLBOX_CAPABILITIES.setdefault(_capability.id, _capability)

if len(TOOLBOX_CAPABILITY_VERSIONS) != len(_CAPABILITIES):
    raise RuntimeError("duplicate capability id and version in the SDK allowlist")
for _capability in _CAPABILITIES:
    if (
        _capability.provider_key is not None
        and _capability.provider_key not in PROVIDER_DEFAULTS
    ):
        raise RuntimeError(
            f"{_capability.id} names provider key "
            f"{_capability.provider_key!r} with no entry in PROVIDER_DEFAULTS"
        )


def selected_capability(
    capability_id: str, version: int | None = None
) -> ToolboxCapability | None:
    """The allowlist entry for ``capability_id`` at ``version``; ``None`` if absent.

    ``version`` is ``None`` for the id's default version
    (:data:`TOOLBOX_CAPABILITIES`). A version the SDK does not select is not
    callable, even when the Toolbox publishes it.
    """
    if version is None:
        return TOOLBOX_CAPABILITIES.get(capability_id)
    return TOOLBOX_CAPABILITY_VERSIONS.get((capability_id, version))


def provider_default(key: str) -> str:
    """Default provider id for a provider key."""
    if key in ROUTE_PROVIDER_DEFAULTS:
        return ROUTE_PROVIDER_DEFAULTS[key]
    return PROVIDER_DEFAULTS[key]


__all__ = [
    "PROVIDER_DEFAULTS",
    "ROUTE_PROVIDER_DEFAULTS",
    "TOOLBOX_CAPABILITIES",
    "TOOLBOX_CAPABILITY_VERSIONS",
    "ToolboxCapability",
    "provider_default",
    "selected_capability",
]
