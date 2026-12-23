"""Client for ``math.recognize``, ``math.convert`` and ``math.verbalize``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.capabilities import provider_default
from acessilia_sdk.toolbox.client import ToolboxCapabilityClient
from acessilia_sdk.toolbox.errors import (
    ToolboxContractViolation,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.results import (
    LatexResult,
    MathmlResult,
    VerbalizedResult,
    read_document,
    read_result,
)

RECOGNIZE_CAPABILITY = "math.recognize"
CONVERT_CAPABILITY = "math.convert"
VERBALIZE_CAPABILITY = "math.verbalize"
#: ``math.recognize@1``: an image (by reference or upload) in, one
#: ``artifact/latex@1`` document per provider out, no outcome and no
#: provenance. Every caller that does not ask for version 2 keeps using it.
RECOGNIZE_V1_VERSION = 1
#: ``math.recognize@2``: the image by artifact reference, an explicit outcome,
#: ranked candidates with their text-layer agreement, the separated equation
#: number and the provenance that produced them (``artifact/math-recognition-result@2``).
RECOGNIZE_V2_VERSION = 2
#: The two outcomes ``math.recognize@2`` publishes. Neither is an error and
#: neither is inferred from the other.
RECOGNIZE_RECOGNIZED = "recognized"
RECOGNIZE_LEGITIMATE_ABSENCE = "legitimate_absence"
RECOGNIZE_OUTCOMES = frozenset({RECOGNIZE_RECOGNIZED, RECOGNIZE_LEGITIMATE_ABSENCE})
#: ``contract`` of the ``math.recognize@2`` result document.
RECOGNIZE_V2_CONTRACT = "math-recognition@2"
#: The published ``recognition_mode`` enum of the @2 provenance. The
#: caller's own modes (``crop_only``, ``vlm_fallback``) never appear here.
RECOGNIZE_RECOGNITION_MODES = frozenset({"remote_ocr", "cache_only"})
#: ``candidates.maxItems`` of the published @2 result schema.
RECOGNIZE_MAX_CANDIDATES = 16
_ROOT_FIELDS = frozenset(
    {
        "contract",
        "outcome",
        "target",
        "candidates",
        "equation_number",
        "provenance",
    }
)
_CANDIDATE_FIELDS = frozenset({"latex", "confidence", "text_layer_agreement"})
_EQUATION_NUMBER_FIELDS = frozenset({"label", "stripped_latex"})
_PROVENANCE_FIELDS = frozenset(
    {
        "capability",
        "capability_version",
        "provider",
        "provider_version",
        "docstruct_version",
        "cache_hit",
        "recognition_mode",
    }
)
_TARGET_FIELDS = frozenset(
    {
        "document_id",
        "revision",
        "page",
        "bbox",
        "media_type",
        "scale",
        "input_digest",
    }
)


def _latex_upload(latex: str) -> tuple[str, bytes, str]:
    return ("formula.tex", latex.encode("utf-8"), "text/plain")


#: The key of ``math.convert``'s answer that holds each direction's result.
DIRECTION_KEYS = {"latex-to-mathml": "mathml", "mathml-to-latex": "latex"}


def _answer_text(envelope: Any, key: str, capability: str) -> str:
    """The ``key`` of the answer's document; ``""`` when absent.

    Anything outside the contract raises :class:`ToolboxContractViolation`
    rather than passing for a formula without that text (a silent degradation).
    """
    document = envelope.get("document") if isinstance(envelope, dict) else None
    if not isinstance(document, dict):
        raise ToolboxContractViolation(
            f"{capability} answered without a document object: {type(document).__name__}"
        )
    value = document.get(key, "")
    if not isinstance(value, str):
        raise ToolboxContractViolation(
            f"{capability} answered a {key!r} that is not text: {type(value).__name__}"
        )
    return value


def conversion_text(envelope: Any, direction: str = "latex-to-mathml") -> str:
    """The converted text of a ``math.convert`` answer, read by ``direction``.

    ``latex-to-mathml`` reads the answer's ``mathml``, ``mathml-to-latex`` its
    ``latex``; any other direction is a ``ValueError``, before anything is
    read. An absent key is ``""``; an answer outside the contract -- no
    document object, or a value that is not text -- raises
    :class:`ToolboxContractViolation`, never a silent empty text.
    """
    if direction not in DIRECTION_KEYS:
        raise ValueError(
            f"direction must be one of {sorted(DIRECTION_KEYS)}, not {direction!r}"
        )
    return _answer_text(envelope, DIRECTION_KEYS[direction], CONVERT_CAPABILITY)


def verbalization_text(envelope: Any) -> str:
    """The spoken text of a ``math.verbalize`` answer, read like ``conversion_text``."""
    return _answer_text(envelope, "verbalized", VERBALIZE_CAPABILITY)


def recognized_formulas(document: Any) -> list[dict[str, Any]]:
    """The formulas of a ``math.recognize`` document, as a list.

    ``math.recognize@1`` providers answer in two shapes. The chip models
    (``pp-formulanet``, ``rapid-latex-ocr``) follow ``artifact/latex@1``: one
    expression, ``{latex, confidence?, bbox?}``. ``docling-math`` lists the
    formulas of a page, ``{formulas: [{latex, confidence, page, bbox}], ...}``.
    Reading only the list made every chip-model answer look like "nothing
    recognized", so both shapes become the list. In both, an entry without a
    non-empty ``latex`` is not a formula and is left out.
    """
    if not isinstance(document, dict):
        return []
    formulas = document.get("formulas")
    if isinstance(formulas, list):
        return [f for f in formulas if isinstance(f, dict) and _has_latex(f)]
    if _has_latex(document):
        return [
            {
                key: document[key]
                for key in ("latex", "confidence", "page", "bbox")
                if key in document
            }
        ]
    return []


def _has_latex(entry: dict[str, Any]) -> bool:
    latex = entry.get("latex")
    return isinstance(latex, str) and bool(latex.strip())


@dataclass(frozen=True)
class RecognitionCandidate:
    """One ranked reading of the region (``math.recognize@2``).

    ``confidence`` is the provider's own score, ``None`` when it reports none.
    ``text_layer_agreement`` compares the candidate with the ``text_layer_hint``
    the request sent, and is ``None`` when the request sent none or when either
    side has no visible symbol: the absence of an observation, never a
    disagreement. Whether an agreement is high enough to accept the reading is
    the caller's threshold.
    """

    latex: str
    confidence: float | None
    text_layer_agreement: float | None


@dataclass(frozen=True)
class RecognitionProvenance:
    """What produced a ``math.recognize@2`` result.

    ``recognition_mode`` is the capability's own: ``remote_ocr`` for a reading
    the provider made, ``cache_only`` for a stored document served instead.
    The caller's own modes (a crop-only read, a vision fallback) are the
    caller's execution evidence and never come from here.
    """

    capability: str
    capability_version: int
    provider: str
    provider_version: str
    docstruct_version: str
    cache_hit: bool
    recognition_mode: str


@dataclass(frozen=True)
class MathRecognition:
    """The ``artifact/math-recognition-result@2`` document, as read.

    ``outcome`` is ``recognized`` (``candidates`` holds at least one reading)
    or ``legitimate_absence`` (no candidate, and the provider said so
    explicitly). ``equation_number`` is ``{"label", "stripped_latex"}``: the
    number the provider separated from the reading and the reading without it,
    both empty for ``legitimate_absence``. ``target`` echoes the requested
    region and is ``None`` when the request carried none.
    """

    outcome: str
    candidates: tuple[RecognitionCandidate, ...]
    equation_number: dict[str, str]
    provenance: RecognitionProvenance
    target: dict[str, Any] | None = None

    @property
    def recognized(self) -> bool:
        """Whether the region holds a formula, as the provider stated."""
        return self.outcome == RECOGNIZE_RECOGNIZED


class ToolboxMathClient(ToolboxCapabilityClient):
    """Formulas: recognize them in images (LaTeX), convert LaTeX and MathML,
    and verbalize LaTeX as natural language.

    ``provider`` is the recognition provider of ``math.recognize@1``;
    ``recognize_v2_provider`` is the one of ``math.recognize@2``, which the
    capability binds to a single provider and keeps on its own configuration
    key so choosing it cannot move the version-1 default. Text
    transformations (``convert``, ``verbalize``) use ``transform_provider``,
    by default the ``toolbox_math_provider`` registry default.
    """

    provider_key = "toolbox_math_recognize_provider"

    def __init__(
        self,
        *,
        transform_provider: str | None = None,
        recognize_v2_provider: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.transform_provider = transform_provider or provider_default(
            "toolbox_math_provider"
        )
        self.recognize_v2_provider = recognize_v2_provider or provider_default(
            "toolbox_math_recognize_v2_provider"
        )

    async def recognize(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        language: str = "pt-BR",
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """``POST /v1/capabilities/math.recognize:execute``.

        Returns the response envelope. Its ``document`` depends on the
        provider: ``artifact/latex@1`` (``pp-formulanet``, ``rapid-latex-ocr``)
        holds one expression, ``{latex, confidence?, bbox?}``; ``docling-math``
        holds ``formulas`` ({latex, confidence, page, bbox}), ``formula_count``
        and ``raw_text``. :func:`recognized_formulas` reads both as a list.
        """
        return await self._execute(
            RECOGNIZE_CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            language=language,
            no_cache=use_remote_cache is False,
        )

    async def recognize_v2(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        region_target: dict[str, Any] | None = None,
        text_layer_hint: str | None = None,
        separate_equation_number: bool = True,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """``POST /v1/capabilities/math.recognize:execute`` at version 2.

        The image travels as ``artifact_id`` (ordinarily the artifact a
        ``pdf.render@3`` returned) or, for a caller that only holds bytes, as
        an upload; this version never takes image bytes in an inline document,
        so a client that has the reference never downloads and re-uploads the
        render. ``region_target`` (document, revision, page, bbox, scale,
        input_digest), ``text_layer_hint`` and ``separate_equation_number`` are
        the optional parameters of the capability. Returns the response
        envelope; :func:`recognition_document` reads its document.
        """
        parameters: dict[str, Any] = {
            "separate_equation_number": separate_equation_number
        }
        if region_target is not None:
            parameters["region_target"] = region_target
        if text_layer_hint is not None:
            parameters["text_layer_hint"] = text_layer_hint
        return await self._execute(
            RECOGNIZE_CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            provider=self.recognize_v2_provider,
            parameters=parameters,
            no_cache=use_remote_cache is False,
            version=RECOGNIZE_V2_VERSION,
        )

    async def recognize_v2_result(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        region_target: dict[str, Any] | None = None,
        text_layer_hint: str | None = None,
        separate_equation_number: bool = True,
        use_remote_cache: bool | None = None,
    ) -> MathRecognition:
        """Typed, validated result of :meth:`recognize_v2`.

        Raises :class:`ToolboxProviderOutputInvalid` for an answer outside the
        published contract: an unknown outcome, ``recognized`` without a
        candidate or with an empty reading, ``legitimate_absence`` carrying
        candidates or an equation number, or an incomplete provenance. None of
        those may be read as "no formula".
        """
        return recognition_document(
            await self.recognize_v2(
                file_path=file_path,
                artifact_id=artifact_id,
                region_target=region_target,
                text_layer_hint=text_layer_hint,
                separate_equation_number=separate_equation_number,
                use_remote_cache=use_remote_cache,
            )
        )

    async def convert(
        self,
        latex: str,
        *,
        direction: str = "latex-to-mathml",
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """``POST /v1/capabilities/math.convert:execute``.

        The formula is sent as a ``text/plain`` file; ``direction`` is
        ``latex-to-mathml`` or ``mathml-to-latex``. Returns the response
        envelope; its ``document`` holds ``latex``, ``mathml`` and
        ``direction``.
        """
        return await self._execute(
            CONVERT_CAPABILITY,
            provider=self.transform_provider,
            upload=_latex_upload(latex),
            parameters={"direction": direction},
            no_cache=use_remote_cache is False,
        )

    async def verbalize(
        self,
        latex: str,
        *,
        language: str = "pt-BR",
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """``POST /v1/capabilities/math.verbalize:execute``.

        The formula is sent as a ``text/plain`` file. Returns the response
        envelope; its ``document`` holds ``latex``, ``verbalized`` and
        ``language``.
        """
        return await self._execute(
            VERBALIZE_CAPABILITY,
            provider=self.transform_provider,
            upload=_latex_upload(latex),
            language=language,
            no_cache=use_remote_cache is False,
        )

    async def recognize_result(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        language: str = "pt-BR",
        use_remote_cache: bool | None = None,
    ) -> list[LatexResult]:
        """Typed published result of :meth:`recognize`; raw compatibility is unchanged."""
        result = await self.recognize(
            file_path=file_path,
            artifact_id=artifact_id,
            language=language,
            use_remote_cache=use_remote_cache,
        )
        if not isinstance(result, dict) or not isinstance(result.get("document"), dict):
            raise ToolboxContractViolation(
                f"{RECOGNIZE_CAPABILITY} response has no document object"
            )
        document = result["document"]
        if isinstance(document.get("formulas"), list):
            return [
                read_result(item, LatexResult) for item in recognized_formulas(document)
            ]
        return [read_result(document, LatexResult)]

    async def convert_result(
        self,
        latex: str,
        *,
        direction: str = "latex-to-mathml",
        use_remote_cache: bool | None = None,
    ) -> MathmlResult:
        """Typed published result of :meth:`convert`; raw compatibility is unchanged."""
        return read_document(
            await self.convert(
                latex=latex,
                direction=direction,
                use_remote_cache=use_remote_cache,
            ),
            MathmlResult,
        )

    async def verbalize_result(
        self,
        latex: str,
        *,
        language: str = "pt-BR",
        use_remote_cache: bool | None = None,
    ) -> VerbalizedResult:
        """Typed published result of :meth:`verbalize`; raw compatibility is unchanged."""
        return read_document(
            await self.verbalize(
                latex=latex,
                language=language,
                use_remote_cache=use_remote_cache,
            ),
            VerbalizedResult,
        )


def _percentage(value: Any, field: str) -> float | None:
    """A 0..1 score of a ``math.recognize@2`` candidate, or ``None``."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported a "
            f"{field!r} that is not a number: {type(value).__name__}"
        )
    if not 0 <= value <= 1:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported "
            f"{field}={value!r}, outside 0..1"
        )
    return float(value)


def _unexpected_fields(
    entry: dict[str, Any], allowed: frozenset[str], where: str
) -> None:
    """Refuse the fields the published schema closes ``where`` against."""
    extra = set(entry) - allowed
    if extra:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported unexpected "
            f"{where} field(s): {sorted(extra, key=repr)}"
        )


def _candidate(entry: Any) -> RecognitionCandidate:
    if not isinstance(entry, dict):
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported a candidate "
            f"that is not an object: {type(entry).__name__}"
        )
    _unexpected_fields(entry, _CANDIDATE_FIELDS, "candidate")
    latex = entry.get("latex")
    if not isinstance(latex, str) or not latex.strip():
        # An empty reading is not an absence: only an explicit outcome is.
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported a candidate "
            "without LaTeX"
        )
    return RecognitionCandidate(
        latex=latex,
        confidence=_percentage(entry.get("confidence"), "confidence"),
        text_layer_agreement=_percentage(
            entry.get("text_layer_agreement"), "text_layer_agreement"
        ),
    )


def _provenance(document: Any) -> RecognitionProvenance:
    if not isinstance(document, dict):
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported no provenance"
        )
    _unexpected_fields(document, _PROVENANCE_FIELDS, "provenance")
    expected = {
        "capability": str,
        "capability_version": int,
        "provider": str,
        "provider_version": str,
        "docstruct_version": str,
        "cache_hit": bool,
        "recognition_mode": str,
    }
    for field, kind in expected.items():
        value = document.get(field)
        if isinstance(value, bool) and kind is int:
            raise ToolboxProviderOutputInvalid(
                f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported a boolean "
                f"{field!r}"
            )
        if not isinstance(value, kind):
            raise ToolboxProviderOutputInvalid(
                f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported "
                f"{field}={value!r}, not a {kind.__name__}"
            )
    if document["capability"] != RECOGNIZE_CAPABILITY:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} provenance names "
            f"{document['capability']!r}"
        )
    if document["capability_version"] != RECOGNIZE_V2_VERSION:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} provenance names "
            f"version {document['capability_version']!r}"
        )
    if document["recognition_mode"] not in RECOGNIZE_RECOGNITION_MODES:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} provenance names "
            f"recognition_mode {document['recognition_mode']!r}, not one of "
            f"{sorted(RECOGNIZE_RECOGNITION_MODES)}"
        )
    return RecognitionProvenance(
        capability=document["capability"],
        capability_version=document["capability_version"],
        provider=document["provider"],
        provider_version=document["provider_version"],
        docstruct_version=document["docstruct_version"],
        cache_hit=document["cache_hit"],
        recognition_mode=document["recognition_mode"],
    )


def _equation_number(document: Any) -> dict[str, str]:
    if not isinstance(document, dict):
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported no "
            "equation_number"
        )
    _unexpected_fields(document, _EQUATION_NUMBER_FIELDS, "equation_number")
    label, stripped = document.get("label"), document.get("stripped_latex")
    if not isinstance(label, str) or not isinstance(stripped, str):
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported an "
            f"equation_number that is not text: {document!r}"
        )
    return {"label": label, "stripped_latex": stripped}


def recognition_document(envelope: Any) -> MathRecognition:
    """Read and validate a ``math.recognize@2`` answer.

    ``envelope`` is the whole execute response. Anything outside the published
    contract -- an unknown outcome, ``recognized`` without a ranked candidate,
    ``legitimate_absence`` carrying candidates or an equation number, an
    incomplete provenance -- raises :class:`ToolboxProviderOutputInvalid`,
    which is the SDK's class for a provider that broke its own contract. An
    empty LaTeX is never read as an absence: only the explicit
    ``legitimate_absence`` outcome is, which is what makes the two
    distinguishable for the caller.
    """
    if not isinstance(envelope, dict) or "document" not in envelope:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} answered without a document"
        )
    return recognition_payload(envelope["document"])


def recognition_payload(document: Any) -> MathRecognition:
    """Read and validate a ``math.recognize@2`` result document on its own.

    The document form of :func:`recognition_document`, for a caller that holds
    the result without the execute envelope around it (a retained outcome).
    """
    if not isinstance(document, dict):
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} document is a "
            f"{type(document).__name__}, not an object"
        )
    _unexpected_fields(document, _ROOT_FIELDS, "root")
    if document.get("contract") != RECOGNIZE_V2_CONTRACT:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} answered contract "
            f"{document.get('contract')!r}, not {RECOGNIZE_V2_CONTRACT!r}"
        )
    outcome = document.get("outcome")
    if outcome not in RECOGNIZE_OUTCOMES:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported outcome "
            f"{outcome!r}, not one of {sorted(RECOGNIZE_OUTCOMES)}"
        )
    raw_candidates = document.get("candidates")
    if not isinstance(raw_candidates, list):
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported no candidates list"
        )
    if len(raw_candidates) > RECOGNIZE_MAX_CANDIDATES:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported "
            f"{len(raw_candidates)} candidates, more than the published "
            f"maximum of {RECOGNIZE_MAX_CANDIDATES}"
        )
    candidates = tuple(_candidate(entry) for entry in raw_candidates)
    equation_number = _equation_number(document.get("equation_number"))
    if outcome == RECOGNIZE_RECOGNIZED:
        if not candidates:
            raise ToolboxProviderOutputInvalid(
                f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported "
                f"{outcome} without a candidate"
            )
    elif candidates or equation_number["label"] or equation_number["stripped_latex"]:
        raise ToolboxProviderOutputInvalid(
            f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported "
            f"{outcome} with candidates or an equation number"
        )
    target: dict[str, Any] | None = None
    if "target" in document:
        raw_target = document["target"]
        if raw_target is None:
            # The schema allows target to be absent, never null.
            raise ToolboxProviderOutputInvalid(
                f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported a null "
                "target"
            )
        if not isinstance(raw_target, dict):
            raise ToolboxProviderOutputInvalid(
                f"{RECOGNIZE_CAPABILITY}@{RECOGNIZE_V2_VERSION} reported a target "
                f"that is not an object: {type(raw_target).__name__}"
            )
        _unexpected_fields(raw_target, _TARGET_FIELDS, "target")
        target = raw_target
    return MathRecognition(
        outcome=outcome,
        candidates=candidates,
        equation_number=equation_number,
        provenance=_provenance(document.get("provenance")),
        target=target,
    )


__all__ = [
    "CONVERT_CAPABILITY",
    "DIRECTION_KEYS",
    "RECOGNIZE_CAPABILITY",
    "RECOGNIZE_LEGITIMATE_ABSENCE",
    "RECOGNIZE_MAX_CANDIDATES",
    "RECOGNIZE_OUTCOMES",
    "RECOGNIZE_RECOGNITION_MODES",
    "RECOGNIZE_RECOGNIZED",
    "RECOGNIZE_V1_VERSION",
    "RECOGNIZE_V2_CONTRACT",
    "RECOGNIZE_V2_VERSION",
    "VERBALIZE_CAPABILITY",
    "MathRecognition",
    "RecognitionCandidate",
    "RecognitionProvenance",
    "ToolboxMathClient",
    "conversion_text",
    "recognized_formulas",
    "recognition_document",
    "recognition_payload",
    "verbalization_text",
]
