"""Availability gate: planning methods checked against the live Toolbox catalogue.

A method whose handler calls the Toolbox declares what it needs (capability and
provider) in ``METHOD_TOOLBOX_REQUIREMENTS``. Before planning a document, the
orchestrator takes one catalogue snapshot and asks :func:`evaluate` which of the
requested methods cannot run against it. The catalogue only restricts: methods
without Toolbox requirements are never affected, and a capability outside the
SDK allowlist is never made available.

``TOOLBOX_AVAILABILITY_GATE`` chooses whether the snapshot is read at all:

- ``enforce`` (default): the snapshot is the input. Its facts reach the planner
  (:meth:`AvailabilityDecision.catalogue_facts`): each method's requirements
  and what the snapshot offers, from which the domain derives ``runnable``.
  Without a usable catalogue every method with Toolbox requirements is ruled
  out (fail closed), so the planner falls back to local methods or
  ``human-review``. The gate itself only reports the decision in the logs and
  the output metadata.
- ``off``: no check; an emergency switch. Every method runs as if the
  catalogue offered everything.

The former ``observe`` mode (report and plan as before) was removed once the
snapshot became the problem's input (#809). An unknown value, including a
deployment still configured with ``observe``, uses ``enforce``.

Since domain 2.4 (#640) the decision reaches the planner as problem facts.

A method's Toolbox calls are of three kinds (#848):

- **required** (``METHOD_TOOLBOX_REQUIREMENTS``): missing one rules the
  method out;
- **optional** (``METHOD_OPTIONAL_CAPABILITIES``): missing one degrades the
  method per element (a picture left with ``crop_unavailable``, a formula
  read by the vision fallback, a table without its inline math), so it
  never rules the method out. The decision records the missing ones as
  ``degraded_methods``, which reach the output metadata. When the document is
  known, the calls are filtered by what it will make (#859): a DOCX picture
  carries its bytes, a DOCX formula is not rendered, and the inline math only
  reads a PDF's text layer, so those methods are not reported. ``evaluate``
  without a manifest reports every optional call: it has no document to
  filter by;
- none: the method runs in the core alone.

Where a method's implementation lives (``LOCAL_METHODS``' role, such as
``transitional``) is a separate dimension: a transitional method can still
have optional capabilities.
"""

from __future__ import annotations

import hashlib
import secrets
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from acessilia_core.config import CoreConfig, ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.pddl_processor import CatalogueFacts
from acessilia_core.toolbox.toolbox_client import endpoints_from
from acessilia_sdk.toolbox import (
    CatalogCache,
    CatalogSnapshot,
    Requirement,
    ToolboxEndpoint,
    ToolboxProviderUnavailable,
    missing_requirements,
    read_catalog,
    selected_capability,
)
from acessilia_sdk.toolbox.clients.math import RECOGNIZE_V2_VERSION
from acessilia_sdk.toolbox.clients.pdf import RENDER_V3_VERSION

GATE_MODES = ("enforce", "off")

#: Reading the catalogue must not hold a document for the extraction timeout.
#: Per request: a refresh makes at most four (one capabilities read, up to three
#: providers reads), so ~40s in the worst case.
CATALOG_TIMEOUT_SECONDS = 10.0

_EXTRACT = "document.structure.extract"

def _provider(config: CoreConfig, key: str) -> str:
    """The provider the client calls: the setting, or the registry default
    when it is empty, as ``ToolboxCapabilityClient`` resolves it. Required
    and optional calls resolve it the same way (#856 review): an empty
    ``TOOLBOX_PDF_PROVIDER`` used to block, under ``enforce``, a method the
    client runs with the default provider."""
    from acessilia_sdk.toolbox.capabilities import provider_default

    return config.toolbox.providers.get(key) or provider_default(key)


def _comparison(config: CoreConfig) -> list[Requirement]:
    """The one capability the dual-source comparisons call."""
    return [
        Requirement(
            "document.fusion.compare",
            _provider(config, "toolbox_fusion_compare_provider"),
        )
    ]


def _one(capability: str, provider_key: str) -> Callable[[CoreConfig], list[Requirement]]:
    """A method that needs exactly one capability, on the provider the run names."""
    return lambda config: [Requirement(capability, _provider(config, provider_key))]


#: The methods C-04 (#1119) moved to ``document.structure.repair@1``: a Toolbox
#: without it rules all six out, and no local repair is left to plan instead.
_STRUCTURE_REPAIR_REQUIREMENTS = {
    method: _one("document.structure.repair", "toolbox_structure_repair_provider")
    for method in (
        "line-number-extractor",
        "verse-chunker",
        "tailjoin",
        "tailjoin-positioned",
        "xycut-order",
        "deterministic-heading-repair",
    )
}


#: The C-10 (#1135) capabilities: the ownership the picture method cannot run
#: without and the table evidence ``table-enrichment`` computes and
#: ``pandoc-table`` validates. A Toolbox that does not publish them rules the
#: method out; no local docstruct computation is left to plan instead.
_C10_REQUIREMENTS = {
    "picture-description": _one("document.visual.context", "toolbox_visual_context_provider"),
    "table-enrichment": _one("document.table.normalize", "toolbox_table_normalize_provider"),
    "pandoc-table": _one("document.table.normalize", "toolbox_table_normalize_provider"),
}


#: Method -> Toolbox requirements, resolved from the run's config when
#: evaluated, so the providers checked are the ones the run calls. Every
#: method whose handler needs the Toolbox to run is listed (#789); one whose
#: calls only degrade it is in ``METHOD_OPTIONAL_CAPABILITIES`` (#848), and
#: every method without requirements is in ``LOCAL_METHODS`` or
#: ``NEVER_AVAILABLE_METHODS`` below. A method may be in both maps when one call
#: is required and another only degrades it (#1135): the required call rules the
#: method out, the optional ones only mark it degraded.
METHOD_TOOLBOX_REQUIREMENTS: dict[str, Callable[[CoreConfig], list[Requirement]]] = {
    "norm-fix": lambda config: [
        Requirement("document.text.normalize", _provider(config, "toolbox_text_normalize_provider"))
    ],
    "unicode-repair": lambda config: [
        Requirement(
            "document.text.repair_unicode", _provider(config, "toolbox_unicode_repair_provider")
        )
    ],
    "dual-provider-fusion": lambda config: [
        Requirement(_EXTRACT, _provider(config, "toolbox_provider")),
        Requirement(_EXTRACT, config.fusion.secondary_provider),
    ],
    "single-provider": lambda config: [
        Requirement(_EXTRACT, _provider(config, "toolbox_provider"))
    ],
    # Methods that render pages or regions; pdf.render@2 also renders raster
    # inputs, so they need it for images too.
    "vision-page-inspection": lambda config: [
        Requirement("pdf.render", _provider(config, "toolbox_pdf_provider"))
    ],
    "pymupdf-region": lambda config: [
        Requirement("pdf.render", _provider(config, "toolbox_pdf_provider"))
    ],
    # The formula handler converts and verbalizes LaTeX through the Toolbox
    # (#789); both use the math transform provider.
    "mathml": lambda config: [
        Requirement("math.convert", _provider(config, "toolbox_math_provider"))
    ],
    "latex-verbalizer": lambda config: [
        Requirement("math.verbalize", _provider(config, "toolbox_math_provider"))
    ],
    "vlm-pairwise-judge": lambda config: [
        Requirement(
            "document.adjudicate.page", _provider(config, "toolbox_adjudicate_provider")
        ),
        Requirement("pdf.render", _provider(config, "toolbox_pdf_provider")),
        Requirement(
            "document.fusion.compare",
            _provider(config, "toolbox_fusion_compare_provider"),
        ),
    ],
    # The dual-source comparisons moved to one Toolbox capability (#804 F2/F3,
    # C-05, ``D-F2-3``, #1130): a Toolbox that does not publish
    # ``document.fusion.compare@1`` rules these out, and no local ``docstruct``
    # comparison is left to plan instead.
    "skeleton-order": _comparison,
    "table-smart-fusion": _comparison,
    "rescue-omitted": _comparison,
    # The structural repairs moved to one Toolbox capability (#804 F2, C-04 of
    # the accepted F2/F3 design, ``D-F2-1`` Option A, #1119): a Toolbox that
    # does not publish ``document.structure.repair@1`` rules all five out, and
    # there is no local ``docstruct`` fallback left to plan instead.
    **_STRUCTURE_REPAIR_REQUIREMENTS,
    # #1135: the picture ownership (its crop stays optional) and the table
    # validation the pandoc method asks for.
    **_C10_REQUIREMENTS,
}


#: A method's optional calls for one document: ``manifest`` is ``None`` when
#: the caller has no document to filter by, and then every call is reported.
OptionalCalls = Callable[[ProcessingManifest | None, CoreConfig], list[Requirement]]


def _picture_description_calls(
    manifest: ProcessingManifest | None, config: CoreConfig
) -> list[Requirement]:
    """``pdf.render`` only when a picture has a page to crop.

    A DOCX or HTML picture carries its own bytes, and a picture the step
    already described is left out, as the step leaves it (#859)."""
    if manifest is not None:
        from acessilia_core.pipeline.enrichment.pictures import pictures_need_crop

        if not pictures_need_crop(manifest):
            return []
    return [Requirement("pdf.render", _provider(config, "toolbox_pdf_provider"))]


def _inline_math_requirement(config: CoreConfig) -> Requirement:
    return Requirement(
        "document.math.mark_inline", _provider(config, "toolbox_inline_math_provider")
    )


def _inline_math_marker_calls(
    manifest: ProcessingManifest | None, config: CoreConfig
) -> list[Requirement]:
    """The marking capability, when the detection will call it.

    Only a PDF, and only with the detection on, with prose or a stale table to
    mark. Without it the detection records ``unavailable`` and the prose keeps
    its text (#859)."""
    if manifest is not None:
        from acessilia_core.pipeline.enrichment.inline_math import (
            inline_math_calls_capability,
        )

        if not inline_math_calls_capability(manifest, config.document):
            return []
    return [_inline_math_requirement(config)]


def _formula_region_calls(
    manifest: ProcessingManifest | None, config: CoreConfig
) -> list[Requirement]:
    """A formula region's crop, when a region still needs one.

    Without it the region stays unclassified (``crop_unavailable``) and takes
    the formula path. A readable saved crop or a region with no page needs no
    render (#859). The crop is ``pdf.render@3``'s ``raw_clip`` (#1131)."""
    if manifest is not None:
        from acessilia_core.pipeline.enrichment.formula_calls import (
            formula_regions_need_render,
        )

        if not formula_regions_need_render(manifest):
            return []
    return [_formula_call(config, "pdf.render", "toolbox_pdf_provider", RENDER_V3_VERSION)]


def _formula_recognizer_calls(
    manifest: ProcessingManifest | None, config: CoreConfig
) -> list[Requirement]:
    """``math.recognize`` and the crop, when a formula has a reading to make.

    A readable saved crop needs no render, and a formula with no page and no
    saved crop makes neither call. ``math.recognize`` degrades to the vision
    fallback, and without a crop the formula records ``crop_unavailable``
    (#859). Both are the versions the handler calls: ``math.recognize@2`` on
    the provider its version binds, and ``pdf.render@3`` for the crop
    (#1131, C-08)."""
    recognize = _formula_call(
        config, "math.recognize", "toolbox_math_recognize_v2_provider", RECOGNIZE_V2_VERSION
    )
    if manifest is not None:
        from acessilia_core.pipeline.enrichment.formula_calls import (
            formula_recognition_calls,
        )

        will_recognize, will_render = formula_recognition_calls(manifest)
        calls: list[Requirement] = []
        if will_recognize:
            calls.append(recognize)
        if will_render:
            calls.append(
                _formula_call(config, "pdf.render", "toolbox_pdf_provider", RENDER_V3_VERSION)
            )
        return calls
    return [
        recognize,
        _formula_call(config, "pdf.render", "toolbox_pdf_provider", RENDER_V3_VERSION),
    ]


def _formula_call(
    config: CoreConfig, capability: str, provider_key: str, version: int | None
) -> Requirement:
    """A Toolbox call at the contract version its handler names (#1131, C-08)."""
    return Requirement(capability, _provider(config, provider_key), version=version)


def _table_enrichment_calls(
    manifest: ProcessingManifest | None, config: CoreConfig
) -> list[Requirement]:
    """The crop of a table read again, and the capability for its cells' inline math.

    ``pdf.render`` only for a table the step crops from an image;
    ``document.math.mark_inline`` for the tables it may mark, including the
    ones it reads first and whose new AST makes them markable. Without it the
    cells' math is recorded as unavailable (#859)."""
    if manifest is None:
        return [
            Requirement("pdf.render", _provider(config, "toolbox_pdf_provider")),
            _inline_math_requirement(config),
        ]
    from acessilia_core.pipeline.enrichment.inline_math import (
        table_enrichment_calls_capability,
    )
    from acessilia_core.pipeline.enrichment.tables import tables_for_enrichment

    to_read, to_crop = tables_for_enrichment(
        manifest, visual_review=config.vision.table_visual_review
    )
    calls: list[Requirement] = []
    if to_crop:
        calls.append(Requirement("pdf.render", _provider(config, "toolbox_pdf_provider")))
    if table_enrichment_calls_capability(
        manifest, config.document, readable=to_read
    ):
        calls.append(_inline_math_requirement(config))
    return calls


#: Method -> the Toolbox calls whose absence only degrades it (#848): the
#: method still runs, and the elements it could not serve keep their reason.
#: Resolved from the document and the run's config when evaluated, so the
#: report names only the calls the document will make (#859). A method here may
#: also declare a required call in ``METHOD_TOOLBOX_REQUIREMENTS`` (#1135):
#: that one rules it out, these only degrade it.
METHOD_OPTIONAL_CAPABILITIES: dict[str, OptionalCalls] = {
    # A picture's crop; without it the picture records crop_unavailable.
    "picture-description": _picture_description_calls,
    # The marking capability: optional, it degrades gracefully on an outage.
    # Without it the detection records `unavailable` and the prose keeps its
    # text; only contract, authority and cancellation errors fail the method.
    "inline-math-marker": _inline_math_marker_calls,
    # A formula region's crop; without it the region stays unclassified
    # (crop_unavailable) and takes the formula path.
    "formula-region-classifier": _formula_region_calls,
    # math.recognize degrades to the vision fallback; without pdf.render a
    # formula has no crop and records crop_unavailable.
    "formula-recognizer": _formula_recognizer_calls,
    # pdf.render only for a table read again; document.math.mark_inline for
    # the cells' inline math, recorded as unavailable without it.
    "table-enrichment": _table_enrichment_calls,
}


#: Roles of the methods without Toolbox requirements (#789); a method here
#: may still have optional capabilities (#848):
#: - ``transitional``: document computation still running in the core. Not a
#:   permanent allowance: ADR-0028 moves it to Toolbox capabilities (#804), and
#:   the method then moves to ``METHOD_TOOLBOX_REQUIREMENTS``;
#: - ``validation``: checks work done before planning; that work becomes a
#:   planned action (ADR-0029, #640 PR 2);
#: - ``symbolic``: a workflow decision that stays in the core.
LOCAL_ROLES = ("transitional", "validation", "symbolic")

#: Method -> (role, reason) for every method without required Toolbox calls
#: (it may have optional ones), so the catalogue cannot rule it out. An inventory of the current state, kept
#: complete by ``tests/test_toolbox_availability_gate.py``.
LOCAL_METHODS: dict[str, tuple[str, str]] = {
    # ``table-enrichment`` left this map with #1135: its table evidence is now
    # document.table.normalize@1, required (METHOD_TOOLBOX_REQUIREMENTS), so the
    # catalogue can rule it out. Its other Toolbox calls stay optional.
    # Moved from before planning into the plan (#640, M3). Its Toolbox calls
    # are optional (METHOD_OPTIONAL_CAPABILITIES).
    "formula-recognizer": ("transitional", "reads formula LaTeX, with the VisionAgent model as fallback"),
    # Moved from before planning into the plan (#640, M4). Its Toolbox call
    # is optional (METHOD_OPTIONAL_CAPABILITIES).
    "formula-region-classifier": ("transitional", "asks the VisionAgent model what a formula region holds"),
    # In the plan since #640 (M4b); the detection is document.math.mark_inline
    # since #1132, optional (METHOD_OPTIONAL_CAPABILITIES): its absence records
    # `unavailable`, so it is not required and the catalogue cannot rule it out.
    "inline-math-marker": ("transitional", "adopts the inline math marks of document.math.mark_inline"),
    "vision-description": ("validation", "the picture descriptions picture-description made"),
    "human-review": ("symbolic", "the terminal escalation"),
}

#: Methods with a cost but no handler: never available, so never planned.
NEVER_AVAILABLE_METHODS: dict[str, str] = {}


@dataclass(frozen=True)
class AvailabilityDecision:
    mode: str
    catalog_revision: str | None
    #: Requested methods the catalogue rules out, with the reasons.
    blocked: dict[str, list[str]] = field(default_factory=dict)
    catalog_error: str | None = None
    #: Requested method -> the ``(capability@version, provider)`` pairs it calls.
    requirements: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    #: The required pairs the snapshot offers; ``None`` offers them all.
    offered: list[tuple[str, str]] | None = None
    #: Requested method -> the optional ``(capability@version, provider)``
    #: pairs it will call for this document (#848, #859). When the document is
    #: known, a method that makes no optional call keeps its key with an empty
    #: list, so the metadata shows the report was filtered.
    optional: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    #: Requested methods that will run degraded, with the optional calls the
    #: snapshot lacks. When the document is known, a method is listed only
    #: when the document will make the call (#859). Whatever the mode, they
    #: are never ruled out.
    degraded: dict[str, list[str]] = field(default_factory=dict)
    #: Whether the optional-call report was filtered by the document (#859).
    #: ``False`` for a decision built without a manifest: its report is per
    #: method, so ``degraded`` names calls the document may not make. Only
    #: serialized when true, so a per-method checkpoint keeps its old metadata.
    document_filtered: bool = False
    #: Optional ``(capability@version, provider)`` pair -> the reasons the
    #: plan's snapshot lacked it (empty when offered), captured once for every
    #: optional call the configuration can make. This is the evidence a later
    #: replan or resume uses without reading the catalogue again (#996).
    optional_evidence: dict[tuple[str, str], list[str]] | None = None
    #: Why the optional report could not be completed, when evidence is
    #: missing or does not cover a later call. ``None`` means complete.
    report_partial_reason: str | None = None
    #: The decisions earlier plans of the run were made under, oldest first,
    #: each with the plan it explains and the failed methods that triggered
    #: the refresh (``planning.catalogue_refresh``, #940). Empty until a
    #: replan replaces the decision; only serialized when not empty.
    superseded: tuple[dict[str, Any], ...] = ()

    @property
    def enforced(self) -> bool:
        """Whether this decision's snapshot restricted the plan.

        True for ``enforce``, the only mode that reads the catalogue; a plan
        checkpoint from the former ``observe`` mode restores ``False`` so its
        metadata keeps describing what it assumed.
        """
        return self.mode == "enforce"

    @property
    def unavailable_methods(self) -> list[str]:
        """Methods to keep out of the plan by name: none since domain 2.4.

        The catalogue restricts the plan through :meth:`catalogue_facts`. A
        plan checkpoint from before 2.4 still carries its own list.
        """
        return []

    @property
    def offered_source(self) -> str:
        """Where the ``offered`` facts come from.

        ``catalogue_snapshot``: what the snapshot publishes (the default
        mode). ``assumed``: every requirement is offered whatever the snapshot
        says; only a plan checkpoint built under the former ``observe`` mode
        restores this. ``none``: no requirement to offer (``off``, or no
        Toolbox method).
        """
        if not self.requirements:
            return "none"
        return "assumed" if self.offered is None else "catalogue_snapshot"

    @property
    def assumed_runnable(self) -> list[str]:
        """Methods the snapshot rules out that the plan may still use.

        New decisions always take ``offered`` from the snapshot, so this is
        empty. A plan checkpoint built under the former ``observe`` mode keeps
        its assumed facts (``from_metadata``), and this names what it assumed.
        """
        return sorted(self.blocked) if self.offered is None else []

    def catalogue_facts(self) -> CatalogueFacts:
        """The decision as problem facts (domain 2.4)."""
        return CatalogueFacts(
            requirements={method: frozenset(pairs) for method, pairs in self.requirements.items()},
            offered=None if self.offered is None else frozenset(self.offered),
        )

    def to_metadata(self) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "mode": self.mode,
            "catalog_revision": self.catalog_revision,
            "catalog_error": self.catalog_error,
            "blocked_methods": self.blocked,
            "applied": self.enforced and bool(self.blocked),
            "requirements": {method: [list(pair) for pair in pairs] for method, pairs in self.requirements.items()},
            "offered": None if self.offered is None else [list(pair) for pair in self.offered],
            "offered_source": self.offered_source,
            "assumed_runnable_methods": self.assumed_runnable,
            "optional": {method: [list(pair) for pair in pairs] for method, pairs in self.optional.items()},
            "degraded_methods": self.degraded,
        }
        # Kept out when false, so a per-method decision keeps the metadata it
        # delivered before #859; absent means not filtered.
        if self.document_filtered:
            metadata["document_filtered"] = True
        # Kept out when absent, so a gate-off or pre-#996 decision keeps the
        # metadata (and the differential references) it delivered before.
        if self.optional_evidence is not None:
            metadata["optional_evidence"] = [
                [capability, provider, list(reasons)]
                for (capability, provider), reasons in sorted(
                    self.optional_evidence.items()
                )
            ]
        if self.report_partial_reason is not None:
            metadata["report_partial_reason"] = self.report_partial_reason
        if self.superseded:
            metadata["superseded_decisions"] = [dict(item) for item in self.superseded]
        return metadata

    @classmethod
    def from_metadata(cls, metadata: dict[str, Any], toolbox: ToolboxConfig) -> AvailabilityDecision:
        """The decision a plan was built under, from its checkpoint.

        A checkpoint without the mode gets the run's (``toolbox``); one from
        before domain 2.4 has no requirements, so its replans add no facts.
        A checkpoint built under the removed ``observe`` mode keeps ``mode``
        and ``offered: null``, so its replans keep offering every requirement
        (see :meth:`catalogue_facts`); deleting the plan checkpoint replans
        under the snapshot.
        """
        offered = metadata.get("offered")
        return cls(
            mode=str(metadata.get("mode") or gate_mode(toolbox)),
            catalog_revision=metadata.get("catalog_revision"),
            blocked=_restored_reasons(metadata.get("blocked_methods")),
            catalog_error=metadata.get("catalog_error"),
            requirements=_restored_pairs(metadata.get("requirements")),
            offered=None if offered is None else [(str(c), str(p)) for c, p in offered],
            # A checkpoint from before #848 has neither: nothing degraded on record.
            optional=_restored_pairs(metadata.get("optional")),
            degraded=_restored_reasons(metadata.get("degraded_methods")),
            # A checkpoint from before #859 has no flag: its report was per
            # method, so "may run degraded" is the accurate wording for it.
            document_filtered=bool(metadata.get("document_filtered", False)),
            optional_evidence=_restored_evidence(metadata.get("optional_evidence")),
            report_partial_reason=metadata.get("report_partial_reason"),
            superseded=tuple(dict(item) for item in metadata.get("superseded_decisions") or ()),
        )


def _restored_pairs(raw: dict[str, Any] | None) -> dict[str, list[tuple[str, str]]]:
    """Method -> ``(capability, provider)`` pairs, from a checkpoint's JSON."""
    return {
        str(method): [(str(capability), str(provider)) for capability, provider in pairs]
        for method, pairs in (raw or {}).items()
    }


def _restored_reasons(raw: dict[str, Any] | None) -> dict[str, list[str]]:
    """Method -> reasons, from a checkpoint's JSON."""
    return {str(method): [str(reason) for reason in reasons] for method, reasons in (raw or {}).items()}


def _restored_evidence(
    raw: list[list[Any]] | None,
) -> dict[tuple[str, str], list[str]] | None:
    """Optional pair -> missing reasons, from a checkpoint's JSON."""
    if raw is None:
        return None
    return {
        (str(capability), str(provider)): [str(reason) for reason in reasons]
        for capability, provider, reasons in raw
    }


def capability_ref(capability_id: str, version: int | None = None) -> str:
    """``capability_id@version``: the capability at an exact contract version.

    The version is the one the caller binds: a fragment binds it in its actions,
    a method requirement takes it from the SDK registry's default entry (#640).
    A capability outside the SDK allowlist has no version to bind; it keeps its
    bare id, and the check rules it out anyway.
    """
    spec = selected_capability(capability_id, version)
    return capability_id if spec is None else f"{capability_id}@{spec.contract_version}"


def gate_mode(toolbox: ToolboxConfig) -> str:
    """``toolbox.availability_gate``, or ``enforce`` for a value it does not know.

    The value is normalised (surrounding whitespace and case), so ``Off`` from
    a direct ``CoreConfig`` caller still means ``off``. ``observe`` was removed
    (#809): a deployment still configured with it gets the default mode, so the
    snapshot becomes the input. :func:`decide` warns once per unknown value;
    the fallback keeps a typo from silently disabling the fail-closed check.
    """
    mode = toolbox.availability_gate.strip().lower()
    return mode if mode in GATE_MODES else "enforce"


#: Raw gate values already reported, so a typo warns once per process instead
#: of on every document.
_WARNED_GATE_MODES: set[str] = set()


def _warn_unknown_gate_mode(raw: str) -> None:
    value = raw.strip().lower()
    if value in GATE_MODES or value in _WARNED_GATE_MODES:
        return
    _WARNED_GATE_MODES.add(value)
    if value == "observe":
        logger.warning(
            "TOOLBOX_AVAILABILITY_GATE=observe was removed (#809); using enforce"
        )
    else:
        logger.warning(
            "TOOLBOX_AVAILABILITY_GATE={!r} is not a known mode ({}); using enforce",
            raw,
            ", ".join(GATE_MODES),
        )


def requested_methods(manifest: ProcessingManifest) -> set[str]:
    """Methods the manifest may plan with."""
    return {
        method
        for obligation in manifest.obligations
        for method in obligation.admissible_methods
    }


def evaluate(
    methods: Iterable[str],
    snapshot: CatalogSnapshot | None,
    *,
    mode: str,
    config: CoreConfig,
    manifest: ProcessingManifest | None = None,
    catalog_error: str | None = None,
) -> AvailabilityDecision:
    """Which of ``methods`` cannot run against ``snapshot``, with ``config``'s
    providers, and which will run degraded (#848).

    ``manifest`` is the document the methods will run for: it filters the
    degradation report to the optional calls the document will make (#859),
    and sets :attr:`AvailabilityDecision.document_filtered`. Without it, every
    optional call is reported, because there is no document to filter by.

    ``mode`` is recorded in the decision and its metadata; the snapshot always
    decides what is offered. ``off`` is handled by :func:`decide`, which never
    calls this function: a caller that asks :func:`evaluate` for ``off`` would
    get catalogue facts the mode promises not to use, so it is refused.
    """
    # Read once: both passes below go over it, and a generator would leave
    # the second empty (#856 review).
    methods = sorted(set(methods))
    mode = mode.strip().lower()
    if mode == "off":
        raise ValueError("evaluate() does not handle the off mode; use decide()")
    # A caller that names the removed ``observe`` asks for the default: the
    # snapshot decides.
    mode = mode if mode in GATE_MODES else "enforce"
    blocked: dict[str, list[str]] = {}
    required: dict[str, list[tuple[str, str]]] = {}
    offered: set[tuple[str, str]] = set()
    optional, degraded = _optional_calls(methods, snapshot, config, manifest)
    evidence = _optional_evidence(snapshot, config)
    for method in methods:
        requirements = METHOD_TOOLBOX_REQUIREMENTS.get(method)
        if requirements is None:
            continue
        needed = requirements(config)
        required[method] = sorted({(capability_ref(item.capability_id, item.version), item.provider) for item in needed})
        offered.update(
            (capability_ref(item.capability_id, item.version), item.provider)
            for item in needed
            if not missing_requirements(snapshot, [item])
        )
        reasons = missing_requirements(snapshot, needed)
        if reasons:
            blocked[method] = reasons
    return AvailabilityDecision(
        mode=mode,
        catalog_revision=snapshot.revision if snapshot else None,
        blocked=blocked,
        catalog_error=catalog_error if snapshot is None else None,
        requirements=required,
        # The snapshot is the input: it decides what is offered.
        offered=sorted(offered),
        optional=optional,
        degraded=degraded,
        document_filtered=manifest is not None,
        optional_evidence=evidence,
    )


def _optional_calls(
    methods: Iterable[str],
    snapshot: CatalogSnapshot | None,
    config: CoreConfig,
    manifest: ProcessingManifest | None,
) -> tuple[dict[str, list[tuple[str, str]]], dict[str, list[str]]]:
    """Each requested method's optional calls for ``manifest``, and the ones
    ``snapshot`` lacks. Without a snapshot nothing is known, so nothing is
    reported degraded: the decision's ``catalog_error`` already says why.
    Without a manifest the calls are per method, not per document (#859)."""
    optional: dict[str, list[tuple[str, str]]] = {}
    degraded: dict[str, list[str]] = {}
    for method in sorted(set(methods)):
        calls = METHOD_OPTIONAL_CAPABILITIES.get(method)
        if calls is None:
            continue
        wanted = calls(manifest, config)
        optional[method] = sorted({(capability_ref(item.capability_id, item.version), item.provider) for item in wanted})
        if snapshot is not None and (reasons := missing_requirements(snapshot, wanted)):
            degraded[method] = reasons
    return optional, degraded


def _optional_evidence(
    snapshot: CatalogSnapshot | None, config: CoreConfig
) -> dict[tuple[str, str], list[str]] | None:
    """Every optional call the configuration can make -> why the snapshot lacks it.

    ``METHOD_OPTIONAL_CAPABILITIES`` is evaluated without a document, so the
    result includes calls the first manifest does not request yet. The empty
    list means the pair is offered. ``None`` means no snapshot was taken, so
    availability is unknown, not "unavailable".
    """
    if snapshot is None:
        return None
    wanted: dict[tuple[str, str], Requirement] = {}
    for calls in METHOD_OPTIONAL_CAPABILITIES.values():
        for item in calls(None, config):
            pair = (capability_ref(item.capability_id, item.version), item.provider)
            wanted.setdefault(pair, item)
    return {
        pair: missing_requirements(snapshot, [item])
        for pair, item in sorted(wanted.items())
    }


def _catalog_endpoint(toolbox: ToolboxConfig) -> ToolboxEndpoint:
    """The capability clients' primary endpoint, so the gate checks where they call.

    The same rule as the clients' (:func:`endpoints_from`). A URL the SDK
    cannot use is reported as an unavailable Toolbox, which the cache records
    like any failed read, so a misconfiguration degrades planning instead of
    failing the document.
    """
    try:
        return endpoints_from(toolbox.base_urls, toolbox.base_url)[0]
    except ValueError as exc:
        raise ToolboxProviderUnavailable(
            f"Toolbox catalogue endpoint is not usable: {exc}"
        ) from exc


async def _fetch(toolbox: ToolboxConfig) -> CatalogSnapshot:
    """The catalogue of the clients' primary endpoint, on the catalogue's budget.

    The primary is the first of ``TOOLBOX_BASE_URLS``, else
    ``TOOLBOX_BASE_URL``: the deployment every capability call goes to first,
    and the one the clients do not check themselves (they check a secondary's
    catalogue before failing over to it). There is deliberately no failover
    here: a secondary's snapshot would admit methods that execution still
    sends to the primary (#429). If the primary's catalogue cannot be read,
    the read fails and ``enforce`` fails closed. Each read has
    ``CATALOG_TIMEOUT_SECONDS`` per request and no retries; the cache's next
    refresh is the retry.
    """
    return await read_catalog(
        _catalog_endpoint(toolbox),
        timeout_seconds=CATALOG_TIMEOUT_SECONDS,
        api_key=toolbox.api_key,
    )


#: How many catalogue sources the process keeps a cache for. The service has
#: one; the bound only stops a process that sees many from keeping them all.
CATALOG_CACHES_MAX = 8

#: The API key's digest in a cache key: a salt per process, and enough rounds
#: for a key derivation (the digest is computed once per document).
_CREDENTIAL_SALT = secrets.token_bytes(16)
_CREDENTIAL_ROUNDS = 10_000

#: One cache per catalogue source and timing, least recently used first.
_caches: OrderedDict[tuple[str, str, int, int], CatalogCache] = OrderedDict()


def _source_key(toolbox: ToolboxConfig) -> tuple[str, str, int, int]:
    """What decides the snapshot: the primary endpoint, the key, the timings.

    The endpoint is the normalized primary, the only one the catalogue is
    read from, so equivalent spellings share a cache; an unusable URL keys on
    its text, and its cache records the error. The API key enters as a
    salted PBKDF2 digest with a salt drawn per process, so the key of the
    table holds no credential and its digest means nothing outside the
    process (the cache's reader still needs the key, and goes with the
    entry).
    """
    try:
        endpoint = endpoints_from(toolbox.base_urls, toolbox.base_url)[0].base_url
    except ValueError:
        endpoint = f"unusable:{toolbox.base_urls}|{toolbox.base_url}"
    credential = hashlib.pbkdf2_hmac(
        "sha256", toolbox.api_key.encode("utf-8"), _CREDENTIAL_SALT, _CREDENTIAL_ROUNDS
    ).hex()
    return (
        endpoint,
        credential,
        toolbox.catalog_refresh_seconds,
        toolbox.catalog_stale_seconds,
    )


def catalog_cache(toolbox: ToolboxConfig) -> CatalogCache:
    """The process-wide cache for ``toolbox``'s catalogue.

    Concurrent documents with the same primary endpoint, key and timings
    share one catalogue read. A run with another of these gets its own
    cache, so it never reads a snapshot taken from a deployment it does not
    call, or with a key it does not hold. At most ``CATALOG_CACHES_MAX``
    caches are kept; the least recently used one goes first.
    """
    key = _source_key(toolbox)
    cache = _caches.get(key)
    if cache is None:
        cache = _caches[key] = CatalogCache(
            lambda: _fetch(toolbox),
            refresh_seconds=toolbox.catalog_refresh_seconds,
            stale_seconds=toolbox.catalog_stale_seconds,
        )
        while len(_caches) > CATALOG_CACHES_MAX:
            _caches.popitem(last=False)
    else:
        _caches.move_to_end(key)
    return cache


async def decide(manifest: ProcessingManifest, config: CoreConfig) -> AvailabilityDecision:
    """Take the catalogue snapshot for one document and evaluate its methods,
    reporting the optional calls that document will make (#859)."""
    _warn_unknown_gate_mode(config.toolbox.availability_gate)
    mode = gate_mode(config.toolbox)
    methods = requested_methods(manifest)
    if mode == "off" or not methods & (set(METHOD_TOOLBOX_REQUIREMENTS) | set(METHOD_OPTIONAL_CAPABILITIES)):
        return AvailabilityDecision(mode=mode, catalog_revision=None)
    cache = catalog_cache(config.toolbox)
    snapshot = await cache.get()
    return evaluate(
        methods,
        snapshot,
        mode=mode,
        config=config,
        manifest=manifest,
        catalog_error=cache.last_error,
    )


__all__ = [
    "LOCAL_METHODS",
    "LOCAL_ROLES",
    "METHOD_OPTIONAL_CAPABILITIES",
    "METHOD_TOOLBOX_REQUIREMENTS",
    "NEVER_AVAILABLE_METHODS",
    "AvailabilityDecision",
    "catalog_cache",
    "decide",
    "capability_ref",
    "evaluate",
    "gate_mode",
    "log_decision",
    "requested_methods",
]


def log_decision(availability: AvailabilityDecision) -> None:
    """Log the methods a decision marks degraded or rules out."""
    if availability.degraded:
        # Optional calls (#848): the methods stay in the plan. With the
        # document known they will run degraded where it makes the missing
        # call (#859); a decision built without a manifest is per method, so
        # the call may not happen.
        wording = "will" if availability.document_filtered else "may"
        logger.warning(
            "Toolbox gate (catalogue {}): methods that {} run degraded — {}",
            availability.catalog_revision or "unavailable",
            wording,
            "; ".join(f"{method}: {', '.join(reasons)}" for method, reasons in availability.degraded.items()),
        )
    if not availability.blocked:
        return
    blocked = "; ".join(
        f"{method}: {', '.join(reasons)}"
        for method, reasons in availability.blocked.items()
    )
    # The gate only reports: the snapshot's facts already reached the problem,
    # so the planner chooses among the methods it marks runnable.
    logger.warning(
        "Toolbox gate (catalogue {}): methods the catalogue rules out — {}",
        availability.catalog_revision or "unavailable",
        blocked,
    )
