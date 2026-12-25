"""Watch a pipeline run until its first plan (#804, guard of the closed list).

:func:`preparation_of` runs one differential case through the whole pipeline
against the fake Toolbox, stops it where the first plan would be built, and
returns what the Core did until then: the capabilities it executed, the model
calls it submitted and the Docstruct functions it called.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType
from typing import Any
from urllib.parse import unquote

import httpx
import pytest

import tests.differential.fake_toolbox as fake_module
import tests.differential.runner as runner
from acessilia_core.pipeline import orchestrator as pipeline
from acessilia_core.planning.preparation import allowed_before_the_first_plan
from acessilia_sdk.toolbox.operation import AUTHORITY_ID_HEADER, OPERATION_ID_HEADER
from acessilia_sdk.toolbox.recovery import (
    RecoveryPermission,
    ToolboxRecoveryRequired,
    automatic_recovery,
    grant_recovery,
)

#: The two ways of asking for a capability: a call and a durable submission.
_CAPABILITY_CALL = re.compile(r"/v1/capabilities/(?P<capability>[^/]+):(?:execute|submit)")
#: The requests, besides a ``GET``, that execute nothing: staging the source and
#: cancelling an operation.
_INERT_POST = re.compile(r"/v1/artifacts|/v1/operations/[^/]+:cancel")


#: The caller of a Docstruct function that a thread or the event loop runs by
#: itself, so that no frame says who asked for it. It is never a pending call.
OFFLOADED = "<offloaded>"
_TESTS = "<tests>"
_PRODUCT = frozenset({"acessilia_core", "acessilia_sdk", "backend"})
_ROOT = Path(__file__).resolve().parents[1]
#: The fake Toolbox runs Docstruct, as the real one does.
_TEST_FOLDERS = tuple(f"{folder}/" for folder in (_ROOT / "tests", *_ROOT.glob("libs/*/tests")))


class FirstPlan(BaseException):
    """The run reached its first plan; it goes no further."""


@dataclass
class Preparation:
    """What the Core did before the first plan."""

    #: ``(capability, request)`` in order, called or submitted; the request is
    #: its form or JSON fields, with those of the JSON document it sends.
    executed: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    #: Every other request that is neither a read nor inert.
    other_requests: list[str] = field(default_factory=list)
    model_calls: list[str] = field(default_factory=list)
    #: ``(caller module or OFFLOADED, docstruct module.function)``.
    docstruct: set[tuple[str, str]] = field(default_factory=set)
    #: The Docstruct functions the fake Toolbox ran, which are its own.
    fake_docstruct: set[str] = field(default_factory=set)
    reached_plan: bool = False
    #: What ended a job's run before its first plan, if anything did.
    stopped: BaseException | None = None

    def capabilities(self) -> set[str]:
        return {capability for capability, _ in self.executed}

    def violations(self) -> list[str]:
        """The calls outside the closed list, as messages."""
        return [
            *(
                f"capability outside the closed list: {capability}"
                for capability, request in self.executed
                if not allowed_before_the_first_plan(capability, request)
            ),
            *(f"request outside the closed list: {path}" for path in self.other_requests),
            *(f"model call: {label}" for label in self.model_calls),
        ]


def _request_body(fake: fake_module.FakeToolbox, request: httpx.Request) -> dict[str, Any]:
    fields: dict[str, Any]
    if request.headers.get("content-type", "").startswith("application/json"):
        fields, files = json.loads(request.content), {}
    else:
        form, files = fake_module._form(request)
        fields = dict(form)
    try:
        document = json.loads(fake._input(fields, files))
    except (ValueError, fake_module._Unanswerable):
        return fields  # the source itself, or no input
    return {**fields, **document} if isinstance(document, dict) else fields


def _record(seen: Preparation, fake: fake_module.FakeToolbox, request: httpx.Request) -> None:
    path = unquote(request.url.path)
    if request.method == "GET":
        return
    if request.method == "POST" and (call := _CAPABILITY_CALL.fullmatch(path)):
        seen.executed.append((call["capability"], _request_body(fake, request)))
    elif request.method != "POST" or not _INERT_POST.fullmatch(path):
        seen.other_requests.append(f"{request.method} {path}")


class _RecordingRunner:
    """The run's model-call port: records the call, which never runs."""

    def __init__(self, seen: Preparation) -> None:
        self._seen = seen

    async def run(self, call: Any, *, timeout: float, label: str) -> Any:
        self._seen.model_calls.append(label)
        raise TimeoutError("no model answers before the first plan")


def _origin(frame: FrameType) -> str | None:
    """Who a call to Docstruct belongs to; ``None``, Docstruct itself.

    The nearest frame of the product, the tests or Docstruct decides, past any
    library frame between them. A function handed to a thread or to the event
    loop has none: it is :data:`OFFLOADED`, never ignored.
    """
    caller = frame.f_back
    while caller is not None:
        module = caller.f_globals.get("__name__", "")
        if module.partition(".")[0] == "docstruct":
            return None
        if module.partition(".")[0] in _PRODUCT:
            return module
        if caller.f_code.co_filename.startswith(_TEST_FOLDERS):
            return _TESTS
        if module == "asyncio.events":
            break  # the frames below started the loop, not this call
        caller = caller.f_back
    return OFFLOADED


@contextmanager
def _watching_docstruct(seen: Preparation) -> Iterator[None]:
    """Record each Docstruct function called from outside it, in every thread."""

    def profile(frame: FrameType, event: str, _arg: Any) -> None:
        if event != "call":
            return
        module = frame.f_globals.get("__name__", "")
        name = frame.f_code.co_name
        if (
            not module.startswith("docstruct.")
            # A class body, a constructor or a comparison of a shared type.
            or name.startswith("<")
            or (name.startswith("__") and name.endswith("__"))
        ):
            return
        origin = _origin(frame)
        if origin == _TESTS:
            seen.fake_docstruct.add(f"{module}.{name}")
        elif origin is not None:
            seen.docstruct.add((origin, f"{module}.{name}"))

    previous = sys.getprofile(), threading.getprofile()
    # The threads that already run too: a pool's worker outlives a run.
    threading.setprofile_all_threads(profile)
    try:
        yield
    finally:
        threading.setprofile_all_threads(previous[1])
        sys.setprofile(previous[0])


def _use_wire_clients(patch: pytest.MonkeyPatch) -> None:
    """Undo the suite's session answers, so every call reaches the fake Toolbox."""
    from acessilia_sdk.toolbox.clients import (
        ToolboxStructureArrangeClient,
        ToolboxTableNormalizeClient,
        ToolboxVisualContextClient,
    )
    from acessilia_sdk.toolbox.clients.json_document import JsonDocumentCapabilityClient

    for client in (
        ToolboxStructureArrangeClient, ToolboxTableNormalizeClient, ToolboxVisualContextClient,
    ):
        patch.setattr(client, "execute_document", JsonDocumentCapabilityClient.execute_document)


@dataclass
class Job:
    """A job of the service: its real journal and checkpoints, over several runs.

    The Toolbox discloses its authority and retains each result, which a
    recovery reads by the operation's id.
    """

    job_id: str
    #: The capability whose answer the run dies without receiving.
    dies_at: str | None = None
    #: Whether the run is an automatic recovery, which admits no new work.
    recovering: bool = False
    #: What that recovery may submit all the same, as a job of the pilot (#1068).
    permission: RecoveryPermission | None = None
    #: What the Toolbox keeps between the runs.
    toolbox: dict[str, Any] = field(default_factory=dict)

    AUTHORITY = "guard-store"

    def answer(self, request: httpx.Request, serve: Any) -> httpx.Response:
        """``serve(request)``, as a Toolbox with an operations store answers it."""
        results = self.toolbox.setdefault("results", {})
        path = unquote(request.url.path)
        if path == "/v1/operations/authority":
            response = httpx.Response(200, json={"authority_id": self.AUTHORITY})
        elif read := re.fullmatch(r"/v1/operations/([^/]+)/result", path):
            retained = results.get(read[1])
            response = httpx.Response(200 if retained else 404, json=retained or {})
        elif read := re.fullmatch(r"/v1/operations/([^/]+)", path):
            response = httpx.Response(200 if read[1] in results else 404, json={
                "operation_id": read[1], "authority_id": self.AUTHORITY,
                "state": "finished", "terminal": True,
            })
        else:
            response = serve(request)
            call = _CAPABILITY_CALL.fullmatch(path)
            if call and response.is_success:
                operation_id = request.headers.get(OPERATION_ID_HEADER, "")
                results[operation_id] = {
                    **response.json(), "contract_version": "operations.v1-candidate",
                    "operation_id": operation_id, "authority_id": self.AUTHORITY,
                    "capability": f"{call['capability']}@1", "capability_version": 1,
                }
                if call["capability"] == self.dies_at:
                    raise fake_module.Interrupted(f"the run dies at {self.dies_at}", [])
        response.headers[AUTHORITY_ID_HEADER] = self.AUTHORITY
        return response


def preparation_of(
    case: Path, *, presentation: bool = False, legacy_unicode: bool = False, job: Job | None = None
) -> Preparation:
    """What the Core does with ``case`` until its first plan, as ``job`` if given."""
    seen = Preparation()

    class Watched(fake_module.FakeToolbox):
        def handle(self, request: httpx.Request) -> httpx.Response:
            _record(seen, self, request)
            serve = super().handle
            return job.answer(request, serve) if job else serve(request)

        def _document_text_repair_unicode(
            self, form: dict[str, str], files: dict[str, bytes]
        ) -> dict[str, Any]:
            from unicode_repair_support import fake_repair

            return fake_repair(json.loads(self._input(form, files)))

    def first_plan(*_args: Any, **_kwargs: Any) -> Any:
        seen.reached_plan = True
        raise FirstPlan

    with pytest.MonkeyPatch.context() as patch:
        _use_wire_clients(patch)
        patch.setattr(fake_module, "FakeToolbox", Watched)
        patch.setattr(
            "backend.services.model_calls.get_model_calls", lambda: _RecordingRunner(seen)
        )
        patch.setattr(pipeline, "_is_presentation", lambda _inspection: presentation)
        patch.setattr(pipeline.PddlAccessibilityOrchestrator, "_build_plan", first_plan)
        if legacy_unicode:
            patch.setitem(runner.ENVIRONMENT, "LEGACY_UNICODE_REPAIR", "repair")
        if job:
            from backend.services.run_ports import service_run_ports

            patch.setitem(runner.ENVIRONMENT, "TOOLBOX_VERIFY_AUTHORITY", "true")
            patch.setattr(runner, "_ports", lambda *_: service_run_ports(job.job_id))
        with _watching_docstruct(seen), automatic_recovery(bool(job and job.recovering)):
            if job and job.recovering and job.permission:
                grant_recovery(job.permission)
            try:
                runner.run_case(case, toolbox_store=job.toolbox if job else None)
            except FirstPlan:
                pass  # the end of the preparation; ``first_plan`` recorded it
            except (fake_module.Interrupted, ToolboxRecoveryRequired) as error:
                seen.stopped = error
    return seen


__all__ = ["OFFLOADED", "FirstPlan", "Job", "Preparation", "preparation_of"]
