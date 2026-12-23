"""The versioned Core envelope schemas, generated from their authoritative models."""

from typing import Any

from jsonschema import Draft202012Validator

from acessilia_core.observations.models import (
    CorrelatedObservation,
    CorrelatedObservationV1_0,
    CorrelatedObservationV1_1,
)

_VERSIONS: dict[str, type[CorrelatedObservation]] = {
    "1.0.0": CorrelatedObservationV1_0,
    "1.1.0": CorrelatedObservationV1_1,
}


def correlated_observation_schema(version: str = "1.0.0") -> dict[str, Any]:
    """Envelope structure; the full reader also validates payloads and bindings."""
    document = _VERSIONS[version].model_json_schema(by_alias=True, mode="validation")
    Draft202012Validator.check_schema(document)
    return document
