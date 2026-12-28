"""``document.fusion.compare@1`` over a real, kept-alive HTTP connection.

The other suites replace ``ToolboxFusionCompareClient.compare``, so no socket is
ever opened. These tests keep the real client: a connection that outlives the
answer must be closed on the event loop that opened it, or the answer is lost.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from core_config_support import toolbox_config
from fusion_compare_support import fake_fusion_compare_envelope
from pddl_support import build_element, build_manifest

from acessilia_core.pipeline.fusion_compare_wire import element_payload, page_input
from acessilia_core.pipeline.toolbox_fusion_compare import (
    compare_context,
    compare_operation,
)


def _uploaded_request(content_type: str, body: bytes) -> dict:
    """The JSON request the multipart upload carries."""
    message = BytesParser(EmailMessage, policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body
    )
    for part in message.iter_parts():
        if part.get_param("name", header="content-disposition") == "file":
            return json.loads(part.get_payload(decode=True))
    raise AssertionError("the request carries no file part")


class _KeepAliveToolbox(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keeps the connection open after the answer

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        request = _uploaded_request(self.headers["Content-Type"], body)
        envelope = {"status": "succeeded", **fake_fusion_compare_envelope(request)}
        answer = json.dumps(envelope).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *_args: object) -> None:
        """Keep the test output quiet."""


@pytest.fixture
def keep_alive_toolbox() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _KeepAliveToolbox)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_an_answer_over_a_kept_alive_connection_is_not_lost(keep_alive_toolbox):
    """The client closes on its own loop, not after it: no ``Event loop is closed``."""
    element = build_element("p-1", "paragraph", text="Text of page 1.")
    element.page_number = 1

    outcome = compare_operation(
        [page_input(1, primary=[element_payload(element, page_number=1)], secondary=[])],
        operation="skeleton_order",
        context=compare_context(
            build_manifest([element], []),
            primary_provider="docling",
            secondary_provider="mineru",
        ),
        toolbox=toolbox_config(base_url=keep_alive_toolbox, base_urls=""),
        target_id="ob-1",
        target_ids={1: ("p-1",)},
    )

    assert outcome.failure is None
    assert [page.page_number for page in outcome.pages] == [1]
