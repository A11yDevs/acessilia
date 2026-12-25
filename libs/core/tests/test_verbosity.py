"""The Core decides the document's level of detail from the mode (ADR-0028)."""

import pytest

from acessilia_core.verbosity import verbosity_for_mode


@pytest.mark.parametrize(
    ("mode", "level"),
    [
        ("baixo", "basic"), ("medio", "detailed"), ("normal", "detailed"), ("ocr", "detailed"),
        ("detalhado", "technical"), ("inexistente", "detailed"),
    ],
)
def test_each_mode_has_its_level(mode, level):
    assert verbosity_for_mode(mode) == level
