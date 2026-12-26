"""The closed list of tests skipped inside the production image (#1263)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest
import yaml

from scripts.ci import check_container_tests as check

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
SKIP = check.Skip("needs a thing", "component-tests")
LISTED = {"tests.test_a::test_one": SKIP}


def _reports(directory: Path, **cases: str | None) -> Path:
    """One report per suite; ``cases`` go in the application's, with their skip reason."""
    for name in check.REPORTS:
        suite = ElementTree.Element("testsuite")
        for test, reason in (cases if name == "app" else {f"ran_in_{name}": None}).items():
            case = ElementTree.SubElement(suite, "testcase", classname="tests.test_a", name=test)
            if reason is not None:
                ElementTree.SubElement(case, "skipped", message=reason)
        ElementTree.ElementTree(suite).write(directory / f"{name}.xml")
    return directory


def test_the_listed_skips_are_accepted(tmp_path: Path) -> None:
    assert check.problems(_reports(tmp_path, test_one=SKIP.reason, test_two=None), LISTED) == []


@pytest.mark.parametrize("cases, problem", [
    ({"test_one": SKIP.reason, "test_two": "whatever"}, "skipped and not listed"),
    ({"test_two": None}, "no longer exists"),
    ({"test_one": None}, "listed, but ran"),
    ({"test_one": "another"}, "skipped for another reason"),
])
def test_any_other_result_is_refused(tmp_path: Path, cases: dict[str, str | None], problem: str) -> None:
    (found,) = check.problems(_reports(tmp_path, **cases), LISTED)
    assert problem in found


@pytest.mark.parametrize("name", check.REPORTS)
def test_a_suite_without_a_report_is_refused(tmp_path: Path, name: str) -> None:
    (_reports(tmp_path, test_one=SKIP.reason) / f"{name}.xml").unlink()
    assert check.problems(tmp_path, LISTED) == [f"no report of the suite: {name}"]


def test_the_command_fails_on_a_problem(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check.main([str(_reports(tmp_path, test_two="whatever"))]) == 1
    assert "::error::skipped and not listed" in capsys.readouterr().out
    assert check.main([]) == 2


def test_every_listed_test_runs_in_the_job_named() -> None:
    """The jobs give the tests what the image lacks, and refuse a skipped one."""
    jobs = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    needed = {
        "component-tests": ("checkout-benchmark-dataset", "Reject missing Dataset tests"),
        "benchmark-adapter": ("ACESSILIA_BENCHMARK_ADAPTER", "Reject skipped or missing adapter tests"),
        "planning-backends": ("ACESSILIA_FAST_DOWNWARD", "Reject skipped or missing backend tests"),
    }
    assert {skip.job for skip in check.ALLOWED.values()} == needed.keys()
    for job, marks in needed.items():
        text = yaml.safe_dump(jobs[job], width=10_000)
        assert all(mark in text for mark in marks), job


@pytest.mark.parametrize("job, step, report", [
    ("benchmark-adapter", "Reject skipped or missing adapter tests", "benchmark-adapter"),
    ("component-tests", "Reject missing Dataset tests", "app"),
])
@pytest.mark.parametrize("result", ["passed", "skipped", "failure", "error", "missing"])
def test_the_job_accepts_only_its_listed_tests_passed(
    tmp_path: Path, job: str, step: str, report: str, result: str
) -> None:
    """The step's own script, against a report where one listed test has each result."""
    jobs = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    (run,) = [item["run"] for item in jobs[job]["steps"] if item.get("name") == step]
    script = run.split("<<'PY'\n", 1)[1].rsplit("PY", 1)[0]
    listed = [test for test, skip in check.ALLOWED.items() if skip.job == job]
    for changed in listed:
        suite = ElementTree.Element("testsuite")
        for test in listed:
            if test == changed and result == "missing":
                continue
            classname, name = test.split("::", 1)
            case = ElementTree.SubElement(suite, "testcase", classname=classname, name=name)
            if test == changed and result != "passed":
                ElementTree.SubElement(case, result)
        path = tmp_path / "var/test-results" / f"{report}.xml"
        path.parent.mkdir(parents=True, exist_ok=True)
        ElementTree.ElementTree(suite).write(path)
        done = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, capture_output=True, text=True)
        assert (done.returncode == 0) is (result == "passed"), done.stderr
        assert result == "passed" or changed.split("::", 1)[1].split("[")[0] in done.stderr


def test_the_job_writes_every_report_and_checks_them() -> None:
    workflow = yaml.safe_load((WORKFLOWS / "production-deployment.yml").read_text(encoding="utf-8"))
    run = "\n".join(step.get("run", "") for step in workflow["jobs"]["container-tests"]["steps"])
    assert set(re.findall(r'--junitxml="?\$REPORTS/(\w+)\.xml', run)) == set(check.REPORTS)
    assert 'scripts/ci/check_container_tests.py "$REPORTS"' in run
    # What the main command leaves out is what the second one runs.
    left_out = " ".join(re.findall(r'--deselect ("\$\w+")', run))
    assert left_out and f'pytest {left_out} --junitxml="$REPORTS/checkout.xml"' in run
