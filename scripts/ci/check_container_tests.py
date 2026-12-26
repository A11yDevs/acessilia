"""Accept only the listed skipped tests in the suites run inside the image (#1263).

The ``container-tests`` job runs the suites with the packages the production
image carries. A few tests need what the image does not have. Each is listed
here, with the exact reason pytest gives and the ``ci.yml`` job that does run
it. The list is closed: another skipped test fails the job, and so does a
listed one that is gone, that runs, or that is skipped for another reason.
Standard library only.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree

#: One JUnit report per command of the job. A missing one fails the job.
REPORTS = ("app", "checkout", "docstruct", "sdk", "core")


class Skip(NamedTuple):
    """Why a test is skipped in the image, and the ``ci.yml`` job that runs it."""

    reason: str
    job: str


_DATASET = "tests.test_dataset_references::"
_READERS = f"{_DATASET}test_public_reader_rejects_inconsistent_task_references"
_SELECTOR = '{"type": "json_pointers", "pointers": ["/structure"], "count_mode": "rules"}'
_PINNED_DATASET = Skip(
    "set ACESSILIA_TEST_DATASET_DIR to run the pinned Dataset smoke test", "component-tests"
)
_EXPORTED_CONTRACT = Skip(
    "set ACESSILIA_TEST_DATASET_DIR to test the exported contract", "component-tests"
)

ALLOWED: dict[str, Skip] = {
    # The Dataset is another repository, checked out by the job.
    f"{_DATASET}test_ci_dataset_contract_and_case_readers_when_checkout_is_provided": _PINNED_DATASET,
    f"{_DATASET}test_missing_degraded_run_task_is_a_reference_error": _PINNED_DATASET,
    f"{_DATASET}test_exported_dataset_tree_without_git_is_supported": Skip(
        "set ACESSILIA_TEST_DATASET_DIR to run the local export compatibility check", "component-tests"
    ),
    f"{_READERS}[math_formula_transcription-eligible_count-90-inconsistent coverage]": _EXPORTED_CONTRACT,
    f"{_READERS}[math_formula_transcription-eligible_count-92-inconsistent coverage]": _EXPORTED_CONTRACT,
    f"{_READERS}[math_text_quality-record_selector-{_SELECTOR}"
    "-invalid JSON selector for task 'math_text_quality']": _EXPORTED_CONTRACT,
    # The adapter is in the benchmark's repository.
    **{
        f"tests.test_benchmark_adapter_smoke::test_external_adapter_uses_current_core_interfaces[{engine}]": Skip(
            "set ACESSILIA_BENCHMARK_ADAPTER to run the external adapter smoke test", "benchmark-adapter"
        )
        for engine in ("structure", "pipeline")
    },
    # Fast Downward runs from its own image.
    **{
        f"tests.test_profile_comparison::test_the_profiles_are_compared_with_fast_downward[{case}-{scenario}]": Skip(
            "ACESSILIA_FAST_DOWNWARD is not set: the causal profile needs it", "planning-backends"
        )
        for case in ("formulas", "inline-math", "degraded")
        for scenario in ("catalogue", "unavailable", "failing")
    },
}


def _cases(directory: Path) -> Iterator[tuple[str, str | None]]:
    """Each test of the reports, with the reason it was skipped for, if it was."""
    for name in REPORTS:
        for case in ElementTree.parse(directory / f"{name}.xml").getroot().iter("testcase"):
            skipped = case.find("skipped")
            yield (
                f"{case.get('classname')}::{case.get('name')}",
                None if skipped is None else skipped.get("message", ""),
            )


def problems(directory: Path, allowed: dict[str, Skip] = ALLOWED) -> list[str]:
    """What differs from the list; empty when the skipped tests are exactly the listed ones."""
    if missing := [name for name in REPORTS if not (directory / f"{name}.xml").is_file()]:
        return [f"no report of the suite: {name}" for name in missing]
    found = list(_cases(directory))
    counts = Counter(test for test, _ in found)
    reasons = dict(found)
    listed = []
    for test, skip in allowed.items():
        if test not in counts:
            listed.append(f"listed, but no longer exists: {test}")
        elif counts[test] > 1:
            listed.append(f"listed, but reported {counts[test]} times: {test}")
        elif reasons[test] is None:
            listed.append(f"listed, but ran: {test}")
        elif reasons[test] != skip.reason:
            listed.append(f"skipped for another reason ({reasons[test]!r}): {test}")
    return listed + [
        f"skipped and not listed ({reason!r}): {test}"
        for test, reason in found
        if reason is not None and test not in allowed
    ]


def main(argv: list[str] | None = None) -> int:
    """Check the reports in the directory given; 1 when a skipped test is not the listed one."""
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print("usage: check_container_tests.py REPORTS_DIRECTORY", file=sys.stderr)
        return 2
    directory = Path(arguments[0])
    if found := problems(directory):
        for problem in found:
            print(f"::error::{problem}")
        return 1
    total = sum(1 for _ in _cases(directory))
    print(f"{total} tests reported; the {len(ALLOWED)} skipped are the listed ones:")
    for test, skip in ALLOWED.items():
        print(f"- {test}: runs in the {skip.job} job of ci.yml")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
