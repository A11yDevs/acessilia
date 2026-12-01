"""One call of Fast Downward, shared by the planning profiles (#934 PR 3a).

Both the domain-2.4 backend (``FastDownwardPlanner``) and the causal profile
(``causal_engine``) run the planner here: one command line, one reading of
the plan files and statistics, and one classification of how the run ended.

The outcome tells apart what the closed loop must handle differently
(ADR-0037): a task proved unsolvable, a run stopped by its time or memory
limit, and any other failure, which is an error and never read as "no plan".
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Literal

FastDownwardOutcome = Literal["solved", "unsolvable", "resource-limit", "error"]
#: The search the 2.4 backend has always used, and the causal profile's
#: default, so the controlled comparison of ADR-0037 runs the same search.
DEFAULT_SEARCH = "astar(blind())"
#: Translator or search proved the task unsolvable, or an incomplete search
#: left it unsolved (Fast Downward's driver exit codes).
UNSOLVABLE_EXIT_CODES = frozenset({10, 11, 12})
#: Translator or search ran out of memory, time, or both.
RESOURCE_LIMIT_EXIT_CODES = frozenset({20, 21, 22, 23, 24})

Statistics = Mapping[str, int | float | str | bool]


@dataclass(frozen=True)
class FastDownwardRun:
    """How one run of Fast Downward ended.

    ``returncode`` is ``None`` when the run outlived ``timeout_seconds`` and
    was killed. ``plan_text`` is the last plan file, set only when solved.
    """

    outcome: FastDownwardOutcome
    returncode: int | None
    configuration: str
    plan_text: str | None = None
    statistics: Statistics = field(default_factory=lambda: MappingProxyType({}))
    #: The end of the planner's error output, for a report.
    detail: str = ""


def configuration(*, search: str = DEFAULT_SEARCH, alias: str | None = None) -> str:
    """The search configuration as plans and reports name it."""
    return f"alias={alias}" if alias else f"search={search}"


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
    (``"60s"``, ``"2G"``); ``timeout_seconds`` bounds the whole process.
    """
    executable = executable.resolve()
    command = [sys.executable, str(executable)] if executable.suffix == ".py" else [str(executable)]
    limits = [*(["--overall-time-limit", time_limit] if time_limit else []),
              *(["--overall-memory-limit", memory_limit] if memory_limit else [])]
    options = ["--alias", alias] if alias else ["--search", search]
    setting = configuration(search=search, alias=alias)
    with tempfile.TemporaryDirectory(prefix="acessilia-pddl-") as temp_dir:
        workdir = Path(temp_dir)
        if isinstance(domain, str):
            domain_path = workdir / "domain.pddl"
            domain_path.write_text(domain, encoding="utf-8")
        else:
            domain_path = domain
        problem_path = workdir / "problem.pddl"
        problem_path.write_text(problem_text, encoding="utf-8")
        try:
            completed = subprocess.run(
                [*command, *limits, str(domain_path), str(problem_path), *options],
                cwd=workdir, capture_output=True, text=True, timeout=timeout_seconds, check=False,
            )
        except subprocess.TimeoutExpired:
            return FastDownwardRun("resource-limit", None, setting, detail=f"timed out after {timeout_seconds}s")
        plans = sorted(
            workdir.glob("sas_plan*"),
            key=lambda path: int(path.suffix[1:]) if path.suffix[1:].isdigit() else 0,
        )
        plan_text = plans[-1].read_text(encoding="utf-8") if plans else None
    statistics = parse_statistics(completed.stdout)
    statistics.update(return_code=completed.returncode, configuration=setting)
    detail = (completed.stderr or completed.stdout).strip()[-1000:]
    code = completed.returncode
    if code == 0 and plan_text is not None:
        outcome: FastDownwardOutcome = "solved"
    elif code in UNSOLVABLE_EXIT_CODES:
        outcome = "unsolvable"
    elif code in RESOURCE_LIMIT_EXIT_CODES:
        outcome = "resource-limit"
    else:
        outcome = "error"
    return FastDownwardRun(
        outcome, code, setting,
        plan_text=plan_text if outcome == "solved" else None,
        statistics=MappingProxyType(statistics),
        detail=detail,
    )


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
