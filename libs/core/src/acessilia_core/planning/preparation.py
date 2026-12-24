"""The closed list of what a run may ask for before its first plan (#804).

The constitution (section 4.7) forbids executing without a valid plan inside the
scope of planning. Obtaining the facts the problem is formulated from comes
before that scope, and this list is the whole of it: inspect the file, extract
its structure, arrange it, and detect what it needs. Before the plan only what
obtains or represents the original content is allowed. Recognizing, describing,
correcting or judging content takes a plan.

Adding an entry widens that exception. It is an architecture decision, not a
fix for ``tests/test_preparation_guard.py``, which runs the pipeline up to the
first plan and fails for any other call.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from acessilia_core.config import EXTRACTION_PROVIDERS


@dataclass(frozen=True)
class RequestRule:
    """What a request to one capability must look like before the first plan.

    The rule qualifies the exception; it does not repeat the capability's schema,
    which the Toolbox checks.
    """

    #: The contract versions the exception was granted for. The request must name
    #: one, so a new default version is refused until it is reviewed here.
    versions: frozenset[int] = frozenset({1})
    #: Fields the request must carry, each with its accepted values, compared
    #: with their type: ``1`` is not ``True``.
    requires: Mapping[str, tuple[Any, ...]] = field(default_factory=dict)
    #: The only fields it may carry; ``None``, any.
    only: frozenset[str] | None = None

    def allows(self, request: Mapping[str, Any]) -> bool:
        """Whether ``request`` follows the rule."""
        return (
            self._names_a_version(request.get("version"))
            and (self.only is None or self.only.issuperset(request))
            and all(
                any(type(request.get(name)) is type(value) and request[name] == value for value in values)
                for name, values in self.requires.items()
            )
        )

    def _names_a_version(self, value: Any) -> bool:
        # A form carries the version as text, a durable submission as a number.
        return type(value) in (int, str) and str(value) in {str(item) for item in self.versions}


_VERSION_1 = RequestRule()

#: The extraction takes the source and nothing else, from a provider that obtains
#: the content instead of recognizing it. A provider's own options can ask it to
#: recognize content (Docling's ``do_formula_enrichment``, ``pipeline`` and
#: ``vlm_engine``), so ``parameters`` and every other field are refused. This
#: covers what the Core sends. The options the Toolbox's own configuration gives
#: a provider are not in the request, and no rule here can see them.
_PLAIN_EXTRACTION = RequestRule(
    requires={"provider": EXTRACTION_PROVIDERS},
    only=frozenset({"artifact_id", "language", "provider", "version", "no_cache"}),
)

#: The repairs a run may ask to detect. The dry run uses the engine that repairs:
#: its answer is evidence of a need. Applying it takes a plan.
_DETECTED_REPAIRS = ("chunk_verse", "extract_line_numbers", "join_tail", "xycut_order")

#: Every capability a run may ask for before its first plan. One that can also
#: correct is allowed only to detect. The upload of the source is not a
#: capability: it executes nothing.
PREPARATION_CAPABILITIES: Final[Mapping[str, RequestRule]] = {
    "media.inspect": _VERSION_1,
    "document.structure.extract": _PLAIN_EXTRACTION,
    "document.fusion.candidate": _VERSION_1,
    "document.structure.arrange": _VERSION_1,
    "document.structure.repair": RequestRule(
        requires={"operation": _DETECTED_REPAIRS, "dry_run": (True,)}
    ),
    "document.text.repair_unicode": RequestRule(requires={"mode": ("detect",)}),
    "document.visual.context": RequestRule(requires={"operation": ("analyze_ownership",)}),
}


def allowed_before_the_first_plan(capability: str, request: Mapping[str, Any]) -> bool:
    """Whether ``request`` to ``capability`` belongs to the preparation."""
    rule = PREPARATION_CAPABILITIES.get(capability)
    return rule is not None and rule.allows(request)


__all__ = ["PREPARATION_CAPABILITIES", "RequestRule", "allowed_before_the_first_plan"]
