"""A Toolbox with the durable operations profile, faked at the HTTP level (#1068).

It deduplicates by operation id and records every submission, which is the
oracle of the identified recognition and commitment pilot tests. ``serve``
answers over a real socket, for a job in another process; the ordinary tests
mount it on ``respx``.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import respx

URL = "http://identified.test"
AUTH = "tbx-identified-01"
OPERATION = "X-Acessilia-Operation-Id"
HEADERS = {"X-Acessilia-Authority-Id": AUTH}
IMAGES = {name: b"\x89PNG\r\n\x1a\n" + name.encode() for name in ("formula-a", "formula-b", "formula-c")}


def recognition(latex: str, agreement: float | None = None) -> dict:
    return {
        "contract": "math-recognition@2", "outcome": "recognized",
        "candidates": [{"latex": latex, "confidence": 0.7, "text_layer_agreement": agreement}],
        "equation_number": {"label": "", "stripped_latex": ""},
        "provenance": {
            "capability": "math.recognize", "capability_version": 2, "provider": "fixture",
            "provider_version": "1", "docstruct_version": "1", "cache_hit": False,
            "recognition_mode": "remote_ocr",
        },
    }


async def no_time(_call: str) -> None:
    """The answer comes at once."""


class Toolbox:
    """The durable profile: authority, artifacts, ``:submit``, status, result, cancel."""

    def __init__(self, router: respx.MockRouter | None = None) -> None:
        self.asynchronous = True
        #: The providers the manifest of ``math.recognize@2`` binds.
        self.bound = ["pp-formulanet", "rapid-latex-ocr", "fixture"]
        self.refusals = 0
        self.refusal = {"admission_committed": False, "refusal_stage": "pre_admission"}
        self.attempts: list[str] = []
        self.lose_submit_response = False
        #: The answer is lost, and the command never reached the store.
        self.lose_submission = False
        self.authority = AUTH
        self.pending_reads = 0
        self.final = "finished"
        self.error: dict | None = None
        self.document = recognition("x + y")
        self.before_submit = lambda: None
        self.spend = no_time
        self.stored: set[str] = set()
        self.submissions: list[str] = []
        self.commands: dict[str, dict] = {}
        self.cancelled: set[str] = set()
        if router is not None:
            router.route(host="identified.test").mock(side_effect=self._answer)

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        """The request takes effect when it arrives; the answer may be slow."""
        response = self._handle(request)
        name = request.url.path.replace(":", "/").rpartition("/")[2]
        await self.spend(name if name in {"artifacts", "submit", "result", "cancel", "authority"} else "status")
        return response

    @contextmanager
    def serve(self) -> Iterator[str]:
        """The address of this Toolbox on a local socket."""
        toolbox, lock = self, threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                content = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with lock:
                    response = toolbox._handle(httpx.Request(
                        self.command, f"http://{self.headers['Host']}{self.path}",
                        headers=dict(self.headers), content=content,
                    ))
                self.send_response(response.status_code)
                for name in ("X-Acessilia-Authority-Id", "Content-Type"):
                    if name in response.headers:
                        self.send_header(name, response.headers[name])
                self.send_header("Content-Length", str(len(response.content)))
                self.end_headers()
                self.wfile.write(response.content)

            do_GET = do_POST = answer

            def log_message(self, *_args) -> None:
                """Quiet."""

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/operations/authority":
            return httpx.Response(200, headers=HEADERS, json={"authority_id": AUTH})
        if path == "/v1/capabilities":
            return httpx.Response(200, json=self._catalogue())
        if path == "/v1/artifacts":
            image = next(item for item in IMAGES.values() if item in request.read())
            artifact = "sha256:" + hashlib.sha256(image).hexdigest()
            self.stored.add(artifact)
            return httpx.Response(200, json={"artifact_id": artifact})
        if path.endswith(":submit"):
            return self._submit(request)
        operation = path.split("/")[3].split(":")[0]
        if self.authority != AUTH:
            return httpx.Response(200, headers={"X-Acessilia-Authority-Id": self.authority}, json={
                **self._identity(operation), "authority_id": self.authority, "state": "finished", "terminal": True})
        if operation not in self.commands:
            return self._refuse(404, "operation_not_found")
        if path.endswith(":cancel"):
            self.cancelled.add(operation)
            return self._status(operation, 200)
        if path.endswith("/result"):
            return httpx.Response(200, headers=HEADERS, json={
                **self._identity(operation), "status": "succeeded", "document": self.document,
                "provenance": {"provider_version": "1"},
            })
        self.pending_reads -= 1
        return self._status(operation, 200)

    def _catalogue(self) -> list[dict]:
        """Both versions list every registered provider; only the binding differs."""
        registered = ["docling-math", "fixture", "pp-formulanet", "rapid-latex-ocr"]
        return [
            {"id": "math.recognize", "version": version, "providers": registered, "declared_providers": bound}
            for version, bound in ((1, registered), (2, self.bound))
        ]

    def _refuse(self, status: int, code: str, **details) -> httpx.Response:
        return httpx.Response(status, headers=HEADERS, json={"code": code, "message": code, "details": details})

    def _identity(self, operation: str) -> dict:
        return {"contract_version": "operations.v1-candidate", "authority_id": AUTH, "operation_id": operation}

    def _status(self, operation: str, http_status: int, **extra) -> httpx.Response:
        state = "running" if self.pending_reads >= 0 and http_status == 200 else self.final
        if operation in self.cancelled:
            state = "cancelled"
        if http_status == 202:
            state = "queued"
        return httpx.Response(http_status, headers=HEADERS, json={
            **self._identity(operation), "state": state,
            "terminal": state in {"finished", "failed", "cancelled"},
            "cancel_requested": operation in self.cancelled, "error": self.error, **extra,
        })

    def _submit(self, request: httpx.Request) -> httpx.Response:
        if not self.asynchronous:
            return self._refuse(503, "operation_authority_unavailable")
        operation = request.headers.get(OPERATION)
        if operation is None:
            return self._refuse(400, "invalid_input", field="operation_id")
        self.before_submit()
        self.attempts.append(operation)
        if len(self.attempts) <= self.refusals:
            return self._refuse(503, "operation_authority_unavailable", **self.refusal)
        if self.lose_submission:
            raise httpx.ReadTimeout("lost before admission")
        body = json.loads(request.content)
        assert body["artifact_id"] in self.stored
        self.submissions.append(operation)
        replayed = operation in self.commands
        assert self.commands.setdefault(operation, body) == body
        if self.lose_submit_response:
            raise httpx.ReadTimeout("response lost after admission")
        return self._status(operation, 200 if replayed else 202, poll_after_ms=1)
