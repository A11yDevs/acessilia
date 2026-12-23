"""The arrangement's operations in the service's real journal (#804, ADR-0019)."""

from __future__ import annotations

import httpx
import pytest

from acessilia_core.manifest.toolbox_structure_arrange import (
    SlideArrangement,
    arrange_extraction,
)
from acessilia_sdk.toolbox.operation import OPERATION_ID_HEADER
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired, automatic_recovery
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations
from tests.core_config_support import toolbox_config
from tests.test_slides import _deck

BASE = "http://toolbox-arrange.test"
ENDPOINT = f"{BASE}/v1/capabilities/document.structure.arrange:execute"
JOB = "job-arrange"


@pytest.fixture
def execute(tmp_path, monkeypatch, respx_mock):
    """The capability over HTTP, with the job's journal in a temporary directory."""
    import json
    import re

    from structure_arrange_support import (
        fake_structure_arrange_envelope,
        use_real_client,
    )

    from backend.config.settings import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    use_real_client(monkeypatch)

    def answer(request: httpx.Request) -> httpx.Response:
        [body] = re.findall(rb"\r\n\r\n(\{.*?\})\r\n--", request.content, re.DOTALL)
        return httpx.Response(200, json=fake_structure_arrange_envelope(json.loads(body)))

    return respx_mock.post(ENDPOINT).mock(side_effect=answer)


def _arrange(tmp_path, *, coverage: float = 0.5):
    return arrange_extraction(
        tmp_path / "lecture.pdf",
        _deck(),
        toolbox=toolbox_config(
            base_url=BASE, base_urls="", use_artifact_store=False,
            use_remote_cache=False, verify_authority=False,
        ),
        operations=JobOperations(JOB),
        refine_reading_order=True,
        slides=SlideArrangement(visual_coverage=coverage, fold_figure_labels=True),
    )


def _sent(execute) -> list[str]:
    return [call.request.headers[OPERATION_ID_HEADER] for call in execute.calls]


def test_the_same_request_finds_its_operation_again(tmp_path, execute):
    _arrange(tmp_path)
    _arrange(tmp_path)

    first, second = _sent(execute)
    assert first == second
    assert [entry.operation_id for entry in journal.list_task_entries(JOB)] == [first]


def test_changed_slide_options_are_another_operation(tmp_path, execute):
    """The options invalidate the extraction phase, so a resume asks again."""
    _arrange(tmp_path)
    _arrange(tmp_path, coverage=0.9)

    first, second = _sent(execute)
    assert first != second
    entries = journal.list_task_entries(JOB)
    assert {entry.operation_id for entry in entries} == {first, second}
    assert {entry.state for entry in entries} == {"finished"}


def test_automatic_recovery_does_not_admit_the_changed_request(tmp_path, execute):
    _arrange(tmp_path)

    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired) as raised:
        _arrange(tmp_path, coverage=0.9)

    assert raised.value.reason == "journal_correlation_unavailable"
    assert len(_sent(execute)) == len(journal.list_task_entries(JOB)) == 1
