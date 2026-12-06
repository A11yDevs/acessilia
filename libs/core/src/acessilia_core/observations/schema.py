"""The versioned Core envelope schema, generated from its authoritative model."""

from typing import Any

from jsonschema import Draft202012Validator

from acessilia_core.observations.models import CorrelatedObservation


def correlated_observation_schema() -> dict[str, Any]:
    """Envelope structure; the full reader also validates payloads and bindings."""
    document = CorrelatedObservation.model_json_schema(by_alias=True, mode="validation")
    Draft202012Validator.check_schema(document)
    return document
