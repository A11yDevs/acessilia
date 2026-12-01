"""Prove that a real Fast Downward container is gone after a planning timeout (#1027).

The `planning-backends` CI job runs this after loading the pinned image. It
uses the production wrapper and `run_fast_downward`, pauses the container so the
planner cannot finish before the timeout, and checks the daemon no longer knows
the unique container name. A failure here is the acceptance criterion, not a
simulation: the container must be absent, not merely stopped.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from acessilia_core.planning.fast_downward import run_fast_downward

NAME = f"acessilia-ci-fd-timeout-{os.getpid()}-{int(time.time())}"
BLOCKS = 30
DOMAIN = """
(define (domain blocks)
  (:requirements :strips)
  (:predicates
    (on ?x ?y) (ontable ?x) (clear ?x) (handempty) (holding ?x))
  (:action pick-up
    :parameters (?x)
    :precondition (and (clear ?x) (ontable ?x) (handempty))
    :effect (and (not (ontable ?x)) (not (clear ?x)) (not (handempty)) (holding ?x)))
  (:action put-down
    :parameters (?x)
    :precondition (holding ?x)
    :effect (and (not (holding ?x)) (clear ?x) (handempty) (ontable ?x)))
  (:action stack
    :parameters (?x ?y)
    :precondition (and (holding ?x) (clear ?y))
    :effect (and (not (holding ?x)) (not (clear ?y)) (clear ?x) (handempty) (on ?x ?y)))
  (:action unstack
    :parameters (?x ?y)
    :precondition (and (on ?x ?y) (clear ?x) (handempty))
    :effect (and (holding ?x) (clear ?y) (not (on ?x ?y)) (not (clear ?x)) (not (handempty)))))
"""


def _blocks_problem() -> str:
    names = [f"b{index}" for index in range(BLOCKS)]
    facts = ["(ontable b0)", f"(clear {names[-1]})", "(handempty)"]
    facts += [f"(on {upper} {lower})" for lower, upper in zip(names, names[1:])]
    goal = [f"(ontable {names[-1]})"] + [
        f"(on {lower} {upper})" for lower, upper in zip(names, names[1:])
    ]
    return (
        "(define (problem blocks-timeout)\n"
        "  (:domain blocks)\n"
        f"  (:objects {' '.join(names)})\n"
        f"  (:init {' '.join(facts)})\n"
        f"  (:goal (and {' '.join(goal)})))\n"
    )


def _docker(*args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and completed.returncode != 0:
        raise RuntimeError(
            f"docker {' '.join(args)} failed ({completed.returncode}): "
            f"{completed.stderr.strip() or completed.stdout.strip()}"
        )
    return completed


def _container_present() -> bool:
    completed = _docker(
        "container", "ls", "-a", "--filter", f"name=^/{NAME}$", "--format", "{{.ID}}",
        check=True,
    )
    return bool(completed.stdout.strip())


def _wait_running(deadline: float) -> bool:
    while time.monotonic() < deadline:
        completed = _docker("container", "inspect", "--format", "{{.State.Running}}", NAME)
        if completed.returncode == 0 and completed.stdout.strip() == "true":
            return True
        # A just-created container reports Running=false until docker start
        # attaches to it; keep polling instead of calling that a failure.
        time.sleep(0.05)
    return False


def _remove() -> None:
    _docker("rm", "-f", NAME)


def main() -> int:
    executable = os.environ.get("ACESSILIA_FAST_DOWNWARD")
    if not executable:
        print("ACESSILIA_FAST_DOWNWARD must point at fast_downward_docker.sh", file=sys.stderr)
        return 2

    os.environ["ACESSILIA_FD_CONTAINER_NAME"] = NAME
    result: dict[str, object] = {}

    def run() -> None:
        result["run"] = run_fast_downward(
            Path(executable), DOMAIN, _blocks_problem(), timeout_seconds=6
        )

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    paused = False
    try:
        if not _wait_running(time.monotonic() + 5):
            print("the wrapper did not start the Fast Downward container", file=sys.stderr)
            return 1
        _docker("pause", NAME, check=True)
        paused = True
        time.sleep(3)
        _docker("unpause", NAME, check=True)
        paused = False
        thread.join(timeout=20)
        if thread.is_alive():
            print("run_fast_downward did not return after the timeout", file=sys.stderr)
            return 1
        run_result = result.get("run")
        if run_result is None or getattr(run_result, "outcome", None) != "resource-limit":
            print(f"unexpected run outcome: {run_result!r}", file=sys.stderr)
            return 1
        if _container_present():
            print(f"container {NAME} still exists after the timeout", file=sys.stderr)
            return 1
        print(f"timeout removed container {NAME}")
        return 0
    finally:
        if paused:
            _docker("unpause", NAME)
        _remove()


if __name__ == "__main__":
    raise SystemExit(main())
