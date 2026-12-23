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


@dataclass(frozen=True)
class RequestRule:
    """What a request to one capability must look like before the first plan."""

    #: Fields the request must carry, with their value.
    requires: Mapping[str, Any] = field(default_factory=dict)
    #: The only fields it may carry; ``None``, any.
    only: frozenset[str] | None = None

    def allows(self, request: Mapping[str, Any]) -> bool:
        """Whether ``request`` follows the rule."""
        return (self.only is None or self.only.issuperset(request)) and all(
            name in request and request[name] == value
            for name, value in self.requires.items()
        )


_ANY_REQUEST = RequestRule()

#: The extraction takes the source and nothing else. A provider's own options can
#: ask it to recognize content (Docling's ``do_formula_enrichment``, ``pipeline``
#: and ``vlm_engine``), so ``parameters`` and every other field are refused.
_PLAIN_EXTRACTION = RequestRule(
    only=frozenset({"artifact_id", "language", "provider", "version", "no_cache"})
)

#: Every capability a run may ask for before its first plan. One that can also
#: correct is allowed only to detect. The upload of the source is not a
#: capability: it executes nothing.
PREPARATION_CAPABILITIES: Final[Mapping[str, RequestRule]] = {
    "media.inspect": _ANY_REQUEST,
    "document.structure.extract": _PLAIN_EXTRACTION,
    "document.fusion.candidate": _ANY_REQUEST,
    "document.structure.arrange": _ANY_REQUEST,
    "document.structure.repair": RequestRule(requires={"dry_run": True}),
    "document.text.repair_unicode": RequestRule(requires={"mode": "detect"}),
    "document.visual.context": RequestRule(requires={"operation": "analyze_ownership"}),
}


def allowed_before_the_first_plan(capability: str, request: Mapping[str, Any]) -> bool:
    """Whether ``request`` to ``capability`` belongs to the preparation."""
    rule = PREPARATION_CAPABILITIES.get(capability)
    return rule is not None and rule.allows(request)


__all__ = ["PREPARATION_CAPABILITIES", "RequestRule", "allowed_before_the_first_plan"]
