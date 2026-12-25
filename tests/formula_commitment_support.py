"""One job of the logical commitment pilot, run by the real executor (#1068).

Real SQLite, real checkpoints and the real durable client. :class:`Job` runs
the plan of a small document from whatever is on disk, so a test, or another
process, can interrupt it anywhere and run it again. Only the crop and the
step after the recognition are stand-ins.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from acessilia_core.execution.executor import ExecutorAgent
from acessilia_core.execution.models import MethodResult
from acessilia_core.manifest.models import BoundingBox, ProcessingManifest, Provenance
from acessilia_core.pipeline.checkpointing import (
    RunCheckpoints,
    checkpoint_manifest,
    execution_resume,
    load_execution_state,
    resumed_manifest,
)
from acessilia_core.pipeline.document_obligations import reconcile_document_steps
from acessilia_core.pipeline.enrichment import formula_commitment
from acessilia_core.pipeline.formula_crop import FormulaCrop
from acessilia_core.pipeline.handlers.registry import bind_run, build_method_registry
from acessilia_core.planning.commitment import JobCommitments
from acessilia_core.planning.models import NominalPlan
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_sdk.toolbox.recovery import automatic_recovery
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.commitment_pilot import PilotPorts, enroll_job
from backend.services.identified_recognition import JobIdentifiedRecognitions
from backend.services.logical_commitment import SqliteLogicalCommitments
from backend.services.run_ports import service_run_ports
from tests.core_config_support import core_config
from tests.identified_toolbox_support import IMAGES, URL
from tests.pddl_support import build_element, build_manifest, build_obligation

ROOT = Path(__file__).resolve().parents[1]
TASK = "pilot-task"
SCOPE = "0123456789abcdef"
FORMULAS = tuple(IMAGES)
RECOGNIZE = "obligation-recognize-formulas"
_MATH = {"status": "math", "reason": None, "confidence": 0.9, "warnings": []}


def _verbalize(target: str):
    obligation = build_obligation("verbalize-formula", [target], ["mathml", "human-review"])
    obligation.id = f"verbalize-{target}"
    obligation.method_costs = {"mathml": 20, "human-review": 100}
    return obligation


def document(
    formulas: tuple[str, ...] = FORMULAS, text: str = "s(t) = s0", *, verbalize: bool = True
) -> ProcessingManifest:
    elements = [build_element("prose", "paragraph", text="Words enough to read the document as text. " * 3)]
    for index, name in enumerate(formulas):
        formula = build_element(name, "formula", text=text, metadata={"formula_classification": dict(_MATH)})
        # Each one has its own place on the page: that is what names its unit.
        formula.provenance = [Provenance(page_number=1, bbox=BoundingBox(
            left=10, top=100 * index + 10, right=200, bottom=100 * index + 60, coord_origin="TOPLEFT"))]
        elements.append(formula)
    manifest = build_manifest(elements, [_verbalize(name) for name in formulas if verbalize])
    reconcile_document_steps(manifest)
    return manifest


class Job:
    """The document's plan, kept on disk like a job's, and its runs."""

    def __init__(self, url: str = URL, formulas: tuple[str, ...] = FORMULAS, *,
                 roots: list[str] | None = None, verbalize: bool = True, **config: dict[str, Any]) -> None:
        toolbox = {
            "base_url": url, "base_urls": "", "retries": 0, "timeout_seconds": 60,
            "verify_authority": True, **config.pop("toolbox", {}),
        }
        self.config = core_config(toolbox=toolbox, **config)
        self.source = settings.data_dir / "upload.pdf"
        self.kept = settings.data_dir / "plan.json"
        self.verbalized: list[str] = []
        self.checkpoints = RunCheckpoints(service_run_ports(TASK).checkpoints, self.config)
        if not self.kept.exists():
            settings.data_dir.mkdir(parents=True, exist_ok=True)
            self.source.write_bytes(b"%PDF-pilot")
            manifest = self.checkpoints.start_manifest(document(formulas, verbalize=verbalize))
            if roots is not None:  # a plan of some goals; the others stay goals of the job (#883)
                for obligation in manifest.obligations:
                    obligation.selected = True
            _, plan = PlannerAgent().plan(manifest, selected_roots=roots)
            self.kept.write_text(json.dumps({
                "manifest": manifest.model_dump(mode="json", by_alias=True),
                "plan": plan.model_dump(mode="json", by_alias=True),
            }))
            # The job's extraction already used the journal: the table exists.
            journal.reserve(TASK, "primary", candidate_operation_id="extraction")
        kept = json.loads(self.kept.read_text())
        self.manifest = checkpoint_manifest(kept["manifest"], None)
        self.plan = NominalPlan.model_validate(kept["plan"])

    def enroll(self, *, resumed: bool = False, scope: str | None = SCOPE) -> PilotPorts | None:
        return asyncio.run(enroll_job(TASK, scope, self.source, self.config.toolbox,
                                      planning_profile="obligations@2.4", dry_run=False, resumed=resumed))

    def pilot(self, *, failpoint=None, cancelled=lambda: False) -> PilotPorts:
        """The ports of a job already enrolled."""
        return PilotPorts(
            JobCommitments(TASK, SqliteLogicalCommitments(failpoint=failpoint)),
            JobIdentifiedRecognitions(TASK, self.config.toolbox, cancelled=cancelled),
        )

    def executor(self, pilot: PilotPorts | None) -> ExecutorAgent:
        """The real registry, with a stand-in for the step after the recognition."""
        ports = service_run_ports(TASK, pilot=pilot)
        ports.services.step_checkpoint = self.checkpoints.step_progress
        registry = bind_run(build_method_registry(), self.config, ports)

        def verbalize(_manifest, obligation_id):
            self.verbalized.append(obligation_id)
            return MethodResult(success=True, validated=True)

        registry.register("mathml", verbalize)
        return ExecutorAgent(registry)

    def run(self, pilot: PilotPorts | None = None, *, budget: tuple[int, int] = (0, 0)):
        """Run the plan from the execution checkpoint, if there is one."""
        state = load_execution_state(self.checkpoints, self.plan)
        resume = None
        if state is not None:
            resume = execution_resume(
                state, checkpoint_manifest(resumed_manifest(state, self.plan), self.manifest)
            )
        return self.executor(pilot or self.pilot()).execute(
            self.plan, self.manifest, resume=resume, replan_budget=budget,
            on_step=self.checkpoints.execution_saver(self.plan, resumed=state),
        )

    def resume(self, **changes: Any):
        """What the worker does after a restart: enroll again, then recover."""
        journal.reset_migration_cache()
        with automatic_recovery():
            self.enroll(resumed=True)
            return self.run(**changes)


def stand_in_crop(monkeypatch) -> None:
    monkeypatch.setattr(
        formula_commitment, "_formula_recognition_crop",
        lambda _source, element, **_: (FormulaCrop(IMAGES[element.id], 1), 1),
    )


#: Where the process ends: ``(owner, attribute, before or after the call)``.
def _boundaries() -> dict[str, tuple[Any, str, str]]:
    from acessilia_sdk.toolbox.clients import ToolboxDurableClient

    return {
        "before-reservation": (journal, "reserve", "before"),
        "before-submission": (journal, "mark_submitted", "before"),
        "intent-recorded": (journal, "mark_submitted", "after"),
        "after-submission": (ToolboxDurableClient, "_classify_submit", "before"),
        "result-received": (formula_commitment, "_derive", "before"),
        "before-projection": (formula_commitment, "_project", "before"),
        "after-projection": (formula_commitment, "_project", "after"),
        "after-checkpoint": (RunCheckpoints, "step_progress", "after"),
    }


def _end_process_at(boundary: str) -> None:
    if boundary not in _boundaries():
        return
    owner, name, when = _boundaries()[boundary]
    original = getattr(owner, name)

    @functools.wraps(original)
    def dying(*args, **kwargs):
        if when == "after":
            original(*args, **kwargs)
        os._exit(17)

    setattr(owner, name, dying)


def child(data_dir: str, url: str, boundary: str) -> None:
    """Run the first attempt in this process and end it, abruptly, at ``boundary``."""
    from tests.test_core_process_recovery import _qualify_sqlite

    _qualify_sqlite()
    settings.data_dir = Path(data_dir)
    job = Job(url, FORMULAS[:1])
    job.enroll()
    formula_commitment._formula_recognition_crop = (  # type: ignore[assignment]
        lambda _source, element, **_: (FormulaCrop(IMAGES[element.id], 1), 1)
    )
    _end_process_at(boundary)

    def failpoint(name: str) -> None:
        if name == boundary:
            os._exit(17)

    job.run(job.pilot(failpoint=failpoint))


def end_first_attempt_at(url: str, boundary: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys; from tests.formula_commitment_support import child; child(*sys.argv[1:])",
         str(settings.data_dir), url, boundary],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 17, result.stderr[-3000:]
