"""Private PL-02 witness checks, not a commitment implementation or store.

A future #640 adapter must independently observe these projections and retain
raw evidence. Fixture aliases/tokens do not prescribe production keys/formats.
"""

from __future__ import annotations

import json
from typing import Any

from acessilia_core.observations import (
    ResultOutcome,
    compare_result_deliveries,
    read_correlated_observation,
)


def same_json(left: Any, right: Any) -> bool:
    """Opaque witness content retains JSON scalar types and ignores key order."""
    return json.dumps(left, sort_keys=True, ensure_ascii=False, allow_nan=False) == json.dumps(
        right, sort_keys=True, ensure_ascii=False, allow_nan=False,
    )


def assert_consumption_witness(actual: dict, oracle: dict) -> None:
    """Check observed facets and safety without imposing write order."""
    resolution = actual["resolution"]
    assert resolution in {"committed", "not_committed", "uncertain"}, "unknown resolution"
    for name in ("decision", "effect", "progress"):
        value = actual[name]
        if value is not None:
            assert same_json(value, oracle[name]), f"wrong {name}"
    assert set(actual["counts"]) == set(oracle["counts"]), "missing independent counter"
    for name, maximum in oracle["counts"].items():
        observed = actual["counts"][name]
        assert type(observed) is int and 0 <= observed <= maximum, f"duplicate or invalid {name}"
    releases = actual["dependent_releases"]
    assert type(releases) is int and 0 <= releases <= 1, "duplicate dependent release"
    if resolution == "committed":
        for name in ("decision", "effect", "progress", "counts"):
            assert same_json(actual[name], oracle[name]), f"incomplete committed {name}"
    else:
        assert releases == 0, "dependent work released while commitment is unproven"
    if resolution == "not_committed":
        assert all(actual[name] is None for name in ("decision", "effect", "progress")), "absence contradicts observed facets"
        assert all(value == 0 for value in actual["counts"].values()), "absence contradicts observed effects"
    for response in actual["responses"]:
        assert response["kind"] in {"accepted", "replay", "conflict", "suspended", "not_committed"}, "unknown response"
        if response["kind"] in {"accepted", "replay"}:
            assert resolution == "committed", "accepted while commitment is unproven"
            assert same_json(response["decision"], oracle["decision"]), "response changed the committed decision"
        if response["kind"] == "suspended":
            assert resolution == "uncertain", "suspension hides the declared resolution"


def assert_case_witnesses(case: dict, snapshots: list[dict], observations: dict) -> None:
    """Evaluate externally supplied checkpoints against frozen scenario oracles.

    This only checks evidence; it executes no protocol, mutation, journal,
    delivery, authentication, threading, restart or provider call.
    """
    assert len(snapshots) == len(case["checkpoints"]), "missing checkpoint evidence"
    for actual, requirement in zip(snapshots, case["checkpoints"]):
        assert actual["boundary"] == requirement["boundary"], "wrong boundary"
        assert set(actual["consumptions"]) == set(case["oracles"]), "missing consumption"
        assert same_json(actual["remote"], case["remote_oracle"]), "remote identity changed or new execution occurred"
        original = read_correlated_observation(observations["original"])
        comparisons = [
            compare_result_deliveries(original, read_correlated_observation(observations[label]))
            for label in actual["deliveries"]
        ]
        assert comparisons == requirement["delivery_comparisons"], "wrong delivered result"
        for alias, oracle in case["oracles"].items():
            # Aliases are external fixture labels, never a production key recipe.
            delivered = read_correlated_observation(observations[oracle["observation"]])
            assert delivered.operation.operation_id == actual["remote"]["operation_id"], "wrong operation witness"
            assert delivered.operation.authority_id == actual["remote"]["authority_id"], "wrong authority witness"
            assert delivered.task_id == case["task_id"], "wrong task witness"
            assert isinstance(delivered.outcome, ResultOutcome), "wrong source outcome"
            assert same_json(delivered.outcome.payload, oracle["result_payload"]), "wrong source payload"
            witness = actual["consumptions"][alias]
            assert_consumption_witness(witness, oracle)
            assert witness["resolution"] in requirement["resolutions"][alias], "wrong required disposition"
            kinds = [
                "decision" if response["kind"] in {"accepted", "replay"} else response["kind"]
                for response in witness["responses"]
            ]
            assert kinds == requirement["responses"][alias], "wrong observable responses"
        if requirement.get("overlap_required"):
            overlap = actual.get("overlap", {})
            assert set(overlap.get("entered", [])) == {"delivery-a", "delivery-b"}, "missing competing delivery evidence"
            assert overlap.get("before_resolution") is True, "no observed overlap"
        for name, expected in requirement.get("diagnostics", {}).items():
            assert actual["diagnostics"][name] == expected, f"wrong {name} witness"
