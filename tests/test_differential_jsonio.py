"""Strict JSON at the differential fixture boundaries (#926)."""

from __future__ import annotations

import pytest

from tests.differential import jsonio
from tests.differential.runner import load_case


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_reader_refuses_non_json_constants(tmp_path, constant) -> None:
    path = tmp_path / "case.json"
    path.write_text(f'{{"canonical": {{"x": {constant}}}}}', encoding="utf-8")

    with pytest.raises(ValueError, match=str(path)):
        jsonio.load(path)


def test_the_runner_case_boundary_is_strict(tmp_path) -> None:
    path = tmp_path / "case.json"
    path.write_text('{"canonical": {"x": NaN}}', encoding="utf-8")

    with pytest.raises(ValueError, match=str(path)):
        load_case(path)


@pytest.mark.parametrize("number", ["1e9999", "-1e9999"], ids=["positive", "negative"])
def test_reader_refuses_a_float_that_overflows_to_infinity(tmp_path, number) -> None:
    path = tmp_path / "case.json"
    path.write_text(f'{{"canonical": {{"x": {number}}}}}', encoding="utf-8")

    with pytest.raises(ValueError, match="not finite"):
        jsonio.load(path)


def test_reader_keeps_the_string_nan(tmp_path) -> None:
    path = tmp_path / "case.json"
    path.write_text('{"canonical": {"x": "NaN"}}', encoding="utf-8")

    assert jsonio.load(path) == {"canonical": {"x": "NaN"}}


def test_reader_preserves_finite_integers_and_floats(tmp_path) -> None:
    big = int("9" * 400)
    path = tmp_path / "case.json"
    path.write_text(f'{{"int": 1, "float": 1.5, "big": {big}}}', encoding="utf-8")

    data = jsonio.load(path)

    assert data == {"int": 1, "float": 1.5, "big": big}
    assert type(data["int"]) is int
    assert type(data["float"]) is float
    assert type(data["big"]) is int


@pytest.mark.parametrize(
    "value",
    [float("nan"), {"x": float("inf")}, [float("-inf")]],
    ids=["nan", "nested-inf", "nested-negative-inf"],
)
def test_writer_refuses_non_finite_numbers(tmp_path, value) -> None:
    path = tmp_path / "reference.json"

    with pytest.raises(ValueError, match="non-finite"):
        jsonio.dump(value, path)

    assert not path.exists()


def test_writer_leaves_an_existing_reference_untouched(tmp_path) -> None:
    path = tmp_path / "reference.json"
    path.write_text("previous complete file\n", encoding="utf-8")

    with pytest.raises(ValueError, match="non-finite"):
        jsonio.dump({"x": float("nan")}, path)

    assert path.read_text(encoding="utf-8") == "previous complete file\n"


def test_writer_emits_strict_json_and_a_trailing_newline(tmp_path) -> None:
    path = tmp_path / "reference.json"

    # The escaped character pins ``ensure_ascii=False`` in the emitted bytes.
    jsonio.dump({"x": 1.5, "text": "\u00e9"}, path, sort_keys=True)

    text = path.read_text(encoding="utf-8")
    assert text.endswith("}\n")
    assert "\u00e9" in text
    assert jsonio.load(path) == {"x": 1.5, "text": "\u00e9"}
