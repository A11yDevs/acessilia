"""The causal profile's actions, run through their capability bindings (#934 PR 3b).

A plan step of the causal profile names its binding (``capability@version``,
from the composition, ADR-0038); the executor resolves the handler by that
binding, never by the action's name (#1012). A handler receives the manifest
and the ids of the elements the step transforms, writes its result into the
manifest and says how the call went. It does not confirm the step's effect:
the executor observes the manifest afterwards and confirms it (ADR-0037).

The production registry has the conversion (``math.convert@1``) and the
speech (``math.verbalize@1``) of the formula pilot. Recognition
(``math.recognize@1``) has no handler yet: the legacy step adds the vision
fallback, which is not a fragment (a gate of #1012), so the closed loop does
not offer it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from acessilia_core.config import CoreConfig
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.formula_conversions import document_variables
from acessilia_core.pipeline.handlers.formula import convert_formula, verbalize_formula
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable

ActionStatus = Literal["succeeded", "failed", "unavailable"]


@dataclass(frozen=True)
class ActionOutcome:
    """How a capability call went.

    ``unavailable``: the capability could not serve (unreachable, failing,
    misconfigured; ADR-0007); ``failed``: it answered without a usable result
    for some element.
    """

    status: ActionStatus
    message: str = ""


CausalActionHandler = Callable[[ProcessingManifest, tuple[str, ...]], ActionOutcome]


class CausalActionRegistry:
    """Handlers by capability binding (``capability@version``)."""

    def __init__(self, handlers: Mapping[str, CausalActionHandler] | None = None) -> None:
        self._handlers: dict[str, CausalActionHandler] = {}
        for binding, handler in (handlers or {}).items():
            self.register(binding, handler)

    def register(self, binding: str, handler: CausalActionHandler) -> None:
        name, _, version = binding.partition("@")
        if not name or not version.isdigit():
            raise ValueError(f"a handler is registered for capability@version, got {binding!r}")
        self._handlers[binding] = handler

    def get(self, binding: str) -> CausalActionHandler | None:
        return self._handlers.get(binding)

    def refs(self) -> frozenset[str]:
        """The capability refs that have a handler."""
        return frozenset(self._handlers)

    def handlers(self) -> Mapping[str, CausalActionHandler]:
        return MappingProxyType(dict(self._handlers))


def _per_formula(
    produce: Callable[[ManifestElement, frozenset[str]], str], what: str
) -> CausalActionHandler:
    """A handler that runs ``produce`` on each formula of the step."""

    def handler(manifest: ProcessingManifest, element_ids: tuple[str, ...]) -> ActionOutcome:
        variables = document_variables(manifest)
        formulas = {element.id: element for element in manifest.elements if element.type == "formula"}
        missing = [element_id for element_id in element_ids if element_id not in formulas]
        if missing:
            return ActionOutcome("failed", f"no formula {missing} in the manifest")
        produced = 0
        for element_id in element_ids:
            try:
                produced += bool(produce(formulas[element_id], variables))
            except MathCapabilityUnavailable as exc:
                return ActionOutcome("unavailable", f"{what}: {exc.reason}")
        if produced < len(element_ids):
            return ActionOutcome("failed", f"{what}: {produced} of {len(element_ids)} produced")
        return ActionOutcome("succeeded", f"{what}: {produced} produced")

    return handler


def formula_action_registry(config: CoreConfig) -> CausalActionRegistry:
    """The pilot's production handlers, calling the run's Toolbox."""
    return CausalActionRegistry({
        "math.convert@1": _per_formula(
            lambda element, variables: convert_formula(element, variables, toolbox=config.toolbox), "MathML"
        ),
        "math.verbalize@1": _per_formula(
            lambda element, variables: verbalize_formula(element, variables, toolbox=config.toolbox), "speech"
        ),
    })
