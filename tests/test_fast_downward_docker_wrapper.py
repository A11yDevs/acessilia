"""The Docker wrapper stops its named container when the planner times out (#1027)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "scripts" / "planning" / "fast_downward_docker.sh"


@pytest.mark.skipif(os.name != "posix", reason="the wrapper and its signal trap are POSIX")
def test_the_wrapper_kills_its_named_container_on_sigterm(tmp_path: Path) -> None:
    state = tmp_path / "docker-state"
    state.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(
        f"""#!{sys.executable}
import json
import os
import pathlib
import sys
import time

state = pathlib.Path(os.environ["FAKE_DOCKER_STATE"])
with (state / "calls.jsonl").open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
command = sys.argv[1:]
if command[:1] == ["run"]:
    name = command[command.index("--name") + 1]
    (state / "name").write_text(name)
    time.sleep(30)
elif command[:1] in (["kill"], ["rm"]):
    (state / f"{{command[0]}}.txt").write_text(command[-1])
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["FAST_DOWNWARD_IMAGE"] = "fake/downward:test"
    env["FAKE_DOCKER_STATE"] = str(state)
    process = subprocess.Popen(
        [str(WRAPPER), "--search", "astar(blind())"],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        name = _wait_for(state / "name", process)
        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=10)
    finally:
        if process.poll() is None:  # pragma: no cover - only on a broken trap
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()

    assert process.returncode == 143, (stdout, stderr)
    calls = [
        json.loads(line)
        for line in (state / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    run = next(call for call in calls if call[:1] == ["run"])
    assert run[run.index("--name") + 1] == name
    assert "--init" in run
    assert (state / "kill.txt").read_text(encoding="utf-8") == name
    assert (state / "rm.txt").read_text(encoding="utf-8") == name


def _wait_for(path: Path, process: subprocess.Popen[str]) -> str:
    deadline = time.monotonic() + 5
    while not path.exists():
        assert process.poll() is None, "the wrapper exited before starting the container"
        assert time.monotonic() < deadline, "the wrapper did not start the container"
        time.sleep(0.05)
    return path.read_text(encoding="utf-8")
