"""The Docker wrapper owns its container, and the runner owns the process group (#1027)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from acessilia_core.planning import fast_downward as fast_downward_module
from acessilia_core.planning.fast_downward import run_fast_downward

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "scripts" / "planning" / "fast_downward_docker.sh"


def _fake_docker(tmp_path: Path) -> tuple[Path, Path]:
    state = tmp_path / "docker-state"
    state.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    payload = bin_dir / "_fake_docker.py"
    payload.write_text(
        """import json
import os
import pathlib
import signal
import subprocess
import sys
import time

state = pathlib.Path(os.environ["FAKE_DOCKER_STATE"])
args = sys.argv[1:]
with (state / "calls.jsonl").open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\\n")


def present() -> pathlib.Path | None:
    path = state / "present"
    return path if path.exists() else None


def filtered_name() -> str:
    for argument in args:
        if argument.startswith("name=^/") and argument.endswith("$"):
            return argument[len("name=^/"):-1]
    return ""


def current_name() -> str:
    return (state / "present").read_text(encoding="utf-8") if (state / "present").exists() else ""


def current_id() -> str:
    return (state / "present_id").read_text(encoding="utf-8") if (state / "present_id").exists() else ""


def remove_present() -> None:
    for name in ("present", "present_id"):
        try:
            (state / name).unlink()
        except FileNotFoundError:
            pass


if args[:1] == ["version"]:
    print("fake-docker")
    raise SystemExit(0)

if args[:2] == ["container", "ls"]:
    path = present()
    selected = filtered_name()
    for argument in args:
        if argument.startswith("id="):
            selected = f"id:{argument[3:]}"
            break
    if path:
        if selected.startswith("id:"):
            if current_id() == selected[3:]:
                print(current_id())
        elif path.read_text(encoding="utf-8") == selected:
            print(current_id() or "fake-container-id")
    raise SystemExit(0)

if args[:2] == ["container", "inspect"] or args[:1] == ["inspect"]:
    target = args[-1]
    path = present()
    if path and (state / "label").exists() and target in {current_name(), current_id()}:
        print(f"{current_id()}|{(state / 'label').read_text(encoding='utf-8')}")
        raise SystemExit(0)
    raise SystemExit(1)

if args[:1] == ["create"]:
    name = args[args.index("--name") + 1]
    (state / "name").write_text(name, encoding="utf-8")
    if os.environ.get("FAKE_DOCKER_CREATE_CONFLICT") == "1":
        raise SystemExit(1)
    label = args[args.index("--label") + 1].split("=", 1)[1]
    (state / "label").write_text(label, encoding="utf-8")
    container_id = f"fake-id-{name}"
    (state / "present_id").write_text(container_id, encoding="utf-8")
    if "--cidfile" in args:
        cidfile = pathlib.Path(args[args.index("--cidfile") + 1])
        cidfile.write_text(container_id, encoding="utf-8")
    delay = float(os.environ.get("FAKE_DOCKER_CREATE_DELAY", "0"))
    if os.environ.get("FAKE_DOCKER_LATE_CREATE") == "1":
        code = (
            "import pathlib, sys, time; time.sleep(float(sys.argv[3])); "
            "pathlib.Path(sys.argv[1], 'present').write_text(sys.argv[2])"
        )
        subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", code, str(state), name, str(delay)],
            start_new_session=True,
        )
        time.sleep(delay)
    else:
        time.sleep(delay)
        (state / "present").write_text(name, encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["start"]:
    name = args[-1]
    (state / "started").write_text(name, encoding="utf-8")
    time.sleep(float(os.environ.get("FAKE_DOCKER_START_SLEEP", "30")))
    if os.environ.get("FAKE_DOCKER_STAY_PRESENT") != "1":
        remove_present()
    raise SystemExit(int(os.environ.get("FAKE_DOCKER_START_STATUS", "0")))

if os.environ.get("FAKE_DOCKER_IGNORE_TERM") == "1":
    signal.signal(signal.SIGTERM, lambda *_: None)

if args[:1] == ["kill"]:
    target = args[-1]
    (state / "kill.txt").write_text(target, encoding="utf-8")
    if os.environ.get("FAKE_DOCKER_REPLACE_ON_KILL") == "1":
        name = current_name()
        (state / "present").write_text(name, encoding="utf-8")
        (state / "present_id").write_text("fake-id-foreign", encoding="utf-8")
        (state / "label").write_text("foreign-run", encoding="utf-8")
    time.sleep(float(os.environ.get("FAKE_DOCKER_KILL_SLEEP", "0")))
    if os.environ.get("FAKE_DOCKER_KILL_FAIL") != "1" and target in {current_name(), current_id()}:
        remove_present()
        raise SystemExit(0)
    raise SystemExit(1)

if args[:1] == ["rm"]:
    target = args[-1]
    (state / "rm.txt").write_text(target, encoding="utf-8")
    time.sleep(float(os.environ.get("FAKE_DOCKER_RM_SLEEP", "0")))
    if os.environ.get("FAKE_DOCKER_RM_FAIL") != "1" and target in {current_name(), current_id()}:
        remove_present()
        raise SystemExit(0)
    raise SystemExit(1)

raise SystemExit(1)
""",
        encoding="utf-8",
    )
    docker = bin_dir / "docker"
    docker.write_text(
        # -I -S: the stand-in uses the standard library only, so it starts without
        # the site hooks (editable installs, the coverage subprocess hook). Under
        # coverage and parallel load those made one call outlast the wrapper's
        # 2-second limit per Docker command, which the tests read as a daemon
        # failure (#1061).
        f'#!/bin/sh\nexec "{sys.executable}" -I -S "{payload}" "$@"\n',
        encoding="utf-8",
    )
    docker.chmod(0o755)
    payload.chmod(0o644)
    return bin_dir, state


def _env(bin_dir: Path, state: Path, **values: str) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["FAST_DOWNWARD_IMAGE"] = "fake/downward:test"
    env["FAKE_DOCKER_STATE"] = str(state)
    env.update(values)
    return env


def _wait_for(path: Path, process: subprocess.Popen[str]) -> str:
    deadline = time.monotonic() + 15
    while not path.exists():
        assert process.poll() is None, "the wrapper exited before starting the container"
        assert time.monotonic() < deadline, "the wrapper did not start the container"
        time.sleep(0.05)
    return path.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
@pytest.mark.parametrize(("signal_number", "exit_code"), [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_the_wrapper_cleans_up_and_returns_the_signal_code(
    tmp_path: Path, signal_number: int, exit_code: int
) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    process = subprocess.Popen(
        [str(WRAPPER), "--search", "astar(blind())"],
        cwd=tmp_path,
        env=_env(bin_dir, state),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        name = _wait_for(state / "started", process)
        process.send_signal(signal_number)
        stdout, stderr = process.communicate(timeout=10)
    finally:
        if process.poll() is None:  # pragma: no cover - only on a broken trap
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()

    assert process.returncode == exit_code, (stdout, stderr)
    targets = {name, f"fake-id-{name}"}
    assert (state / "kill.txt").read_text(encoding="utf-8") in targets
    assert (state / "rm.txt").read_text(encoding="utf-8") in targets


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_normal_planning_run_makes_no_cleanup_calls(tmp_path: Path) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    completed = subprocess.run(
        [str(WRAPPER), "--search", "astar(blind())"],
        cwd=tmp_path,
        env=_env(bin_dir, state, FAKE_DOCKER_START_SLEEP="0"),
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert completed.returncode == 0, completed.stderr
    assert not (state / "kill.txt").exists()
    assert not (state / "rm.txt").exists()


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_the_runner_waits_past_the_old_two_second_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    monkeypatch.setattr(fast_downward_module, "CLEANUP_TIMEOUT_SECONDS", 8.0)
    monkeypatch.setenv("PATH", _env(bin_dir, state)["PATH"])
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(state))
    monkeypatch.setenv("FAKE_DOCKER_KILL_SLEEP", "1.5")
    monkeypatch.setenv("FAKE_DOCKER_RM_SLEEP", "1")
    monkeypatch.setenv("ACESSILIA_FD_CLEANUP_SECONDS", "6")
    monkeypatch.setenv("FAST_DOWNWARD_IMAGE", "fake/downward:test")

    started = time.monotonic()
    run = run_fast_downward(WRAPPER, "(define)", "(define)", timeout_seconds=10)

    assert run.outcome == "resource-limit"
    assert time.monotonic() - started >= 2.5
    assert (state / "kill.txt").exists()
    if not (state / "rm.txt").exists():
        assert "acessilia-fast-downward-cleanup-error:" in run.detail
    assert not (state / "present").exists() or "acessilia-fast-downward-cleanup-error:" in run.detail


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_hanging_cleanup_command_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    monkeypatch.setattr(fast_downward_module, "CLEANUP_TIMEOUT_SECONDS", 8.0)
    for key, value in _env(bin_dir, state).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("FAKE_DOCKER_KILL_SLEEP", "5")
    monkeypatch.setenv("ACESSILIA_FD_CLEANUP_SECONDS", "6")

    started = time.monotonic()
    run = run_fast_downward(WRAPPER, "(define)", "(define)", timeout_seconds=4)

    assert run.outcome == "resource-limit"
    assert time.monotonic() - started < 14
    assert (state / "kill.txt").exists()
    if not (state / "rm.txt").exists():
        assert "acessilia-fast-downward-cleanup-error:" in run.detail


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_failed_start_with_a_surviving_container_is_infrastructure(tmp_path: Path) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    completed = subprocess.run(
        [str(WRAPPER), "--search", "astar(blind())"],
        cwd=tmp_path,
        env=_env(
            bin_dir,
            state,
            FAKE_DOCKER_START_SLEEP="0",
            FAKE_DOCKER_START_STATUS="1",
            FAKE_DOCKER_STAY_PRESENT="1",
        ),
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert completed.returncode == 125, completed.stderr
    assert not (state / "present").exists()
    assert (state / "kill.txt").exists()


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_legitimate_planner_exit_one_is_preserved(tmp_path: Path) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    completed = subprocess.run(
        [str(WRAPPER), "--search", "astar(blind())"],
        cwd=tmp_path,
        env=_env(
            bin_dir,
            state,
            FAKE_DOCKER_START_SLEEP="0",
            FAKE_DOCKER_START_STATUS="1",
        ),
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert completed.returncode == 1, completed.stderr
    assert not (state / "kill.txt").exists()
    assert not (state / "rm.txt").exists()


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_name_reused_after_ownership_check_is_not_removed(tmp_path: Path) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    process = subprocess.Popen(
        [str(WRAPPER), "--search", "astar(blind())"],
        cwd=tmp_path,
        env=_env(bin_dir, state, FAKE_DOCKER_REPLACE_ON_KILL="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        own_name = _wait_for(state / "started", process)
        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=15)
    finally:
        if process.poll() is None:  # pragma: no cover - only on a broken trap
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()

    assert process.returncode == 143, (stdout, stderr)
    assert (state / "present_id").read_text(encoding="utf-8") == "fake-id-foreign"
    assert (state / "label").read_text(encoding="utf-8") == "foreign-run"
    assert (state / "present").read_text(encoding="utf-8") == own_name
    own_id = f"fake-id-{own_name}"
    assert (state / "kill.txt").read_text(encoding="utf-8") == own_id
    assert (state / "rm.txt").read_text(encoding="utf-8") == own_id


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_name_collision_is_not_removed(tmp_path: Path) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    (state / "present").write_text("foreign-container", encoding="utf-8")
    (state / "label").write_text("another-run", encoding="utf-8")
    completed = subprocess.run(
        [str(WRAPPER), "--search", "astar(blind())"],
        cwd=tmp_path,
        env=_env(
            bin_dir,
            state,
            ACESSILIA_FD_CONTAINER_NAME="foreign-container",
            FAKE_DOCKER_CREATE_CONFLICT="1",
        ),
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert completed.returncode == 1, completed.stderr
    assert (state / "present").read_text(encoding="utf-8") == "foreign-container"
    assert not (state / "kill.txt").exists()
    assert not (state / "rm.txt").exists()


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_cleanup_command_that_ignores_sigterm_is_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    monkeypatch.setattr(fast_downward_module, "CLEANUP_TIMEOUT_SECONDS", 8.0)
    for key, value in _env(bin_dir, state).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("FAKE_DOCKER_KILL_SLEEP", "5")
    monkeypatch.setenv("FAKE_DOCKER_IGNORE_TERM", "1")
    monkeypatch.setenv("ACESSILIA_FD_CLEANUP_SECONDS", "6")

    started = time.monotonic()
    run = run_fast_downward(WRAPPER, "(define)", "(define)", timeout_seconds=4)

    assert run.outcome == "resource-limit"
    assert time.monotonic() - started < 14
    assert (state / "kill.txt").exists()
    if (state / "present").exists():
        assert "acessilia-fast-downward-cleanup-error:" in run.detail


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_the_cleanup_budget_stays_observable_when_commands_are_slow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    monkeypatch.setattr(fast_downward_module, "CLEANUP_TIMEOUT_SECONDS", 6.0)
    for key, value in _env(bin_dir, state).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("FAKE_DOCKER_KILL_SLEEP", "0.8")
    monkeypatch.setenv("FAKE_DOCKER_RM_SLEEP", "0.8")
    monkeypatch.setenv("FAKE_DOCKER_KILL_FAIL", "1")
    monkeypatch.setenv("FAKE_DOCKER_RM_FAIL", "1")
    monkeypatch.setenv("FAKE_DOCKER_STAY_PRESENT", "1")
    monkeypatch.setenv("ACESSILIA_FD_CLEANUP_SECONDS", "2")

    started = time.monotonic()
    run = run_fast_downward(WRAPPER, "(define)", "(define)", timeout_seconds=4)

    assert run.outcome == "resource-limit"
    assert time.monotonic() - started < 12
    assert "acessilia-fast-downward-cleanup-error:" in run.detail


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_pending_create_reports_uncertainty_when_the_budget_expires(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    monkeypatch.setattr(fast_downward_module, "CLEANUP_TIMEOUT_SECONDS", 5.0)
    for key, value in _env(bin_dir, state).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("FAKE_DOCKER_CREATE_DELAY", "6")
    monkeypatch.setenv("ACESSILIA_FD_CLEANUP_SECONDS", "1")

    run = run_fast_downward(WRAPPER, "(define)", "(define)", timeout_seconds=4)

    assert run.outcome == "resource-limit"
    assert "creation result is unknown" in run.detail or "cannot confirm whether" in run.detail
    assert not (state / "present").exists()


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_cleanup_failure_reaches_the_run_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    monkeypatch.setattr(fast_downward_module, "CLEANUP_TIMEOUT_SECONDS", 5.0)
    for key, value in _env(bin_dir, state).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("FAKE_DOCKER_KILL_FAIL", "1")
    monkeypatch.setenv("FAKE_DOCKER_RM_FAIL", "1")
    monkeypatch.setenv("FAKE_DOCKER_STAY_PRESENT", "1")
    monkeypatch.setenv("ACESSILIA_FD_CLEANUP_SECONDS", "1")

    run = run_fast_downward(WRAPPER, "(define)", "(define)", timeout_seconds=4)

    assert run.outcome == "resource-limit"
    assert "acessilia-fast-downward-cleanup-error:" in run.detail


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_a_container_created_after_the_timeout_is_still_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    monkeypatch.setattr(fast_downward_module, "CLEANUP_TIMEOUT_SECONDS", 10.0)
    for key, value in _env(bin_dir, state).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("FAKE_DOCKER_LATE_CREATE", "1")
    monkeypatch.setenv("FAKE_DOCKER_CREATE_DELAY", "5")
    monkeypatch.setenv("ACESSILIA_FD_CLEANUP_SECONDS", "8")

    run = run_fast_downward(WRAPPER, "(define)", "(define)", timeout_seconds=3)

    assert run.outcome == "resource-limit"
    assert (state / "rm.txt").exists()
    assert not (state / "present").exists()
    # A probe costs what Docker takes, not its whole 2-second limit: the 8-second
    # budget is not spent on the 2 seconds the container takes to appear (#1061).
    assert "cleanup budget exhausted" not in run.detail
    probes = [line for line in (state / "calls.jsonl").read_text(encoding="utf-8").splitlines()
              if '"ls"' in line]
    assert len(probes) > 4


def test_the_wrapper_records_create_before_start(tmp_path: Path) -> None:
    bin_dir, state = _fake_docker(tmp_path)
    completed = subprocess.run(
        [str(WRAPPER), "--search", "astar(blind())"],
        cwd=tmp_path,
        env=_env(bin_dir, state, FAKE_DOCKER_START_SLEEP="0"),
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert completed.returncode == 0, completed.stderr
    calls = [
        json.loads(line)
        for line in (state / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    commands = [call[:1] for call in calls]
    assert commands.index(["create"]) < commands.index(["start"])
    create = calls[commands.index(["create"])]
    assert "--name" in create and "--init" in create
    assert "--label" in create and create[create.index("--label") + 1].startswith(
        "acessilia.fast-downward.run="
    )
