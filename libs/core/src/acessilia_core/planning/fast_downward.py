"""One call of Fast Downward, shared by the planning profiles (#934 PR 3a).

Both the domain-2.4 backend (``FastDownwardPlanner``) and the causal profile
(``causal_engine``) run the planner here: one command line, one reading of
the plan files and statistics, and one classification of how the run ended.

The classification follows Fast Downward's documented exit codes
(https://www.fast-downward.org/latest/documentation/exit-codes/) and keeps
apart what the closed loop must handle differently (ADR-0037):

- ``solved``: exit 0 with a plan file;
- ``solved-at-limit``: exits 1–3, which only portfolios return, with a plan
  file: a plan was found while another component ran out of memory or time,
  so the plan is not claimed optimal;
- ``unsolvable``: exits 10 and 11, the task proved unsolvable;
- ``search-incomplete``: exits 12 and 13, the search ended without a
  solution, which is no proof that none exists (13 is relative to a cost
  bound). A caller may treat it as a proof only with its own evidence;
- ``resource-limit``: exits 20–24, or the process outliving its timeout;
- ``error``: anything else, including 0–3 without a plan file, 30–37
  (critical, input and unsupported-feature errors, such as a memory limit on
  macOS) and a failure to start the process.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Literal

FastDownwardOutcome = Literal[
    "solved", "solved-at-limit", "unsolvable", "search-incomplete", "resource-limit", "error"
]
#: The search the 2.4 backend has always used, and the causal profile's
#: default, so the controlled comparison of ADR-0037 runs the same search.
DEFAULT_SEARCH = "astar(blind())"
PLAN_FOUND_AT_LIMIT_EXIT_CODES = frozenset({1, 2, 3})
UNSOLVABLE_EXIT_CODES = frozenset({10, 11})
INCOMPLETE_EXIT_CODES = frozenset({12, 13})
RESOURCE_LIMIT_EXIT_CODES = frozenset({20, 21, 22, 23, 24})
#: What Fast Downward's eager search prints when its open list ran empty.
EXHAUSTED_STATE_SPACE = "Completely explored state space -- no solution!"
#: Time a timed-out planner has to stop and let an adapter clean up before SIGKILL.
#: This is separate from the planning timeout: a Docker wrapper uses it to remove
#: the container it started, including a slow or cold daemon.
CLEANUP_TIMEOUT_SECONDS = 15.0

Statistics = Mapping[str, int | float | str | bool]


@dataclass(frozen=True)
class FastDownwardRun:
    """How one run of Fast Downward ended.

    ``returncode`` is ``None`` when the process was killed at its timeout or
    could not start; ``exception`` then holds what was raised, so a caller
    can re-raise it unchanged. ``plan_text`` is the last plan file, set only
    when a plan was found.
    """

    outcome: FastDownwardOutcome
    returncode: int | None
    configuration: str
    plan_text: str | None = None
    statistics: Statistics = field(default_factory=lambda: MappingProxyType({}))
    #: The end of the planner's error output, for a report.
    detail: str = ""
    #: Whether the search reported that it explored the whole state space.
    exhausted: bool = False
    exception: BaseException | None = field(default=None, compare=False)


def configuration(
    *, search: str = DEFAULT_SEARCH, alias: str | None = None,
    time_limit: str | None = None, memory_limit: str | None = None,
) -> str:
    """The search configuration and limits, as plans and reports name them."""
    setting = f"alias={alias}" if alias else f"search={search}"
    limits = [f"time-limit={time_limit}" if time_limit else "", f"memory-limit={memory_limit}" if memory_limit else ""]
    return ";".join([setting, *(limit for limit in limits if limit)])


def classify(returncode: int, has_plan: bool) -> FastDownwardOutcome:
    """The outcome of an exit code, given whether a plan file was written."""
    if returncode == 0 or returncode in PLAN_FOUND_AT_LIMIT_EXIT_CODES:
        if not has_plan:
            return "error"
        return "solved" if returncode == 0 else "solved-at-limit"
    if returncode in UNSOLVABLE_EXIT_CODES:
        return "unsolvable"
    if returncode in INCOMPLETE_EXIT_CODES:
        return "search-incomplete"
    if returncode in RESOURCE_LIMIT_EXIT_CODES:
        return "resource-limit"
    return "error"


def run_fast_downward(
    executable: Path,
    domain: Path | str,
    problem_text: str,
    *,
    search: str = DEFAULT_SEARCH,
    alias: str | None = None,
    time_limit: str | None = None,
    memory_limit: str | None = None,
    timeout_seconds: int = 300,
) -> FastDownwardRun:
    """Run Fast Downward on ``domain`` (a file, or the domain text) and ``problem_text``.

    ``time_limit`` and ``memory_limit`` are the driver's overall limits
    (``"60s"``, ``"2G"``); ``timeout_seconds`` bounds the planning call. When it
    expires, the process group receives ``SIGTERM`` and has
    :data:`CLEANUP_TIMEOUT_SECONDS` to exit and let an adapter clean up before
    the group is killed. The run is classified as ``resource-limit``; a cleanup
    diagnostic from a wrapper remains in ``detail``.
    """
    executable = executable.resolve()
    command = [sys.executable, str(executable)] if executable.suffix == ".py" else [str(executable)]
    limits = [*(["--overall-time-limit", time_limit] if time_limit else []),
              *(["--overall-memory-limit", memory_limit] if memory_limit else [])]
    options = ["--alias", alias] if alias else ["--search", search]
    setting = configuration(search=search, alias=alias, time_limit=time_limit, memory_limit=memory_limit)
    with tempfile.TemporaryDirectory(prefix="acessilia-pddl-") as temp_dir:
        workdir = Path(temp_dir)
        if isinstance(domain, str):
            domain_path = workdir / "domain.pddl"
            domain_path.write_text(domain, encoding="utf-8")
        else:
            domain_path = domain
        problem_path = workdir / "problem.pddl"
        problem_path.write_text(problem_text, encoding="utf-8")
        arguments = [*command, *limits, str(domain_path), str(problem_path), *options]
        try:
            returncode, stdout, stderr = _run(arguments, workdir, timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            partial = exc.output if isinstance(exc.output, str) else ""
            cleanup = exc.stderr if isinstance(exc.stderr, str) else ""
            detail = f"timed out after {timeout_seconds}s"
            if cleanup.strip():
                detail += f"; cleanup: {cleanup.strip()[-500:]}"
            return FastDownwardRun(
                "resource-limit", None, setting, statistics=MappingProxyType(parse_statistics(partial)),
                detail=detail, exception=exc,
            )
        except OSError as exc:
            return FastDownwardRun("error", None, setting, detail=str(exc), exception=exc)
        plans = sorted(
            workdir.glob("sas_plan*"),
            key=lambda path: int(path.suffix[1:]) if path.suffix[1:].isdigit() else 0,
        )
        plan_text = plans[-1].read_text(encoding="utf-8") if plans else None
    statistics = parse_statistics(stdout)
    statistics.update(return_code=returncode, configuration=setting)
    outcome = classify(returncode, plan_text is not None)
    return FastDownwardRun(
        outcome, returncode, setting,
        plan_text=plan_text if outcome in {"solved", "solved-at-limit"} else None,
        statistics=MappingProxyType(statistics),
        detail=(stderr or stdout).strip()[-1000:],
        exhausted=EXHAUSTED_STATE_SPACE in stdout,
    )


def _run(arguments: list[str], workdir: Path, timeout_seconds: int) -> tuple[int, str, str]:
    """Run the planner in its own process group, and stop the whole group at the timeout.

    The driver starts the translator and the search as child processes; killing
    only the driver would leave them running. A wrapper (the Docker script) also
    needs a chance to stop the container it started, so the group receives
    SIGTERM first and SIGKILL only after :data:`TERMINATION_GRACE_SECONDS`.
    """
    posix = os.name == "posix"
    with subprocess.Popen(
        arguments, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=posix,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            stdout, stderr = _stop(process, posix=posix)
            raise subprocess.TimeoutExpired(
                exc.cmd, timeout_seconds, output=stdout, stderr=stderr
            ) from None
    return process.returncode, stdout, stderr


def _stop(process: subprocess.Popen[str], *, posix: bool) -> tuple[str, str]:
    """Terminate the planner's process group, escalating after the cleanup window.

    The leader exiting, or its pipes closing, is not proof that the group is
    gone: a descendant may ignore ``SIGTERM`` and redirect its own output. The
    group is therefore always killed once the cleanup window ends, even when
    ``communicate`` returned. A missing group raises ``ProcessLookupError``.
    """
    if posix:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:  # pragma: no cover - exited between timeout and signal
            pass
    else:  # pragma: no cover - Windows
        process.terminate()
    stdout: str | None = None
    stderr: str | None = None
    try:
        stdout, stderr = process.communicate(timeout=CLEANUP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        pass
    if posix:
        try:
            # start_new_session gave the planner its own process group, so this
            # signal cannot reach the runner's group. If every member already
            # exited, killpg raises ProcessLookupError and the call is a no-op.
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:  # pragma: no cover - no member left
            pass
    elif process.poll() is None:  # pragma: no cover - Windows
        process.kill()
    if stdout is None and stderr is None:
        stdout, stderr = process.communicate()
    return stdout or "", stderr or ""


_STATISTICS: tuple[tuple[str, str, type], ...] = (
    ("expanded_states", r"Expanded ([0-9]+) state", int),
    ("evaluated_states", r"Evaluated ([0-9]+) state", int),
    ("generated_states", r"Generated ([0-9]+) state", int),
    ("dead_ends", r"Dead ends: ([0-9]+) state", int),
    ("search_time_seconds", r"Search time: ([0-9.]+)s", float),
    ("total_time_seconds", r"Total time: ([0-9.]+)s", float),
    ("reported_plan_cost", r"Plan cost: ([0-9]+)", int),
    ("plan_length", r"Plan length: ([0-9]+) step", int),
)


def parse_statistics(stdout: str) -> dict[str, int | float | str | bool]:
    """The search statistics Fast Downward printed, by their last occurrence."""
    statistics: dict[str, int | float | str | bool] = {}
    for key, pattern, converter in _STATISTICS:
        matches = re.findall(pattern, stdout)
        if matches:
            statistics[key] = converter(matches[-1])
    return statistics
