"""Contracts and canonical integration for Vision/Data structured outputs."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from agno.exceptions import ModelProviderError
from agno.run.base import RunStatus
from canonical_document_support import build_canonical_document
from pydantic import ValidationError

from acessilia_core.agents.output_schemas import (
    DataOutput,
    VisionOutput,
    validate_structured_content,
    validate_structured_run,
)
from acessilia_core.agents.salvage import RegionOwner
from acessilia_core.manifest.table_normalize_wire import structured_normalize_request
from docstruct.tables.structured import table_ast_from_structured_rows
from tests.core_config_support import model_config, toolbox_config
from tests.pddl_support import build_element, build_manifest


def _capability_ast(output: DataOutput) -> dict:
    """The AST the capability builds from the reading the Core sends.

    ``DataOutput.table_ast()`` left the Core with #1135: the reading is
    normalized by ``document.table.normalize@1``, so this test drives the
    request the Core builds and the builder the capability runs on it.
    """
    request = structured_normalize_request(
        "t-1",
        [[cell.model_dump() for cell in row.cells] for row in output.rows],
        caption=output.caption,
        notes=output.notes,
        warnings=output.warnings,
    )
    return table_ast_from_structured_rows(
        [
            [SimpleNamespace(**cell) for cell in row["cells"]]
            for row in request["structured_rows"]
        ],
        caption=request["caption"],
        notes=request["notes"],
        warnings=request["warnings"],
    )


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (RunStatus.error, "model run failed"),
        (RunStatus.cancelled, "Agent run did not complete"),
        (RunStatus.paused, "Agent run did not complete"),
    ],
)
def test_unsuccessful_agent_run_cannot_publish_valid_looking_content(status, message):
    content = VisionOutput(
        kind="description", description="A blue circle.", language="en",
        confidence=0.9, mentioned_elements=["circle"],
    )
    response = SimpleNamespace(status=status, content=content)
    with pytest.raises(RuntimeError, match=message):
        validate_structured_run(response, VisionOutput)


def test_vision_output_requires_description_for_description_kind() -> None:
    with pytest.raises(ValidationError):
        VisionOutput(
            kind="description",
            description="",
            language="pt-BR",
            confidence=0.8,
            mentioned_elements=[],
        )


def test_vision_description_normalizes_empty_optional_formula() -> None:
    output = VisionOutput(
        kind="description",
        description="A sunset over a city.",
        language="en",
        confidence=0.98,
        mentioned_elements=["sunset", "city"],
        formula_latex="  ",
    )

    assert output.formula_latex is None


def _vision_json(**fields) -> str:
    payload = {
        "language": "pt-BR",
        "confidence": 0.9,
        "mentioned_elements": [],
        "warnings": [],
        **fields,
    }
    return json.dumps(payload)


def test_a_description_that_also_carries_a_formula_keeps_the_description() -> None:
    """006.pdf, page 29: kind='description' with formula_latex='NaCl' failed the job."""
    output = validate_structured_content(
        _vision_json(
            kind="description",
            description="Cubic crystals of sodium chloride (NaCl).",
            formula_latex="NaCl",
        ),
        VisionOutput,
    )

    assert output.kind == "description"
    assert output.description.startswith("Cubic crystals of sodium chloride")
    assert output.formula_latex is None
    assert output.warnings == [
        "formula_latex dropped because kind is 'description': NaCl"
    ]
    # The orchestrator revalidates the dumped output; that must be a no-op.
    assert VisionOutput.model_validate(output.model_dump()) == output


@pytest.mark.parametrize("description", ["", "   "])
def test_a_description_with_only_a_formula_becomes_a_formula(description: str) -> None:
    # A whitespace-only description counts as absent because AgentOutput strips
    # strings; this pins that, since it decides which branch applies.
    output = validate_structured_content(
        _vision_json(kind="description", description=description, formula_latex="E=mc^2"),
        VisionOutput,
    )

    assert (output.kind, output.formula_latex) == ("formula", "E=mc^2")
    assert output.warnings == [
        "kind changed from 'description' to 'formula': only formula_latex was provided"
    ]
    assert VisionOutput.model_validate(output.model_dump()) == output


@pytest.mark.parametrize("description", ["", "   "])
def test_a_description_with_neither_text_nor_formula_is_still_rejected(description: str) -> None:
    with pytest.raises(ValidationError, match="description is required"):
        validate_structured_content(
            _vision_json(kind="description", description=description), VisionOutput
        )


def test_json_content_is_validated_into_the_requested_schema() -> None:
    result = validate_structured_content(
        """{
            "kind": "formula",
            "description": "",
            "language": "und",
            "confidence": 0.75,
            "mentioned_elements": ["equação"],
            "formula_latex": "E=mc^2",
            "warnings": []
        }""",
        VisionOutput,
    )

    assert isinstance(result, VisionOutput)
    assert result.formula_latex == "E=mc^2"


@pytest.mark.parametrize("opening_fence", ["```json", "```JSON", "```"])
def test_fenced_json_content_is_validated_into_the_requested_schema(
    opening_fence: str,
) -> None:
    result = validate_structured_content(
        f"""{opening_fence}
        {{
            "kind": "formula",
            "description": "",
            "language": "und",
            "confidence": 0.75,
            "mentioned_elements": ["equation"],
            "formula_latex": "E=mc^2",
            "warnings": []
        }}
        ```""",
        VisionOutput,
    )

    assert isinstance(result, VisionOutput)
    assert result.formula_latex == "E=mc^2"


def test_non_json_fence_is_not_silently_accepted() -> None:
    with pytest.raises(ValidationError):
        validate_structured_content(
            """```yaml
            kind: formula
            ```""",
            VisionOutput,
        )


def test_data_table_preserves_cells_spans_and_warnings_in_canonical_ast() -> None:
    output = DataOutput(
        kind="table",
        rows=[
            {
                "cells": [
                    {"text": "Produto", "header": True, "scope": "col"},
                    {"text": "Valor", "header": True, "scope": "col"},
                ]
            },
            {
                "cells": [
                    {"text": "Arroz", "rowspan": 2},
                    {"text": ""},
                ]
            },
        ],
        caption="Preços",
        notes=["Fonte: levantamento interno."],
        language="pt-BR",
        confidence=0.91,
        warnings=["Uma célula está ilegível."],
    )

    ast = _capability_ast(output)

    assert ast["header"][0]["cells"][0]["header"] is True
    assert ast["body"][0]["cells"][0]["rowspan"] == 2
    assert ast["body"][0]["cells"][1]["text"] == ""
    assert ast["footer"] == [
        {
            "cells": [
                {
                    "text": "Fonte: levantamento interno.",
                    "colspan": 2,
                }
            ]
        }
    ]
    assert ast["metadata"]["warnings"] == ["Uma célula está ilegível."]

    document = build_canonical_document(
        {"pages": [{"blocks": [{"type": "table", "table_ast": ast}]}]},
        toolbox=toolbox_config(),
    )
    table = document["sections"][0]["blocks"][0]
    assert table["rows"][1] == ["Arroz", ""]
    assert table["table_ast"]["footer"][0]["cells"][0]["text"] == (
        "Fonte: levantamento interno."
    )


def test_data_formula_rejects_table_rows() -> None:
    with pytest.raises(ValidationError):
        DataOutput(
            kind="formula",
            rows=[{"cells": [{"text": "x"}]}],
            latex="x",
            language="und",
            confidence=1.0,
        )


def test_data_formula_rejects_table_notes() -> None:
    with pytest.raises(ValidationError):
        DataOutput(
            kind="formula",
            latex="x",
            notes=["Nota exclusiva de tabela"],
            language="und",
            confidence=1.0,
        )


def test_data_output_normalizes_blank_optional_latex_and_caption() -> None:
    output = DataOutput(
        kind="table",
        rows=[{"cells": [{"text": "Item"}]}],
        latex="  ",
        caption="\n ",
        language="en",
        confidence=0.9,
    )

    assert output.latex is None
    assert output.caption is None


def test_data_formula_rejects_blank_latex_after_normalization() -> None:
    with pytest.raises(ValidationError, match="latex is required"):
        DataOutput(
            kind="formula",
            latex="  ",
            language="und",
            confidence=1.0,
        )


def test_data_table_keeps_row_headers_in_body() -> None:
    output = DataOutput(
        kind="table",
        rows=[
            {
                "cells": [
                    {"text": "Janeiro", "header": True, "scope": "row"},
                    {"text": "10"},
                ]
            },
            {
                "cells": [
                    {"text": "Fevereiro", "header": True, "scope": "row"},
                    {"text": "12"},
                ]
            },
        ],
        language="pt-BR",
        confidence=0.9,
    )

    ast = _capability_ast(output)

    assert "header" not in ast
    assert ast["body"][0]["cells"][0] == {
        "text": "Janeiro",
        "header": True,
        "scope": "row",
    }


def test_all_header_table_keeps_final_row_in_body() -> None:
    output = DataOutput(
        kind="table",
        rows=[
            {"cells": [{"text": "Group", "header": True, "scope": "colgroup"}]},
            {"cells": [{"text": "Value", "header": True, "scope": "col"}]},
        ],
        language="en",
        confidence=0.9,
    )

    ast = _capability_ast(output)

    assert ast["header"] == [
        {"cells": [{"text": "Group", "header": True, "scope": "colgroup"}]}
    ]
    assert ast["body"] == [
        {"cells": [{"text": "Value", "header": True, "scope": "col"}]}
    ]


@pytest.mark.asyncio
async def test_vision_agent_requests_and_returns_its_output_schema(monkeypatch) -> None:
    from acessilia_core.agents import vision_agent as vision_module

    captured: dict = {}

    class FakeAgent:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def run(self, **_kwargs):
            content = {
                "kind": "description",
                "description": "Um círculo azul.",
                "language": "pt-BR",
                "confidence": 0.96,
                "mentioned_elements": ["círculo"],
                "warnings": [],
            }
            return type("Response", (), {"content": content})()

    monkeypatch.setattr(vision_module, "Agent", FakeAgent)
    monkeypatch.setattr(vision_module, "get_agno_model", lambda *_args, **_kwargs: object())

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image"
    )

    assert captured["output_schema"] is VisionOutput
    assert isinstance(result, VisionOutput)
    assert result.description == "Um círculo azul."


#: What qwen3-vl-8b returned for an image on page 25 of 006.pdf: a formula padded
#: with "\\text{ }" until max_tokens cut the JSON string off.
TRUNCATED_FORMULA = '{\n  "kind": "formula",\n  "formula_latex": "x = ' + "\\\\text{ }" * 200


def _scripted_vision_agent(monkeypatch, answers: list[object]):
    from acessilia_core.agents import vision_agent as vision_module

    calls: list[dict] = []

    class FakeAgent:
        def __init__(self, **_kwargs):
            pass

        def run(self, **kwargs):
            calls.append(kwargs)
            answer = answers[len(calls) - 1]
            if isinstance(answer, Exception):
                raise answer
            return type("Response", (), {"content": answer})()

    monkeypatch.setattr(vision_module, "Agent", FakeAgent)
    monkeypatch.setattr(vision_module, "get_agno_model", lambda *_args, **_kwargs: object())
    return vision_module, calls


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["describe_region", "inspect_page"])
async def test_each_vision_call_takes_its_model_and_deadline_from_the_agent_models(
    monkeypatch, model_calls, call
) -> None:
    """The agent's ``ModelConfig`` (distinct values, not the settings') reaches the
    model factory and bounds the call."""
    vision_module, _ = _scripted_vision_agent(
        monkeypatch, [VALID_FORMULA if call == "describe_region" else BLANK_PAGE]
    )
    models = model_config(model_call_timeout_seconds=17)
    built, deadlines = [], []
    run = model_calls.run

    async def capture_deadline(function, *, timeout, label):
        deadlines.append(timeout)
        return await run(function, timeout=timeout, label=label)

    monkeypatch.setattr(
        vision_module, "get_agno_model", lambda m, _t, **_k: built.append(m) or object()
    )
    monkeypatch.setattr(model_calls, "run", capture_deadline)
    agent = vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=models)

    if call == "describe_region":
        await agent.describe_region(b"image", "embedded_image")
    else:
        await agent.inspect_page(b"image", page_num=1, total_pages=1)

    assert built and all(m is models for m in built)
    assert deadlines == [vision_module.model_call_deadline(17)]


def _context_retry_vision(monkeypatch, answers: list[object]):
    from acessilia_core.agents import vision_agent as vision_module

    calls: list[dict] = []
    model_budgets: list[int | None] = []

    class FakeAgent:
        def __init__(self, **_kwargs):
            pass

        def run(self, **kwargs):
            calls.append(kwargs)
            answer = answers[len(calls) - 1]
            if isinstance(answer, Exception):
                raise answer
            if hasattr(answer, "status"):
                # An Agno run as the provider ends it: no exception, a status.
                return answer
            return type("Response", (), {"content": answer})()

    def fake_model(*_args, **kwargs):
        model_budgets.append(kwargs["max_tokens"])
        return object()

    monkeypatch.setattr(vision_module, "Agent", FakeAgent)
    monkeypatch.setattr(vision_module, "get_agno_model", fake_model)
    return vision_module, calls, model_budgets


VALID_FORMULA = {
    "kind": "formula",
    "formula_latex": "x = y",
    "language": "pt-BR",
    "confidence": 0.8,
    "mentioned_elements": [],
    "warnings": [],
}


@pytest.mark.asyncio
async def test_vision_agent_retries_a_truncated_answer(monkeypatch) -> None:
    from acessilia_core.logger import logger

    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [TRUNCATED_FORMULA, VALID_FORMULA]
    )
    infos: list[str] = []
    sink = logger.add(infos.append, level="INFO", format="{message}")
    try:
        result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
            b"image", "embedded_image", page_num=25
        )
    finally:
        logger.remove(sink)

    assert isinstance(result, VisionOutput)
    assert result.formula_latex == "x = y"
    assert len(calls) == 2
    assert vision_module.RETRY_INSTRUCTION not in calls[0]["input"]
    assert calls[1]["input"].endswith(vision_module.RETRY_INSTRUCTION)
    # Every try sends the image again: that is what a retry costs.
    assert all([image.content for image in call["images"]] == [b"image"] for call in calls)
    # A recovered region is logged, so the retry rate can be measured.
    assert any("2/2" in message and "embedded_image" in message for message in infos)


@pytest.mark.asyncio
async def test_vision_agent_gives_up_after_its_attempts(monkeypatch) -> None:
    from acessilia_core.agents.vision_agent import REGION_ATTEMPTS
    from acessilia_core.logger import logger

    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [TRUNCATED_FORMULA] * REGION_ATTEMPTS
    )
    critical: list[str] = []
    warnings: list[str] = []
    sinks = [
        logger.add(critical.append, level="CRITICAL", format="{message}"),
        logger.add(
            warnings.append,
            level="WARNING",
            format="{message}",
            filter=lambda record: record["level"].name == "WARNING",
        ),
    ]
    try:
        result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
            b"image", "embedded_image", page_num=25
        )
    finally:
        for sink in sinks:
            logger.remove(sink)

    assert result is None
    assert len(calls) == REGION_ATTEMPTS
    assert len(critical) == 1
    assert len(warnings) == REGION_ATTEMPTS - 1
    # The retry warning names the cause, without the rejected answer itself.
    for message in warnings:
        assert "Invalid JSON" in message and "line 3" in message
        assert "\\text{ }" not in message
        assert len(message) < 500


@pytest.mark.asyncio
async def test_vision_agent_does_not_retry_a_provider_failure(monkeypatch) -> None:
    # A timeout gets one more try (see the timeout tests below); any other
    # provider error may be permanent and fails at once.
    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [ModelProviderError("HTTP 500 from the provider"), VALID_FORMULA]
    )

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=25
    )

    assert result is None
    assert len(calls) == 1


def _png_bytes(width: int, height: int) -> bytes:
    from io import BytesIO

    from PIL import Image as PILImage

    output = BytesIO()
    PILImage.new("RGB", (width, height), color="white").save(output, format="PNG")
    return output.getvalue()


@pytest.mark.asyncio
async def test_context_overflow_retries_full_page_with_smaller_image_and_token_cap(
    monkeypatch, fake_toolbox_render,
):
    from io import BytesIO

    from PIL import Image as PILImage

    from acessilia_core.agents.run_helpers import AgentRunError
    from acessilia_core.i18n import reset_request_locale, set_request_locale
    from acessilia_core.logger import logger
    from backend.config.settings import settings

    vision_module, calls, budgets = _context_retry_vision(
        monkeypatch,
        [
            AgentRunError("model run failed: Context size has been exceeded"),
            VALID_FORMULA,
        ],
    )
    monkeypatch.setattr(settings, "vision_region_max_tokens", 1234)
    model_options = []
    model_factory = vision_module.get_agno_model

    def capture_model(*_args, **kwargs):
        model_options.append(kwargs)
        return model_factory(**kwargs)

    monkeypatch.setattr(vision_module, "get_agno_model", capture_model)
    warnings: list[str] = []
    critical: list[str] = []
    sinks = [
        logger.add(
            warnings.append,
            level="WARNING",
            format="{message}",
            filter=lambda record: record["level"].name == "WARNING",
        ),
        logger.add(critical.append, level="CRITICAL", format="{message}"),
    ]
    image = _png_bytes(400, 240)
    # Pinned, so the expected English message holds on a pt_BR machine too.
    token = set_request_locale("en_US")
    try:
        result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
            image, "full_page_fallback", page_num=14, total_pages=14
        )
    finally:
        reset_request_locale(token)
        for sink in sinks:
            logger.remove(sink)

    assert isinstance(result, VisionOutput)
    assert len(calls) == 2
    first_image = calls[0]["images"][0].content
    retry_image = calls[1]["images"][0].content
    with PILImage.open(BytesIO(first_image)) as first, PILImage.open(
        BytesIO(retry_image)
    ) as retry:
        assert first.size == (400, 240)
        # ``pdf.render@3`` bounds the retry with ``shrink_to``, a shade in
        # pixels per page unit: the Toolbox derives the page of a raster from
        # its own resolution (400 px at the default 96 dpi is 300 pt), so half
        # of it is 150 px (#1131, addendum §4.3).
        assert retry.size == (150, 90)
    assert budgets == [None, 1234]
    # The bound the retry asks for: the shrink, not a pixel count (#1131).
    assert fake_toolbox_render.parameters[0]["shrink_to"] == 0.5
    assert fake_toolbox_render.requests[0]["version"] == "3"
    assert "reasoning_enabled" not in model_options[0]
    assert model_options[1]["reasoning_enabled"] is False
    assert calls[0]["input"] == calls[1]["input"]
    assert len(warnings) == 1 and "Context limit exceeded" in warnings[0]
    assert critical == []


@pytest.mark.asyncio
async def test_context_retry_does_not_consume_a_region_answer_attempt(monkeypatch, fake_toolbox_render):
    from acessilia_core.agents.run_helpers import AgentRunError
    from backend.config.settings import settings

    vision_module, calls, budgets = _context_retry_vision(
        monkeypatch,
        [
            AgentRunError("Context size has been exceeded"),
            {},  # invalid answer consumes the first answer attempt
            VALID_FORMULA,
        ],
    )
    monkeypatch.setattr(settings, "vision_region_max_tokens", 1234)

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        _png_bytes(400, 240), "full_page_fallback", page_num=14, total_pages=14
    )

    assert isinstance(result, VisionOutput)
    assert len(calls) == 3
    assert calls[0]["images"][0].content != calls[1]["images"][0].content
    assert calls[1]["images"][0].content == calls[2]["images"][0].content
    assert calls[0]["input"] == calls[1]["input"]
    assert calls[2]["input"].endswith(vision_module.RETRY_INSTRUCTION)
    assert budgets == [None, 1234, 1234]


@pytest.mark.asyncio
async def test_context_overflow_is_critical_only_after_the_smaller_request_fails(
    monkeypatch, fake_toolbox_render,
):
    from acessilia_core.agents.run_helpers import AgentRunError
    from acessilia_core.i18n import reset_request_locale, set_request_locale
    from acessilia_core.logger import logger

    error = AgentRunError("model run failed: maximum context length exceeded")
    vision_module, calls, _ = _context_retry_vision(monkeypatch, [error, error])
    warnings: list[str] = []
    critical: list[str] = []
    sinks = [
        logger.add(
            warnings.append,
            level="WARNING",
            format="{message}",
            filter=lambda record: record["level"].name == "WARNING",
        ),
        logger.add(critical.append, level="CRITICAL", format="{message}"),
    ]
    # Pinned, so the expected English message holds on a pt_BR machine too.
    token = set_request_locale("en_US")
    try:
        result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
            _png_bytes(400, 240), "full_page_image", page_num=11, total_pages=14
        )
    finally:
        reset_request_locale(token)
        for sink in sinks:
            logger.remove(sink)

    assert result is None
    assert len(calls) == 2
    assert len(warnings) == 1 and "Context limit exceeded" in warnings[0]
    assert len(critical) == 1 and "maximum context length exceeded" in critical[0]


def _errored_run(status, content):
    from types import SimpleNamespace

    return SimpleNamespace(status=status, content=content)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first_answer",
    [
        # Agno does not raise on a provider error: the run ends with status
        # error, and validate_structured_run raises AgentRunError (#319).
        "error",
        # A run that stopped without completing carries the provider message.
        "cancelled",
    ],
)
async def test_context_overflow_from_the_run_status_is_recovered(
    monkeypatch, fake_toolbox_render, first_answer
):
    from agno.run.base import RunStatus

    from backend.config.settings import settings

    status = "error" if first_answer == "error" else RunStatus.cancelled
    vision_module, calls, budgets = _context_retry_vision(
        monkeypatch,
        [
            _errored_run(status, "Context size has been exceeded."),
            VALID_FORMULA,
        ],
    )
    monkeypatch.setattr(settings, "vision_region_max_tokens", 1234)

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        _png_bytes(400, 240), "full_page_fallback", page_num=14, total_pages=14
    )

    assert isinstance(result, VisionOutput)
    assert len(calls) == 2
    assert calls[0]["images"][0].content != calls[1]["images"][0].content
    assert budgets == [None, 1234]


@pytest.mark.asyncio
async def test_page_inspection_recovers_with_the_whole_page_budget(
    monkeypatch, fake_toolbox_render
):
    from acessilia_core.agents.output_schemas import PageInspectionOutput
    from backend.config.settings import settings

    vision_module, calls, budgets = _context_retry_vision(
        monkeypatch,
        [_errored_run("error", "Context size has been exceeded."), BLANK_PAGE],
    )
    monkeypatch.setattr(settings, "vision_region_max_tokens", 1234)
    model_options = []
    model_factory = vision_module.get_agno_model

    def capture_model(*_args, **kwargs):
        model_options.append(kwargs)
        return model_factory(**kwargs)

    monkeypatch.setattr(vision_module, "get_agno_model", capture_model)

    output = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).inspect_page(
        _png_bytes(400, 240), page_num=11, total_pages=14
    )

    assert isinstance(output, PageInspectionOutput) and output.kind == "blank"
    assert budgets == [None, 1234]
    assert "reasoning_enabled" not in model_options[0]
    assert model_options[1]["reasoning_enabled"] is False


@pytest.mark.asyncio
async def test_a_failed_toolbox_render_lets_the_context_error_stand(monkeypatch):
    from acessilia_core.logger import logger
    from acessilia_core.toolbox import vision_payload

    def unreachable_toolbox(*_args, **_kwargs):
        raise ValueError("Toolbox base_url must be an absolute http(s) URL")

    monkeypatch.setattr(vision_payload, "make_toolbox_client", unreachable_toolbox)
    vision_module, calls, _ = _context_retry_vision(
        monkeypatch,
        [_errored_run("error", "Context size has been exceeded."), VALID_FORMULA],
    )
    critical: list[str] = []
    sink = logger.add(critical.append, level="CRITICAL", format="{message}")
    try:
        result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
            _png_bytes(400, 240), "full_page_image", page_num=11, total_pages=14
        )
    finally:
        logger.remove(sink)

    assert result is None
    assert len(calls) == 1
    assert len(critical) == 1 and "Context size has been exceeded" in critical[0]


@pytest.mark.asyncio
async def test_the_smaller_image_is_rendered_with_the_agent_toolbox_config(monkeypatch):
    """The context retry renders on the run's Toolbox, not one built from the settings."""
    from acessilia_core.toolbox import vision_payload

    run_toolbox = toolbox_config(retries=7)
    seen = []

    def factory(_cls, toolbox, **_kwargs):
        seen.append(toolbox)
        raise ValueError("stop after the config is seen")

    monkeypatch.setattr(vision_payload, "make_toolbox_client", factory)
    vision_module, _, _ = _context_retry_vision(
        monkeypatch,
        [_errored_run("error", "Context size has been exceeded."), VALID_FORMULA],
    )

    await vision_module.VisionAgent(region_cache=None, toolbox=run_toolbox, models=model_config()).describe_region(
        _png_bytes(400, 240), "full_page_image", page_num=11, total_pages=14
    )

    assert seen == [run_toolbox] and seen[0] is run_toolbox


#: 006.pdf, page 23 (a periodic table): the description was whole and
#: mentioned_elements listed element names until max_tokens cut the JSON off.
TRUNCATED_IN_A_LATER_FIELD = (
    '{\n  "kind": "description",\n'
    '  "description": "The image shows the Periodic Table of the Elements on a '
    'blue background, arranged in groups and periods.",\n'
    '  "language": "en",\n  "confidence": 0.9,\n  "mentioned_elements": [\n'
    + "".join(f'    "Ununennium {index}",\n' for index in range(300))
    + '    "Ununen'
)

#: The description itself loops ("Ununennium" over and over) and is cut mid-word.
TRUNCATED_IN_THE_DESCRIPTION = (
    '{\n  "kind": "description",\n'
    '  "description": "The Periodic Table of the Elements on a blue background. '
    'The elements are: '
    + "Ununennium, " * 300
    + 'Unun'
)


def _owner() -> RegionOwner:
    return RegionOwner(build_manifest([build_element("pic-1", "picture")], []), "pic-1")


@pytest.mark.asyncio
async def test_a_description_cut_off_in_a_later_field_is_salvaged(monkeypatch) -> None:
    from acessilia_core.agents.salvage import SALVAGE_WARNING
    from acessilia_core.agents.vision_agent import REGION_ATTEMPTS

    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [TRUNCATED_IN_A_LATER_FIELD] * REGION_ATTEMPTS
    )

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=23, owner=_owner()
    )

    assert isinstance(result, VisionOutput)
    assert result.kind == "description"
    assert result.description == (
        "The image shows the Periodic Table of the Elements on a blue background, "
        "arranged in groups and periods."
    )
    assert result.language == "en"
    # Recovered, not what the model meant to send: the evidence says so.
    assert result.confidence == 0.0
    assert result.warnings == [SALVAGE_WARNING]
    assert len(calls) == REGION_ATTEMPTS


@pytest.mark.asyncio
async def test_a_looping_description_is_salvaged_without_the_loop(monkeypatch) -> None:
    from acessilia_core.agents.vision_agent import REGION_ATTEMPTS

    vision_module, _ = _scripted_vision_agent(
        monkeypatch, [TRUNCATED_IN_THE_DESCRIPTION] * REGION_ATTEMPTS
    )

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=23, owner=_owner()
    )

    assert isinstance(result, VisionOutput)
    # The repetition collapses and the cut sentence is dropped.
    assert result.description == "The Periodic Table of the Elements on a blue background."
    assert result.language == "und"


#: 006.pdf, slide 37: a sentence of 14 words was said 80 times, and the Toolbox
#: collapses runs of up to 12.
VITAMIN_C = (
    "The image shows the structural formula of vitamin C. "
    "A hydroxyl group (OH) is attached to the ring carbon."
)
LOOPED_SENTENCE = "A hydroxyl group (OH) is attached to the ring carbon by one single bond."
OTHER_SENTENCE = "An oxygen atom is attached to the ring carbon by one double and one single bond."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("looped", "end"),
    [
        pytest.param([LOOPED_SENTENCE], "A hydroxyl gr", id="one-sentence"),
        pytest.param([LOOPED_SENTENCE, OTHER_SENTENCE], "A hydroxyl gr", id="two-sentences"),
        pytest.param([LOOPED_SENTENCE, OTHER_SENTENCE], f"{LOOPED_SENTENCE} An", id="cut-inside-the-loop"),
    ],
)
async def test_a_loop_of_long_sentences_is_said_once_in_the_salvaged_description(
    monkeypatch, looped, end
) -> None:
    from acessilia_core.agents.vision_agent import REGION_ATTEMPTS

    description = " ".join([VITAMIN_C, *looped * 80, end])
    answer = f'{{"kind": "description", "description": "{description}'
    vision_module, _ = _scripted_vision_agent(monkeypatch, [answer] * REGION_ATTEMPTS)

    result = await vision_module.VisionAgent(
        region_cache=None, toolbox=toolbox_config(), models=model_config(vision_region_max_tokens=16000)
    ).describe_region(b"image", "embedded_image", page_num=37, owner=_owner())

    assert isinstance(result, VisionOutput)
    assert result.description == " ".join([VITAMIN_C, *looped])


@pytest.mark.parametrize(
    "text",
    [
        " ".join([VITAMIN_C, *[LOOPED_SENTENCE] * 4]),
        " ".join([*[LOOPED_SENTENCE] * 6, "The ring has five members."]),
        "No final period",
        "",
    ],
    ids=["four-times", "text-after-it", "no-sentence-end", "empty"],
)
def test_a_repetition_that_is_not_the_loop_of_a_cut_answer_is_kept(text) -> None:
    from acessilia_core.agents.salvage import _without_final_loop

    assert _without_final_loop(text) == text


#: 006.pdf, slide 7: a bar chart the model called a formula.
CHART = (
    "Metals : Density\n\nVertical axis: Density (gram/cm3)\nHorizontal axis: Metal\n\n"
    "Values:\nAluminum: 2.70\nCadmium: 8.65\nChromium: 7.19"
)


CHART_CODE = (
    "Metals : Density\n\n\\begin{tikzpicture}\n\\begin{axis}[xlabel={Metal}, title={Metals : Density}]\n"
    "\\addplot coordinates {\n(Aluminum, 2.70)\n(Cadmium, 8.65)\n};\n\\end{axis}\n\\end{tikzpicture}"
)


async def _describe(monkeypatch, answers, classification):
    vision_module, calls = _scripted_vision_agent(monkeypatch, answers)
    result = await vision_module.VisionAgent(
        region_cache=None, toolbox=toolbox_config(), models=model_config()
    ).describe_region(b"image", classification, page_num=7)
    return result, calls


def _formula_answer(description: str, latex: str | None) -> str:
    return _vision_json(kind="formula", description=description, formula_latex=latex)


@pytest.mark.asyncio
@pytest.mark.parametrize("classification", ["full_page_image", "embedded_image"])
@pytest.mark.parametrize(
    ("description", "latex"),
    [
        pytest.param(CHART, " ", id="blank-latex"),
        pytest.param(CHART, None, id="no-latex"),
        pytest.param(CHART, CHART, id="description-copied"),
        pytest.param(CHART, CHART_CODE, id="drawing-code"),
        pytest.param("Metals : Density", CHART, id="values-only-in-the-latex"),
        pytest.param("", f"\\text{{{CHART}}}", id="text-command"),
    ],
)
async def test_a_chart_called_a_formula_is_a_description(
    monkeypatch, classification, description, latex
) -> None:
    answer = _formula_answer(description, latex)

    result, calls = await _describe(monkeypatch, [answer], classification)

    assert isinstance(result, VisionOutput)
    assert (result.kind, result.description, result.formula_latex) == ("description", CHART, None)
    assert result.warnings == [
        "kind changed from 'formula' to 'description'; formula_latex had no mathematics"
    ]
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("description", "latex"),
    [
        ("Metals : Density", "Metals : Density"),
        ("Metals : Density", CHART_CODE),
        # Invented for the chart, and delivered in its place.
        ("", "\\text{Density} = \\sum_{i=1}^{n} \\frac{m_i}{V_i}"),
    ],
    ids=["title", "drawing-code", "invented-formula"],
)
async def test_a_slide_that_was_not_described_is_asked_again(monkeypatch, description, latex) -> None:
    title = _formula_answer(description, latex)

    result, calls = await _describe(monkeypatch, [title, _formula_answer(CHART, CHART)], "full_page_image")

    assert isinstance(result, VisionOutput)
    assert result.description == CHART
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("classification", "kind"), [("full_page_image", "description"), ("embedded_image", "formula")]
)
async def test_a_described_slide_with_a_formula_is_a_description(monkeypatch, classification, kind) -> None:
    text = "A slide titled Density, with the formula of density and a photograph of a scale."

    result, _ = await _describe(monkeypatch, [_formula_answer(text, "d = m/v")], classification)

    assert isinstance(result, VisionOutput)
    assert (result.kind, result.description) == (kind, text)
    if kind == "description":
        assert result.warnings == [
            "kind changed from 'formula' to 'description'; formula_latex dropped: d = m/v"
        ]


@pytest.mark.asyncio
async def test_a_short_text_in_a_picture_is_its_description(monkeypatch) -> None:
    answer = _formula_answer("", "Central Bank")

    result, _ = await _describe(monkeypatch, [answer], "embedded_image")

    assert isinstance(result, VisionOutput)
    assert (result.kind, result.description) == ("description", "Central Bank")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "latex", ["SO_4^{2-}", "NaCl", "x", "\\text{mass} = \\text{volume}", "\\frac{\\text{mass}}{\\text{volume}}"]
)
async def test_a_formula_in_a_picture_stays_a_formula(monkeypatch, latex) -> None:
    result, _ = await _describe(monkeypatch, [_formula_answer("", latex)], "embedded_image")

    assert isinstance(result, VisionOutput)
    assert (result.kind, result.formula_latex, result.warnings) == ("formula", latex, [])


@pytest.mark.asyncio
@pytest.mark.parametrize("classification", ["formula_candidate", "formula"])
async def test_a_formula_candidate_without_latex_is_not_a_description(monkeypatch, classification) -> None:
    result, calls = await _describe(monkeypatch, [_formula_answer(CHART, " ")] * 2, classification)

    assert result is None
    assert len(calls) == 2


def test_the_lists_after_a_description_are_bounded_in_the_schema_sent() -> None:
    properties = VisionOutput.model_json_schema()["properties"]

    assert properties["mentioned_elements"]["maxItems"] == 40
    assert properties["mentioned_elements"]["items"]["maxLength"] == 80
    assert properties["warnings"]["maxItems"] == 10
    assert properties["warnings"]["items"]["maxLength"] == 300


def test_lists_over_their_bounds_are_shortened_and_the_answer_is_kept() -> None:
    output = VisionOutput.model_validate({
        "kind": "description",
        "description": "A periodic table.",
        "language": "en",
        "confidence": 0.9,
        "mentioned_elements": ["e" * 500, *(f"element {n}" for n in range(300))],
        "warnings": ["w" * 5000] * 50,
    })

    assert output.description == "A periodic table."
    assert output.mentioned_elements[0] == "e" * 80
    assert len(output.mentioned_elements) == 40
    assert output.warnings == ["w" * 300] * 10
    # A stored answer is validated again when it is read from the cache.
    assert VisionOutput.model_validate(output.model_dump(mode="json")) == output


def test_a_list_with_another_type_is_still_refused() -> None:
    fields = {"kind": "description", "description": "x", "language": "en", "confidence": 0.9}
    for value in ("circle", [1], None):
        with pytest.raises(ValidationError):
            VisionOutput.model_validate({**fields, "mentioned_elements": value})


def test_a_description_over_the_region_budget_is_truncated_and_warns() -> None:
    from acessilia_core.agents.vision_agent import (
        DESCRIPTION_CHARS_PER_TOKEN,
        _truncate_description,
    )
    from acessilia_core.i18n import t
    from acessilia_core.i18n.log_messages import MSG_VISION_TRUNCATION_NOTICE
    from backend.config.settings import settings

    limit_chars = settings.vision_region_max_tokens * DESCRIPTION_CHARS_PER_TOKEN
    output = VisionOutput(
        kind="description",
        description="a" * (limit_chars + 100),
        language="en",
        confidence=0.9,
    )

    truncated, was_truncated = _truncate_description(
        output, page_num=18, region_type="embedded_image",
        limit_tokens=settings.vision_region_max_tokens,
    )

    assert was_truncated
    assert len(truncated.description) == limit_chars
    assert truncated.description.endswith("\n\n" + t(MSG_VISION_TRUNCATION_NOTICE))
    assert truncated.warnings == [
        "description truncated to the "
        f"{settings.vision_region_max_tokens}-token budget ({limit_chars} characters kept)"
    ]


def test_a_description_within_the_region_budget_is_kept_whole() -> None:
    from acessilia_core.agents.vision_agent import _truncate_description
    from backend.config.settings import settings

    output = VisionOutput(
        kind="description", description="Short description.", language="en", confidence=0.9
    )

    kept, was_truncated = _truncate_description(
        output, page_num=18, region_type="embedded_image",
        limit_tokens=settings.vision_region_max_tokens,
    )

    assert not was_truncated
    assert kept.description == "Short description."
    assert kept.warnings == []


@pytest.mark.asyncio
async def test_a_region_on_the_general_budget_is_never_truncated(monkeypatch) -> None:
    from backend.config.settings import settings

    description = "a" * (settings.vision_region_max_tokens * 100)
    vision_module, _ = _scripted_vision_agent(
        monkeypatch,
        [{"kind": "description", "description": description, "language": "en", "confidence": 0.9}],
    )

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", full_budget=True
    )

    # Transcription content: a cut there would lose document text.
    assert isinstance(result, VisionOutput)
    assert result.description == description
    assert result.warnings == []


@pytest.mark.asyncio
async def test_a_rate_limited_region_waits_and_is_retried(monkeypatch) -> None:
    from acessilia_core.agents.vision_agent import _RATE_LIMIT_RETRIES

    class RateLimited(Exception):
        status_code = 429

    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [RateLimited("HTTP 429")] * _RATE_LIMIT_RETRIES + [VALID_FORMULA]
    )
    monkeypatch.setattr(vision_module, "_RATE_LIMIT_RETRY_SECONDS", 0)

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=7
    )

    assert isinstance(result, VisionOutput)
    assert result.formula_latex == "x = y"
    # The rate-limit retries are a budget of their own: they did not consume
    # any of the answer tries, and the answer came on the first real try.
    assert len(calls) == _RATE_LIMIT_RETRIES + 1


@pytest.mark.asyncio
async def test_a_hung_model_call_is_abandoned_at_the_deadline(monkeypatch) -> None:
    """The HTTP timeout is per read; a call that never answers must still end."""
    import asyncio
    import threading

    from acessilia_core.agents import model_call_policy, vision_agent as vision_module

    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    class HangingAgent:
        def __init__(self, **_kwargs):
            pass

        def run(self, **_kwargs):
            started.set()
            try:
                release.wait()
                raise AssertionError("the caller should already have given up")
            finally:
                finished.set()

    monkeypatch.setattr(vision_module, "Agent", HangingAgent)
    monkeypatch.setattr(vision_module, "get_agno_model", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(model_call_policy, "CALL_DEADLINE_GRACE_SECONDS", 0.05)

    call = asyncio.create_task(vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config(model_call_timeout_seconds=0)).describe_region(
        b"image", "full_page_image", page_num=14
    ))
    try:
        assert await asyncio.wait_for(call, 2) is None
        assert started.is_set() and not finished.is_set()
    finally:
        release.set()
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_provider_timeout_is_not_rewritten_as_the_deadline(monkeypatch) -> None:
    """A call that raises TimeoutError itself finishes; only an expiry is ours."""
    from acessilia_core.agents import vision_agent as vision_module

    class ProviderTimeoutAgent:
        def __init__(self, **_kwargs):
            pass

        def run(self, **_kwargs):
            raise TimeoutError("provider gave up")

    monkeypatch.setattr(vision_module, "Agent", ProviderTimeoutAgent)
    monkeypatch.setattr(vision_module, "get_agno_model", lambda *_args, **_kwargs: object())

    with pytest.raises(TimeoutError, match="provider gave up"):
        await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).inspect_page(b"image", 1, 1)


@pytest.mark.asyncio
async def test_a_call_that_times_out_is_tried_once_more(monkeypatch) -> None:
    """A stalled provider says nothing about the image, like a rate limit."""

    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [TimeoutError("provider gave up"), VALID_FORMULA]
    )

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=14
    )

    assert result is not None and result.formula_latex == "x = y"
    assert len(calls) == 2
    # The timeout retry did not consume an answer try: the retry instruction
    # is for unusable answers only.
    assert calls[1]["input"] == calls[0]["input"]


@pytest.mark.asyncio
async def test_a_call_that_keeps_timing_out_reports_the_error(monkeypatch) -> None:
    from acessilia_core.agents.vision_agent import _TIMEOUT_RETRIES

    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [TimeoutError("provider gave up")] * (_TIMEOUT_RETRIES + 1)
    )
    errors: list[str] = []

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=14, errors=errors
    )

    assert result is None
    assert len(calls) == _TIMEOUT_RETRIES + 1
    assert errors == ["TimeoutError: provider gave up"]


@pytest.mark.asyncio
async def test_a_rate_limit_budget_exhausted_degrades_the_region(monkeypatch) -> None:
    from acessilia_core.agents.vision_agent import _RATE_LIMIT_RETRIES

    class RateLimited(Exception):
        status_code = 429

    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [RateLimited("HTTP 429")] * (_RATE_LIMIT_RETRIES + 1)
    )
    monkeypatch.setattr(vision_module, "_RATE_LIMIT_RETRY_SECONDS", 0)

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=7
    )

    assert result is None
    assert len(calls) == _RATE_LIMIT_RETRIES + 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "message"),
    [
        ("cancelled", "429 Too Many Requests"),
        ("error", "429 Too Many Requests"),
        # A 429 of the provider behind OpenRouter: Agno keeps only its message.
        ("error", "Provider returned error"),
    ],
)
async def test_a_failed_run_rejected_as_a_rate_limit_is_retried(monkeypatch, status, message) -> None:
    vision_module, calls, _ = _context_retry_vision(
        monkeypatch,
        [
            _errored_run(status, message),
            VALID_FORMULA,
        ],
    )
    monkeypatch.setattr(vision_module, "_RATE_LIMIT_RETRY_SECONDS", 0)

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=7
    )

    assert isinstance(result, VisionOutput)
    assert len(calls) == 2
    # Asked again as it was: the busy provider did not use up an answer try.
    assert calls[0]["input"] == calls[1]["input"]


@pytest.mark.asyncio
async def test_completed_content_mentioning_429_is_not_mistaken_for_a_rate_limit(
    monkeypatch,
) -> None:
    vision_module, calls = _scripted_vision_agent(
        monkeypatch,
        [
            {
                "kind": "description",
                "description": "A rodovia 429 tem uma placa de rate limit na entrada.",
                "language": "pt-BR",
                "confidence": 0.9,
                "mentioned_elements": [],
                "warnings": [],
            }
        ],
    )

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(
        b"image", "embedded_image", page_num=7
    )

    # The 429 text lives in the model's answer, not in a provider failure: the
    # answer validates on the first try, with no backoff and no extra call.
    assert isinstance(result, VisionOutput)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_an_identical_region_reuses_the_cached_description(monkeypatch, tmp_path) -> None:
    from backend.services import cache as cache_module

    vision_module, calls = _scripted_vision_agent(monkeypatch, [VALID_FORMULA])
    monkeypatch.setattr(cache_module, "CACHE_DIR", tmp_path / "cache")

    first = await vision_module.VisionAgent(region_cache=cache_module.ContentCache(), toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image")
    second = await vision_module.VisionAgent(region_cache=cache_module.ContentCache(), toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image")

    assert isinstance(first, VisionOutput)
    assert second.model_dump(mode="json") == first.model_dump(mode="json")
    # The second identical call never reached the model.
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_an_agent_without_the_region_cache_neither_reads_nor_writes_it(
    monkeypatch, tmp_path
) -> None:
    """``region_cache=None`` asks the model even when an entry is stored, and stores nothing."""
    from backend.services import cache as cache_module

    vision_module, calls = _scripted_vision_agent(monkeypatch, [VALID_FORMULA] * 3)
    cache_dir = tmp_path / "cache"
    monkeypatch.setattr(cache_module, "CACHE_DIR", cache_dir)

    await vision_module.VisionAgent(region_cache=cache_module.ContentCache(), toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image")
    stored = sorted(cache_dir.rglob("*"))
    await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image")
    await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(b"other", "embedded_image")

    assert stored
    assert len(calls) == 3
    assert sorted(cache_dir.rglob("*")) == stored


@pytest.mark.asyncio
async def test_a_truncated_description_is_not_cached(monkeypatch, tmp_path) -> None:
    from backend.config.settings import settings
    from backend.services import cache as cache_module

    long_answer = {
        "kind": "description",
        "description": "a" * (settings.vision_region_max_tokens * 100),
        "language": "en",
        "confidence": 0.9,
        "mentioned_elements": [],
        "warnings": [],
    }
    vision_module, calls = _scripted_vision_agent(monkeypatch, [long_answer, long_answer])
    monkeypatch.setattr(cache_module, "CACHE_DIR", tmp_path / "cache")

    first = await vision_module.VisionAgent(region_cache=cache_module.ContentCache(), toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image")
    second = await vision_module.VisionAgent(region_cache=cache_module.ContentCache(), toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image")

    # A truncated answer is degraded: a rerun asks the model again instead of
    # being served the same cut text for the TTL.
    assert len(calls) == 2
    assert first is not None and second is not None
    assert first.description == second.description


@pytest.mark.asyncio
async def test_a_salvaged_description_is_not_cached(monkeypatch, tmp_path) -> None:
    from acessilia_core.agents.vision_agent import REGION_ATTEMPTS
    from backend.services import cache as cache_module

    vision_module, calls = _scripted_vision_agent(
        monkeypatch, [TRUNCATED_IN_A_LATER_FIELD] * (2 * REGION_ATTEMPTS)
    )
    monkeypatch.setattr(cache_module, "CACHE_DIR", tmp_path / "cache")

    first = await vision_module.VisionAgent(region_cache=cache_module.ContentCache(), toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image", owner=_owner())
    second = await vision_module.VisionAgent(region_cache=cache_module.ContentCache(), toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image", owner=_owner())

    assert isinstance(first, VisionOutput) and isinstance(second, VisionOutput)
    assert first.warnings and second.warnings
    # Both calls reached the model: the salvaged prefix is never stored.
    assert len(calls) == 2 * REGION_ATTEMPTS


def test_the_region_cache_key_varies_with_what_the_answer_depends_on() -> None:
    from acessilia_core.agents.vision_agent import _region_cache_extra
    from acessilia_core.i18n import reset_request_locale, set_request_locale

    openrouter = model_config(ai_client="openrouter", openrouter_model="test/model")

    def key(prompt="a prompt", mode="medio", budget=2000, models=openrouter, **kwargs):
        return _region_cache_extra(prompt, mode, budget, models, **kwargs)

    token = set_request_locale("en_US")
    base = key()
    reset_request_locale(token)

    assert key(prompt="another prompt") != base
    assert key(mode="detalhado") != base
    assert key(budget=1500) != base
    # The same model name under another client is a different ask.
    assert key(models=model_config(ai_client="ollama", ollama_model="test/model")) != base
    assert key(
        models=model_config(ai_client="toolbox", toolbox_vlm_provider="test/model")
    ) != base
    # The stored notice text is localized, so the locale is part of the key.
    token = set_request_locale("pt_BR")
    localized = key()
    reset_request_locale(token)
    assert localized != base

    full_page_key = key(budget=None, context_retry_max_tokens=2000)
    assert key(budget=None, context_retry_max_tokens=1500) != full_page_key


BLANK_PAGE = {"kind": "blank", "language": "und", "confidence": 0.9}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call, answer, budget",
    [
        # A picture description gets the region budget.
        (lambda agent: agent.describe_region(b"image", "embedded_image"), VALID_FORMULA, 1234),
        # So does a slide shown as one picture: a runaway answer there held the
        # model for minutes (#370).
        (lambda agent: agent.describe_region(b"image", "full_page_image"), _vision_json(kind="description", description=CHART), 1234),
        # A whole page and a region inspected for review-structure may need
        # transcribing: they keep the general budget.
        (lambda agent: agent.describe_region(b"image", "full_page_fallback"), VALID_FORMULA, None),
        (
            lambda agent: agent.describe_region(b"image", "embedded_image", full_budget=True),
            VALID_FORMULA,
            None,
        ),
        (lambda agent: agent.inspect_page(b"image", page_num=1, total_pages=1), BLANK_PAGE, None),
    ],
    ids=["picture", "slide-picture", "full-page", "region-inspection", "page-inspection"],
)
async def test_the_token_budget_of_each_vision_call(monkeypatch, call, answer, budget) -> None:
    vision_module, _ = _scripted_vision_agent(monkeypatch, [answer])
    budgets: list = []
    monkeypatch.setattr(
        vision_module,
        "get_agno_model",
        lambda *_args, **kwargs: budgets.append(kwargs.get("max_tokens")),
    )

    await call(vision_module.VisionAgent(
        region_cache=None, toolbox=toolbox_config(),
        models=model_config(vision_region_max_tokens=1234),
    ))

    assert budgets == [budget]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        # Complete, but with an unquoted label inside the description.
        '{"kind": "description", "description": "A bar chart of monthly revenue '
        + 'for the whole year, labelled "Revenue" on its axis.", "language": "en", '
        '"confidence": 0.9}',
        # Complete, but with an invalid escape.
        '{"kind": "description", "description": "A bar chart of monthly revenue '
        + 'for the whole year \\q with its axis.", "language": "en", "confidence": 0.9}',
    ],
    ids=["inner-quote", "invalid-escape"],
)
async def test_an_answer_malformed_before_its_end_is_not_salvaged(monkeypatch, answer) -> None:
    """Only a cut answer is salvaged; a malformed one would be kept as a fragment."""
    from acessilia_core.agents.vision_agent import REGION_ATTEMPTS

    vision_module, _ = _scripted_vision_agent(monkeypatch, [answer] * REGION_ATTEMPTS)

    result = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image", owner=_owner())

    assert result is None


@pytest.mark.asyncio
async def test_inspect_page_retries_a_truncated_answer(monkeypatch) -> None:
    from acessilia_core.agents.output_schemas import PageInspectionOutput

    truncated = '{\n  "kind": "content",\n  "description": "' + "a " * 200
    blank = {"kind": "blank", "language": "und", "confidence": 0.9}
    vision_module, calls = _scripted_vision_agent(monkeypatch, [truncated, blank])

    output = await vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).inspect_page(b"image", page_num=2, total_pages=3)

    assert isinstance(output, PageInspectionOutput) and output.kind == "blank"
    assert len(calls) == 2
    assert calls[1]["input"].endswith(vision_module.RETRY_INSTRUCTION)


@pytest.mark.asyncio
async def test_data_agent_rejects_output_for_the_wrong_region_kind(monkeypatch) -> None:
    from acessilia_core.agents import data_agent as data_module

    class FakeAgent:
        def __init__(self, **_kwargs):
            pass

        def run(self, **_kwargs):
            content = DataOutput(
                kind="formula",
                latex="x^2",
                language="und",
                confidence=0.9,
            )
            return type("Response", (), {"content": content})()

    monkeypatch.setattr(data_module, "Agent", FakeAgent)
    monkeypatch.setattr(data_module, "get_agno_model", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(data_module, "load_region_prompt", lambda _key: "prompt")

    result = await data_module.DataAgent(models=model_config(), toolbox=toolbox_config()).process_region(b"image", "table")

    assert result is None


@pytest.mark.asyncio
async def test_data_agent_uses_larger_token_budget_for_tables(monkeypatch, model_calls) -> None:

    from acessilia_core.agents import data_agent as data_module

    captured: dict[str, object] = {}
    deadlines: list[float] = []
    run = model_calls.run

    async def capture_deadline(call, *, timeout, label):
        deadlines.append(timeout)
        return await run(call, timeout=timeout, label=label)

    class FakeAgent:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def run(self, **_kwargs):
            content = DataOutput(
                kind="table",
                rows=[{"cells": [{"text": "Item"}, {"text": "Valor"}]}],
                language="pt-BR",
                confidence=0.9,
            )
            return type("Response", (), {"content": content})()

    monkeypatch.setattr(data_module, "Agent", FakeAgent)
    monkeypatch.setattr(
        data_module,
        "get_agno_model",
        lambda *_args, **kwargs: (captured.update(model_kwargs=kwargs) or object()),
    )
    monkeypatch.setattr(data_module, "load_region_prompt", lambda _key: "prompt")
    monkeypatch.setattr(model_calls, "run", capture_deadline)
    models = model_config(data_agent_max_tokens=8191, data_agent_timeout_seconds=3599)

    result = await data_module.DataAgent(models=models, toolbox=toolbox_config()).process_region(
        b"image", "table"
    )

    assert result is not None and result.kind == "table"
    # Table transcription keeps the long ceiling: a local Ollama may run long
    # with the 8192-token budget.
    assert captured["model_kwargs"] == {
        "max_tokens": 8191,
        "timeout_seconds": 3599,
        "max_retries": 0,
    }
    assert captured["output_schema"] is DataOutput
    assert deadlines == [3629]


def test_run_content_raises_when_the_run_failed() -> None:
    """Agno reports provider errors as a run with status=error, not an exception."""
    from agno.run.base import RunStatus

    from acessilia_core.agents.run_helpers import AgentRunError, run_content

    failed = type("Run", (), {"status": RunStatus.error, "content": "Invalid API Key"})()
    with pytest.raises(AgentRunError, match="Invalid API Key"):
        run_content(failed)

    done = type("Run", (), {"status": RunStatus.completed, "content": {"a": 1}})()
    assert run_content(done) == {"a": 1}
    # Responses without a status (older fakes, plain objects) keep working.
    assert run_content(type("Run", (), {"content": "x"})()) == "x"
    # A plain string status is accepted too.
    with pytest.raises(AgentRunError, match="x"):
        run_content(type("Run", (), {"status": "error", "content": "x"})())
    # A failed run without content still says why it raised.
    with pytest.raises(AgentRunError, match="no error message"):
        run_content(type("Run", (), {"status": RunStatus.error, "content": None})())


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_module", ["vision_agent", "data_agent"])
async def test_failed_run_is_logged_with_its_real_cause(monkeypatch, agent_module) -> None:
    """A rejected key must be logged as such, not as a JSON validation error."""
    import importlib

    from agno.run.base import RunStatus

    from acessilia_core.logger import logger

    module = importlib.import_module(f"acessilia_core.agents.{agent_module}")

    class FakeAgent:
        def __init__(self, **_kwargs):
            pass

        def run(self, **_kwargs):
            return type("Run", (), {"status": RunStatus.error, "content": "Invalid API Key"})()

    monkeypatch.setattr(module, "Agent", FakeAgent)
    monkeypatch.setattr(module, "get_agno_model", lambda *_args, **_kwargs: object())
    if agent_module == "data_agent":
        monkeypatch.setattr(module, "load_region_prompt", lambda _key: "prompt")

    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="CRITICAL")
    try:
        if agent_module == "vision_agent":
            result = await module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(b"image", "embedded_image")
        else:
            result = await module.DataAgent(models=model_config(), toolbox=toolbox_config()).process_region(b"image", "table")
    finally:
        logger.remove(sink)

    assert result is None
    logged = "\n".join(messages)
    assert "model run failed: Invalid API Key" in logged
    assert "json_invalid" not in logged


def _assembled_prompt(monkeypatch, classification: str) -> str:
    """The prompt describe_region sends for ``classification``, prompt files included."""
    import asyncio

    from acessilia_core.agents import vision_agent as vision_module

    sent = []

    async def capture(prompt, *_args, **_kwargs):
        sent.append(prompt)
        return vision_module.VisionOutput.model_validate(VALID_FORMULA)

    monkeypatch.setattr(vision_module, "_run_with_retry", capture)
    asyncio.run(
        vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=model_config()).describe_region(b"image", classification, page_num=1)
    )
    return sent[0]


@pytest.mark.parametrize(
    "classification", ["embedded_image", "full_page_image", "full_page_fallback", "formula_candidate"]
)
def test_a_picture_or_page_prompt_carries_the_chemistry_rules(monkeypatch, classification):
    """006.pdf slides 25-26: drawn molecules came back as LaTeX formulas."""
    from acessilia_core.agents.output_schemas import VISION_SCHEMA_INSTRUCTION
    from acessilia_core.agents.prompt_tools import load_chemistry_prompt

    chemistry = load_chemistry_prompt()
    prompt = _assembled_prompt(monkeypatch, classification)

    assert 'kind="description"' in chemistry
    assert chemistry in prompt
    assert VISION_SCHEMA_INSTRUCTION in prompt


def test_a_formula_prompt_stays_without_the_chemistry_rules(monkeypatch):
    # Its answer is only kept as a formula, and the data agent shares it with a
    # schema that has no description.
    from acessilia_core.agents.prompt_tools import load_chemistry_prompt

    assert load_chemistry_prompt() not in _assembled_prompt(monkeypatch, "formula")
