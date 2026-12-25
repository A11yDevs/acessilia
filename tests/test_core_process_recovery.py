"""An abruptly killed Core recovers one durable operation in a new process (#900).

The 0.3.0 slice of #900: a reusable proof of abrupt process interruption and
recovery from persisted state on the supported path, including the case in
which the durable operation's result is already available at the Toolbox but
the Core has not confirmed its progress.

The fault boundary is the manifest: a Core process reaches
``document.structure.extract`` and then ``document.structure.arrange`` (#804)
over the SDK, the Toolbox answers and retains both results, and the process is
killed with ``SIGKILL`` when it is about to
commit the manifest checkpoint (``PHASE_MANIFEST``). Nothing runs in
``finally``, and no in-memory state survives: the media checkpoint, the SQLite
operation journal and the Toolbox's retained result are the only evidence.

A second OS process then resumes the same task in ``automatic_recovery``, as
the worker does for a job reconstructed from its durable request
(``docs/f9-automatic-recovery.md``). It must recover those results through the
original operational authority and identity -- the journal's operation id and
bound authority, never a fresh admission -- and it must neither lose the
progress the killed process committed nor duplicate an effect: one provider
execution and one result read each, the same journal rows, and the committed media
checkpoint untouched. Where the next work has no durable correlation the run
suspends instead of inventing one, which is the documented behaviour, so the
proof ends there rather than completing the document: the resumed run reaches
``document.visual.context@1``, a capability the killed run never submitted, so
the journal holds no row for it and automatic recovery refuses to create one.

Identity and transport are the ones #639 delivers (``X-Acessilia-Operation-Id``,
``Task-Id``, ``Attempt-Id`` and ``Expected-Authority-Id``); commitment and
replay are #640's plan and result handling; checkpoints are #908's
compatibility format; the operational recovery policy is Toolbox #255 as
recorded in F9. This test does not attempt the wider interruption campaign
(multiple fault placements, concurrency, broader profiles), which remains
later work.

The Toolbox is the frozen differential fake (#849) plus the operations surface
of #255/#259, which the recorded harness deliberately does not serve: the
adapter lives here so the harness and its references stay byte-identical.
"""

from __future__ import annotations

import base64
import json
import os
import selectors
import signal
import sqlite3
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

import tests.differential.fake_toolbox as fake_module
import tests.differential.runner as runner
from acessilia_core.ports import PHASE_MANIFEST, PHASE_MEDIA
from tests.differential import assembled_run, build_cases, structure_arrange_fake
from tests.differential.fake_toolbox import FakeToolbox
from tests.differential.runner import run_case

REPO_ROOT = Path(__file__).resolve().parents[1]

E = build_cases.element
PROSE = build_cases.PROSE

#: The job, and the one durable operation the proof follows.
TASK = "core-process-recovery"
AUTHORITY = "core-process-store"
AUTHORITY_HEADER = "X-Acessilia-Authority-Id"
EXPECTED_AUTHORITY_HEADER = "X-Acessilia-Expected-Authority-Id"
OPERATION_ID_HEADER = "X-Acessilia-Operation-Id"
TASK_ID_HEADER = "X-Acessilia-Task-Id"
ATTEMPT_ID_HEADER = "X-Acessilia-Attempt-Id"

AUTHORITY_SURFACE = "/v1/operations/authority"
EXTRACT = "/v1/capabilities/document.structure.extract:execute"
ARRANGE = "/v1/capabilities/document.structure.arrange:execute"
#: What the manifest is made of: path -> (capability, provider).
RETAINED = {
    EXTRACT: ("document.structure.extract", "docling"),
    ARRANGE: ("document.structure.arrange", "docstruct-arrange"),
}

#: Why the recovery run stops: it reaches a capability the killed run never
#: submitted (``document.visual.context@1``, journalized since #1135), which has
#: no journal correlation to read a result under, so automatic recovery refuses
#: to create one and the operation registry suspends it
#: (``docs/f9-automatic-recovery.md``).
SUSPENSION = "journal_correlation_unavailable"

#: Prose and one picture: the Toolbox inspects the media and extracts the
#: structure before the run can plan anything, and the enrichment after the
#: recovery reads the text spans and the picture's visual context (#900).
CASE = {
    "description": "An abruptly killed Core recovers the extraction it was answered (#900).",
    "environment": {"VISION_CONCURRENCY": "1", "TOOLBOX_VERIFY_AUTHORITY": "true"},
    "elements": [
        E("p1", "paragraph", PROSE * 3, 60, 170, 1),
        E("pic1", "picture", "", 180, 300, 2),
        E("p2", "paragraph", PROSE * 2, 580, 700, 5),
    ],
    "vision": {"pic1": {"description": "A bench with an oscilloscope."}},
}


class _Store(FakeToolbox):
    """The differential Toolbox with the operations surface of Toolbox #259.

    It retains the two results of the manifest under the operation id the
    caller sent, discloses its authority, and answers a retained result by id. ``requests``
    is the transport evidence: what each process asked for, with the headers
    the Core attached.
    """

    def __init__(
        self,
        case: dict[str, Any],
        *,
        interrupt: tuple[str, int] | None = None,
        store: dict[str, Any] | None = None,
        retained: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(case, interrupt=interrupt, store=store)
        self.retained: dict[str, Any] = dict(retained or {})
        self.executions: dict[str, int] = {}
        self.reads: list[dict[str, Any]] = []
        self.requests: list[dict[str, Any]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append({
            "method": request.method,
            "path": request.url.path,
            "headers": {
                name.lower(): value for name, value in request.headers.items()
                if name.lower().startswith("x-acessilia-")
            },
        })
        path = request.url.path
        if request.method == "GET" and path == AUTHORITY_SURFACE:
            return httpx.Response(
                200, json={"authority_id": AUTHORITY}, headers={AUTHORITY_HEADER: AUTHORITY}
            )
        if request.method == "GET" and path.startswith("/v1/operations/") and path.endswith("/result"):
            operation_id = path.split("/")[3]
            self.reads.append({
                "operation_id": operation_id,
                "headers": self.requests[-1]["headers"],
            })
            retained = self.retained.get(operation_id)
            if retained is None:
                return httpx.Response(404, json={"code": "expired_or_unavailable"})
            return httpx.Response(200, json=retained, headers={AUTHORITY_HEADER: AUTHORITY})
        response = super().handle(request)
        # A verified caller checks the authority every answer discloses (AR-02).
        response.headers[AUTHORITY_HEADER] = AUTHORITY
        if request.method == "POST" and path in RETAINED:
            self._retain(request, response)
        return response

    def _retain(self, request: httpx.Request, response: httpx.Response) -> None:
        """One admission, whose result the Toolbox keeps."""
        operation_id = request.headers.get(OPERATION_ID_HEADER)
        assert operation_id, f"{request.url.path} carried no operation id"
        capability, provider = RETAINED[request.url.path]
        self.executions[operation_id] = self.executions.get(operation_id, 0) + 1
        if response.status_code == 200:
            self.retained[operation_id] = {
                **response.json(),
                "contract_version": "operations.v1-candidate",
                "authority_id": AUTHORITY,
                "operation_id": operation_id,
                "capability_version": 1,
                "capability": f"{capability}@1",
                "provider": provider,
                "task_id": request.headers.get(TASK_ID_HEADER),
            }

    def state(self) -> dict[str, Any]:
        """What a later process needs, as the Toolbox would still keep it."""
        return {
            "artifacts": {
                digest: base64.b64encode(content).decode("ascii")
                for digest, content in self.artifacts.items()
            },
            "renders": list(self.renders),
            "retained": self.retained,
            "executions": self.executions,
            "reads": self.reads,
            "requests": self.requests,
            "served": [list(item) for item in self.served],
            "calls": list(self.calls),
        }


def _qualify_sqlite() -> None:
    """Assume a qualified SQLite build, as the suite's own fixture does.

    ``operation_journal`` refuses every write below the ratified floor
    (``>= 3.51.3``, #1084 AR-01), and qualifying the shipped image is separate
    infrastructure work; ``tests/conftest.py`` assumes a qualified build so its
    tests exercise the journal's logic instead of the host's binary. A fresh
    process loads no fixture, so it repeats that assumption here. The guard
    itself is covered by ``tests/test_operation_journal.py``.
    """
    from backend.services import operation_journal as journal
    from backend.services.sqlite_runtime import inspect_sqlite_runtime

    if sqlite3.sqlite_version_info < journal.MIN_SQLITE_VERSION:
        qualified = journal.MIN_SQLITE_VERSION
        sqlite3.sqlite_version_info = qualified
        sqlite3.sqlite_version = ".".join(str(part) for part in qualified)
        journal.inspect_sqlite_runtime = lambda: replace(  # type: ignore[assignment]
            inspect_sqlite_runtime(), engine_version=qualified
        )


def _ports(job_id: str):
    """The run's ports, with the job's operation registry (ADR-0016/#639)."""
    from acessilia_core.ports import NoRegionCache, RunPorts
    from backend.services.operation_registry import JobOperations

    def build(cls: Any, checkpoints: Any) -> Any:
        if checkpoints is None:
            return cls.none()
        return RunPorts(
            region_cache=NoRegionCache(),
            checkpoints=checkpoints,
            operations=JobOperations(job_id),
        )

    return build


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


class _FaultAtTheManifestSave:
    """The job's checkpoints, killed where the answer is not yet committed.

    Wraps the port at its boundary, as the resume tests do; the extraction has
    already been answered and retained when the Core asks to save the manifest.
    """

    def __init__(self, inner: Any, *, config: dict[str, Any], store: list[_Store]) -> None:
        self.inner = inner
        self.job_id = inner.job_id
        self.options = inner.options
        self._config = config
        self._store = store

    def load(self, phase: str) -> dict[str, Any] | None:
        return self.inner.load(phase)

    def save(self, phase: str, payload: dict[str, Any]) -> None:
        if phase != PHASE_MANIFEST:
            self.inner.save(phase, payload)
            return
        # The Toolbox has answered; the Core has not confirmed its progress.
        _write_json_atomic(Path(self._config["state_path"]), self._store[-1].state())
        os.write(int(self._config["ready_fd"]), b"READY\n")
        os.close(int(self._config["ready_fd"]))
        threading.Event().wait()

    def remove(self, phase: str) -> None:
        self.inner.remove(phase)


def _killed_core(config_path: str) -> None:
    """Child process that dies by ``SIGKILL`` with the answer uncommitted."""
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    _qualify_sqlite()
    structure_arrange_fake.install()
    assembled_run.install_in_a_process()
    from backend.config.settings import settings
    from backend.services.job_checkpoint import FileJobCheckpoints
    from backend.services.run_ports import checkpoint_options

    settings.data_dir = Path(config["data_dir"])
    stores: list[_Store] = []
    checkpoints = _FaultAtTheManifestSave(
        FileJobCheckpoints(config["job_id"], checkpoint_options()),
        config=config,
        store=stores,
    )

    def factory(case: dict[str, Any], **kwargs: Any) -> _Store:
        fake = _Store(case, **kwargs)
        stores.append(fake)
        return fake

    try:
        with patch.object(fake_module, "FakeToolbox", factory), \
                patch.object(runner, "_ports", _ports(config["job_id"])):
            run_case(Path(config["case_path"]), checkpoints=checkpoints)
    finally:
        # Must never run when the OS delivers SIGKILL.
        Path(config["sentinel_path"]).write_text("finally-ran", encoding="utf-8")


def _resumed_core(config_path: str) -> None:
    """Fresh process that resumes the task in the worker's recovery scope."""
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    _qualify_sqlite()
    structure_arrange_fake.install()
    assembled_run.install_in_a_process()
    from acessilia_sdk.toolbox.recovery import (
        ToolboxRecoveryRequired,
        automatic_recovery,
    )
    from backend.config.settings import settings
    from backend.services.job_checkpoint import FileJobCheckpoints
    from backend.services.run_ports import checkpoint_options

    settings.data_dir = Path(config["data_dir"])
    saved = json.loads(Path(config["state_path"]).read_text(encoding="utf-8"))
    # The Toolbox still keeps what the killed run staged and rendered.
    kept = {
        "artifacts": {
            digest: base64.b64decode(encoded)
            for digest, encoded in saved["artifacts"].items()
        },
        "renders": list(saved["renders"]),
    }
    stores: list[_Store] = []
    report: dict[str, Any] = {"outcome": "completed", "reason": None, "error": None}

    def factory(case: dict[str, Any], *, interrupt: Any = None, store: Any = None) -> _Store:
        fake = _Store(case, interrupt=interrupt, store=kept, retained=saved["retained"])
        stores.append(fake)
        return fake

    try:
        with patch.object(fake_module, "FakeToolbox", factory), \
                patch.object(runner, "_ports", _ports(config["job_id"])), \
                automatic_recovery():
            run_case(Path(config["case_path"]), checkpoints=FileJobCheckpoints(config["job_id"], checkpoint_options()))
    except ToolboxRecoveryRequired as error:
        report["outcome"] = "suspended"
        report["reason"] = error.reason
    except BaseException as error:  # noqa: BLE001 - reported, then re-raised
        report["outcome"] = "failed"
        report["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        if stores:
            report["toolbox"] = stores[-1].state()
        _write_json_atomic(Path(config["result_path"]), report)


def _case(tmp_path: Path) -> Path:
    target = tmp_path / "case" / "case.json"
    target.parent.mkdir(parents=True)
    target.write_text(
        json.dumps(build_cases.build("process-recovery", CASE), ensure_ascii=False),
        encoding="utf-8",
    )
    return target


def _kill_mid_step(config: dict[str, Any], read_fd: int, write_fd: int) -> subprocess.CompletedProcess[bytes]:
    """Start the killed worker, wait for its fault signal, and ``SIGKILL`` it."""
    config_path = Path(config["config_path"])
    _write_json_atomic(config_path, config)
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from tests.test_core_process_recovery import _killed_core; "
            "_killed_core(sys.argv[1])",
            str(config_path),
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        pass_fds=(write_fd,),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    os.close(write_fd)
    try:
        selector = selectors.DefaultSelector()
        try:
            selector.register(read_fd, selectors.EVENT_READ)
            ready = selector.select(timeout=120.0)
        finally:
            selector.close()
        signal_bytes = os.read(read_fd, 64) if ready else b""
        if signal_bytes != b"READY\n":
            process.kill()
            stdout, stderr = process.communicate(timeout=30)
            pytest.fail(
                f"the killed worker never reached the fault (got {signal_bytes!r}, rc={process.returncode})\n"
                f"stdout:\n{stdout.decode(errors='replace')}\nstderr:\n{stderr.decode(errors='replace')}"
            )
        assert process.poll() is None, "the worker ended before SIGKILL was sent"
        os.kill(process.pid, signal.SIGKILL)
        returncode = process.wait(timeout=30)
        stdout = process.stdout.read() if process.stdout is not None else b""
        stderr = process.stderr.read() if process.stderr is not None else b""
    finally:
        os.close(read_fd)
        if process.poll() is None:
            process.kill()
            process.wait(timeout=30)
        for stream in (process.stdout, process.stderr):
            if stream is not None and not stream.closed:
                stream.close()
    return subprocess.CompletedProcess(process.args, returncode, stdout, stderr)


@pytest.fixture
def job_data(tmp_path, monkeypatch):
    """A data directory of one job, and the journal and checkpoints on it."""
    from backend.config.settings import settings
    from backend.services import operation_journal as journal

    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)
    journal.reset_migration_cache()
    yield data_dir
    journal.reset_migration_cache()


def _check_journal(entries: Any, slots: dict[str, str]) -> None:
    """One finished row per call, still bound to its operation and authority."""
    assert {entry.slot: entry.operation_id for entry in entries} == slots
    assert len(entries) == len(slots)
    for entry in entries:
        assert (entry.state, entry.authority, entry.verify_authority, entry.attempt_count) == (
            "finished", AUTHORITY, True, 1
        )


def test_abruptly_killed_core_recovers_the_retained_result_in_a_new_process(
    tmp_path, job_data
) -> None:
    """The proof: one fault boundary, the original identity and authority, no
    lost progress and no duplicated effect."""
    from backend.services import operation_journal as journal
    from backend.services.job_checkpoint import FileJobCheckpoints
    from backend.services.run_ports import checkpoint_options

    case = _case(tmp_path)
    state_path = tmp_path / "toolbox_state.json"
    sentinel_path = tmp_path / "finally_sentinel.txt"
    result_path = tmp_path / "resumed.json"
    read_fd, write_fd = os.pipe()

    def checkpoints():
        return FileJobCheckpoints(TASK, checkpoint_options())

    killed = _kill_mid_step(
        {
            "config_path": str(tmp_path / "killed.json"),
            "case_path": str(case),
            "data_dir": str(job_data),
            "job_id": TASK,
            "state_path": str(state_path),
            "sentinel_path": str(sentinel_path),
            "ready_fd": write_fd,
        },
        read_fd,
        write_fd,
    )

    assert killed.returncode == -signal.SIGKILL, killed.stderr.decode(errors="replace")
    assert not sentinel_path.exists(), "finally must not run when the OS kills the process"

    # What the Toolbox kept: one admission of each call, under the Core's ids.
    answered = json.loads(state_path.read_text(encoding="utf-8"))
    operation_ids = list(answered["retained"])
    assert len(operation_ids) == len(RETAINED)
    assert answered["executions"] == dict.fromkeys(operation_ids, 1)
    admissions = [
        request for request in answered["requests"]
        if request["method"] == "POST" and request["path"] in RETAINED
    ]
    assert [admission["path"] for admission in admissions] == list(RETAINED)
    for operation_id, admission in zip(operation_ids, admissions, strict=True):
        assert admission["headers"][OPERATION_ID_HEADER.lower()] == operation_id
        assert admission["headers"][TASK_ID_HEADER.lower()] == TASK
        assert admission["headers"][ATTEMPT_ID_HEADER.lower()]
        assert admission["headers"][EXPECTED_AUTHORITY_HEADER.lower()] == AUTHORITY
    slots = {entry.slot: entry.operation_id for entry in journal.list_task_entries(TASK)}
    assert slots["primary"] == operation_ids[0]
    assert set(slots.values()) == set(operation_ids)

    # What the Core committed: the media inspection, not the extraction's
    # progress, and one journal row per call, bound to the authority it reached.
    media_before = checkpoints().load(PHASE_MEDIA)
    assert media_before is not None, "the killed run committed no progress to keep"
    assert checkpoints().load(PHASE_MANIFEST) is None, "the killed run must not have confirmed the extraction"
    _check_journal(journal.list_task_entries(TASK), slots)
    assert answered["calls"].count("media.inspect") == 1

    # A new process resumes the same task in the worker's recovery scope.
    config_path = tmp_path / "resume.json"
    _write_json_atomic(
        config_path,
        {
            "case_path": str(case),
            "data_dir": str(job_data),
            "job_id": TASK,
            "state_path": str(state_path),
            "result_path": str(result_path),
        },
    )
    resumed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from tests.test_core_process_recovery import _resumed_core; "
            "_resumed_core(sys.argv[1])",
            str(config_path),
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert resumed.returncode == 0, f"the resumed process failed:\n{resumed.stderr}"

    report = json.loads(result_path.read_text(encoding="utf-8"))
    toolbox = report["toolbox"]
    # It suspends rather than admit: the first work it cannot recover ends the
    # run, and nothing worse (an unexpected error) may stand in for that.
    assert report["outcome"] == "suspended", report
    assert report["reason"] == SUSPENSION, report["reason"]

    # The results were recovered through the original identities and authority,
    # by reading them: no admission, no provider execution.
    assert toolbox["executions"] == {}
    assert "document.structure.extract" not in toolbox["calls"]
    assert "document.structure.arrange" not in toolbox["calls"]
    assert [read["operation_id"] for read in toolbox["reads"]] == operation_ids
    for read, admission in zip(toolbox["reads"], admissions, strict=True):
        assert read["headers"][OPERATION_ID_HEADER.lower()] == read["operation_id"]
        assert read["headers"][EXPECTED_AUTHORITY_HEADER.lower()] == AUTHORITY
        assert read["headers"][TASK_ID_HEADER.lower()] == TASK
        assert read["headers"][ATTEMPT_ID_HEADER.lower()] != admission["headers"][ATTEMPT_ID_HEADER.lower()]
    assert not [
        request for request in toolbox["requests"]
        if request["method"] == "POST" and request["path"] in RETAINED
    ]

    # Committed progress was kept, not repeated; the recovered manifest is the
    # extraction's, so the run continued from it instead of from nothing.
    assert checkpoints().load(PHASE_MEDIA) == media_before
    assert toolbox["calls"].count("media.inspect") == 0
    manifest = checkpoints().load(PHASE_MANIFEST)
    assert manifest is not None, "the resumed run recovered no manifest"
    assert [element["id"] for element in manifest["manifest"]["elements"]] == ["p1", "pic1", "p2"]

    # And the journal kept its rows: no replacement identity was minted for
    # the work the run could not recover.
    _check_journal(journal.list_task_entries(TASK), slots)
