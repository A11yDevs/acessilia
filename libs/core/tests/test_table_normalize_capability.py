"""The ``document.table.normalize@1`` seam and the ``pandoc-table`` verdict (#1135).

The Core no longer asks ``docstruct.tables.ast.linearize_table_for_text``
locally whether a table can be linearized: it sends the table to the capability
with ``verify_linearizable=true`` and reads ``linearizable`` **and**
``error_reason``. A table over the published limits is refused as a limit,
never reported as "not linearizable" (spec §5.8, CA18); a capability that
cannot answer is refused with its own message and keeps the run out of the
cache.
"""

from __future__ import annotations

from typing import Any

import pytest
from core_config_support import core_config
from pddl_support import build_element, build_manifest, build_obligation
from table_normalize_support import TableNormalizeRecorder

from acessilia_core.capability_records import CAPABILITY_FAILURE_KIND
from acessilia_core.manifest.toolbox_table_normalize import (
    CAPABILITY,
    TableRequestTooLarge,
    normalize_request,
    project_table_ast,
)
from acessilia_core.pipeline.handlers.content import _handle_pandoc_table_method
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import ToolboxInvalidInput, ToolboxProviderUnavailable

TABLE_AST = {
    "caption": "Tabela 1",
    "header": [{"cells": [{"text": "Nome", "header": True, "scope": "col"}]}],
    "body": [
        {"cells": [{"text": "Ana", "rowspan": 1}, {"text": "10", "colspan": 2}]},
        {"cells": [{"text": "Bia"}, {"text": "20"}]},
    ],
    "metadata": {"warnings": ["w"]},
}


class _Records:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def record(self, decision: dict[str, Any]) -> None:
        self.records.append(dict(decision))


def _ports(records: _Records | None = None) -> RunPorts:
    ports = RunPorts.none()
    object.__setattr__(ports, "capability_records", records or _Records())
    return ports


def _manifest(*, table_ast: Any = TABLE_AST) -> tuple[Any, str]:
    element = build_element("t-1", "table", metadata={"table_ast": table_ast})
    obligation = build_obligation("linearize-table", ["t-1"], ["pandoc-table"])
    manifest = build_manifest([element], [obligation])
    return manifest, obligation.id


def _run(manifest, obligation_id: str, ports: RunPorts):
    return _handle_pandoc_table_method(
        manifest, obligation_id, config=core_config(), ports=ports
    )


def _markers(manifest) -> list:
    return [item for item in manifest.observations if item.kind == CAPABILITY_FAILURE_KIND]


# ── The projection ───────────────────────────────────────────────────────────


def test_the_projection_keeps_only_the_closed_schema() -> None:
    projected = project_table_ast(
        {
            "caption": "Tabela 1",
            "header": [{"cells": [{"text": 7, "header": "yes", "scope": "bogus", "extra": 1}]}],
            "body": [
                {"cells": [{"text": "Ana", "rowspan": 0, "colspan": 2, "metadata": {"column_index": 3, "x": 1}}]},
                "not a row",
                {"cells": "not a list"},
            ],
            "footer": [{"cells": [{"text": "f"}]}],
            "metadata": {"warnings": ["w", 3]},
            "unknown": True,
        },
        element_id="t-1",
    )

    assert projected.table_ast == {
        "caption": "Tabela 1",
        "header": [{"cells": [{"text": "7"}]}],
        "body": [{"cells": [{"text": "Ana", "colspan": 2, "metadata": {"column_index": 3}}]}],
        "footer": [{"cells": [{"text": "f"}]}],
        "metadata": {"warnings": ["w", "3"]},
    }
    # The header, the scope, the rowspan and the column index were dropped:
    # the capability would judge a table the Core does not hold.
    assert projected.lossy is True


def test_a_table_without_a_body_is_unusable_and_never_sent() -> None:
    with pytest.raises(TableRequestTooLarge) as refused:
        project_table_ast({"header": [{"cells": []}]}, element_id="t-1")

    assert refused.value.kind == "malformed"


def test_a_well_formed_table_is_projected_without_loss() -> None:
    projected = project_table_ast(TABLE_AST, element_id="t-1")

    assert projected.lossy is False


@pytest.mark.asyncio
async def test_a_lossy_projection_is_not_linearizable_and_is_not_sent(
    table_normalize: TableNormalizeRecorder,
) -> None:
    """§5.4: a value the capability would drop changes the verdict, so the
    table is refused as not linearizable instead of being sent."""
    from acessilia_core.manifest.toolbox_table_normalize import verify_linearizable

    manifest, _obligation_id = _manifest()
    outcome = await verify_linearizable(
        manifest,
        element_id="t-1",
        table_ast={
            "body": [
                {"cells": [{"text": "Value", "metadata": {"column_index": 100000}}]}
            ]
        },
        toolbox=core_config().toolbox,
        ports=_ports(),
    )

    assert not outcome.ok
    assert outcome.failure.kind == "malformed"
    assert table_normalize.requests == []


def test_the_request_asks_for_the_linearizability_check_only() -> None:
    request = normalize_request("t-1", {"body": [{"cells": [{"text": "a"}]}]})

    assert request == {
        "contract": "table-normalize@1",
        "operation": "normalize_structured",
        "id": "t-1",
        "table_ast": {"body": [{"cells": [{"text": "a"}]}]},
        "caption": None,
        "notes": [],
        "warnings": [],
        "verify_linearizable": True,
    }


# ── The pandoc verdict ───────────────────────────────────────────────────────


def test_a_linearizable_table_validates(table_normalize: TableNormalizeRecorder) -> None:
    manifest, obligation_id = _manifest()
    records = _Records()

    result = _run(manifest, obligation_id, _ports(records))

    assert result.success and result.validated
    [request] = table_normalize.requests
    assert request["verify_linearizable"] is True
    assert request["table_ast"]["caption"] == "Tabela 1"
    [record] = records.records
    assert record["capability"] == CAPABILITY
    assert record["applied"] == "adopted"
    assert record["target_ids"] == ["t-1"]


def test_a_table_the_exporters_cannot_linearize_is_refused(
    table_normalize: TableNormalizeRecorder, monkeypatch
) -> None:
    from acessilia_core.manifest import toolbox_table_normalize

    monkeypatch.setattr(
        toolbox_table_normalize, "parse_linearizable",
        lambda document: toolbox_table_normalize.LinearizabilityAnswer(
            linearizable=False, error_reason="not_linearizable"
        ),
    )
    manifest, obligation_id = _manifest()
    records = _Records()

    result = _run(manifest, obligation_id, _ports(records))

    assert not result.success and not result.validated
    assert "t-1" in result.message
    assert "limit" not in result.message
    # The Core followed the verdict: the record is the adoption, not a failure.
    [record] = records.records
    assert record["applied"] == "adopted"
    assert not _markers(manifest)


def test_a_table_over_the_limits_is_refused_as_a_limit(table_normalize: TableNormalizeRecorder) -> None:
    """CA18: over the limit is never reported as "not linearizable"."""
    manifest, obligation_id = _manifest()

    def over_the_limit(document: dict) -> None:
        document["linearizable"] = False
        document["error_reason"] = "table_limits_exceeded"
        document["valid"] = False

    table_normalize.mutate = over_the_limit
    records = _Records()

    result = _run(manifest, obligation_id, _ports(records))

    assert not result.success and not result.validated
    assert "t-1" in result.message
    assert "limits" in result.message
    [record] = records.records
    assert record["applied"] == "failed"
    assert record["reason"] == "table_limits_exceeded"
    [marker] = _markers(manifest)
    assert marker.evidence["retryable"] is False


def test_a_deterministic_rejection_keeps_the_run_cacheable(
    table_normalize: TableNormalizeRecorder,
) -> None:
    table_normalize.fail_with = ToolboxInvalidInput("invalid_input")
    manifest, obligation_id = _manifest()
    records = _Records()

    result = _run(manifest, obligation_id, _ports(records))

    assert not result.success
    [marker] = _markers(manifest)
    assert marker.evidence["retryable"] is False


def test_an_unavailable_capability_is_refused_with_its_own_message(
    table_normalize: TableNormalizeRecorder,
) -> None:
    table_normalize.fail_with = ToolboxProviderUnavailable("down")
    manifest, obligation_id = _manifest()
    records = _Records()

    result = _run(manifest, obligation_id, _ports(records))

    assert not result.success and not result.validated
    assert "t-1" in result.message
    assert "capability" in result.message
    [marker] = _markers(manifest)
    assert marker.evidence["retryable"] is True
    [record] = records.records
    assert record["applied"] == "failed"


def test_a_table_without_structure_is_refused_locally(
    table_normalize: TableNormalizeRecorder,
) -> None:
    """The structure check stays local (spec §5.8): no call for a table no
    paragraph of text was extracted from."""
    manifest, obligation_id = _manifest(table_ast={"caption": "sem corpo"})

    result = _run(manifest, obligation_id, _ports())

    assert not result.success and not result.validated
    assert table_normalize.requests == []
    assert _markers(manifest) == []


@pytest.mark.asyncio
async def test_a_malformed_ast_is_refused_by_the_seam_without_a_call(
    table_normalize: TableNormalizeRecorder,
) -> None:
    from acessilia_core.manifest.toolbox_table_normalize import verify_linearizable

    manifest, _obligation_id = _manifest()

    outcome = await verify_linearizable(
        manifest,
        element_id="t-1",
        table_ast={"caption": "sem corpo"},
        toolbox=core_config().toolbox,
        ports=_ports(),
    )

    assert not outcome.ok
    assert outcome.failure.kind == "malformed"
    assert outcome.failure.retryable is False
    assert table_normalize.requests == []


def test_an_answer_without_the_linearizability_check_is_a_contract_violation(
    table_normalize: TableNormalizeRecorder,
) -> None:
    from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid

    def drop(document: dict) -> None:
        document["linearizable"] = None

    table_normalize.mutate = drop
    manifest, obligation_id = _manifest()

    with pytest.raises(ToolboxProviderOutputInvalid):
        _run(manifest, obligation_id, _ports())


def test_a_table_without_text_is_refused_locally(table_normalize: TableNormalizeRecorder) -> None:
    element = build_element(
        "t-1", "table", metadata={"table_ast": {"body": [{"cells": [{"text": "  "}]}]}}
    )
    obligation = build_obligation("linearize-table", ["t-1"], ["pandoc-table"])
    manifest = build_manifest([element], [obligation])

    result = _run(manifest, obligation.id, _ports())

    assert not result.success
    assert table_normalize.requests == []
