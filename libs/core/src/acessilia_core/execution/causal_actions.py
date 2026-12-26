"""The causal profile's actions, run through their capability bindings (#934 PR 3b).

A plan step of the causal profile names its binding (``capability@version``,
from the composition, ADR-0038); the executor resolves the handler by that
binding, never by the action's name (#1012). A handler receives the manifest
and the ids of the elements the step transforms, writes its result into the
manifest and says how the call went. It does not confirm the step's effect:
the executor observes the manifest afterwards and confirms it (ADR-0037).

The production registry has the pilot's readers (#934 PR 3c-2) and its
conversions (#934 PR 3b):

- ``pdf.render@3`` crops a formula's region and saves the crop as an artifact
  of the run's data directory, recorded as ``region_crop_ref``
  (``pipeline.enrichment.formula_evidence``), given where the source is and
  where crops go (:class:`FormulaSource`);
- ``math.recognize@2`` and ``vision.formula@1`` read a saved crop as LaTeX,
  folded into the formula as the legacy step records it. The vision reader is
  given as a port (:data:`FormulaVisionReader`;
  ``pipeline.enrichment.formula_readers.vision_formula_reader`` adapts the vision
  model); whether it is asked after math.recognize is the planner's decision,
  through the facts (a refusal of math.recognize leaves the crop to it) and
  the costs, not a sequence written here;
- ``math.convert@2`` and ``math.verbalize@2`` produce MathML and speech.

How a call went, per target:

- ``unavailable``: the capability is down (a Toolbox outage, an open vision
  breaker);
- ``declined``: it gave no result for a reason local to the target, recorded
  in the manifest so the action's preconditions no longer hold there: a
  reader's refusal, a formula the vision model read as a drawing, a box the
  renderer refused, a saved crop that is gone, a provider that failed on the
  crop. It is not evidence against the
  capability (the executor checks the precondition did go);
- ``failed``: an answer without a usable result, retried within the
  capability's failure budget (no answer from the model, a missing source).

A shutdown of the model runner while a reader runs interrupts the job
(:class:`CausalCallInterrupted`): it is neither a capability failure nor a
handler defect.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from acessilia_core.agents.model_calls import ModelCallClosed
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.config import CoreConfig, ToolboxConfig
from acessilia_core.hashing import file_sha256
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.enrichment.common import element_crop_page
from acessilia_core.pipeline.enrichment.formula_evidence import (
    CROP_REF,
    FormulaEvidence,
    crop_reference,
    crop_scope,
    forget_crop,
)
from acessilia_core.pipeline.enrichment.formula_readers import (
    CropReading,
    ReaderUnavailable,
    fold_vision_formula_reading,
    recognize_formula_crop,
    record_refusal,
)
from acessilia_core.pipeline.formula_conversions import document_variables
from acessilia_core.pipeline.handlers.common import write_atomic_artifact
from acessilia_core.pipeline.handlers.formula import convert_formula, verbalize_formula
from acessilia_core.pipeline.toolbox import _source_artifact_id, _toolbox_formula_crop
from acessilia_core.ports import RunPorts
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.toolbox import ToolboxError
from acessilia_sdk.toolbox.errors import (
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxUnsupportedMediaType,
)

ActionStatus = Literal["succeeded", "declined", "failed", "unavailable"]
#: The binding form a plan step carries (``CausalStep.binding``).
_BINDING = re.compile(r"[a-z][a-z0-9._-]*@[1-9][0-9]*")
#: What a handler made of one target.
_Made = Literal["produced", "declined", "failed"]


@dataclass(frozen=True)
class ActionOutcome:
    """How a capability call went (the statuses are those of the module docstring)."""

    status: ActionStatus
    message: str = ""


class CausalCallInterrupted(Exception):
    """The job must stop now (a shutdown): the executor lets it through, unrecorded."""


CausalActionHandler = Callable[[ProcessingManifest, tuple[str, ...]], ActionOutcome]


class CausalActionRegistry(Mapping[str, CausalActionHandler]):
    """Handlers by capability binding (``capability@version``), read-only once built."""

    def __init__(self, handlers: Mapping[str, CausalActionHandler] | None = None) -> None:
        for binding in handlers or {}:
            if not _BINDING.fullmatch(binding):
                raise ValueError(f"a handler is registered for capability@version (version >= 1), got {binding!r}")
        self._handlers: Mapping[str, CausalActionHandler] = MappingProxyType(dict(handlers or {}))

    def __getitem__(self, binding: str) -> CausalActionHandler:
        return self._handlers[binding]

    def __iter__(self) -> Iterator[str]:
        return iter(self._handlers)

    def __len__(self) -> int:
        return len(self._handlers)

    def refs(self) -> frozenset[str]:
        """The capability refs that have a handler."""
        return frozenset(self._handlers)


#: The vision model as a formula reader: the crop and its page, to the model's
#: answer, ``None`` without one; raises ``ReaderUnavailable`` when it cannot serve.
FormulaVisionReader = Callable[[bytes, int], VisionOutput | None]


class FormulaSourceMismatch(RuntimeError):
    """The file the pilot would crop from is not the document the manifest describes."""


@dataclass(frozen=True)
class FormulaSource:
    """What ``pdf.render`` crops from, and where the crops are saved."""

    source_file: Path
    data_dir: Path

    @classmethod
    def bound(cls, manifest: ProcessingManifest, source_file: Path, data_dir: Path) -> FormulaSource:
        """The source of ``manifest``, once ``source_file`` is the document it records (#1053).

        Crops and refusals are bound to ``manifest.source.sha256``; cropping
        another file would record evidence about a document the manifest is
        not about. Checked once, before the first render; a source file that
        is missing or cannot be read is a mismatch too, with its cause.
        """
        expected = manifest.source.sha256
        if not expected:
            raise FormulaSourceMismatch("the manifest records no source digest to check the source file against")
        try:
            actual = file_sha256(source_file)
        except OSError as exc:
            raise FormulaSourceMismatch(f"the source file {source_file} cannot be read: {exc}") from exc
        if actual != expected:
            raise FormulaSourceMismatch(
                f"{source_file.name} has digest {actual}, but the manifest is about the document {expected}"
            )
        return cls(source_file, data_dir)


def _each_formula(
    manifest: ProcessingManifest,
    element_ids: tuple[str, ...],
    act: Callable[[ManifestElement], _Made],
    what: str,
) -> ActionOutcome:
    """Run ``act`` on each formula of the step.

    ``succeeded`` when every one produced; ``declined`` when the others were
    declined; ``failed`` when any failed.
    """
    formulas = {element.id: element for element in manifest.elements if element.type == "formula"}
    missing = [element_id for element_id in element_ids if element_id not in formulas]
    if missing:
        return ActionOutcome("failed", f"no formula {missing} in the manifest")
    made: list[_Made] = []
    for element_id in element_ids:
        try:
            made.append(act(formulas[element_id]))
        except (MathCapabilityUnavailable, ReaderUnavailable) as exc:
            return ActionOutcome("unavailable", f"{what}: {exc.reason}")
    produced = made.count("produced")
    message = f"{what}: {produced} of {len(element_ids)} produced"
    if "failed" in made:
        return ActionOutcome("failed", message)
    return ActionOutcome("succeeded" if produced == len(made) else "declined", message)


def _per_formula(
    produce: Callable[[ManifestElement, frozenset[str]], str], what: str
) -> CausalActionHandler:
    """A handler that runs ``produce`` on each formula of the step."""

    def handler(manifest: ProcessingManifest, element_ids: tuple[str, ...]) -> ActionOutcome:
        variables = document_variables(manifest)
        return _each_formula(
            manifest, element_ids, lambda element: "produced" if produce(element, variables) else "failed", what
        )

    return handler


def _render_crops(source: FormulaSource, config: CoreConfig) -> CausalActionHandler:
    """``pdf.render@3``: crop each formula's region, save it as a content-addressed artifact,
    and record it: ``region_crop_ref`` (``formula_evidence``) and the legacy ``region_crop``.

    No crop of a box (a sliver, a box or source the Toolbox refuses) is
    declined and recorded, so the region is not rendered again; a source that
    cannot be read fails, within the budget; any other Toolbox error is an
    outage.
    """

    def crop(manifest: ProcessingManifest, element: ManifestElement) -> _Made:
        provenance = element.provenance[0] if element.provenance else None
        try:
            result = _toolbox_formula_crop(
                source.source_file,
                element_crop_page(element, element.page_number),
                provenance.bbox if provenance is not None else None,
                media_type=manifest.source.media_type,
                artifact_id=_source_artifact_id(manifest),
                toolbox=config.toolbox,
            )
        except (ToolboxInvalidInput, ToolboxUnsupportedMediaType, ValueError) as exc:
            record_refusal(element, "pdf.render", {"reason": f"{type(exc).__name__}: {exc}"}, manifest.source.sha256)
            return "declined"
        except OSError as exc:
            logger.warning("Formula crop failed for {}: {}", element.id, exc)
            return "failed"
        except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
            # Cancellation is a terminal outcome (ADR-0035), and a contract
            # violation on the render's own output is not an outage
            # (ADR-0040): wrapping either as ReaderUnavailable would report
            # "unavailable" and withdraw pdf.render from the causal
            # catalogue for the rest of the job. Propagates unconditionally
            # instead.
            raise
        except ToolboxError as exc:
            raise ReaderUnavailable(f"{type(exc).__name__}: {exc}") from exc
        if not result.image:
            record_refusal(element, "pdf.render", {"reason": result.reason or "no crop"}, manifest.source.sha256)
            return "declined"
        scope = crop_scope(manifest.source.sha256, element.id)
        saved = write_atomic_artifact(
            result.image, category="regions", scope=scope, kind="formula-crop", suffix="png",
            media_type="image/png", data_dir=source.data_dir,
        )
        element.metadata["region_crop"] = saved.path
        element.metadata[CROP_REF] = crop_reference(
            element, artifact_id=saved.id, path=Path(saved.path).relative_to(source.data_dir).as_posix(),
            sha256=saved.sha256 or hashlib.sha256(result.image).hexdigest(), source_sha256=manifest.source.sha256,
        )
        return "produced"

    def handler(manifest: ProcessingManifest, element_ids: tuple[str, ...]) -> ActionOutcome:
        return _each_formula(manifest, element_ids, lambda element: crop(manifest, element), "crop")

    return handler


#: A crop larger than this is not read: no formula crop is that large.
MAX_CROP_BYTES = 32 * 1024 * 1024


def _read_crop(data_dir: Path, ref: dict[str, object]) -> tuple[bytes | None, str]:
    """The crop's bytes if they are the recorded artifact, else ``None`` and why.

    The path is resolved inside the data directory (a symbolic link out of it
    is refused) and the bytes must have the recorded digest. Every expected
    failure of a path from the manifest (a NUL byte, a link loop, a missing
    file) is a crop that cannot be read, never an error of the handler.
    """
    try:
        root = data_dir.resolve()
        path = (root / str(ref["path"])).resolve()
        if not path.is_relative_to(root):
            return None, "outside the data directory"
        if path.stat().st_size > MAX_CROP_BYTES:
            return None, "larger than a formula crop"
        content = path.read_bytes()
    except (OSError, ValueError, RuntimeError) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    if hashlib.sha256(content).hexdigest() != ref["sha256"]:
        return None, "its digest does not match"
    return content, ""


def _saved_crop(manifest: ProcessingManifest, element: ManifestElement, data_dir: Path) -> bytes | None:
    """The formula's crop, checked against its reference (#1048); else ``None``, and the crop is forgotten.

    The reference must still be about this formula (``formula_evidence``) and
    the bytes must be the recorded artifact (``_read_crop``). A crop that
    fails is forgotten, so the region is cropped again.
    """
    ref = FormulaEvidence.of(element, manifest.source.sha256).crop
    content, problem = (None, "no current crop reference") if ref is None else _read_crop(data_dir, ref)
    if content is not None:
        return content
    logger.warning("Formula crop of {} forgotten: {}", element.id, problem)
    forget_crop(element)
    return None


#: What a reader's answer is for the step: only a recognition produces; no
#: answer is retried; a refusal, a drawing, a lost crop or a provider that failed
#: on this crop is local to the target.
_READ: dict[CropReading, _Made] = {
    "recognized": "produced", "refused": "declined", "reclassified": "declined",
    "provider-failed": "declined", "unanswered": "failed",
}


def _reader(
    read: Callable[[ProcessingManifest, ManifestElement, bytes, int], CropReading], what: str, data_dir: Path
) -> CausalActionHandler:
    """A handler that reads each formula's saved crop, from the run's data directory."""

    def act(manifest: ProcessingManifest, element: ManifestElement) -> _Made:
        image = _saved_crop(manifest, element, data_dir)
        if image is None:
            return "declined"
        return _READ[read(manifest, element, image, element_crop_page(element, element.page_number))]

    def handler(manifest: ProcessingManifest, element_ids: tuple[str, ...]) -> ActionOutcome:
        return _each_formula(manifest, element_ids, lambda element: act(manifest, element), what)

    return handler


def _vision_reading(
    reader: FormulaVisionReader, toolbox: ToolboxConfig, agreement_min: float, ports: RunPorts | None
) -> Callable[[ProcessingManifest, ManifestElement, bytes, int], CropReading]:
    """The vision reader folded into the formula; a shutdown of the runner interrupts the job."""

    def read(manifest: ProcessingManifest, element: ManifestElement, image: bytes, page: int) -> CropReading:
        try:
            output = reader(image, page)
        except ModelCallClosed as exc:
            raise CausalCallInterrupted(f"the model runner closed: {exc}") from exc
        if output is None:
            return "unanswered"
        return fold_vision_formula_reading(
            manifest, element, image, page, output, toolbox=toolbox, agreement_min=agreement_min, ports=ports
        )

    return read


def formula_action_registry(
    config: CoreConfig,
    *,
    source: FormulaSource | None = None,
    vision: FormulaVisionReader | None = None,
    ports: RunPorts | None = None,
) -> CausalActionRegistry:
    """The pilot's production handlers, calling the run's Toolbox.

    The crop actions need a ``source``: ``pdf.render@3`` crops from it, and
    ``math.recognize@2`` and ``vision.formula@1`` read the crops in its data
    directory (``vision.formula@1`` also needs a ``vision`` reader). A
    capability without a handler is not offered (``execution.causal_loop``).
    ``ports`` journals the check of the vision model's reading.
    """
    agreement_min = config.document.formula_text_agreement_min
    handlers: dict[str, CausalActionHandler] = {
        "math.convert@2": _per_formula(
            lambda element, variables: convert_formula(element, variables, toolbox=config.toolbox), "MathML"
        ),
        "math.verbalize@2": _per_formula(
            lambda element, variables: verbalize_formula(element, variables, toolbox=config.toolbox), "speech"
        ),
    }
    if source is not None:
        handlers["pdf.render@3"] = _render_crops(source, config)
        handlers["math.recognize@2"] = _reader(
            lambda manifest, element, image, page: recognize_formula_crop(
                element, image, page, toolbox=config.toolbox, agreement_min=agreement_min,
                source_sha256=manifest.source.sha256,
            ),
            "LaTeX",
            source.data_dir,
        )
        if vision is not None:
            handlers["vision.formula@1"] = _reader(
                _vision_reading(vision, config.toolbox, agreement_min, ports), "LaTeX by vision", source.data_dir
            )
    return CausalActionRegistry(handlers)
