"""A run that dies mid-step and resumes from its checkpoints (#874).

The differential fixtures (#849) compare a run with older cores. A resume
compares a run with itself: the same case run without interruption is the
oracle. The fake Toolbox interrupts the run at its N-th vision or
``math.recognize`` request, with a ``BaseException`` no step handler
catches; the run then starts again from the checkpoints the service writes
(``FileJobCheckpoints``, in a temporary data directory), read by a new
instance, as a restarted worker would.

Two steps save their progress inside the step (``step_progress``, #836):
the picture descriptions (M1) and the formula LaTeX (M3). For each, the
interrupted run must have saved what it was answered, and the resumed run
must deliver the canonical document of the uninterrupted run, asking for
exactly what the interrupted run had not been answered: nothing twice, of
any kind (the formula case's VLM classifications too), nothing missing.
"""

from __future__ import annotations

import base64
import json
import os
import selectors
import signal
import subprocess
import sys
import threading
from collections import Counter
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from tests.differential import (
    assembled_run,
    build_cases,
    inline_math_fake,
    jsonio,
    structure_arrange_fake,
    table_normalize_fake,
    visual_context_fake,
)
from tests.differential.fake_toolbox import FakeToolbox, Interrupted
from tests.differential.runner import CASES, run_case

REPO_ROOT = Path(__file__).resolve().parents[1]

E = build_cases.element
PROSE = build_cases.PROSE

#: Three pictures, described one at a time (``VISION_CONCURRENCY=1``).
PICTURES = {
    "description": "Three pictures, for the resume of the descriptions (M1).",
    "environment": {"VISION_CONCURRENCY": "1"},
    "elements": [
        E("p1", "paragraph", PROSE * 3, 60, 170, 1),
        E("pic1", "picture", "", 180, 300, 2),
        E("pic2", "picture", "", 310, 430, 3),
        E("pic3", "picture", "", 440, 560, 4),
        E("p2", "paragraph", PROSE * 2, 580, 700, 5),
    ],
    "vision": {
        "pic1": {"description": "A bench with an oscilloscope."},
        "pic2": {"description": "A cart on a ramp."},
        "pic3": {"description": "A chart of the speed over time."},
    },
}

#: Two formulas without LaTeX markup, classified then read one at a time.
FORMULAS = {
    "description": "Two formulas to read, for the resume of the formula LaTeX (M3).",
    "environment": {"VISION_CONCURRENCY": "1"},
    "elements": [
        E("p1", "paragraph", PROSE * 3, 60, 170, 1),
        E("f1", "formula", "s ( t ) = t 3", 180, 200, 2),
        E("f2", "formula", "v ( t ) = 3 t 2", 210, 230, 3),
        E("p2", "paragraph", PROSE * 2, 240, 350, 4),
    ],
    "vision": {
        "f1": {"kind": "formula", "formula_latex": "s(t) = t^3", "description": "s of t equals t cubed"},
        "f2": {"kind": "formula", "formula_latex": "v(t) = 3t^2", "description": "v of t equals 3 t squared"},
    },
    "latex": {"f1": "s(t) = t^{3}", "f2": "v(t) = 3t^{2}"},
}


def _described(element: dict[str, Any]) -> bool:
    return bool(element.get("text"))


def _recognized(element: dict[str, Any]) -> bool:
    return "formula_recognition" in (element.get("metadata") or {})


def _interruption(error: BaseException) -> Interrupted:
    """The :class:`Interrupted` ``error`` is, alone or inside the exception
    groups of the core's concurrent stages; a group that also holds another
    failure is not an interruption, and fails the test."""
    if isinstance(error, Interrupted):
        return error
    assert isinstance(error, BaseExceptionGroup), f"the run died of {error!r}, not of the interruption"
    interrupted, rest = error.split(Interrupted)
    assert rest is None, f"the run died of {rest!r} besides the interruption"
    assert interrupted is not None
    return _interruption(interrupted.exceptions[0])


@contextmanager
def _terminal_interruption():
    """Keep the injected death terminal while sibling tasks unwind (#900).

    A picture releases its semaphore before saving progress in ``finally``.
    A waiting sibling can acquire it before TaskGroup propagates cancellation.
    The fake must not answer that sibling after it declared the run dead.
    This patch belongs to the resume tests, not the recorded harness.
    """
    interrupting = FakeToolbox._interrupting
    stopped: Interrupted | None = None

    def check(toolbox: FakeToolbox, kind: str) -> None:
        nonlocal stopped
        if stopped is not None:
            raise Interrupted(str(stopped), list(stopped.served))
        try:
            interrupting(toolbox, kind)
        except Interrupted as error:
            stopped = error
            raise

    with patch.object(FakeToolbox, "_interrupting", check):
        yield


def _dies(case: Path, **kwargs: Any) -> Interrupted:
    with _terminal_interruption(), pytest.raises(BaseException) as error:  # noqa: B017 - checked by _interruption
        run_case(case, **kwargs)
    return _interruption(error.value)


def test_a_request_after_the_injected_death_cannot_receive_an_answer() -> None:
    """Force the second-then-third request schedule seen on Linux CI (#900)."""
    toolbox = FakeToolbox({}, interrupt=("vlm", 2))
    with _terminal_interruption():
        toolbox._interrupting("vlm")
        toolbox.served.append(("vlm", "pic1"))
        with pytest.raises(Interrupted) as first:
            toolbox._interrupting("vlm")
        with pytest.raises(Interrupted) as later:
            toolbox._interrupting("vlm")
        assert first.value.served == later.value.served == [("vlm", "pic1")]


def test_an_interruption_beside_another_failure_is_not_accepted() -> None:
    """#898 review: an unexpected error next to the interruption must not
    pass for it."""
    alone = Interrupted("dies", [])
    assert _interruption(BaseExceptionGroup("stage", [BaseExceptionGroup("inner", [alone])])) is alone
    with pytest.raises(AssertionError, match="besides the interruption"):
        _interruption(BaseExceptionGroup("stage", [Interrupted("dies", []), ValueError("invalid state")]))
    with pytest.raises(AssertionError, match="not of the interruption"):
        _interruption(ValueError("invalid state"))


def test_normalization_resume_keeps_a_committed_one_pass_result(tmp_path, job_checkpoints):
    """A 0.3.34 per-element plan remains resumable after the page-cohort upgrade."""
    spec = build_cases.CASES["text-normalization"]
    case = _case(tmp_path, "normalization-resume", spec)
    store = {}
    with patch("acessilia_core.manifest.detectors.detect_text_and_formula_normalizations", _legacy_normalization_needs):
        whole = run_case(case)
        _dies(case, checkpoints=job_checkpoints(), interrupt=("document.text.normalize", 2), toolbox_store=store)
    state = job_checkpoints().load("execution")
    assert state is not None and "step_progress" not in state
    elements = {item["id"]: item for item in state["manifest"]["elements"]}
    assert elements["p1"]["metadata"]["norm_fixed"] is True
    assert "ab-\nc" in elements["p1"]["text"]
    assert elements["p2"]["metadata"]["norm_fixed"] is False
    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=store)
    assert resumed["canonical"] == whole["canonical"]
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert whole["calls"].get("document.text.normalize") == 2
    assert resumed["calls"].get("document.text.normalize") == 1


def _legacy_normalization_needs(elements):
    """Frozen 0.3.34 prose-detector oracle (0dc033a4), only for upgrade fixtures."""
    from acessilia_core.manifest.detectors.types import NeedCandidate
    from docstruct.text.norm_fix import norm_fix

    return [
        NeedCandidate("normalize-text", [element], {"before": element.text, "after": norm_fix(element.text)})
        for element in elements
        if element.text and element.type in {"paragraph", "heading", "title", "list_item", "caption"}
        and norm_fix(element.text) != element.text
    ]


def test_page_normalization_batches_the_real_detector_plan(tmp_path):
    case = _case(tmp_path, "normalization-page", build_cases.CASES["text-normalization"])
    result = run_case(case)
    assert result["unhandled"] == []
    assert result["calls"].get("document.text.normalize") == 1


def test_multibatch_page_resume_never_applies_a_successful_prefix(tmp_path, job_checkpoints):
    spec = {"description": "A page larger than one technical batch.", "elements": [
        E(f"p{i}", "paragraph", "ﬁ " + PROSE, 60, 200, i + 1, norm_fixed=False)
        for i in range(257)
    ]}
    case = _case(tmp_path, "normalization-multibatch", spec)
    whole = run_case(case)
    _dies(case, checkpoints=job_checkpoints(), interrupt=("document.text.normalize", 2))
    state = job_checkpoints().load("execution")
    assert all(not item["metadata"].get("norm_fixed") for item in state["manifest"]["elements"])
    resumed = run_case(case, checkpoints=job_checkpoints())
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["calls"].get("document.text.normalize") == 2


def _case(tmp_path: Path, name: str, spec: dict[str, Any]) -> Path:
    target = tmp_path / name / "case.json"
    target.parent.mkdir(parents=True)
    jsonio.dump(build_cases.build(name, spec), target, indent=None)
    return target


@pytest.fixture
def job_checkpoints(tmp_path, monkeypatch):
    """A new ``FileJobCheckpoints`` of one job at each call, on files under a
    temporary data directory, with the service's options."""
    from backend.config.settings import settings
    from backend.services.job_checkpoint import FileJobCheckpoints
    from backend.services.run_ports import checkpoint_options

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    return lambda: FileJobCheckpoints("differential-resume", checkpoint_options())


@pytest.mark.parametrize(
    ("spec", "interrupt", "obligation", "saved"),
    [
        (PICTURES, ("vlm", 2), "obligation-describe-images", _described),
        (FORMULAS, ("math.recognize", 2), "obligation-recognize-formulas", _recognized),
    ],
    ids=["picture-descriptions", "formula-latex"],
)
def test_a_resumed_run_delivers_what_an_uninterrupted_one_does(
    tmp_path, job_checkpoints, monkeypatch, spec, interrupt, obligation, saved
) -> None:
    """The run dies at the second request of the step, after its first
    answer was saved; the resume finishes it without asking again for any
    answer the interrupted run had, and delivers the same document."""
    from structure_arrange_support import StructureArrangeRecorder

    arranged = StructureArrangeRecorder().install(monkeypatch)
    case = _case(tmp_path, "resume", spec)
    whole = run_case(case)
    toolbox: dict[str, Any] = {}
    kind = interrupt[0]

    interrupted = _dies(case, checkpoints=job_checkpoints(), interrupt=interrupt, toolbox_store=toolbox)

    # What the interrupted run saved, read back from the files: the step is
    # still open, and its progress holds the answers of that kind it had.
    state = job_checkpoints().load("execution")
    assert state is not None and "step_progress" in state, "the interrupted run saved no step progress"
    progress = state["step_progress"]
    assert progress["obligation_id"] == obligation
    [step] = [item for item in progress["manifest"]["obligations"] if item["id"] == obligation]
    assert step["status"] != "satisfied"
    targets = {element for served_kind, element in whole["served"] if served_kind == kind}
    elements = {item["id"]: item for item in progress["manifest"]["elements"] if item["id"] in targets}
    answered = {element for served_kind, element in interrupted.served if served_kind == kind}
    assert answered and answered < targets
    assert {element for element, item in elements.items() if saved(item)} == answered

    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox)

    # One arrangement for each run that built its manifest; the resume reads the
    # saved one and asks for neither it nor the extraction again (#804).
    assert len(arranged.requests) == 2
    assert "document.structure.extract" not in resumed["calls"]
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert (resumed["cacheable"], resumed["refused"]) == (whole["cacheable"], whole["refused"]) == (True, [])
    # Every answer, of every kind, once across the two runs: the resume asks
    # for none the interrupted run had, and for every other one.
    assert Counter(map(tuple, interrupted.served)) + Counter(map(tuple, resumed["served"])) == Counter(
        map(tuple, whole["served"])
    )


def test_checkpoints_saved_before_the_arrangement_moved_are_resumed(
    tmp_path, job_checkpoints, monkeypatch
) -> None:
    """The identity had no arrangement provider then (#804): the saved manifest
    is resumed as it is, with neither an extraction nor an arrangement."""
    from structure_arrange_support import StructureArrangeRecorder

    from acessilia_core import run_identity

    arranged = StructureArrangeRecorder().install(monkeypatch)
    case = _case(tmp_path, "before-arrangement", PICTURES)
    whole = run_case(case)
    toolbox: dict[str, Any] = {}
    earlier = run_identity.PROCESSING_PROVIDERS - {"toolbox_structure_arrange_provider"}
    with patch.object(run_identity, "PROCESSING_PROVIDERS", earlier):
        _dies(case, checkpoints=job_checkpoints(), interrupt=("vlm", 2), toolbox_store=toolbox)
    before = len(arranged.requests)

    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox)

    assert len(arranged.requests) == before
    assert "document.structure.extract" not in resumed["calls"]
    assert resumed["canonical"] == whole["canonical"]


def test_a_run_without_checkpoints_starts_over(tmp_path) -> None:
    """The control: the same interruption with no checkpoints leaves nothing
    to resume from, so a second run asks for every answer again."""
    case = _case(tmp_path, "control", PICTURES)
    interrupted = _dies(case, interrupt=("vlm", 2))
    again = run_case(case)

    assert interrupted.served == [("vlm", "pic1")]
    assert [element for kind, element in again["served"] if kind == "vlm"] == ["pic1", "pic2", "pic3"]


def test_normalizer_upgrade_invalidates_legacy_identity_and_restarts_from_source(
    tmp_path, job_checkpoints
):
    from acessilia_core import run_identity

    case = _case(tmp_path, "normalization-upgrade", build_cases.CASES["text-normalization"])
    whole = run_case(case)
    legacy_providers = run_identity.PROCESSING_PROVIDERS - {"toolbox_text_normalize_provider"}
    # Emulate the 0.3.29 identity, which had no normalization provider. Keep a
    # committed, non-fixed-point first step and an interrupted second one.
    with patch.object(run_identity, "PROCESSING_PROVIDERS", legacy_providers), patch(
        "acessilia_core.manifest.detectors.detect_text_and_formula_normalizations", _legacy_normalization_needs
    ):
        _dies(case, checkpoints=job_checkpoints(), interrupt=("document.text.normalize", 2))
    state = job_checkpoints().load("execution")
    first = next(item for item in state["manifest"]["elements"] if item["id"] == "p1")
    assert "ab-\nc" in first["text"] and first["metadata"]["norm_fixed"] is True

    resumed = run_case(case, checkpoints=job_checkpoints())
    assert resumed["canonical"] == whole["canonical"]
    # The media identity changed too: no old processed manifest is input to
    # another normalization pass. Fresh extraction supplies original text.
    assert resumed["calls"].get("document.structure.extract") == 1
    assert resumed["calls"].get("document.text.normalize") == 1


# Historical resume scenarios independent of the 0.3.0 durable path (#900).


def _four_pictures(*, concurrency: int) -> dict[str, Any]:
    return {
        "description": "Four pictures for multi-resume and concurrent out-of-order resume (#900).",
        "environment": {"VISION_CONCURRENCY": str(concurrency)},
        "elements": [
            E("p1", "paragraph", PROSE * 3, 40, 120, 1),
            E("pic1", "picture", "", 130, 230, 2),
            E("pic2", "picture", "", 240, 340, 3),
            E("pic3", "picture", "", 350, 450, 4),
            E("pic4", "picture", "", 460, 560, 5),
            E("p2", "paragraph", PROSE * 2, 580, 700, 6),
        ],
        "vision": {
            "pic1": {"description": "A bench with an oscilloscope."},
            "pic2": {"description": "A cart on a ramp."},
            "pic3": {"description": "A chart of the speed over time."},
            "pic4": {"description": "A pendulum near a ruler."},
        },
    }


class _HookedCheckpoints:
    """Wrap a real ``FileJobCheckpoints`` at the port boundary to observe or
    interrupt specific persistence transitions without modifying production code."""

    def __init__(
        self,
        inner: Any,
        *,
        on_save: Callable[[str, dict[str, Any], Callable[[str, dict[str, Any]], None]], None] | None = None,
        on_remove: Callable[[str, Callable[[str], None]], None] | None = None,
    ) -> None:
        self._inner = inner
        self._on_save = on_save
        self._on_remove = on_remove
        self.job_id = inner.job_id
        self.options = inner.options

    def load(self, phase: str) -> dict[str, Any] | None:
        return self._inner.load(phase)

    def save(self, phase: str, payload: dict[str, Any]) -> None:
        if self._on_save is not None:
            self._on_save(phase, payload, self._inner.save)
            return
        self._inner.save(phase, payload)

    def remove(self, phase: str) -> None:
        if self._on_remove is not None:
            self._on_remove(phase, self._inner.remove)
            return
        self._inner.remove(phase)


@contextmanager
def _capture_fake():
    """Capture the ``FakeToolbox`` instance ``run_case`` creates so port-level
    interruption hooks can snapshot ``served`` and ``calls`` accurately."""
    captured: list[FakeToolbox] = []
    original_init = FakeToolbox.__init__

    def wrapped_init(self: FakeToolbox, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        captured.append(self)

    with patch.object(FakeToolbox, "__init__", wrapped_init):
        yield captured


def _served_snapshot(captured: list[FakeToolbox]) -> list[tuple[str, str]]:
    if not captured:
        return []
    fake = captured[-1]
    with fake._lock:
        return list(fake.served)


def _described_in_progress(state: dict[str, Any] | None, targets: set[str]) -> set[str]:
    assert state is not None and "step_progress" in state
    progress = state["step_progress"]
    assert progress["obligation_id"] == "obligation-describe-images"
    [step] = [item for item in progress["manifest"]["obligations"] if item["id"] == "obligation-describe-images"]
    assert step["status"] != "satisfied"
    return {
        item["id"]
        for item in progress["manifest"]["elements"]
        if item["id"] in targets and _described(item)
    }


def _vlm_element(fake: FakeToolbox, request: httpx.Request) -> str:
    body = json.loads(request.content or b"{}")
    images = [
        part["image_url"]["url"]
        for message in body.get("messages", [])
        if isinstance(message.get("content"), list)
        for part in message["content"]
        if isinstance(part, dict) and str((part.get("image_url") or {}).get("url", "")).startswith("data:")
    ]
    assert len(images) == 1
    content = base64.b64decode(images[0].split(",", 1)[1])
    with fake._lock:
        return fake._element_of_image(content)


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _install_differential_capabilities() -> None:
    """The migrated capabilities answer in a child that bypasses ``conftest``.

    The worker processes are started with ``python -c``, so the session
    fixtures that install the differential fakes never run: the ownership, the
    table validation (#1135) and the inline math marking (#1132) are calls the
    Core makes now, and without their answers the methods refuse instead of
    running. The stand-ins are the same the parent process installs.
    """
    visual_context_fake.install()
    table_normalize_fake.install()
    inline_math_fake.install()
    structure_arrange_fake.install()
    assembled_run.install_in_a_process()


def _subprocess_killed_worker(config_path: str) -> None:
    """Child process for the abrupt ``SIGKILL`` test (#900).

    Persists the first picture's ``step_progress`` durably to disk, pauses
    mid-step on the second VLM request, signals readiness on the inherited pipe
    fd, and waits to be terminated by ``SIGKILL`` without running ``finally``.
    """
    _install_differential_capabilities()
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    from backend.config.settings import settings
    from backend.services.job_checkpoint import FileJobCheckpoints
    from backend.services.run_ports import checkpoint_options

    settings.data_dir = Path(cfg["data_dir"])
    first_saved = threading.Event()
    store: dict[str, Any] = {}
    ready_fd = int(cfg["ready_fd"])

    def on_save(phase: str, payload: dict[str, Any], real_save: Callable[[str, dict[str, Any]], None]) -> None:
        real_save(phase, payload)
        if phase == "execution" and "step_progress" in payload:
            described = {
                item["id"]
                for item in payload["step_progress"]["manifest"]["elements"]
                if item["id"] == "pic1" and _described(item)
            }
            if described:
                first_saved.set()

    checkpoints = _HookedCheckpoints(
        FileJobCheckpoints(cfg["job_id"], checkpoint_options()),
        on_save=on_save,
    )

    original_interrupting = FakeToolbox._interrupting

    def park_on_second_vlm(toolbox: FakeToolbox, kind: str) -> None:
        original_interrupting(toolbox, kind)
        if kind == "vlm" and toolbox._requests.get("vlm") == 2:
            assert first_saved.wait(timeout=30), "first picture step_progress did not finish saving"
            _write_json_atomic(
                Path(cfg["state_path"]),
                {
                    "artifacts": {
                        digest: base64.b64encode(content).decode("ascii")
                        for digest, content in store.get("artifacts", {}).items()
                    },
                    "renders": list(store.get("renders", [])),
                    "served": [list(item) for item in toolbox.served],
                },
            )
            os.write(ready_fd, b"READY\n")
            os.close(ready_fd)
            threading.Event().wait()

    try:
        with patch.object(FakeToolbox, "_interrupting", park_on_second_vlm):
            run_case(Path(cfg["case_path"]), checkpoints=checkpoints, toolbox_store=store)
    finally:
        # Must never run when the OS delivers SIGKILL.
        Path(cfg["sentinel_path"]).write_text("finally-ran", encoding="utf-8")


def _subprocess_resumed_worker(config_path: str) -> None:
    """Fresh OS process that resumes strictly from persisted checkpoint files
    and the persisted fake Toolbox store (#900)."""
    _install_differential_capabilities()
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    from backend.config.settings import settings
    from backend.services.job_checkpoint import FileJobCheckpoints
    from backend.services.run_ports import checkpoint_options

    settings.data_dir = Path(cfg["data_dir"])
    saved_state = json.loads(Path(cfg["state_path"]).read_text(encoding="utf-8"))
    store: dict[str, Any] = {
        "artifacts": {
            digest: base64.b64decode(encoded)
            for digest, encoded in saved_state["artifacts"].items()
        },
        "renders": list(saved_state["renders"]),
    }
    checkpoints = FileJobCheckpoints(cfg["job_id"], checkpoint_options())
    resumed = run_case(Path(cfg["case_path"]), checkpoints=checkpoints, toolbox_store=store)
    _write_json_atomic(Path(cfg["result_path"]), resumed)


def test_abrupt_sigkill_mid_step_resumes_in_a_new_process(tmp_path, job_checkpoints) -> None:
    """Abrupt process death (#900): kill a worker subprocess mid-step with
    ``SIGKILL`` (proving ``finally`` blocks do not run and no in-memory state
    survives), then resume in a brand-new OS process from files alone."""
    case = _case(tmp_path, "sigkill-resume", PICTURES)
    whole = run_case(case)
    data_dir = tmp_path / "data"
    state_path = tmp_path / "toolbox_state.json"
    sentinel_path = tmp_path / "finally_sentinel.txt"
    result_path = tmp_path / "resumed_result.json"
    job_id = job_checkpoints().job_id

    read_fd, write_fd = os.pipe()
    kill_cfg = tmp_path / "kill_cfg.json"
    _write_json_atomic(
        kill_cfg,
        {
            "case_path": str(case),
            "data_dir": str(data_dir),
            "job_id": job_id,
            "state_path": str(state_path),
            "sentinel_path": str(sentinel_path),
            "ready_fd": write_fd,
        },
    )

    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from tests.test_differential_resume import _subprocess_killed_worker; "
            "_subprocess_killed_worker(sys.argv[1])",
            str(kill_cfg),
        ],
        cwd=REPO_ROOT,
        env=env,
        pass_fds=(write_fd,),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    os.close(write_fd)

    try:
        selector = selectors.DefaultSelector()
        try:
            selector.register(read_fd, selectors.EVENT_READ)
            ready = selector.select(timeout=30.0)
        finally:
            selector.close()
        signal_bytes = os.read(read_fd, 64) if ready else b""
        if signal_bytes != b"READY\n":
            process.kill()
            stdout, stderr = process.communicate(timeout=15)
            pytest.fail(
                f"killed worker never signalled READY (got {signal_bytes!r}, rc={process.returncode})\n"
                f"stdout:\n{stdout.decode(errors='replace')}\nstderr:\n{stderr.decode(errors='replace')}"
            )
        assert process.poll() is None, "child exited before SIGKILL was sent"
        os.kill(process.pid, signal.SIGKILL)
        returncode = process.wait(timeout=15)
    finally:
        os.close(read_fd)
        if process.poll() is None:
            process.kill()
            process.wait(timeout=15)
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()

    assert returncode == -signal.SIGKILL
    assert not sentinel_path.exists(), "finally block must not run on SIGKILL"

    saved_state = json.loads(state_path.read_text(encoding="utf-8"))
    killed_served = [tuple(item) for item in saved_state["served"]]
    assert killed_served == [("vlm", "pic1")]

    # Inspect persisted files directly in the parent process.
    assert _described_in_progress(job_checkpoints().load("execution"), {"pic1", "pic2", "pic3"}) == {"pic1"}

    # Resume in a brand-new OS process from files on disk alone.
    resume_cfg = tmp_path / "resume_cfg.json"
    _write_json_atomic(
        resume_cfg,
        {
            "case_path": str(case),
            "data_dir": str(data_dir),
            "job_id": job_id,
            "state_path": str(state_path),
            "result_path": str(result_path),
        },
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from tests.test_differential_resume import _subprocess_resumed_worker; "
            "_subprocess_resumed_worker(sys.argv[1])",
            str(resume_cfg),
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, f"resumed process failed:\n{completed.stderr}"

    resumed = json.loads(result_path.read_text(encoding="utf-8"))
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert (resumed["cacheable"], resumed["refused"]) == (True, [])
    assert resumed["calls"].get("document.structure.extract") is None
    assert [tuple(item) for item in resumed["served"]] == [("vlm", "pic2"), ("vlm", "pic3")]
    assert Counter(killed_served) + Counter(map(tuple, resumed["served"])) == Counter(
        map(tuple, whole["served"])
    )

    final_state = job_checkpoints().load("execution")
    assert final_state is not None and "step_progress" not in final_state


def test_answer_received_before_step_progress_write_is_asked_again_on_resume(
    tmp_path, job_checkpoints
) -> None:
    """Answer received, not yet saved (#900): interrupt after the Toolbox
    answers ``pic2`` but before ``step_progress`` persists it. Checkpoints do
    not give exactly-once delivery, so the resume must ask again for exactly
    ``pic2`` while keeping ``pic1`` and finishing ``pic3``."""
    case = _case(tmp_path, "unsaved-answer", PICTURES)
    whole = run_case(case)
    toolbox_store: dict[str, Any] = {}
    pic1_saved = threading.Event()
    died_before_pic2_save = threading.Event()

    with _capture_fake() as captured:
        def on_save(
            phase: str,
            payload: dict[str, Any],
            real_save: Callable[[str, dict[str, Any]], None],
        ) -> None:
            if phase == "execution" and "step_progress" in payload:
                described = {
                    item["id"]
                    for item in payload["step_progress"]["manifest"]["elements"]
                    if item["id"] in {"pic1", "pic2", "pic3"} and _described(item)
                }
                if "pic2" in described:
                    died_before_pic2_save.set()
                    raise Interrupted("crash before persisting pic2 step_progress", _served_snapshot(captured))
                real_save(phase, payload)
                if "pic1" in described:
                    pic1_saved.set()
                return
            real_save(phase, payload)

        original_interrupting = FakeToolbox._interrupting

        def sync_vlm(toolbox: FakeToolbox, kind: str) -> None:
            original_interrupting(toolbox, kind)
            if kind == "vlm":
                count = toolbox._requests.get("vlm", 0)
                if count == 2:
                    assert pic1_saved.wait(timeout=15), "pic1 progress was not saved before pic2"
                elif count >= 3:
                    assert died_before_pic2_save.wait(timeout=15), "pic2 save interruption never triggered"
                    raise Interrupted("run already died before pic2 save", list(toolbox.served))

        hooked = _HookedCheckpoints(job_checkpoints(), on_save=on_save)
        try:
            with patch.object(FakeToolbox, "_interrupting", sync_vlm):
                interrupted = _dies(case, checkpoints=hooked, toolbox_store=toolbox_store)
        finally:
            pic1_saved.set()
            died_before_pic2_save.set()

    # The Toolbox answered both pic1 and pic2, but only pic1 reached disk.
    assert interrupted.served == [("vlm", "pic1"), ("vlm", "pic2")]
    state = job_checkpoints().load("execution")
    assert _described_in_progress(state, {"pic1", "pic2", "pic3"}) == {"pic1"}

    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert (resumed["cacheable"], resumed["refused"]) == (True, [])
    assert [tuple(item) for item in resumed["served"]] == [("vlm", "pic2"), ("vlm", "pic3")]
    # Exactly pic2 is duplicated across the two runs; pic1 is reused, pic3 runs once.
    assert Counter(interrupted.served) + Counter(map(tuple, resumed["served"])) == (
        Counter(map(tuple, whole["served"])) + Counter([("vlm", "pic2")])
    )


@pytest.mark.parametrize(
    "point",
    [
        "before-first-answer",
        "after-last-answer-before-step-finishes",
        "between-steps",
    ],
)
def test_resume_from_other_interruption_points(tmp_path, job_checkpoints, point: str) -> None:
    """Other interruption points (#900): before a step's first answer, after
    its last answer but before the step commits, and cleanly between steps."""
    spec = FORMULAS if point == "between-steps" else PICTURES
    case = _case(tmp_path, f"point-{point}", spec)
    whole = run_case(case)
    toolbox_store: dict[str, Any] = {}

    if point == "before-first-answer":
        interrupted = _dies(
            case, checkpoints=job_checkpoints(), interrupt=("vlm", 1), toolbox_store=toolbox_store
        )
        assert interrupted.served == []
        state = job_checkpoints().load("execution")
        assert state is not None
        if "step_progress" in state:
            assert _described_in_progress(state, {"pic1", "pic2", "pic3"}) == set()
        else:
            assert all(r.get("obligation_id") != "obligation-describe-images" for r in state["results"])
        resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
        assert resumed["calls"].get("document.structure.extract") is None
        assert [tuple(item) for item in resumed["served"]] == [("vlm", "pic1"), ("vlm", "pic2"), ("vlm", "pic3")]

    elif point == "after-last-answer-before-step-finishes":
        with _capture_fake() as captured:
            def die_on_step_commit(
                phase: str,
                payload: dict[str, Any],
                real_save: Callable[[str, dict[str, Any]], None],
            ) -> None:
                if (
                    phase == "execution"
                    and "step_progress" not in payload
                    and payload.get("results")
                    and payload["results"][-1].get("obligation_id") == "obligation-describe-images"
                ):
                    raise Interrupted("crash before describe-images step commit", _served_snapshot(captured))
                real_save(phase, payload)

            hooked = _HookedCheckpoints(job_checkpoints(), on_save=die_on_step_commit)
            interrupted = _dies(case, checkpoints=hooked, toolbox_store=toolbox_store)

        assert interrupted.served == [("vlm", "pic1"), ("vlm", "pic2"), ("vlm", "pic3")]
        state = job_checkpoints().load("execution")
        assert _described_in_progress(state, {"pic1", "pic2", "pic3"}) == {"pic1", "pic2", "pic3"}
        resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
        assert resumed["served"] == []
        assert resumed["calls"].get("vlm") is None

    else:  # between-steps
        with _capture_fake() as captured:
            def die_after_classify_step(
                phase: str,
                payload: dict[str, Any],
                real_save: Callable[[str, dict[str, Any]], None],
            ) -> None:
                real_save(phase, payload)
                if (
                    phase == "execution"
                    and "step_progress" not in payload
                    and payload.get("results")
                    and payload["results"][-1].get("obligation_id") == "obligation-classify-formula-regions"
                ):
                    raise Interrupted("crash between steps after classification", _served_snapshot(captured))

            hooked = _HookedCheckpoints(job_checkpoints(), on_save=die_after_classify_step)
            interrupted = _dies(case, checkpoints=hooked, toolbox_store=toolbox_store)

        assert interrupted.served == [("vlm", "f1"), ("vlm", "f2")]
        state = job_checkpoints().load("execution")
        assert state is not None and "step_progress" not in state
        completed_ids = [r.get("obligation_id") for r in state["results"]]
        assert "obligation-classify-formula-regions" in completed_ids
        assert "obligation-recognize-formulas" not in completed_ids
        resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
        assert resumed["calls"].get("vlm") is None
        assert [tuple(item) for item in resumed["served"]] == [("math.recognize", "f1"), ("math.recognize", "f2")]

    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert (resumed["cacheable"], resumed["refused"]) == (True, [])
    assert Counter(interrupted.served) + Counter(map(tuple, resumed["served"])) == Counter(
        map(tuple, whole["served"])
    )
    final_state = job_checkpoints().load("execution")
    assert final_state is not None and "step_progress" not in final_state


def test_interruption_during_replan_resumes_from_new_plan_without_repeating_first(
    job_checkpoints,
) -> None:
    """Interruption during a replan (#900): crash right after ``save_plan``
    writes the discovery replan (``discoveries=1``) and before ``remove`` clears
    the previous plan's execution checkpoint. The resume must adopt the new
    plan, ignore the stale execution checkpoint, and not repeat plan 1's work."""
    case = CASES / "formulas" / "case.json"
    whole = run_case(case)
    toolbox_store: dict[str, Any] = {}

    with _capture_fake() as captured:
        def die_before_removing_old_execution(
            phase: str,
            real_remove: Callable[[str], None],
        ) -> None:
            if phase == "execution":
                raise Interrupted("crash during replan transition", _served_snapshot(captured))
            real_remove(phase)

        hooked = _HookedCheckpoints(job_checkpoints(), on_remove=die_before_removing_old_execution)
        interrupted = _dies(case, checkpoints=hooked, toolbox_store=toolbox_store)

    plan_state = job_checkpoints().load("plan")
    exec_state = job_checkpoints().load("execution")
    assert plan_state is not None and exec_state is not None
    assert plan_state["discoveries"] == 1
    assert exec_state["plan_id"] != plan_state["plan"]["plan_id"]
    assert interrupted.served == [("vlm", "f1"), ("vlm", "pic1"), ("math.recognize", "f1")]

    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert (resumed["cacheable"], resumed["refused"]) == (True, [])
    assert resumed["calls"].get("document.structure.extract") is None
    # ``math.recognize@2`` states that the region holds no formula
    # (``legitimate_absence``), so the vision fallback is not paid for it
    # (#1131, C-08).
    assert [tuple(item) for item in resumed["served"]] == [("math.recognize", "pic1")]
    assert resumed["converted"] == {"E = mc^2": 1}
    assert Counter(interrupted.served) + Counter(map(tuple, resumed["served"])) == Counter(
        map(tuple, whole["served"])
    )


def test_interruption_during_a_second_resume_keeps_progress(tmp_path, job_checkpoints) -> None:
    """Multiple interruptions including during a second resume (#857, #900):
    each resumed run must extend the persisted execution baseline so none of
    its completed pictures are lost across successive crashes."""
    case = _case(tmp_path, "multi-resume", _four_pictures(concurrency=1))
    whole = run_case(case)
    toolbox_store: dict[str, Any] = {}
    targets = {"pic1", "pic2", "pic3", "pic4"}

    # Initial run dies at pic2; 1st resume dies at pic3; 2nd resume dies at pic4.
    run1 = _dies(case, checkpoints=job_checkpoints(), interrupt=("vlm", 2), toolbox_store=toolbox_store)
    assert run1.served == [("vlm", "pic1")]
    assert _described_in_progress(job_checkpoints().load("execution"), targets) == {"pic1"}

    run2 = _dies(case, checkpoints=job_checkpoints(), interrupt=("vlm", 2), toolbox_store=toolbox_store)
    assert run2.served == [("vlm", "pic2")]
    assert _described_in_progress(job_checkpoints().load("execution"), targets) == {"pic1", "pic2"}

    run3 = _dies(case, checkpoints=job_checkpoints(), interrupt=("vlm", 2), toolbox_store=toolbox_store)
    assert run3.served == [("vlm", "pic3")]
    assert _described_in_progress(job_checkpoints().load("execution"), targets) == {"pic1", "pic2", "pic3"}

    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert (resumed["cacheable"], resumed["refused"]) == (True, [])
    assert [tuple(item) for item in resumed["served"]] == [("vlm", "pic4")]
    assert (
        Counter(run1.served)
        + Counter(run2.served)
        + Counter(run3.served)
        + Counter(map(tuple, resumed["served"]))
    ) == Counter(map(tuple, whole["served"]))
    final_state = job_checkpoints().load("execution")
    assert final_state is not None and "step_progress" not in final_state


def test_concurrent_out_of_order_interruption_preserves_completed_progress(
    tmp_path, job_checkpoints
) -> None:
    """Concurrency (#900): three vision requests run concurrently in flight,
    synchronized with a barrier and events (no sleeps), answering out of order
    (``pic3`` then ``pic2``) before interrupting ``pic1`` and ``pic4``. The
    resumed run asks only for ``pic1`` and ``pic4`` and matches the oracle."""
    case = _case(tmp_path, "concurrent-resume", _four_pictures(concurrency=3))
    whole = run_case(case)
    toolbox_store: dict[str, Any] = {}
    targets = {"pic1", "pic2", "pic3", "pic4"}

    in_flight = threading.Barrier(3, timeout=15)
    pic3_saved = threading.Event()
    pic2_saved = threading.Event()
    died = threading.Event()
    arrived_lock = threading.Lock()
    concurrent_arrivals: list[str] = []

    def on_save(
        phase: str,
        payload: dict[str, Any],
        real_save: Callable[[str, dict[str, Any]], None],
    ) -> None:
        real_save(phase, payload)
        if phase == "execution" and "step_progress" in payload:
            described = {
                item["id"]
                for item in payload["step_progress"]["manifest"]["elements"]
                if item["id"] in targets and _described(item)
            }
            if "pic3" in described:
                pic3_saved.set()
            if {"pic2", "pic3"} <= described:
                pic2_saved.set()

    original_handle = FakeToolbox.handle

    def coordinated_handle(fake: FakeToolbox, request: httpx.Request) -> httpx.Response:
        if not request.url.path.startswith("/v1/vlm"):
            return original_handle(fake, request)
        element = _vlm_element(fake, request)
        if element in {"pic1", "pic2", "pic3"}:
            with arrived_lock:
                concurrent_arrivals.append(element)
            in_flight.wait()
            if element == "pic3":
                return original_handle(fake, request)
            if element == "pic2":
                assert pic3_saved.wait(timeout=15), "pic3 step_progress was not saved in time"
                return original_handle(fake, request)
            assert pic2_saved.wait(timeout=15), "pic2 step_progress was not saved in time"
            died.set()
            with fake._lock:
                served = list(fake.served)
            raise Interrupted("concurrent interruption on pic1", served)
        assert died.wait(timeout=15), "pic1 interruption did not trigger for pic4"
        with fake._lock:
            served = list(fake.served)
        raise Interrupted("concurrent interruption on pic4", served)

    hooked = _HookedCheckpoints(job_checkpoints(), on_save=on_save)
    try:
        with patch.object(FakeToolbox, "handle", coordinated_handle):
            interrupted = _dies(case, checkpoints=hooked, toolbox_store=toolbox_store)
    finally:
        in_flight.abort()
        pic3_saved.set()
        pic2_saved.set()
        died.set()

    # Three requests were concurrently in flight and completed strictly out of order.
    assert set(concurrent_arrivals) == {"pic1", "pic2", "pic3"}
    assert interrupted.served == [("vlm", "pic3"), ("vlm", "pic2")]
    assert _described_in_progress(job_checkpoints().load("execution"), targets) == {"pic2", "pic3"}

    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert (resumed["cacheable"], resumed["refused"]) == (True, [])
    assert {tuple(item) for item in resumed["served"]} == {("vlm", "pic1"), ("vlm", "pic4")}
    assert len(resumed["served"]) == 2
    assert Counter(interrupted.served) + Counter(map(tuple, resumed["served"])) == Counter(
        map(tuple, whole["served"])
    )
    final_state = job_checkpoints().load("execution")
    assert final_state is not None and "step_progress" not in final_state


def test_degraded_resume_preserves_warnings_and_non_cacheability(
    tmp_path, job_checkpoints
) -> None:
    """Degraded resume (#882, #900): ``vlm:pic2`` and ``document.math.mark_inline``
    fail and commit before the interruption, and ``math.recognize`` fails on
    formula recognition. Resuming must not repeat the earlier failed steps yet
    must preserve warnings, unsatisfied obligations, and ``cacheable=False``."""
    spec = {**build_cases.CASES["degraded"], "environment": {"VISION_CONCURRENCY": "1"}}
    case = _case(tmp_path, "degraded-resume", spec)
    whole = run_case(case)
    assert whole["cacheable"] is False
    assert whole["canonical"]["technical_warnings"]
    assert whole["canonical"]["metadata"]["pddl_unsatisfied_obligations"]

    toolbox_store: dict[str, Any] = {}
    interrupted = _dies(
        case, checkpoints=job_checkpoints(), interrupt=("vlm", 3), toolbox_store=toolbox_store
    )
    assert interrupted.served == [("vlm", "f1"), ("vlm", "pic1")]

    state = job_checkpoints().load("execution")
    assert state is not None and state.get("replan_required") is True
    failed_steps = [
        r.get("obligation_id") for r in state["results"] if r.get("status") == "failed"
    ]
    assert "obligation-describe-image-pic2" in failed_steps

    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["cacheable"] is False
    assert resumed["canonical"]["technical_warnings"] == whole["canonical"]["technical_warnings"]
    assert (
        resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"]
        == whole["canonical"]["metadata"]["pddl_unsatisfied_obligations"]
    )
    # Earlier failed capabilities (document.math.mark_inline, vlm:pic2) are not repeated on resume.
    assert set(resumed["refused"]) == {"math.recognize"}
    assert resumed["calls"].get("document.math.mark_inline") is None
    assert Counter(interrupted.served) + Counter(map(tuple, resumed["served"])) == Counter(
        map(tuple, whole["served"])
    )


def test_invalidation_after_evidence_change_asks_again_on_resume(
    tmp_path, job_checkpoints
) -> None:
    """Invalidation (#840, #900): ``t1``'s inline-math detection is committed
    before the interruption. On resume, ``select-table-source`` replaces ``t1``'s
    cells with the secondary provider's table, invalidating the checkpointed
    result so the resumed run legitimately replans and calls
    ``document.math.mark_inline`` again without repeating unchanged earlier steps."""
    data_dir = tmp_path / "data"
    dual = build_cases.CASES["dual-provider"]

    def table_ast(*rows: tuple[str, str]) -> dict[str, Any]:
        header = {"cells": [{"text": "Quantity", "header": True}, {"text": "Value", "header": True}]}
        return {"body": [header, *({"cells": [{"text": a}, {"text": b}]} for a, b in rows)]}

    table_primary = "| Quantity | Value |\n|---|---|\n| Mass | 2 kg |"
    table_secondary = "| Quantity | Value |\n|---|---|\n| Mass | 3 kg |\n| Speed | 4 m/s |\n| Start | s 0 ∈ R |"
    page2_primary = [
        E("q1", "paragraph", PROSE * 2, 60, 170, 1),
        E("t1", "table", table_primary, 200, 300, 2, table_ast=table_ast(("Mass", "2 kg"))),
    ]
    page2_secondary = [
        E("r1", "paragraph", PROSE * 2, 60, 170, 1),
        E(
            "r2",
            "table",
            table_secondary,
            200,
            300,
            2,
            table_ast=table_ast(("Mass", "3 kg"), ("Speed", "4 m/s"), ("Start", "s 0 ∈ R")),
        ),
    ]
    spec = {
        "description": "Table adoption invalidates checkpointed inline-math detection on resume (#840, #900).",
        "environment": {"FUSION_MODE": "dual", "DATA_DIR": str(data_dir)},
        "elements": page2_primary,
        "secondary": page2_secondary,
        "text_spans": {"1": dual["text_spans"]["2"]},
    }
    case = _case(tmp_path, "invalidation-resume", spec)
    whole = run_case(case)
    # One call per marking step: the prose, the table's first marks and its
    # marks after the secondary table was adopted (each is its own capability
    # call since C-09, where the shared span reader fetched the page once).
    assert whole["calls"].get("document.math.mark_inline") == 3
    assert whole["converted"] == {"s_0\\in\\mathbb{R}": 1}
    toolbox_store: dict[str, Any] = {}

    with _capture_fake() as captured:
        def die_before_table_adoption(
            phase: str,
            payload: dict[str, Any],
            real_save: Callable[[str, dict[str, Any]], None],
        ) -> None:
            real_save(phase, payload)
            if (
                phase == "execution"
                and "step_progress" not in payload
                and payload.get("results")
                and str(payload["results"][-1].get("obligation_id") or "").startswith(
                    "obligation-normalize-text-"
                )
            ):
                raise Interrupted("crash before select-table-source invalidation", _served_snapshot(captured))

        hooked = _HookedCheckpoints(job_checkpoints(), on_save=die_before_table_adoption)
        interrupted = _dies(case, checkpoints=hooked, toolbox_store=toolbox_store)
        interrupted_calls = Counter(captured[-1].calls)

    # Before the crash, mark-inline-math already ran (prose and table) and
    # checkpointed t1's result.
    assert interrupted_calls["document.math.mark_inline"] == 2
    assert interrupted_calls["document.text.normalize"] == 1
    state = job_checkpoints().load("execution")
    assert state is not None and "step_progress" not in state
    t1_before = next(item for item in state["manifest"]["elements"] if item["id"] == "t1")
    assert t1_before["metadata"].get("inline_math_detection") == {"marked": 0, "unmatched": 1}
    assert not t1_before["metadata"].get("inline_math_stale")

    # On resume, unchanged work (extraction, normalization) is not repeated, while
    # adopting the secondary table invalidates t1 (#840) and legitimately triggers
    # a replan that calls document.math.mark_inline again for the changed table.
    resumed = run_case(case, checkpoints=job_checkpoints(), toolbox_store=toolbox_store)
    assert whole["unhandled"] == resumed["unhandled"] == []
    assert resumed["canonical"] == whole["canonical"]
    assert resumed["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    assert (resumed["cacheable"], resumed["refused"]) == (True, [])
    assert resumed["calls"].get("document.structure.extract") is None
    assert resumed["calls"].get("document.text.normalize") is None
    assert resumed["calls"].get("document.math.mark_inline") == 1
    assert resumed["converted"] == {"s_0\\in\\mathbb{R}": 1}
    assert Counter(interrupted.served) + Counter(map(tuple, resumed["served"])) == Counter(
        map(tuple, whole["served"])
    )
    final_plan = job_checkpoints().load("plan")
    final_state = job_checkpoints().load("execution")
    assert final_plan is not None and final_plan["discoveries"] == 1
    assert final_state is not None
    t1_after = next(item for item in final_state["manifest"]["elements"] if item["id"] == "t1")
    assert t1_after["metadata"].get("inline_math_detection") == {"marked": 1, "unmatched": 0}
    assert not t1_after["metadata"].get("inline_math_stale")
