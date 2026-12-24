"""A job restarted after its plan assembles its document and delivers it (#804, 12B).

Until core 0.3.72 the document was built inside ``automatic_recovery``. A
formula without its MathML or its speech, or any inline span, asked the Toolbox
there; the SDK refused it, and the job suspended although its plan had finished.
The assembly is now a phase of the delivery (ADR-0020), so these jobs finish.
"""

from __future__ import annotations

import re

import httpx
import pytest

from acessilia_core.execution.models import MethodResult
from acessilia_core.pipeline.enrichment.pictures import media_facts_from_inspection
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import PHASE_ENRICHED, PHASE_MANIFEST, PHASE_MEDIA, PHASE_PLAN
from acessilia_sdk.toolbox.recovery import is_automatic_recovery
from backend.config.settings import settings
from backend.services import job_checkpoint, operation_journal
from backend.services.job_store import load_record
from tests.core_config_support import core_config
from tests.pddl_support import build_element, build_manifest, build_obligation
from tests.test_job_resume import (
    _save_processing_job,
    isolated_worker as isolated_worker,
)

BASE = "http://assembly-recovery.test"
TASK = "assembly-recovery"
MATHML = '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math>'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prose", "metadata", "asked"),
    [
        pytest.param("A paragraph.", {}, {"math.convert", "math.verbalize"}, id="nothing-converted"),
        pytest.param("A paragraph.", {"mathml": MATHML}, {"math.verbalize"}, id="speech-missing"),
        pytest.param("A paragraph.", {"verbalization": "x"}, {"math.convert"}, id="mathml-missing"),
        pytest.param("A paragraph.", {"mathml": MATHML, "verbalization": "x"}, set(), id="converted"),
        # No step of the plan converts a span inside the prose: the delivery always does.
        pytest.param(
            "Let $y$ be real.", {"mathml": MATHML, "verbalization": "x"},
            {"math.convert", "math.verbalize"}, id="inline",
        ),
    ],
)
async def test_a_restart_after_the_plan_delivers_the_document(
    prose, metadata, asked, isolated_worker, tmp_path, monkeypatch, respx_mock, model_calls,
    canonical_prepare,
):
    from backend import service
    from backend.api import worker

    config = core_config(
        toolbox={"base_url": BASE, "base_urls": "", "media_inspect_enabled": False}
    )
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-assembly-recovery")
    _save_processing_job(TASK, source)
    obligation = build_obligation("normalize-text", ["p"], ["norm-fix"])
    manifest = build_manifest(
        [
            build_element("p", "paragraph", text=prose),
            build_element("f", "formula", text="x^2", metadata=metadata, reading_order=2),
        ],
        [obligation],
    )
    manifest.extractor.configuration.update(
        media_facts_from_inspection(None).to_configuration()
    )
    _, plan = PlannerAgent().plan(manifest, selected_roots=[obligation.id])
    saved = manifest.model_dump(mode="json")
    for phase, payload in (
        (PHASE_MEDIA, {"inspection": None, "configuration": {}}),
        (PHASE_MANIFEST, {"manifest": saved}),
        (PHASE_ENRICHED, {"manifest": saved}),
        (PHASE_PLAN, {"manifest": saved, "plan": plan.model_dump(mode="json")}),
    ):
        job_checkpoint.save(TASK, phase, payload)

    async def no_cache(*_args, **_kwargs):
        return None

    monkeypatch.setattr(settings, "job_resume_on_restart", True)
    monkeypatch.setattr(worker, "core_config_from_settings", lambda _settings: config)
    monkeypatch.setattr(service, "get_model_calls", lambda: model_calls)
    monkeypatch.setattr(service, "get_cached", no_cache)
    monkeypatch.setattr(service.agente, "execute_dry_run", False)
    # The plan ends without a remote call, so only the delivery calls the Toolbox.
    monkeypatch.setitem(
        service.agente.executor.registry._handlers,
        "norm-fix",
        lambda *_args, **_kwargs: MethodResult(success=True, validated=True),
    )
    # The conversions are admitted, and an outage leaves the formula its LaTeX.
    submissions = respx_mock.post(url__regex=rf"{BASE}/.*").mock(
        return_value=httpx.Response(503)
    )
    journaled, recovering = [], []

    def watch(_answer):
        recovering.append(is_automatic_recovery())
        journaled.append([entry.slot for entry in operation_journal.list_task_entries(TASK)])

    canonical_prepare.change = watch

    await worker.recover_pending_jobs()
    item = isolated_worker._queue.popleft()
    assert item.callback_args["job"].recovery
    outcome = await item.callback(**item.callback_args)

    assert outcome == "done", load_record(TASK)["status"]
    called = {
        re.search(r"/capabilities/([^/:]+)", str(call.request.url))[1]
        for call in submissions.calls
    }
    # The optional formats are down too, and are warnings of the job.
    assert {name for name in called if name.startswith("math.")} == asked
    # Nothing was converted, so there was nothing to say in a second call.
    assert recovering == [False]
    # The assembly is an operation of the job, so a job stopped here names it again.
    assert [len(slots) for slots in journaled] == [1]
