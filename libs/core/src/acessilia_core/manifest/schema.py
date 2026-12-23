from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from acessilia_core.manifest.contracts import (
    CorePlanningManifest,
    ManifestContractError,
    ManifestOrigin,
    read_planning_manifest,
)
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.schema_files import write_schema


def processing_manifest_schema() -> dict[str, Any]:
    return ProcessingManifest.model_json_schema(
        by_alias=True,
        mode="validation",
    )


def write_processing_manifest_schema(destination: Path) -> Path:
    return write_schema(processing_manifest_schema(), destination)


def core_planning_manifest_schema() -> dict[str, Any]:
    return CorePlanningManifest.model_json_schema(by_alias=True, mode="validation")


def write_core_planning_manifest_schema(destination: Path) -> Path:
    return write_schema(core_planning_manifest_schema(), destination)


def validate_manifest(
    payload: dict[str, Any],
    schema_path: Path | None = None,
) -> list[str]:
    """Valida o contrato Pydantic e, opcionalmente, o Schema versionado."""
    errors: list[str] = []
    try:
        read_planning_manifest(payload, origin=ManifestOrigin.CORE_CHECKPOINT)
    except ManifestContractError as exc:
        errors.append(f"$schema: {exc}")
    except ValidationError as exc:
        errors.extend(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
            for error in exc.errors()
        )

    if schema_path is not None:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        errors.extend(
            f"{'.'.join(map(str, error.absolute_path)) or '$'}: {error.message}"
            for error in sorted(
                validator.iter_errors(payload),
                key=lambda item: list(item.absolute_path),
            )
        )
    return errors
