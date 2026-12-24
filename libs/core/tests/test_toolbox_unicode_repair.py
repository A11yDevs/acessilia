"""Real-client HTTP envelope and published-schema tests for ``document.text.repair_unicode@1``.

Unlike ``test_legacy_unicode_repair.py`` (which monkeypatches
``ToolboxUnicodeRepairClient.repair``), this module drives the real SDK client
through a fake HTTP transport (``respx``) returning the real Toolbox response
envelope, and validates Core's ``build_request`` output against the published
``unicode-repair-request@1`` JSON Schema (#1118 C-03, RV-01, RV-05).
"""

from __future__ import annotations

import json
from email.parser import BytesParser
from email.policy import HTTP
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
import unicode_repair_support
from core_config_support import core_config
from jsonschema import Draft202012Validator, ValidationError
from pddl_support import build_element, build_manifest

from acessilia_core.manifest.models import BoundingBox, Obligation, Provenance
from acessilia_core.manifest.toolbox_unicode_repair import (
    build_request,
    detect_document_evidence,
    detect_evidence_if_enabled_result,
)
from acessilia_core.pipeline.handlers import text as text_handlers
from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid
from acessilia_sdk.toolbox.recovery import automatic_recovery, grant_recovery

BASE = "http://toolbox-render.test"
ENDPOINT = f"{BASE}/v1/capabilities/document.text.repair_unicode:execute"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "unicode_repair"
REQUEST_SCHEMA = json.loads((FIXTURE_DIR / "unicode-repair-request@1.json").read_text())
RESULT_SCHEMA = json.loads((FIXTURE_DIR / "unicode-repair-result@1.json").read_text())
REQUEST_VALIDATOR = Draft202012Validator(REQUEST_SCHEMA)
RESULT_VALIDATOR = Draft202012Validator(RESULT_SCHEMA)


def _uploaded_request_json(request: httpx.Request) -> dict[str, Any]:
    raw = (
        f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode("ascii")
        + request.content
    )
    message = BytesParser(policy=HTTP).parsebytes(raw)
    for part in message.iter_parts():
        if part.get_param("name", header="content-disposition") == "file":
            body = part.get_payload(decode=True) or b""
            return json.loads(body.decode("utf-8"))
    raise AssertionError("multipart upload had no 'file' part")


def _sample_elements() -> list[Any]:
    paragraph = build_element(
        "p-1", "paragraph", text="Bras\u0131\u0301lia", reading_order=1
    ).model_copy(
        update={
            "page_number": 1,
            "provenance": [
                Provenance(
                    page_number=1,
                    bbox=BoundingBox(
                        left=10.0,
                        top=20.0,
                        right=200.0,
                        bottom=40.0,
                        coord_origin="TOPLEFT",
                    ),
                )
            ],
        }
    )
    heading = build_element("h-1", "heading", text="Ca\u0301lculo", reading_order=2)
    table = build_element(
        "t-1",
        "table",
        text="",
        metadata={
            "table_ast": {
                "caption": "Tabela C\u00b4 alculo",
                "body": [{"cells": [{"text": "h = 0"}]}],
            }
        },
        reading_order=3,
    )
    formula = build_element("f-1", "formula", text=r"h \neq 0", reading_order=4)
    picture = build_element("pic-1", "picture", text="alt", reading_order=5)
    slash = build_element(
        "s-1",
        "paragraph",
        text="\u0338",
        metadata={"negation_overlay": {"outcome": "no-host", "host": None}},
        reading_order=6,
    )
    return [paragraph, heading, table, formula, picture, slash]


@pytest.mark.parametrize("mode", ["detect", "repair"])
@pytest.mark.parametrize("override", [None, False, True])
def test_build_request_validates_against_published_schema(
    mode: str, override: bool | None
) -> None:
    request = build_request(
        _sample_elements(),
        mode=mode,  # type: ignore[arg-type]
        language="pt-BR",
        allow_standalone_override=override,
    )

    REQUEST_VALIDATOR.validate(request)
    RESULT_VALIDATOR.validate(unicode_repair_support.fake_repair(request))


def test_request_schema_rejects_invalid_contract_and_list_bbox() -> None:
    request = build_request(_sample_elements()[:1], mode="repair", language="pt-BR")
    REQUEST_VALIDATOR.validate(request)

    wrong_contract = {**request, "contract": "unicode-repair-request@1"}
    with pytest.raises(ValidationError):
        REQUEST_VALIDATOR.validate(wrong_contract)

    list_bbox = {
        **request,
        "elements": [{**request["elements"][0], "bbox": [0.0, 0.0, 1.0, 1.0]}],
    }
    with pytest.raises(ValidationError):
        REQUEST_VALIDATOR.validate(list_bbox)


def test_real_client_detect_and_repair_unwrap_toolbox_envelope() -> None:
    """Drive the real ToolboxUnicodeRepairClient over HTTP returning the real envelope."""
    config = core_config()
    element = _sample_elements()[0]
    seen_modes: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        payload = _uploaded_request_json(request)
        REQUEST_VALIDATOR.validate(payload)
        seen_modes.append(payload["mode"])
        envelope = unicode_repair_support.fake_repair_envelope(payload)
        RESULT_VALIDATOR.validate(envelope["document"])
        return httpx.Response(200, json=envelope)

    with respx.mock() as router:
        route = router.post(ENDPOINT).mock(side_effect=answer)

        evidence = detect_document_evidence(
            [element], language="pt-BR", toolbox=config.toolbox
        )
        assert evidence is not None
        assert evidence["elements_with_signal"] == 1
        assert evidence["dotless"] == 1
        assert evidence["combining_marks"] == 1
        assert element.text == "Bras\u0131\u0301lia"

        obligation = Obligation(
            id="o-unicode",
            kind="repair-legacy-unicode",
            target_ids=[element.id],
            admissible_methods=["unicode-repair", "human-review"],
            method_costs={"unicode-repair": 5, "human-review": 100},
            rationale="Legacy text needs Unicode repair",
        )
        manifest = build_manifest([element], [obligation])
        result = text_handlers._handle_unicode_repair_method(
            manifest, "o-unicode", config=config
        )

    assert route.call_count == 2
    assert seen_modes == ["detect", "repair"]
    assert result.success is True
    assert element.text == "Bras\u00edlia"
    assert element.metadata["unicode_repair"]["edited"] is True
    assert element.metadata["unicode_repair"]["rules"] == ["dotless-base"]
    assert element.metadata["unicode_repair"]["edits"] == 1


@pytest.mark.parametrize(
    "bad_envelope",
    [
        {"status": "succeeded", "capability": "document.text.repair_unicode@1"},
        {
            "status": "succeeded",
            "capability": "document.text.repair_unicode@1",
            "document": None,
        },
    ],
)
def test_envelope_without_document_raises_provider_output_invalid(
    bad_envelope: dict[str, Any],
) -> None:
    config = core_config()
    element = _sample_elements()[0]
    obligation = Obligation(
        id="o-unicode",
        kind="repair-legacy-unicode",
        target_ids=[element.id],
        admissible_methods=["unicode-repair", "human-review"],
        method_costs={"unicode-repair": 5, "human-review": 100},
        rationale="Legacy text needs Unicode repair",
    )
    manifest = build_manifest([element], [obligation])

    with respx.mock() as router:
        router.post(ENDPOINT).mock(
            return_value=httpx.Response(200, json=bad_envelope)
        )
        with pytest.raises(ToolboxProviderOutputInvalid):
            detect_document_evidence(
                [element], language="pt-BR", toolbox=config.toolbox
            )
        with pytest.raises(ToolboxProviderOutputInvalid):
            text_handlers._handle_unicode_repair_method(
                manifest, "o-unicode", config=config
            )


def test_automatic_recovery_skips_the_detect_probe_and_marks_the_skip() -> None:
    """RV-01/RV-02 (#1142 correction): a configured, enabled detect probe is still never called during recovery.

    Removing the ``may_submit`` guard in
    ``detect_evidence_if_enabled_result`` would let this call reach the
    Toolbox client, which the asserted zero ``call_count`` below would catch;
    the guard's own degraded branch must additionally mark the skip so
    ``payload._is_payload_cacheable`` can keep the result out of the cache.
    """
    config = core_config()
    element = _sample_elements()[0]

    with respx.mock(assert_all_called=False) as router:
        route = router.post(ENDPOINT).mock(
            return_value=httpx.Response(200, json={"status": "succeeded"})
        )
        with automatic_recovery():
            detection = detect_evidence_if_enabled_result(
                [element],
                legacy_unicode_repair="detect",
                language="pt-BR",
                toolbox=config.toolbox,
            )

    assert route.call_count == 0
    assert detection.evidence is None
    assert [observation.kind for observation in detection.observations] == [
        "legacy-unicode-recovery-skipped"
    ]


def test_a_recovery_with_a_permission_makes_the_detect_probe(monkeypatch) -> None:
    from acessilia_core.manifest import toolbox_unicode_repair as tur

    detected = tur.UnicodeRepairDetection(evidence={"probe": "answered"})
    monkeypatch.setattr(tur, "detect_document_evidence_result", lambda *_args, **_kwargs: detected)
    with automatic_recovery():
        grant_recovery(SimpleNamespace(may_send=lambda *_call: True))
        assert detect_evidence_if_enabled_result(
            [_sample_elements()[0]], legacy_unicode_repair="detect", language="pt-BR",
            toolbox=core_config().toolbox,
        ) is detected


def test_real_client_multibatch_detect_and_repair_validate_wire_bounds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real HTTP transport: multi-batch detect and two-step repair stay within bounds."""
    from acessilia_core.manifest import toolbox_unicode_repair as tur

    config = core_config()
    monkeypatch.setattr(tur, "MAX_ELEMENTS", 2)

    p1 = build_element("p1-1", "paragraph", text="C\u00b4 alculo C\u00b4 alculo C\u00b4 alculo", reading_order=1)
    p1.page_number = 1
    p2 = build_element("p2-1", "paragraph", text="C\u00b4 alculo C\u00b4 alculo", reading_order=2)
    p2.page_number = 2
    p3 = build_element("p3-1", "paragraph", text="ratio ` a rate h fi ca", reading_order=3)
    p3.page_number = 3
    elements = [p1, p2, p3]

    seen: list[tuple[str, bool | None, int]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        payload = _uploaded_request_json(request)
        REQUEST_VALIDATOR.validate(payload)
        assert len(payload["elements"]) <= 2
        seen.append(
            (
                payload["mode"],
                payload["policy"]["allow_standalone_override"],
                len(payload["elements"]),
            )
        )
        envelope = unicode_repair_support.fake_repair_envelope(payload)
        RESULT_VALIDATOR.validate(envelope["document"])
        return httpx.Response(200, json=envelope)

    with respx.mock() as router:
        router.post(ENDPOINT).mock(side_effect=answer)

        evidence = detect_document_evidence(
            elements, language="pt-BR", toolbox=config.toolbox
        )
        assert evidence is not None
        assert evidence["spacing_word_internal"] == 5
        assert evidence["allow_standalone_applied"] is True

        obligation = Obligation(
            id="o-unicode",
            kind="repair-legacy-unicode",
            target_ids=[e.id for e in elements],
            admissible_methods=["unicode-repair", "human-review"],
            method_costs={"unicode-repair": 5, "human-review": 100},
            rationale="Legacy text needs Unicode repair",
        )
        manifest = build_manifest(elements, [obligation])
        result = text_handlers._handle_unicode_repair_method(
            manifest, "o-unicode", config=config
        )

    assert result.success is True
    assert p3.text == "ratio \u00e0 rate h fica"
    assert seen == [
        ("detect", None, 2),
        ("detect", None, 1),
        ("detect", None, 2),
        ("detect", None, 1),
        ("repair", True, 2),
        ("repair", True, 1),
    ]
