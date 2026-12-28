"""The reader never meets the identifier of an open obligation."""

import pytest

from acessilia_core.i18n import reset_request_locale, set_request_locale, t
from acessilia_core.i18n.obligation_messages import (
    MSG_OPEN_OBLIGATIONS,
    OBLIGATION_NAMES,
)
from acessilia_core.manifest.builder import OBLIGATION_BY_TYPE, V23_OBLIGATION_BY_KIND
from acessilia_core.manifest.models import Obligation
from acessilia_core.pipeline.document_obligations import DOCUMENT_STEPS
from acessilia_core.pipeline.obligations import (
    NON_CRITICAL_OBLIGATION_KINDS,
    _unsatisfied_summary,
)
from tests.pddl_support import build_element, build_manifest


def _planned_kinds() -> set[str]:
    """Every kind that has a method: a kind with none is only an observation."""
    by_type = {kind for kind, _message, methods in OBLIGATION_BY_TYPE.values() if methods}
    v23 = {kind for kind, (_why, methods) in V23_OBLIGATION_BY_KIND.items() if methods}
    return by_type | v23 | {step.kind for step in DOCUMENT_STEPS} | NON_CRITICAL_OBLIGATION_KINDS


def test_every_kind_that_can_be_left_open_has_a_name():
    assert _planned_kinds() <= OBLIGATION_NAMES.keys()


@pytest.mark.parametrize("name", sorted(set(OBLIGATION_NAMES.values()) | {MSG_OPEN_OBLIGATIONS}))
def test_every_name_is_translated(name):
    token = set_request_locale("pt_BR")
    try:
        assert t(name) != name
    finally:
        reset_request_locale(token)


def test_a_page_the_two_extractions_disagree_on_is_reported_in_plain_words():
    """The photo of the staging run of 28/12 said ``adjudicate-page``."""
    manifest = build_manifest(
        [build_element("photo", "picture")],
        [
            Obligation(
                id="o-1", kind="adjudicate-page", target_ids=["photo"], rationale="r",
                admissible_methods=["human-review"], selected=True,
            )
        ],
    )
    token = set_request_locale("en_US")
    try:
        summary = _unsatisfied_summary(manifest)
    finally:
        reset_request_locale(token)

    assert summary == (
        "What could not be settled automatically: "
        "differences between two readings of the page (page 1)"
    )
