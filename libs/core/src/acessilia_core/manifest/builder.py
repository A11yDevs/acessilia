from __future__ import annotations

import mimetypes
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from acessilia_core.config import ToolboxConfig
from acessilia_core.hashing import file_sha256
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_MANIFEST_STRUCTURAL_CONTAINER_SKIPPED,
    MSG_HEADING_GAP,
    MSG_OBLIGATION_CODE,
    MSG_OBLIGATION_FORMULA,
    MSG_OBLIGATION_IMAGE,
    MSG_OBLIGATION_TABLE,
    MSG_OBLIGATION_UNKNOWN,
    MSG_OBLIGATION_UNSTRUCTURED_PAGE,
    MSG_OBSERVATION_PAGE_WITHOUT_STRUCTURE,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.detectors import (
    LayoutRepairEvidence,
    inspect_document_needs as _inspect_document_needs,
    normalized_element_bbox as _normalized_element_bbox,
    oriented_bbox as _oriented_bbox,
)
from acessilia_core.manifest.models import (
    Artifact,
    ManifestElement,
    Obligation,
    Observation,
    ProcessingManifest,
)
from acessilia_core.manifest.normalization import uncovered_normalization_needs
from acessilia_core.manifest.reconciliation import (
    build_element_obligation,
    build_element_observation,
    reconcile_reclassified_element,
)
from acessilia_core.manifest.slides import (
    DEFAULT_FOLD_FIGURE_LABELS,
    DEFAULT_VISUAL_COVERAGE,
    split_across_slides,
    structure_as_slides,
)
from acessilia_core.manifest.toolbox_bootstrap_facts import (
    BootstrapFacts,
    HeadingGapFact,
    ReadingOrderFacts,
    read_bootstrap_facts,
)
from acessilia_core.manifest.toolbox_layout_detection import document_layout_evidence
from acessilia_core.manifest.toolbox_unicode_repair import (
    detect_evidence_if_enabled_result,
)
from docstruct.fusion.payload import normalize_element_ids
from docstruct.geometry import ReadingItem, order_reading_items, reading_role
from docstruct.placeholders import (
    UNSTRUCTURED_PAGE_FLAG,
    UNSTRUCTURED_PAGE_LABEL as _UNSTRUCTURED_PAGE_LABEL,
    is_unstructured_page_placeholder as _is_placeholder,
)
from docstruct.sections import find_heading_gaps
from docstruct.text.equations import preserve_equation_number
from docstruct.text.latex import has_latex_markup

if TYPE_CHECKING:
    from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction


# Store message IDs here; translate only while building the current request.
# Translation at import time freezes the server locale for all later requests.
OBLIGATION_BY_TYPE = {
    "picture": (
        "describe-image",
        MSG_OBLIGATION_IMAGE,
        ["vision-description", "human-review"],
    ),
    "table": (
        "linearize-table",
        MSG_OBLIGATION_TABLE,
        ["pandoc-table", "human-review"],
    ),
    "formula": (
        "verbalize-formula",
        MSG_OBLIGATION_FORMULA,
        ["mathml", "latex-verbalizer", "human-review"],
    ),
    # Observation only since Core 0.3.42 (#993): the payload builder
    # normalizes every code block (``_element_to_block``), so no method is
    # planned for it. An empty method list means observation only, on purpose:
    # ``test_observation_only_kinds_are_exactly_the_retired_ones`` keeps every
    # such kind in ``RETIRED_OBLIGATION_KINDS``, so a list emptied by mistake
    # fails a test instead of silently stopping the planning of a type.
    "code": (
        "preserve-code-semantics",
        MSG_OBLIGATION_CODE,
        [],
    ),
    "unknown": (
        "review-structure",
        MSG_OBLIGATION_UNKNOWN,
        ["pymupdf-region", "human-review"],
    ),
}

DEFAULT_METHOD_COSTS = {
    "vision-description": 20,
    "pandoc-table": 15,
    "mathml": 10,
    "latex-verbalizer": 20,
    "pymupdf-region": 30,
    "vision-page-inspection": 25,
    "deterministic-heading-repair": 5,
    "human-review": 100,
    # --- Capacidades da PR #125 (domínio v2.3) ---
    # Determinísticas: custo baixo, o planner deve preferi-las.
    "xycut-order": 10,
    "skeleton-order": 5,
    "tailjoin": 5,
    "tailjoin-positioned": 5,
    "verse-chunker": 5,
    "line-number-extractor": 5,
    "norm-fix": 5,
    "unicode-repair": 5,
    "rescue-omitted": 15,
    "table-smart-fusion": 20,
    "single-provider": 20,
    # The document's table enrichment (#640, M2): before planning until 0.3.11,
    # now a planned action; its only alternative is human-review.
    "table-enrichment": 15,
    # The document's picture descriptions (#640, M1): before planning until
    # 0.3.13, now a planned action; its only alternative is human-review.
    "picture-description": 15,
    # The document's formula LaTeX (#640, M3): before planning until 0.3.14,
    # now a planned action; its only alternative is human-review.
    "formula-recognizer": 15,
    # The document's formula region classification (#640, M4): before
    # planning until 0.3.18, now a planned action.
    "formula-region-classifier": 15,
    # The document's prose inline math (#640, M4b): before planning, and in a
    # pass after execution, until 0.3.19; now a planned action.
    "inline-math-marker": 15,
    # Consomem modelo: custo alto, só admissíveis com a política ativa.
    "vlm-pairwise-judge": 40,
    "dual-provider-fusion": 60,
}

# Obrigações introduzidas na versão 2.3 do domínio PDDL (PR #125).
# kind -> (rationale, métodos admissíveis)
#: v2.3 needs the builder emits only for an element of this type, on its own
#: text: once the element is another type they no longer apply, and their
#: observations would describe text the element no longer has.
TYPE_BOUND_V23_KINDS: dict[str, frozenset[str]] = {
    "formula": frozenset({"normalize-formula"}),
}

V23_OBLIGATION_BY_KIND = {
    # ``agreement-rule`` was retired by ``D-F2-3`` (#1130): the router it re-ran
    # had already decided from the evidence.
    "adjudicate-page": (
        "Página com divergência entre providers exige adjudicação.",
        ["vlm-pairwise-judge", "human-review"],
    ),
    "fuse-providers": (
        "Extração fundida de dois providers melhora a fidelidade do texto.",
        ["dual-provider-fusion", "single-provider", "human-review"],
    ),
    "refine-reading-order": (
        "Ordem de leitura precisa seguir as colunas da página.",
        ["xycut-order", "skeleton-order", "human-review"],
    ),
    # Observation only since Core 0.3.37 (#804): the formula conversions
    # (``verbalize-formula``) already strip the delimiters from their input,
    # so the detector records the evidence and no obligation is planned.
    "normalize-formula": (
        "Fórmula traz delimitadores e espaços que a conversão remove.",
        [],
    ),
    "rescue-omitted-block": (
        "Bloco presente em um provider foi omitido na fusão.",
        ["rescue-omitted", "human-review"],
    ),
    # Observation only since Core 0.3.39 (#986): the fusion guards its merged
    # blocks with the providers' page texts as references and records the
    # tokens it cut. That merge is an intermediate representation: a
    # structured document keeps the primary (or routed) extraction, so the
    # evidence describes the merge, not the delivered text, and no
    # reference-less guard is planned on the latter.
    "guard-repetition": (
        "O processamento intermediário da fusão removeu tokens repetidos.",
        [],
    ),
    "join-tail-blocks": (
        "Blocos curtos finais (cabeçalho/rodapé/número) devem ser unidos.",
        ["tailjoin-positioned", "tailjoin", "human-review"],
    ),
    "select-table-source": (
        "Tabela exige escolha da melhor fonte entre os providers.",
        ["table-smart-fusion", "human-review"],
    ),
    "chunk-verse": (
        "Bloco de verso/registro excede o limite de reagrupamento do avaliador.",
        ["verse-chunker", "human-review"],
    ),
    "extract-line-numbers": (
        "Números de linha marginais devem virar blocos próprios.",
        ["line-number-extractor", "human-review"],
    ),
    "normalize-text": (
        "Prose text requires remote normalization assessment.",
        ["norm-fix", "human-review"],
    ),
    "repair-legacy-unicode": (
        "Texto extraído de PDF legado contém Unicode mal composto (NFD ou i sem ponto).",
        ["unicode-repair", "human-review"],
    ),
    "inspect-unstructured-page": (
        "Página sem estrutura extraída exige inspeção visual.",
        ["vision-page-inspection", "human-review"],
    ),
}

#: Artifact holding the secondary provider's extraction when FUSION_MODE=dual;
#: the v2.3 methods that choose between providers read it.
#: A page the extractor returned without any element gets a placeholder element
#: (``docstruct.placeholders``), an observation and a critical obligation: the
#: page is inspected visually and either described or accepted as blank.
UNSTRUCTURED_PAGE_OBSERVATION_KIND = "page-without-structure"
UNSTRUCTURED_PAGE_OBLIGATION_KIND = "inspect-unstructured-page"
UNSTRUCTURED_PAGE_METHODS = V23_OBLIGATION_BY_KIND[UNSTRUCTURED_PAGE_OBLIGATION_KIND][1]

SECONDARY_EXTRACTION_KIND = "provider-extraction"
SECONDARY_EXTRACTION_ARTIFACT_ID = "artifact-secondary-extraction"


def build_processing_manifest(
    source_path: Path,
    extraction: ToolboxExtraction,
    *,
    language: str = "pt-BR",
    refine_reading_order: bool = False,
    presentation: bool = False,
    slide_visual_coverage: float = DEFAULT_VISUAL_COVERAGE,
    slide_fold_figure_labels: bool = DEFAULT_FOLD_FIGURE_LABELS,
    legacy_unicode_repair: str = "off",
    toolbox: ToolboxConfig | None = None,
    fusion_judge_max_pages: int = 0,
) -> ProcessingManifest:
    """Builds the processing manifest from the Toolbox structural extraction.

    The Toolbox is the only extractor (docs/adr/0003): ``extraction.document``
    is its JSON response, whose elements already carry callouts, code text and
    table structure. This core adds its own planning policy on top. A
    ``presentation`` is structured slide by slide (``slides.structure_as_slides``)
    before its processing needs are derived.

    ``toolbox``, given and ``legacy_unicode_repair`` not ``"off"``, makes the live detect-mode call #1118 needs, unless this rebuilds the manifest during automatic recovery (#1142); see ``_build_from_toolbox_json``.

    Raises:
        TypeError: When the extraction is not a Toolbox JSON response.
    """
    document = getattr(extraction, "document", None)
    if not isinstance(document, dict):
        raise TypeError(
            "build_processing_manifest expects the Toolbox JSON extraction, "
            f"got {type(document).__name__}"
        )
    source_path = source_path.resolve()
    return _build_from_toolbox_json(
        source_path,
        extraction,
        digest=file_sha256(source_path),
        language=language,
        refine_reading_order=refine_reading_order,
        presentation=presentation,
        slide_visual_coverage=slide_visual_coverage,
        slide_fold_figure_labels=slide_fold_figure_labels,
        legacy_unicode_repair=legacy_unicode_repair,
        toolbox=toolbox,
        fusion_judge_max_pages=fusion_judge_max_pages,
    )


def formula_has_latex(element: ManifestElement, *, flag: bool = True) -> bool:
    """Whether a formula already carries LaTeX: markup in its text, or the
    ``latex_markup`` flag :func:`separate_equation_number` leaves.

    The recognition selection and the causal pilot's ``has-latex`` fact
    (#934) read the same evidence. ``flag=False`` reads the text's markup
    alone (the causal profile's strict evidence mode, #1053).
    """
    return has_latex_markup(element.text) or (flag and bool(element.metadata.get("latex_markup")))


def separate_equation_number(element: ManifestElement) -> None:
    """Move a formula's trailing equation label into ``metadata.equation_number``.

    A label written as LaTeX (``x=y\\tag{1}``) proves the extractor already
    delivered LaTeX, even when nothing else in the expression is a command:
    ``metadata.latex_markup`` keeps that, so formula recognition still skips
    it once the label is gone.
    """
    if element.type != "formula" or not element.text:
        return
    original = element.text
    element.text = preserve_equation_number(original, element.metadata)
    if (
        element.text != original
        and has_latex_markup(original)
        and not has_latex_markup(element.text)
    ):
        element.metadata["latex_markup"] = True


@dataclass(frozen=True)
class _SecondaryExtractionInfo:
    path: str
    sha256: str | None
    present: bool
    readable: bool


def _prepare_manifest_data(
    source_path: Path,
    extraction: ToolboxExtraction,
    *,
    digest: str,
    language: str,
    facts: BootstrapFacts,
) -> dict[str, Any]:
    raw_document = extraction.document["document"]
    identity = facts.structural_identity
    if identity is not None and identity.ids_normalized:
        # The Toolbox already guarantees usable ids and consistent page
        # membership for this response (#804 F1a); normalize_element_ids
        # would only recompute that, so it is retired here.
        data: dict[str, Any] = {**raw_document}
    else:
        data = normalize_element_ids(raw_document)
    data["manifest_id"] = data.get("manifest_id") or f"manifest-{digest[:16]}-r1"
    data["source"] = {
        "document_id": f"doc-{digest[:16]}",
        "filename": source_path.name,
        "path": str(source_path.resolve()),
        "media_type": mimetypes.guess_type(source_path.name)[0]
        or "application/octet-stream",
        "byte_size": source_path.stat().st_size,
        "sha256": digest,
    }
    data["extractor"] = {
        "name": data.get("extractor", {}).get(
            "name", extraction.configuration.get("toolbox_provider") or "toolbox"
        ),
        "version": extraction.version,
        "started_at": extraction.started_at.isoformat(),
        "completed_at": extraction.completed_at.isoformat(),
        "duration_ms": extraction.duration_ms,
        "configuration": extraction.configuration,
    }
    data.setdefault("language", language)
    data.setdefault("created_at", extraction.completed_at.isoformat())
    # The Toolbox is a capability layer: deciding what a document needs and which
    # methods may satisfy it is this core's planning policy. Whatever processing
    # needs the payload carries (older Toolbox images derive their own, with
    # methods the core does not implement) are discarded and derived below.
    data["observations"] = []
    data["obligations"] = []
    if isinstance(data.get("summary"), dict):
        data["summary"] = {
            **data["summary"],
            "observation_count": 0,
            "obligation_count": 0,
        }
    return data


def _extract_secondary_info(extraction: ToolboxExtraction) -> _SecondaryExtractionInfo:
    secondary = extraction.document.get("secondary_extraction")
    secondary_path = (
        str(secondary["path"])
        if isinstance(secondary, dict) and secondary.get("path")
        else ""
    )
    present = bool(secondary_path.strip())
    # skeleton-order reads the file, so it is planned only while the file the
    # extractor wrote is still there; a recorded path alone would plan a
    # method that fails and forces a replan (#298).
    readable = present and Path(secondary_path).is_file()
    sha256 = secondary.get("sha256") if isinstance(secondary, dict) else None
    return _SecondaryExtractionInfo(
        path=secondary_path, sha256=sha256, present=present, readable=readable
    )


def _sync_page_element_ids(manifest: ProcessingManifest) -> None:
    by_page: dict[int, list[str]] = {}
    for elem in manifest.elements:
        if elem.page_number is not None:
            by_page.setdefault(elem.page_number, []).append(elem.id)
    for page in manifest.pages:
        page.element_ids = by_page.get(page.page_number, [])


def _apply_reading_order_facts(
    manifest: ProcessingManifest, facts: ReadingOrderFacts
) -> None:
    """Reorder ``manifest.elements`` to the Toolbox's already-refined order.

    Equivalent to ``_refine_reading_order``, without calling
    ``docstruct.geometry.order_reading_items``/``reading_role`` again: the
    Toolbox already ran them (#804 F1a). ``facts.element_ids`` must name
    every element exactly once; a mismatch means the facts do not describe
    this response, so this raises instead of silently reordering a subset
    (ADR-0032: Core rejects a result it cannot correlate to its input).
    """
    by_id = {element.id: element for element in manifest.elements}
    if set(facts.element_ids) != set(by_id) or len(facts.element_ids) != len(by_id):
        raise ValueError(
            "reading_order facts do not match this document's element ids"
        )
    reordered = [by_id[element_id] for element_id in facts.element_ids]
    for index, element in enumerate(reordered, start=1):
        element.reading_order = index
    manifest.elements = reordered


def _apply_layout_passes(
    manifest: ProcessingManifest,
    *,
    presentation: bool,
    refine_reading_order: bool,
    slide_visual_coverage: float,
    slide_fold_figure_labels: bool,
    facts: BootstrapFacts,
) -> None:
    if presentation:
        split_across_slides(manifest)
    if refine_reading_order:
        # Reading-order facts describe the document the Toolbox extracted,
        # before split_across_slides can rename a cross-slide element into
        # several parts (#804 F1a, RV-01). A presentation always runs that
        # split first, so the facts can no longer be the final
        # representation's order; apply them only outside presentation, and
        # refine locally otherwise (ADR-0032: correlate with the processed
        # input, reject what can no longer be correlated).
        if facts.reading_order is not None and not presentation:
            _apply_reading_order_facts(manifest, facts.reading_order)
        else:
            manifest.elements = _refine_reading_order(manifest.elements)
        _sync_page_element_ids(manifest)
    if presentation:
        page_sizes = {
            page.page_number: (page.width, page.height) for page in manifest.pages
        }
        structure_as_slides(
            manifest,
            visual_coverage=slide_visual_coverage,
            fold_figure_labels=slide_fold_figure_labels,
            page_fractions=lambda element: _normalized_element_bbox(
                element, page_sizes
            ),
        )


def _build_from_toolbox_json(
    source_path: Path,
    extraction: ToolboxExtraction,
    *,
    digest: str,
    language: str,
    refine_reading_order: bool = False,
    presentation: bool = False,
    slide_visual_coverage: float = DEFAULT_VISUAL_COVERAGE,
    slide_fold_figure_labels: bool = DEFAULT_FOLD_FIGURE_LABELS,
    legacy_unicode_repair: str = "off",
    toolbox: ToolboxConfig | None = None,
    fusion_judge_max_pages: int = 0,
) -> ProcessingManifest:
    """Build a ProcessingManifest from a pre-built Toolbox JSON response.

    The Toolbox already returns a complete ProcessingManifest-compatible JSON
    payload inside ``extraction.document["document"]``, so we parse it directly.

    ``toolbox``, given and ``legacy_unicode_repair`` not ``"off"``, makes one live ``document.text.repair_unicode@1`` detect-mode call over this manifest's own final elements, feeding ``inspect_document_needs`` plain evidence (#1118); a refused or unavailable call emits no need, never a local docstruct fallback. During automatic recovery (#1142) that call is skipped instead, and the skip is marked on the manifest rather than treated as an ordinary negative result.
    """
    facts = read_bootstrap_facts(extraction.document)
    data = _prepare_manifest_data(
        source_path, extraction, digest=digest, language=language, facts=facts
    )
    manifest = ProcessingManifest.model_validate(data)
    for element in manifest.elements:
        separate_equation_number(element)
    secondary = _extract_secondary_info(extraction)
    _apply_layout_passes(
        manifest, presentation=presentation, refine_reading_order=refine_reading_order,
        slide_visual_coverage=slide_visual_coverage,
        slide_fold_figure_labels=slide_fold_figure_labels, facts=facts,
    )
    observations, obligations = _derive_processing_needs(manifest.elements, heading_gap_facts=facts.heading_gaps)
    unicode_repair_detection = detect_evidence_if_enabled_result(
        manifest.elements, legacy_unicode_repair=legacy_unicode_repair, language=language, toolbox=toolbox,
    )
    observations.extend(unicode_repair_detection.observations)
    page_sizes = {page.page_number: (page.width, page.height) for page in manifest.pages}
    detected = document_layout_evidence(manifest, page_sizes=page_sizes, toolbox=toolbox)
    observations.extend(detected.observations)
    document_observations, document_obligations = inspect_document_needs(
        manifest.elements,
        page_sizes=page_sizes,
        fusion_evidence=extraction.document.get("fusion_evidence"),
        fusion_stats=extraction.document.get("fusion_stats"),
        legacy_unicode_repair=legacy_unicode_repair,
        unicode_repair_evidence=unicode_repair_detection.evidence,
        layout_evidence=detected.evidence,
        fusion_judge_max_pages=fusion_judge_max_pages,
        secondary_extraction_available=secondary.readable,
    )
    observations.extend(document_observations)
    obligations.extend(document_obligations)
    _append_processing_needs(manifest, observations, obligations)
    append_unstructured_page_needs(manifest)
    if secondary.present:
        manifest.artifacts.append(
            Artifact(
                id=SECONDARY_EXTRACTION_ARTIFACT_ID,
                kind=SECONDARY_EXTRACTION_KIND,
                path=secondary.path,
                media_type="application/json",
                sha256=secondary.sha256,
            )
        )
    return manifest


def _element_bbox(element: ManifestElement) -> tuple[float, float, float, float] | None:
    """Element box with the y axis growing downwards, whatever the source origin.

    See ``docstruct.geometry.OrientedBox.top_down``: only differences and
    orderings are meaningful. ``_normalized_element_bbox`` gives page
    fractions instead.
    """
    box = _oriented_bbox(element)
    return box.top_down() if box is not None else None


def _refine_reading_order(elements: list[ManifestElement]) -> list[ManifestElement]:
    """Reorder elements as ``docstruct.geometry.order_reading_items`` reads them.

    Headers stay at the top of their page, footers and page numbers at the
    bottom, and the body follows its columns. ``reading_order`` is renumbered
    from 1. The same element objects are returned.
    """
    if not elements:
        return elements

    by_id = {element.id: element for element in elements}
    order = order_reading_items(
        [
            ReadingItem(
                key=element.id,
                page=element.page_number,
                role=reading_role(str(element.type), str(element.raw_label)),
                box=_oriented_bbox(element),
                rank=element.reading_order,
            )
            for element in elements
        ]
    )
    refined = [by_id[cast(str, key)] for key in order]
    for index, element in enumerate(refined, start=1):
        element.reading_order = index
    return refined


def is_unstructured_page_placeholder(element: ManifestElement) -> bool:
    """Whether ``element`` stands for a page the extractor left without structure."""
    return _is_placeholder(element.raw_label, element.metadata)


def append_unstructured_page_needs(manifest: ProcessingManifest) -> None:
    """Give every page without elements a placeholder and a visual-inspection obligation.

    An extractor can return a page with no element when it is blank, or when its
    content is purely visual (a scan, a photo, a diagram). Telling them apart
    needs a look at the page, so the page becomes an explicit planning need:
    the critical ``inspect-unstructured-page`` obligation, satisfied by
    describing the page or by accepting it as blank. Without it, the content of
    such a page would be lost silently.
    """
    known = {element.id for element in manifest.elements}
    # Same rule as the payload builder: a page without element_ids still has
    # structure when elements point at it by page_number.
    numbered = {element.page_number or 1 for element in manifest.elements}
    next_order = max((element.reading_order for element in manifest.elements), default=0)
    for page in sorted(manifest.pages, key=lambda item: item.page_number):
        if page.element_ids or page.page_number in numbered:
            continue
        number = page.page_number
        element_id = f"element-unstructured-page-{number:04d}"
        if element_id in known:
            continue
        next_order += 1
        element = ManifestElement(
            id=element_id,
            type="unknown",
            raw_label=_UNSTRUCTURED_PAGE_LABEL,
            reading_order=next_order,
            hierarchy_level=0,
            text=None,
            page_number=number,
            metadata={UNSTRUCTURED_PAGE_FLAG: True},
        )
        manifest.elements.append(element)
        page.element_ids.append(element_id)
        manifest.observations.append(
            Observation(
                id=f"observation-{UNSTRUCTURED_PAGE_OBSERVATION_KIND}-{number:04d}",
                kind=UNSTRUCTURED_PAGE_OBSERVATION_KIND,
                severity="warning",
                message=t(MSG_OBSERVATION_PAGE_WITHOUT_STRUCTURE).format(page_number=number),
                target_ids=[element_id],
                evidence={"page_number": number},
            )
        )
        manifest.obligations.append(
            Obligation(
                id=f"obligation-{UNSTRUCTURED_PAGE_OBLIGATION_KIND}-{number:04d}",
                kind=UNSTRUCTURED_PAGE_OBLIGATION_KIND,
                target_ids=[element_id],
                admissible_methods=list(UNSTRUCTURED_PAGE_METHODS),
                method_costs={
                    method: DEFAULT_METHOD_COSTS.get(method, 50)
                    for method in UNSTRUCTURED_PAGE_METHODS
                },
                rationale=t(MSG_OBLIGATION_UNSTRUCTURED_PAGE),
            )
        )
    manifest.summary.element_count = len(manifest.elements)
    manifest.summary.observation_count = len(manifest.observations)
    manifest.summary.obligation_count = len(manifest.obligations)
    manifest.summary.element_types = dict(
        sorted(Counter(item.type for item in manifest.elements).items())
    )


def _is_structural_container(
    element: ManifestElement, parent_ids: set[str]
) -> bool:
    """An unknown element that only groups others and has no region of its own.

    The Toolbox maps Docling's group labels other than lists (``key_value_area``,
    ``form_area``) to ``unknown`` instead of ``group``. Such a node has no
    provenance, so region inspection cannot render it and its review-structure
    obligation could only be escalated, failing the job; its children carry the
    content and get their own obligations. An unknown leaf, or one with a
    region, is still reviewed.
    """
    return (
        element.type == "unknown"
        and not element.provenance
        and element.id in parent_ids
    )


def _local_heading_gaps(elements: list[ManifestElement]) -> list[tuple[str, int, int]]:
    """Heading-hierarchy gaps computed locally via ``docstruct.sections.find_heading_gaps``.

    Retired for a response whose ``heading_gaps`` facts are present (#804 F1a).
    """
    heading_levels = [
        (element.id, 1 if element.type == "title" else element.hierarchy_level)
        for element in sorted(elements, key=lambda item: item.reading_order)
        if element.type in {"title", "heading"}
    ]
    return [
        (heading_levels[gap.index][0], gap.previous_level, gap.current_level)
        for gap in find_heading_gaps([level for _, level in heading_levels])
    ]


def _heading_gap_facts_correlate(
    elements: list[ManifestElement], heading_gap_facts: tuple[HeadingGapFact, ...]
) -> bool:
    """Whether every fact still names an actual heading at its reported level.

    ``_apply_reading_order_facts`` raises on a mismatch; this gate instead lets
    ``_derive_heading_gap_needs`` fall back silently to ``_local_heading_gaps``.
    Proportional to blast radius: a wrong order corrupts the whole element
    sequence, an unapplied gap only forgoes a locally recomputed optimization,
    so a third correlated fact type raises only when applying it could corrupt
    the document. Correlation is stricter than an id lookup either way, since a
    dangling target seeds an ``Observation``/``Obligation`` past the model's own
    reference checks (#804 F1a, RV-02; ADR-0032: correlate beyond the id).
    """
    by_id = {element.id: element for element in elements}
    for fact in heading_gap_facts:
        element = by_id.get(fact.element_id)
        if element is None or element.type not in {"title", "heading"}:
            return False
        effective_level = 1 if element.type == "title" else element.hierarchy_level
        if effective_level != fact.current_level:
            return False
    return True


def _derive_heading_gap_needs(
    elements: list[ManifestElement],
    heading_gap_facts: tuple[HeadingGapFact, ...] | None,
) -> tuple[list[Observation], list[Obligation]]:
    """Projects heading-gap evidence into observations and obligations.

    ``heading_gap_facts``, when the Toolbox supplied it and still correlates
    with ``elements`` (:func:`_heading_gap_facts_correlate`), replaces the
    local ``find_heading_gaps`` computation (#804 F1a); projection into
    logical observations/obligations stays here either way. Facts that no
    longer correlate -- for example after a presentation split or slide
    restructuring renamed or dropped their target -- fall back to the local
    computation instead of projecting a dangling target (RV-02).
    """
    gaps = (
        [(fact.element_id, fact.previous_level, fact.current_level) for fact in heading_gap_facts]
        if heading_gap_facts is not None
        and _heading_gap_facts_correlate(elements, heading_gap_facts)
        else _local_heading_gaps(elements)
    )
    observations: list[Observation] = []
    obligations: list[Obligation] = []
    for element_id, previous_level, current_level in gaps:
        suffix = element_id.removeprefix("element-")
        message = t(MSG_HEADING_GAP).format(
            previous=previous_level, level=current_level
        )
        observations.append(
            Observation(
                id=f"observation-heading-gap-{suffix}",
                kind="heading-hierarchy-gap",
                severity="error",
                message=message,
                target_ids=[element_id],
                evidence={
                    "previous_level": previous_level,
                    "current_level": current_level,
                },
            )
        )
        obligations.append(
            Obligation(
                id=f"obligation-repair-heading-{suffix}",
                kind="repair-heading-hierarchy",
                target_ids=[element_id],
                admissible_methods=["deterministic-heading-repair", "human-review"],
                method_costs={
                    "deterministic-heading-repair": DEFAULT_METHOD_COSTS[
                        "deterministic-heading-repair"
                    ],
                    "human-review": DEFAULT_METHOD_COSTS["human-review"],
                },
                rationale=message,
            )
        )
    return observations, obligations


def _derive_processing_needs(
    elements: list[ManifestElement],
    *,
    heading_gap_facts: tuple[HeadingGapFact, ...] | None = None,
) -> tuple[list[Observation], list[Obligation]]:
    observations: list[Observation] = []
    obligations: list[Obligation] = []
    parent_ids: set[str] = {
        element.parent_id for element in elements if element.parent_id
    }

    for element in elements:
        if is_unstructured_page_placeholder(element):
            # Planned by append_unstructured_page_needs, not as an unknown region.
            continue
        if _is_structural_container(element, parent_ids):
            logger.debug(
                t(LOG_MANIFEST_STRUCTURAL_CONTAINER_SKIPPED).format(
                    element_id=element.id, raw_label=element.raw_label
                )
            )
            continue
        spec = OBLIGATION_BY_TYPE.get(element.type)
        if spec is None:
            continue
        kind, msgid, methods = spec
        rationale = t(msgid)
        observations.append(
            build_element_observation(element, kind=kind, rationale=rationale)
        )
        if not methods:
            # Observation only: another step does the work (#993).
            continue
        obligations.append(
            build_element_obligation(
                element,
                kind=kind,
                methods=methods,
                method_costs=DEFAULT_METHOD_COSTS,
                rationale=rationale,
            )
        )

    heading_observations, heading_obligations = _derive_heading_gap_needs(
        elements, heading_gap_facts
    )
    observations.extend(heading_observations)
    obligations.extend(heading_obligations)
    return observations, obligations


def inspect_document_needs(
    elements: list[ManifestElement],
    *,
    page_sizes: dict[int, tuple[float | None, float | None]] | None = None,
    fusion_evidence: Any = None,
    fusion_stats: Any = None,
    fusion_judge_max_pages: int = 0,
    legacy_unicode_repair: str = "off",
    unicode_repair_evidence: Any = None,
    layout_evidence: LayoutRepairEvidence | None = None,
    secondary_extraction_available: bool = False,
) -> tuple[list[Observation], list[Obligation]]:
    """Emit document-level needs when deterministic checks or fusion evidence support them.

    ``fusion_judge_max_pages`` caps how many pages get the VLM judge
    (the run's ``FusionConfig``; 0, no judge). ``legacy_unicode_repair`` is
    ``off``/``detect``/``repair``, the run's ``DocumentConfig`` value; only
    ``repair`` emits the obligation, while ``detect`` keeps the observation.
    ``unicode_repair_evidence`` is the caller's pre-computed detect-mode evidence (plain data, like ``fusion_evidence``/``fusion_stats``; #1118); this stays pure, with no Toolbox call of its own. ``skeleton-order`` is admissible only when the secondary extraction file the extractor recorded for this document can be read.
    """
    return _inspect_document_needs(
        elements,
        obligation_specs=V23_OBLIGATION_BY_KIND,
        method_costs=DEFAULT_METHOD_COSTS,
        page_sizes=page_sizes,
        fusion_evidence=fusion_evidence,
        fusion_stats=fusion_stats,
        fusion_judge_max_pages=fusion_judge_max_pages,
        legacy_unicode_repair=legacy_unicode_repair,
        unicode_repair_evidence=unicode_repair_evidence,
        layout_evidence=layout_evidence,
        secondary_extraction_available=secondary_extraction_available,
    )


def _append_processing_needs(
    manifest: ProcessingManifest,
    observations: list[Observation],
    obligations: list[Obligation],
) -> None:
    observations, obligations = uncovered_normalization_needs(manifest, observations, obligations)
    existing_observations = {item.id for item in manifest.observations}
    existing_obligations = {item.id for item in manifest.obligations}
    existing_pairs = {
        (item.kind, tuple(item.target_ids)) for item in manifest.obligations
    }
    manifest.observations.extend(
        item for item in observations if item.id not in existing_observations
    )
    for item in obligations:
        pair = (item.kind, tuple(item.target_ids))
        if item.id not in existing_obligations and (pair not in existing_pairs or item.kind == "normalize-text"):
            manifest.obligations.append(item)
            existing_pairs.add(pair)
    manifest.summary.observation_count = len(manifest.observations)
    manifest.summary.obligation_count = len(manifest.obligations)


def reconcile_reclassified_element_processing_needs(
    manifest: ProcessingManifest,
    element: ManifestElement,
    *,
    previous_type: str,
) -> None:
    """Reconcile derived observations/obligations after an element changes type.

    The standard processing need associated with the reclassified element is
    replaced (or only removed, when the new type is observation only, such as
    ``code`` since #993), and the v2.3 needs bound to its previous type
    (``TYPE_BOUND_V23_KINDS``, such as ``normalize-formula``) are dropped;
    every other observation/obligation (e.g. the v2.3 needs derived from
    dual-provider fusion evidence) is kept untouched instead of rebuilding the
    complete list.
    """
    reconcile_reclassified_element(
        manifest,
        element,
        previous_type=previous_type,
        obligation_by_type=OBLIGATION_BY_TYPE,
        type_bound_v23_kinds=TYPE_BOUND_V23_KINDS,
        method_costs=DEFAULT_METHOD_COSTS,
    )
