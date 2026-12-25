"""Before the first plan a run does only what the closed list allows (#804).

``acessilia_core.planning.preparation`` holds the list. The runs here go through
the whole pipeline, in single, dual and presentation modes, until the first plan
would be built. A capability outside the list, a request that corrects instead of
detecting, a model call or a Docstruct computation in the Core fails.

Some Docstruct calls remain.
``tests/fixtures/preparation_docstruct_pending.json`` pins each one to its
function, its caller and the task that removes it. The list only shrinks: here
against the runs, and against the base branch in
``scripts/check_docstruct_allowlist.py``.

The guard is a test, not a barrier at run time. It proves what the Core asks for
in the runs below, not which options the Toolbox's own configuration gives a
provider (``docs/architecture/bootstrap-facts-f1a.md``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from acessilia_core.pipeline import orchestrator as pipeline
from acessilia_core.planning.commitment import NewSubmission
from acessilia_core.planning.preparation import (
    PREPARATION_CAPABILITIES,
    allowed_before_the_first_plan,
)
from acessilia_sdk.toolbox import capabilities as sdk_capabilities
from acessilia_sdk.toolbox.clients import ToolboxDurableClient
from acessilia_sdk.toolbox.errors import ToolboxContractViolation
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired
from acessilia_sdk.toolbox.transport import execute_capability
from backend.services import operation_journal as journal
from backend.services.logical_commitment import SqliteLogicalCommitments
from backend.services.recovery_permission import PilotRecovery
from tests.differential.fake_toolbox import Interrupted
from tests.differential.runner import CASES
from tests.preparation_observer import OFFLOADED, Job, Preparation, preparation_of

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


def _run(name: str, *, job: Job | None = None) -> Preparation:
    case, options = RUNS[name]
    return preparation_of(CASES / case / "case.json", **options, job=job)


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


def test_the_docstruct_of_the_fake_toolbox_is_not_the_cores(runs):
    """The dual run's fusion is computed by the fake Toolbox, not by the Core."""
    assert any(name.startswith("docstruct.fusion.") for name in runs["dual-provider"].fake_docstruct)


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


EXTRACT, REPAIR = "document.structure.extract", "document.structure.repair"
ARRANGE = "document.structure.arrange"
VISUAL, UNICODE = "document.visual.context", "document.text.repair_unicode"


@pytest.mark.parametrize(
    ("capability", "request_body", "allowed"),
    [
        (REPAIR, {"operation": "join_tail", "dry_run": True}, True),
        (REPAIR, {"operation": "join_tail", "dry_run": False}, False),
        (REPAIR, {"operation": "join_tail", "dry_run": 1}, False),
        (REPAIR, {"operation": "join_tail", "dry_run": "true"}, False),
        (REPAIR, {"operation": "join_tail"}, False),
        (REPAIR, {"operation": "repair_headings", "dry_run": True}, False),
        (REPAIR, {"operation": "new_unknown", "dry_run": True}, False),
        (REPAIR, {"operation": ["join_tail"], "dry_run": True}, False),
        (REPAIR, {"dry_run": True}, False),
        (UNICODE, {"mode": "detect"}, True),
        (UNICODE, {"mode": "repair"}, False),
        (VISUAL, {"operation": "analyze_ownership"}, True),
        (VISUAL, {"operation": "deduplicate_description"}, False),
        (EXTRACT, {"artifact_id": "a", "provider": "docling"}, True),
        (EXTRACT, {"artifact_id": "a", "provider": "mineru"}, True),
        (EXTRACT, {"artifact_id": "a"}, False),
        (EXTRACT, {"provider": "nougat"}, False),
        (EXTRACT, {"provider": "teleocr"}, False),
        (EXTRACT, {"provider": "mineru-hyb"}, False),
        (EXTRACT, {"provider": "docling", "do_formula_enrichment": "true"}, False),
        (EXTRACT, {"provider": "docling", "pipeline": "vlm"}, False),
        (EXTRACT, {"provider": "docling", "vlm_engine": "granitedocling"}, False),
        (EXTRACT, {"provider": "docling", "parameters": '{"pipeline": "vlm"}'}, False),
        (EXTRACT, {"provider": "docling", "parameters": {"vlm_engine": "x"}}, False),
        ("math.recognize", {}, False),
    ],
)
def test_an_allowed_capability_is_allowed_only_to_obtain_or_detect(capability, request_body, allowed):
    request = {"version": "1", **request_body}

    assert allowed_before_the_first_plan(capability, request) is allowed


#: One accepted request of each capability, without its version.
ACCEPTED: dict[str, dict[str, Any]] = {
    **{capability: {} for capability in PREPARATION_CAPABILITIES},
    EXTRACT: {"provider": "docling"},
    REPAIR: {"operation": "join_tail", "dry_run": True},
    UNICODE: {"mode": "detect"},
    VISUAL: {"operation": "analyze_ownership"},
}


@pytest.mark.parametrize("capability", PREPARATION_CAPABILITIES)
def test_the_exception_is_for_a_reviewed_version(capability):
    def allowed(**version: Any) -> bool:
        return allowed_before_the_first_plan(capability, {**ACCEPTED[capability], **version})

    # A form carries the version as text, a durable submission as a number.
    assert allowed(version="1") and allowed(version=1)
    assert not allowed()  # the Toolbox would choose
    for other in (2, "2", 999, "01", True, 1.0, None, [1]):
        assert not allowed(version=other), other


def test_a_new_default_version_is_refused(monkeypatch):
    """The SDK selecting another contract version is a change to review here."""
    capability = "media.inspect"
    current = sdk_capabilities.TOOLBOX_CAPABILITIES[capability]
    monkeypatch.setitem(
        sdk_capabilities.TOOLBOX_CAPABILITIES, capability, replace(current, contract_version=2)
    )

    assert _run("text-and-picture").violations() == [
        f"capability outside the closed list: {capability}"
    ]


# --- the guard itself ----------------------------------------------------------


def _preparation_with(
    monkeypatch, step: Callable[[], Any], *, job: Job | None = None
) -> Preparation:
    """A run whose preparation also does ``step``, as a new stage would.

    The step follows the enrichment stage, which every run passes, a resumed one
    too.
    """
    orchestrator = pipeline.PddlAccessibilityOrchestrator
    original = orchestrator._load_or_enrich_manifest

    async def enrich(*args: Any, **kwargs: Any) -> Any:
        result = await original(*args, **kwargs)
        await step()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(orchestrator, "_load_or_enrich_manifest", enrich)
        return _run("text-and-picture", job=job)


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
        ("document.structure.extract", {"provider": "nougat"}),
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


def _core_step(caller: str, function: str, body: str, **names: Any) -> Callable[[], Any]:
    """A step of the Core module ``caller``; ``body`` calls ``function`` as ``f``."""
    module, _, name = function.rpartition(".")
    core: dict[str, Any] = {"__name__": caller, **names}
    exec(f"from {module} import {name} as f\nasync def step():\n    {body}\n", core)  # noqa: S102
    return core["step"]


def _new_calls(seen: Preparation) -> set[tuple[str, str]]:
    return _computations(seen) - _pending()


@pytest.mark.parametrize(
    ("caller", "function"),
    [
        # A function nobody calls in this phase.
        ("acessilia_core.manifest.builder", "docstruct.text.latex.bare_latex"),
        # A pending function, from another caller.
        ("acessilia_core.manifest.new_step", "docstruct.text.latex.has_latex_markup"),
        # The SDK and the service compute nothing either.
        ("acessilia_sdk.toolbox.clients", "docstruct.text.latex.bare_latex"),
        ("backend.services.new_step", "docstruct.text.latex.bare_latex"),
    ],
)
def test_the_guard_refuses_a_new_docstruct_call(monkeypatch, caller, function):
    step = _core_step(caller, function, "f('x')")

    assert _new_calls(_preparation_with(monkeypatch, step)) == {(caller, function)}


@pytest.fixture
def running_pool() -> Iterator[ThreadPoolExecutor]:
    """A pool whose only thread runs before the guard starts to watch."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(int).result()
        yield pool


CALLER, FUNCTION = "acessilia_core.manifest.new_step", "docstruct.text.latex.bare_latex"


@pytest.mark.parametrize(
    ("body", "caller"),
    [
        ("alias = f; alias('x')", CALLER),
        ("import functools; functools.partial(f, 'x')()", CALLER),
        # A library calls it back: the caller is not the nearest frame.
        ("import textwrap; textwrap.indent('x', '', predicate=f)", CALLER),
        ("from acessilia_core.blocking import run_blocking; await run_blocking(f, 'x')", OFFLOADED),
        ("import asyncio; await asyncio.to_thread(f, 'x')", OFFLOADED),
        ("import asyncio; await asyncio.to_thread(lambda: f('x'))", CALLER),
        ("import asyncio; await asyncio.get_running_loop().run_in_executor(pool, f, 'x')", OFFLOADED),
        ("import asyncio; asyncio.get_running_loop().call_soon(f, 'x'); await asyncio.sleep(0)", OFFLOADED),
        ("import threading; t = threading.Thread(target=f, args=('x',)); t.start(); t.join()", OFFLOADED),
    ],
    ids=[
        "alias", "partial", "callback", "run_blocking", "to_thread",
        "to_thread-wrapper", "running-thread", "event-loop", "new-thread",
    ],
)
def test_no_way_of_calling_docstruct_escapes_the_guard(monkeypatch, running_pool, body, caller):
    step = _core_step(CALLER, FUNCTION, body, pool=running_pool)

    assert _new_calls(_preparation_with(monkeypatch, step)) == {(caller, FUNCTION)}


def test_an_offloaded_pending_call_is_a_new_one(monkeypatch):
    """A pending call is one caller's: without the caller it is not pending."""
    function = "docstruct.text.latex.has_latex_markup"
    step = _core_step(
        "acessilia_core.manifest.builder", function,
        "from acessilia_core.blocking import run_blocking; await run_blocking(f, 'x')",
    )

    assert _new_calls(_preparation_with(monkeypatch, step)) == {(OFFLOADED, function)}


# --- a job: its journal, a recovery and a resume --------------------------------


@pytest.fixture
def job(tmp_path, monkeypatch) -> Job:
    """A job on the service's own ports, with its files in a temporary directory."""
    from backend.config.settings import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    return Job("job-preparation")


def _states(job: Job) -> dict[str, str]:
    """The state of each journalled operation, by its capability."""
    return {
        str(entry.capability).partition("@")[0]: entry.state
        for entry in journal.list_task_entries(job.job_id)
    }


def _executed(seen: Preparation) -> list[str]:
    return [capability for capability, _ in seen.executed]


def _assert_inside_the_list(seen: Preparation) -> None:
    assert seen.violations() == []
    assert _new_calls(seen) == set()


def test_a_job_journals_its_preparation_and_stays_inside_the_list(runs, job):
    seen = _run("text-and-picture", job=job)

    assert seen.reached_plan
    _assert_inside_the_list(seen)
    assert _executed(seen) == _executed(runs["text-and-picture"])
    assert _states(job) == dict.fromkeys((EXTRACT, "document.structure.arrange", VISUAL), "finished")


@pytest.mark.parametrize(
    ("capability", "reaches_plan"),
    [(EXTRACT, False), (ARRANGE, False), (VISUAL, True)],
)
def test_a_recovery_of_the_preparation_executes_nothing(job, capability, reaches_plan):
    """The run dies without an answer; the recovery only reads what was retained."""
    job.dies_at = capability
    interrupted = _run("text-and-picture", job=job)
    assert isinstance(interrupted.stopped, Interrupted)
    assert _states(job)[capability] == "unresolved"
    job.dies_at, job.recovering = None, True

    recovered = _run("text-and-picture", job=job)

    # What it cannot read it does not ask for: it suspends. The visual context is
    # the last call, so a recovery that reads its answer has all it needs.
    assert recovered.reached_plan is reaches_plan
    assert isinstance(recovered.stopped, ToolboxRecoveryRequired) is not reaches_plan
    assert recovered.executed == []
    _assert_inside_the_list(recovered)


#: The detections of ``text-and-picture``, which carry no identity.
DETECTIONS = [REPAIR] * 4


@pytest.fixture
def pilot(job) -> Job:
    """The same job, enrolled in the commitment pilot before its recovery."""
    store = SqliteLogicalCommitments()
    store.enroll(
        job.job_id, NewSubmission(document_sha256="0" * 64, access_scope="0123456789abcdef")
    )
    job.permission = PilotRecovery(lambda connection: store.confirm_window(connection, job.job_id))
    return job


@pytest.mark.parametrize(
    ("dies_at", "asked"),
    [
        (EXTRACT, [ARRANGE, *DETECTIONS, VISUAL]),
        (ARRANGE, [*DETECTIONS, VISUAL]),
        (VISUAL, []),
    ],
)
def test_a_recovery_of_a_pilot_job_executes_only_the_closed_list(pilot, dies_at, asked):
    """It reads the answer the run died without and asks for what nobody sent (#1068)."""
    pilot.dies_at = dies_at
    interrupted = _run("text-and-picture", job=pilot)
    assert isinstance(interrupted.stopped, Interrupted)
    pilot.dies_at, pilot.recovering = None, True

    recovered = _run("text-and-picture", job=pilot)

    assert recovered.reached_plan
    assert _executed(recovered) == asked
    _assert_inside_the_list(recovered)


def test_the_guard_refuses_a_forbidden_call_of_a_pilot_recovery(monkeypatch, pilot):
    """The permission says what may be sent again, not what belongs before the plan."""
    pilot.dies_at = VISUAL
    _run("text-and-picture", job=pilot)
    pilot.dies_at, pilot.recovering = None, True

    async def step() -> None:
        async with httpx.AsyncClient(base_url="http://toolbox.differential.test") as client:
            with pytest.raises(ToolboxContractViolation):  # the fake reads the body it got
                await execute_capability(
                    client, "document.table.normalize", provider="docstruct-tables",
                    artifact_id="sha256:x",
                )

    seen = _preparation_with(monkeypatch, step, job=pilot)

    assert seen.violations() == ["capability outside the closed list: document.table.normalize"]


@pytest.mark.parametrize(
    ("dies_at", "asked"),
    [
        (VISUAL, [VISUAL]),  # from the manifest's checkpoint
        (None, []),  # from the enrichment's
    ],
    ids=["manifest", "enrichment"],
)
def test_a_resumed_preparation_stays_inside_the_list(job, dies_at, asked):
    job.dies_at = dies_at
    _run("text-and-picture", job=job)
    job.dies_at = None

    resumed = _run("text-and-picture", job=job)

    assert resumed.reached_plan
    assert _executed(resumed) == asked
    _assert_inside_the_list(resumed)


@pytest.mark.parametrize(
    ("dies_at", "recovering"), [(VISUAL, False), (None, False), (None, True)],
    ids=["manifest", "enrichment", "recovery"],
)
def test_the_guard_refuses_a_forbidden_call_in_a_continued_job(
    monkeypatch, job, dies_at, recovering
):
    job.dies_at = dies_at
    _run("text-and-picture", job=job)
    job.dies_at, job.recovering = None, recovering
    recognize = _execute("math.recognize", {})
    compute = _core_step(
        CALLER, FUNCTION,
        "from acessilia_core.blocking import run_blocking; await run_blocking(f, 'x')",
    )

    async def step() -> None:
        await recognize()
        await compute()

    seen = _preparation_with(monkeypatch, step, job=job)

    assert seen.violations() == ["capability outside the closed list: math.recognize"]
    assert _new_calls(seen) == {(OFFLOADED, FUNCTION)}


@pytest.mark.parametrize(
    ("capability", "version", "refused"),
    [("math.recognize", 2, True), (EXTRACT, 2, True), (EXTRACT, None, True), (EXTRACT, 1, False)],
)
def test_the_guard_sees_the_sdks_durable_submission(monkeypatch, job, capability, version, refused):
    """No capability of the preparation is submitted today; the SDK's client is
    the binding a new one would use."""

    async def step() -> None:
        client = ToolboxDurableClient(
            base_url="http://toolbox.differential.test", provider="docling", retries=0
        )
        try:
            await client.submit(
                capability, task_id=job.job_id, operation_id="op-1", artifact_id="sha256:x",
                expected_authority_id=job.AUTHORITY, before_submit=lambda *_: None, version=version,
            )
        finally:
            await client.close()

    seen = _preparation_with(monkeypatch, step, job=job)

    assert _executed(seen)[-1] == capability
    assert seen.violations() == [f"capability outside the closed list: {capability}"] * refused
