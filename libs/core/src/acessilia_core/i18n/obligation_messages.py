"""How the reader is told about work a run left open.

An obligation's kind (``adjudicate-page``) is an identifier of the planning
domain. The job status, the result e-mail and a failed job's error say these
names instead, resolved through :func:`acessilia_core.i18n.t` when shown. The
kinds stay in ``pddl_unsatisfied_obligations``, for whoever operates the service.
"""

#: What is still open, by name and page: "reading order (pages 1, 7); image description (page 18)".
MSG_OPEN_OBLIGATIONS: str = "What could not be settled automatically: {items}"

_IMAGE = "image description"
_TABLE = "table reading"
_FORMULA = "formula reading"

#: The name of each kind that can be left open. ``tests/test_obligation_names.py``
#: checks that none is missing.
OBLIGATION_NAMES: dict[str, str] = {
    "describe-image": _IMAGE,
    "describe-images": _IMAGE,
    "linearize-table": _TABLE,
    "enrich-tables": _TABLE,
    "verbalize-formula": _FORMULA,
    "recognize-formulas": _FORMULA,
    "classify-formula-regions": "check of the formula regions",
    "mark-inline-math": "math inside the text",
    "adjudicate-page": "differences between two readings of the page",
    "fuse-providers": "combination of two readings of the document",
    "rescue-omitted-block": "text missing from one of the readings",
    "select-table-source": "choice between two readings of a table",
    "refine-reading-order": "reading order",
    "repair-heading-hierarchy": "heading levels",
    "join-tail-blocks": "short blocks at the end of the page",
    "chunk-verse": "division of a long verse",
    "extract-line-numbers": "line numbers in the margin",
    "normalize-text": "text clean-up",
    "repair-legacy-unicode": "characters of an old PDF",
    "inspect-unstructured-page": "page with no recognized content",
    "review-structure": "content of an unknown type",
}
