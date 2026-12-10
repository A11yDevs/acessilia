"""The answer's document the core's ``_judge_page`` returns, for fakes.

Tests that replace the core's ``_judge_page`` return what it returns. ``judged``
builds that from a ``document.adjudicate.page`` document with the core's own
reading of the answer, so a fake is read exactly as a run reads it.
"""

from __future__ import annotations

from typing import Any

from acessilia_core.pipeline.judge import _answer_document


def judged(document: Any) -> dict[str, Any]:
    """What ``_judge_page`` returns when the Toolbox answers ``document``."""
    return _answer_document({"document": document})
