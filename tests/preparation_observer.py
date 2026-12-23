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
from tests.differential.fake_toolbox import FakeToolbox, _form

#: The two ways of asking for a capability: a call and a durable submission.
_CAPABILITY_CALL = re.compile(r"/v1/capabilities/(?P<capability>[^/]+):(?:execute|submit)")
#: The requests, besides a ``GET``, that execute nothing: staging the source and
#: cancelling an operation.
_INERT_POST = re.compile(r"/v1/artifacts|/v1/operations/[^/]+:cancel")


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
    #: ``caller file -> docstruct module.function``.
    docstruct: set[tuple[str, str]] = field(default_factory=set)
    reached_plan: bool = False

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


def _request_body(fake: FakeToolbox, request: httpx.Request) -> dict[str, Any]:
    fields: dict[str, Any]
    if request.headers.get("content-type", "").startswith("application/json"):
        fields, files = json.loads(request.content), {}
    else:
        form, files = _form(request)
        fields = dict(form)
    try:
        document = json.loads(fake._input(fields, files))
    except (ValueError, fake_module._Unanswerable):
        return fields  # the source itself, or no input
    return {**fields, **document} if isinstance(document, dict) else fields


def _record(seen: Preparation, fake: FakeToolbox, request: httpx.Request) -> None:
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


@contextmanager
def _watching_docstruct(seen: Preparation) -> Iterator[None]:
    """Record each Docstruct function a Core frame calls, in every thread."""

    def profile(frame: FrameType, event: str, _arg: Any) -> None:
        caller = frame.f_back
        if event != "call" or caller is None:
            return
        module = frame.f_globals.get("__name__", "")
        origin = caller.f_globals.get("__name__", "")
        name = frame.f_code.co_name
        if (
            module.startswith("docstruct.")
            and origin.startswith("acessilia_core.")
            # A class body, a constructor or a comparison of a shared type.
            and not name.startswith("<")
            and not (name.startswith("__") and name.endswith("__"))
        ):
            seen.docstruct.add((origin, f"{module}.{name}"))

    previous = sys.getprofile(), threading.getprofile()
    threading.setprofile(profile)
    sys.setprofile(profile)
    try:
        yield
    finally:
        sys.setprofile(previous[0])
        threading.setprofile(previous[1])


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


def preparation_of(
    case: Path, *, presentation: bool = False, legacy_unicode: bool = False
) -> Preparation:
    """What the Core does with ``case`` until its first plan."""
    seen = Preparation()

    class Watched(FakeToolbox):
        def handle(self, request: httpx.Request) -> httpx.Response:
            _record(seen, self, request)
            return super().handle(request)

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
        with _watching_docstruct(seen):
            try:
                runner.run_case(case)
            except FirstPlan:
                pass
    return seen


__all__ = ["FirstPlan", "Preparation", "preparation_of"]
