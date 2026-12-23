"""Before the first plan a run does only what the closed list allows (#804).

``acessilia_core.planning.preparation`` holds the list. The runs here go through
the whole pipeline, in single, dual and presentation modes, until the first plan
would be built. A capability outside the list, a request that corrects instead of
detecting, a model call or a Docstruct computation in the Core fails.

Some Docstruct calls remain.
``tests/fixtures/preparation_docstruct_pending.json`` pins each one to its
function, its caller and the task that removes it, and the list only shrinks.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from acessilia_core.pipeline import orchestrator as pipeline
from acessilia_core.planning.preparation import (
    PREPARATION_CAPABILITIES,
    allowed_before_the_first_plan,
)
from tests.differential.runner import CASES
from tests.preparation_observer import Preparation, preparation_of

FIXTURES = Path(__file__).parent / "fixtures"
#: Modules that only hold a contract may be called: the Core checks answers with them.
CONTRACT_MODULES = {
    module
    for module, entry in json.loads(
        (FIXTURES / "docstruct_import_allowlist.json").read_text(encoding="utf-8")
    ).items()
    if entry["class"] == "contract"
}
PENDING = json.loads(
    (FIXTURES / "preparation_docstruct_pending.json").read_text(encoding="utf-8")
)

RUNS: dict[str, tuple[str, dict[str, bool]]] = {
    **{case.parent.name: (case.parent.name, {}) for case in sorted(CASES.glob("*/case.json"))},
    **{
        f"{case.parent.name}-presentation": (case.parent.name, {"presentation": True})
        for case in sorted(CASES.glob("*/case.json"))
    },
    "legacy-unicode": ("text-normalization", {"legacy_unicode": True}),
}


def _run(name: str) -> Preparation:
    case, options = RUNS[name]
    return preparation_of(CASES / case / "case.json", **options)


@pytest.fixture(scope="module")
def runs() -> dict[str, Preparation]:
    return {name: _run(name) for name in RUNS}


def _computations(seen: Preparation) -> set[tuple[str, str]]:
    """The Docstruct functions the Core called, without the contract modules."""
    return {
        (caller, function)
        for caller, function in seen.docstruct
        if function.rpartition(".")[0] not in CONTRACT_MODULES
    }


def _pending() -> set[tuple[str, str]]:
    return {(entry["caller"], entry["function"]) for entry in PENDING}


# --- the runs ------------------------------------------------------------------


@pytest.mark.parametrize("name", RUNS)
def test_a_run_stays_inside_the_closed_list(runs, name):
    seen = runs[name]

    assert seen.reached_plan
    assert seen.violations() == []
    assert _computations(seen) - _pending() == set()


def test_the_runs_cover_the_modes(runs):
    def count(name: str, capability: str) -> int:
        return [item for item, _ in runs[name].executed].count(capability)

    assert count("text-and-picture", "document.structure.extract") == 1
    assert count("dual-provider", "document.structure.extract") == 2
    for name, seen in runs.items():
        [arranged] = [body for item, body in seen.executed if item == "document.structure.arrange"]
        assert (arranged["presentation"] is not None) is name.endswith("-presentation")


def test_the_legacy_unicode_repair_only_detects(runs):
    modes = [
        body["mode"] for capability, body in runs["legacy-unicode"].executed
        if capability == "document.text.repair_unicode"
    ]
    assert modes and set(modes) == {"detect"}


def test_the_pending_docstruct_calls_only_shrink(runs):
    """A call that no run makes any more leaves the list."""
    called = set().union(*(_computations(seen) for seen in runs.values()))

    assert _pending() - called == set()
    assert len(_pending()) == len(PENDING)
    assert all(entry["task"] for entry in PENDING)


# --- the list ------------------------------------------------------------------


def test_the_list_is_closed():
    """Widening it is an architecture decision, reviewed here."""
    assert set(PREPARATION_CAPABILITIES) == {
        "media.inspect",
        "document.structure.extract",
        "document.fusion.candidate",
        "document.structure.arrange",
        "document.structure.repair",
        "document.text.repair_unicode",
        "document.visual.context",
    }


@pytest.mark.parametrize(
    ("capability", "request_body", "allowed"),
    [
        ("document.structure.repair", {"operation": "join_tail", "dry_run": True}, True),
        ("document.structure.repair", {"operation": "join_tail", "dry_run": False}, False),
        ("document.structure.repair", {"operation": "join_tail"}, False),
        ("document.text.repair_unicode", {"mode": "detect"}, True),
        ("document.text.repair_unicode", {"mode": "repair"}, False),
        ("document.visual.context", {"operation": "analyze_ownership"}, True),
        ("document.visual.context", {"operation": "deduplicate_description"}, False),
        ("document.structure.extract", {"artifact_id": "a", "provider": "docling"}, True),
        ("document.structure.extract", {"do_formula_enrichment": "true"}, False),
        ("document.structure.extract", {"pipeline": "vlm"}, False),
        ("document.structure.extract", {"vlm_engine": "granitedocling"}, False),
        ("document.structure.extract", {"parameters": '{"pipeline": "vlm"}'}, False),
        ("document.structure.extract", {"parameters": {"vlm_engine": "x"}}, False),
        ("math.recognize", {}, False),
    ],
)
def test_an_allowed_capability_is_allowed_only_to_obtain_or_detect(capability, request_body, allowed):
    assert allowed_before_the_first_plan(capability, request_body) is allowed


# --- the guard itself ----------------------------------------------------------


def _preparation_with(monkeypatch, step: Callable[[], Any]) -> Preparation:
    """A run whose preparation also does ``step``, as a new stage would."""
    original = pipeline._prepare_pictures

    async def prepare(*args: Any, **kwargs: Any) -> Any:
        result = await original(*args, **kwargs)
        await step()
        return result

    monkeypatch.setattr(pipeline, "_prepare_pictures", prepare)
    return _run("text-and-picture")


def _post(path: str, body: dict[str, Any]) -> Callable[[], Any]:
    async def step() -> None:
        async with httpx.AsyncClient() as client:
            await client.post(f"http://toolbox.differential.test{path}", json=body)

    return step


def _execute(capability: str, body: dict[str, Any]) -> Callable[[], Any]:
    async def step() -> None:
        async with httpx.AsyncClient() as client:
            await client.post(
                f"http://toolbox.differential.test/v1/capabilities/{capability}:execute",
                files={"file": ("request.json", json.dumps(body).encode())},
            )

    return step


@pytest.mark.parametrize(
    ("capability", "body"),
    [
        ("math.recognize", {}),
        ("document.structure.repair", {"operation": "join_tail", "dry_run": False}),
        ("document.visual.context", {"operation": "deduplicate_description"}),
    ],
)
def test_the_guard_refuses_a_call_outside_the_list(monkeypatch, capability, body):
    seen = _preparation_with(monkeypatch, _execute(capability, body))

    assert seen.violations() == [f"capability outside the closed list: {capability}"]


@pytest.mark.parametrize(
    ("capability", "body"),
    [
        ("math.recognize", {"artifact_id": "sha256:x"}),
        ("document.structure.repair", {"operation": "join_tail", "dry_run": False}),
        ("document.structure.extract", {"parameters": {"pipeline": "vlm"}}),
    ],
)
def test_the_guard_refuses_a_durable_submission_outside_the_list(monkeypatch, capability, body):
    step = _post(f"/v1/capabilities/{capability}:submit", body)

    assert _preparation_with(monkeypatch, step).violations() == [
        f"capability outside the closed list: {capability}"
    ]


@pytest.mark.parametrize(
    "path",
    ["/v1/vlm/chat/completions", "/v1/operations", "/v1/capabilities/math.recognize:other"],
)
def test_the_guard_refuses_any_other_post(monkeypatch, path):
    assert _preparation_with(monkeypatch, _post(path, {})).violations() == [
        f"request outside the closed list: POST {path}"
    ]


def test_the_guard_accepts_a_cancellation(monkeypatch):
    step = _post("/v1/operations/op-1:cancel", {})

    assert _preparation_with(monkeypatch, step).violations() == []


def test_the_guard_refuses_a_model_call(monkeypatch):
    from acessilia_core.agents.model_calls import current_model_calls

    async def step() -> None:
        with pytest.raises(TimeoutError):
            await current_model_calls().run(lambda: "text", timeout=1, label="describe")

    assert _preparation_with(monkeypatch, step).violations() == ["model call: describe"]


@pytest.mark.parametrize(
    ("caller", "function"),
    [
        # A function nobody calls in this phase.
        ("acessilia_core.manifest.builder", "docstruct.text.latex.bare_latex"),
        # A pending function, from another caller.
        ("acessilia_core.manifest.new_step", "docstruct.text.latex.has_latex_markup"),
    ],
)
def test_the_guard_refuses_a_new_docstruct_call(monkeypatch, caller, function):
    module, _, name = function.rpartition(".")
    core: dict[str, Any] = {"__name__": caller}
    exec(f"from {module} import {name}\nasync def step():\n    {name}('x')\n", core)  # noqa: S102

    seen = _preparation_with(monkeypatch, core["step"])

    assert _computations(seen) - _pending() == {(caller, function)}
