"""The SDK registry's contract data is generated from the published contract (#213).

``scripts/generate_sdk_bindings.py`` writes the block of
``libs/sdk/src/acessilia_sdk/toolbox/capabilities.py`` between
``# BEGIN GENERATED BINDINGS`` and ``# END GENERATED BINDINGS`` from
``tests/fixtures/toolbox-contract.json``. CI runs this suite, so a stale block,
or a selected capability the contract no longer supports, fails it.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
GENERATOR_PATH = REPO_ROOT / "scripts" / "generate_sdk_bindings.py"


@pytest.fixture(scope="module")
def generator():
    spec = importlib.util.spec_from_file_location("generate_sdk_bindings", GENERATOR_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def source(generator) -> str:
    return generator.REGISTRY_PATH.read_text(encoding="utf-8")


@pytest.fixture
def contract(generator) -> dict:
    return json.loads(generator.CONTRACT_PATH.read_text(encoding="utf-8"))


def _entry(contract: dict, capability_id: str, version: int) -> dict:
    return next(
        entry
        for entry in contract["capabilities"]
        if (entry["id"], entry["version"]) == (capability_id, version)
    )


def test_the_generated_block_is_up_to_date(generator, source, contract) -> None:
    assert generator.regenerate(source, contract) == source, (
        "the SDK bindings are stale: run python scripts/generate_sdk_bindings.py"
    )


def test_the_registry_is_built_from_the_generated_block(generator, source, contract) -> None:
    """Every allowed capability version takes its schema and idempotency from the contract.

    A capability id may be selected at several versions (#1131), so the
    comparison is over the selected ``(id, version)`` pairs, not over one entry
    per id.
    """
    from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITY_VERSIONS

    data = generator.bindings(generator.selection(source), contract)
    assert set(data) == set(TOOLBOX_CAPABILITY_VERSIONS)
    for (capability_id, version), capability in TOOLBOX_CAPABILITY_VERSIONS.items():
        assert (capability.output_schema, capability.idempotent) == data[
            (capability_id, version)
        ], f"{capability_id}@{version}"


def test_a_changed_contract_makes_the_block_stale(generator, source, contract) -> None:
    _entry(contract, "dataset.sync", 1)["execution"]["idempotent"] = False

    regenerated = generator.regenerate(source, contract)

    assert regenerated != source
    assert "('dataset.sync', 1): (None, False)," in regenerated
    # Only the generated block changes; the hand-written selection stays.
    head, _, tail = source.partition(generator.BEGIN)
    assert regenerated.startswith(head + generator.BEGIN)
    assert regenerated.endswith(tail.partition(generator.END)[2])


def test_the_execute_output_schema_drops_the_artifact_prefix(generator, contract) -> None:
    data = generator.bindings([("pdf.render", 2, "execute")], contract)

    assert data == {("pdf.render", 2): ("image@2", True)}


def test_a_rest_capability_has_no_output_schema(generator, contract) -> None:
    data = generator.bindings([("dataset.list", 1, "rest")], contract)

    assert data == {("dataset.list", 1): (None, True)}


def test_a_selected_capability_the_contract_does_not_publish_is_refused(
    generator, contract
) -> None:
    with pytest.raises(generator.BindingError, match=r"pdf\.render@9 is selected"):
        generator.bindings([("pdf.render", 9, "execute")], contract)


@pytest.mark.parametrize("value", [None, "true", 1])
def test_a_non_boolean_idempotent_is_refused(generator, contract, value) -> None:
    _entry(contract, "dataset.sync", 1)["execution"]["idempotent"] = value

    with pytest.raises(generator.BindingError, match="not a boolean"):
        generator.bindings([("dataset.sync", 1, "rest")], contract)


def test_a_missing_idempotent_is_refused(generator, contract) -> None:
    del _entry(contract, "dataset.sync", 1)["execution"]

    with pytest.raises(generator.BindingError, match="not a boolean"):
        generator.bindings([("dataset.sync", 1, "rest")], contract)


def test_an_execute_capability_without_an_output_schema_is_refused(generator, contract) -> None:
    del _entry(contract, "document.ocr", 1)["output"]

    with pytest.raises(generator.BindingError, match="no output.schema"):
        generator.bindings([("document.ocr", 1, "execute")], contract)


def test_the_selection_is_read_from_literal_arguments_only(generator) -> None:
    source = (
        'A = _selected("x.y", 1, "X")\n'
        'B = _selected("z.w", 2, "Z", transport="rest")\n'
    )
    assert generator.selection(source) == [("x.y", 1, "execute"), ("z.w", 2, "rest")]

    with pytest.raises(generator.BindingError, match="must be literals"):
        generator.selection('ID = "x.y"\nA = _selected(ID, 1, "X")\n')


def test_the_registry_needs_exactly_one_generated_block(generator, source, contract) -> None:
    without = source.replace(generator.BEGIN, "")
    with pytest.raises(generator.BindingError, match="exactly one generated block"):
        generator.regenerate(without, contract)

    twice = source + generator.BEGIN + generator.END
    with pytest.raises(generator.BindingError, match="exactly one generated block"):
        generator.regenerate(twice, copy.deepcopy(contract))


# ── Result models generated from published schemas (#185) ──────────────────


def _reference_schema(generator) -> dict:
    return json.loads((generator.SCHEMAS_DIR / "reference@1.json").read_text(encoding="utf-8"))


def test_the_generated_models_are_up_to_date(generator) -> None:
    for path, text in generator.models().items():
        assert path.read_text(encoding="utf-8") == text, (
            f"{path.name} is stale: run python scripts/generate_sdk_bindings.py"
        )


def test_the_reference_model_comes_from_the_captured_schema(generator) -> None:
    from acessilia_sdk.toolbox.reference import REQUIRED, SCHEMA_ID, ArtifactReference

    schema = _reference_schema(generator)
    assert SCHEMA_ID == schema["$id"]
    assert REQUIRED == tuple(schema["required"])
    assert list(ArtifactReference.__dataclass_fields__) == list(schema["properties"])


def test_identical_property_constraints_share_one_checker(generator) -> None:
    schema = {
        "$id": "urn:test:1",
        "type": "object",
        "properties": {
            "artifact_id": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
            "digest": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
        },
        "required": ["artifact_id", "digest"],
    }

    module = generator.render_model(schema, "Model", "test@1.json")

    assert module.count("def _check_shared_0") == 1
    assert (
        "def _check_artifact_id(value: Any) -> str:\n"
        "    return _check_shared_0(value, 'artifact_id')"
    ) in module
    assert (
        "def _check_digest(value: Any) -> str:\n"
        "    return _check_shared_0(value, 'digest')"
    ) in module


@pytest.mark.parametrize("names", [("a",), ("a", "b")])
def test_a_pattern_containing_the_placeholder_is_preserved(generator, names) -> None:
    schema = {
        "$id": "urn:test:1",
        "type": "object",
        "properties": {
            name: {"type": "string", "pattern": "^__field__$"} for name in names
        },
        "required": list(names),
    }

    module = generator.render_model(schema, "Model", "test@1.json")

    assert "re.fullmatch('^__field__$', value)" in module


def test_shared_checker_names_do_not_collide_with_properties(generator) -> None:
    schema = {
        "$id": "urn:test:1",
        "type": "object",
        "properties": {
            "a": {"type": "string", "pattern": "^x$"},
            "b": {"type": "string", "pattern": "^x$"},
            "shared_0": {"type": "integer"},
        },
        "required": ["a", "b", "shared_0"],
    }

    module = generator.render_model(schema, "Model", "test@1.json")

    assert module.count("def _check_shared_0") == 1
    assert module.count("def _check_shared_1") == 1
    assert "return _check_shared_1(value, 'a')" in module


def test_shared_checkers_keep_length_and_minimum_messages_interpolated(
    generator,
) -> None:
    schema = {
        "$id": "urn:test:1",
        "type": "object",
        "properties": {
            "name": {"type": "string", "minLength": 2},
            "code": {"type": "string", "minLength": 2},
            "count": {"type": "integer", "minimum": 1},
            "total": {"type": "integer", "minimum": 1},
        },
        "required": ["name", "code", "count", "total"],
    }

    module = generator.render_model(schema, "Model", "test@1.json")

    assert 'raise ValueError(f"{name}: shorter than 2")' in module
    assert 'raise ValueError(f"{name}: below 1")' in module


def test_a_changed_schema_changes_the_generated_model(generator) -> None:
    schema = _reference_schema(generator)
    schema["properties"]["size"]["minimum"] = 1

    module = generator.render_model(schema, "ArtifactReference", "reference@1.json")

    assert "value < 1" in module
    assert module != generator.models()[generator.MODELS["reference@1.json"][1]]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"type": "array"}, "only flat object schemas"),
        ({"properties": {"nested": {"type": "object"}}}, "unsupported type"),
        ({"properties": {"x": {"type": "string", "format": "uri"}}}, "unsupported keywords"),
        ({"properties": {"x": {"type": "string"}}, "required": ["y"]}, "not declared"),
        ({"properties": {"not-an-id": {"type": "string"}}, "required": []}, "not an identifier"),
    ],
)
def test_the_model_generator_refuses_what_it_cannot_express(generator, change, message) -> None:
    schema = {"$id": "urn:test:1", "type": "object", "properties": {}, "required": []}
    schema.update(change)

    with pytest.raises(generator.BindingError, match=message):
        generator.render_model(schema, "Model", "test@1.json")


@pytest.mark.parametrize(
    "keyword",
    [
        {"allOf": [{"properties": {"store": {"not": {"const": "failover"}}}}]},
        {"oneOf": [{"required": ["store"]}]},
        {"not": {"required": ["scope"]}},
        {"if": {"required": ["store"]}, "then": {"required": ["size"]}},
        {"dependencies": {"store": ["size"]}},
    ],
    ids=["allOf", "oneOf", "not", "if-then", "dependencies"],
)
def test_a_root_constraint_the_reader_would_not_enforce_is_refused(generator, keyword) -> None:
    """Review of #425: a root constraint must fail generation, not vanish."""
    schema = {**_reference_schema(generator), **keyword}

    with pytest.raises(generator.BindingError, match="unsupported root keywords"):
        generator.render_model(schema, "ArtifactReference", "reference@1.json")


def test_check_fails_when_the_published_schema_gains_a_root_constraint(
    generator, tmp_path, monkeypatch, capsys
) -> None:
    schema = _reference_schema(generator)
    schema["allOf"] = [{"properties": {"store": {"not": {"const": "failover"}}}}]
    (tmp_path / "reference@1.json").write_text(json.dumps(schema), encoding="utf-8")
    monkeypatch.setattr(generator, "SCHEMAS_DIR", tmp_path)

    assert generator.main(["--check"]) == 1
    assert "unsupported root keywords ['allOf']" in capsys.readouterr().err


def test_additional_properties_stays_allowed_for_the_tolerant_reader(generator) -> None:
    schema = _reference_schema(generator)
    assert schema["additionalProperties"] is False

    generator.render_model(schema, "ArtifactReference", "reference@1.json")


@pytest.mark.parametrize(
    "size",
    [0, 10, 0.0, 10.0, 1e3, 10.5, -1, -1.0, True, False, "10", None],
    ids=lambda value: repr(value),
)
def test_the_size_reader_agrees_with_draft_7(generator, size) -> None:
    """Review of #425: JSON Schema's integer includes 10.0 and 1e3 (Draft-07, 6.1.1)."""
    import jsonschema

    from acessilia_sdk.toolbox import ToolboxContractViolation, parse_reference

    schema = _reference_schema(generator)
    artifact_id = "sha256:" + "ab" * 32
    document = {
        "artifact_id": artifact_id,
        "digest": artifact_id,
        "media_type": "application/pdf",
        "size": size,
        "store": "s3",
    }
    valid = jsonschema.Draft7Validator(schema).is_valid(document)

    try:
        reference = parse_reference(document)
    except ToolboxContractViolation:
        accepted = False
    else:
        accepted = True
        assert type(reference.size) is int and reference.size == size
    assert accepted is valid, (size, valid)
