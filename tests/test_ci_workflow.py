"""The CI gate keeps its required name and runs the main suite in parallel (#448)."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/ci.yml"
WORKFLOWS = ROOT / ".github/workflows"
ACTIONS = ROOT / ".github/actions"
SECURITY = ROOT / ".github/workflows/security.yml"
SCHEDULED = ROOT / ".github/workflows/scheduled-tests.yml"
PRODUCTION = ROOT / ".github/workflows/production-deployment.yml"
RELEASE = ROOT / ".github/workflows/release.yml"
RULESETS = ROOT / ".github/rulesets"
SETUP_ACTION = ROOT / ".github/actions/setup-root/action.yml"
BYPASS_FILTER = ROOT / "scripts/rulesets-bypass.jq"

# A standalone Python 3.11 mention, whatever the quoting and the placement:
# `'3.11'`, `["3.11", "3.12"]`, `--python-version=3.11`, `python:3.11-slim`.
# The lookarounds keep `1.3.11`, `0.3.11`, `83.11` and `3.115` out.
PYTHON_311 = re.compile(r"(?<![\d.])3\.11(?![\d.])")

# The single CodeQL pin shared by every workflow. Update both values together.
CODEQL_ACTION_SHA = "33d7b85da1a04171e211befe2c739303b9a4c066"
CODEQL_ACTION_VERSION = "v4.39.3"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _apply_bypass(payload: dict) -> dict:
    jq = shutil.which("jq")
    if jq is None:
        pytest.skip("jq is required by scripts/setup-rulesets.sh")
    completed = subprocess.run(
        [jq, "-f", str(BYPASS_FILTER)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(completed.stdout)


def _rendered_job_names(job: dict) -> set[str]:
    template = job["name"]
    versions = (
        job.get("strategy", {}).get("matrix", {}).get("python-version") or []
    )
    if not versions:
        return {template}
    return {
        template.replace("${{ matrix.python-version }}", str(v))
        for v in versions
    }


def test_ci_jobs_use_python_312() -> None:
    jobs = _workflow()["jobs"]
    for job_id in ("sdk-isolated", "core-isolated", "docstruct-isolated"):
        assert jobs[job_id]["strategy"]["matrix"]["python-version"] == ["3.12"]
        assert jobs[job_id]["env"]["UV_PYTHON"] == "${{ matrix.python-version }}"
    assert jobs["quality"]["env"]["UV_PYTHON"] == "3.12"
    assert jobs["component-tests"]["env"]["UV_PYTHON"] == "3.12"
    assert _rendered_job_names(jobs["tests"]) == {"tests (Python 3.12)"}
    assert _rendered_job_names(jobs["sdk-isolated"]) == {"SDK alone (Python 3.12)"}


def test_no_workflow_or_action_targets_python_311() -> None:
    """The runtime is Python 3.12 only (#654; see docs/testing.md).

    Every workflow and composite action is scanned, with the quoting and the
    placement ignored, so a leg added to a workflow other than `ci.yml` — the
    release of the library that still declares 3.11, say — is refused too.
    """
    paths = sorted(
        [
            *WORKFLOWS.glob("*.yml"),
            *WORKFLOWS.glob("*.yaml"),
            *ACTIONS.rglob("action.yml"),
            *ACTIONS.rglob("action.yaml"),
        ]
    )
    offenders = [
        f"{path.relative_to(ROOT)}:{number}: {line.strip()}"
        for path in paths
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if PYTHON_311.search(line)
    ]
    assert not offenders, (
        "The runtime is Python 3.12 only (#654; see docs/testing.md), but a "
        f"Python 3.11 leg is back: {offenders}"
    )


def test_the_python_311_guard_recognizes_each_spelling() -> None:
    """A broken regex would pass every workflow: pin what it must catch."""
    caught = (
        "python-version: '3.11'",
        'python-version: "3.11"',
        "python-version: 3.11",
        'UV_PYTHON: "3.11"',
        'python-version: ["3.11", "3.12"]',
        "--python-version 3.11",
        "--python-version=3.11",
        "uv run --python 3.11",
        "image: python:3.11-slim",
    )
    for line in caught:
        assert PYTHON_311.search(line), line
    allowed = (
        "python-version: '3.12'",
        'UV_PYTHON: "3.12"',
        "ruff==0.17.6",
        "uv-0.11.17",
        "1.3.11",
        "83.11",
        "3.115",
        "# v4.39.3",
    )
    for line in allowed:
        assert not PYTHON_311.search(line), line


def test_the_container_scan_builds_without_layer_cache() -> None:
    """A cached apt layer can hide Debian security updates (#750)."""
    workflow = yaml.safe_load(SECURITY.read_text(encoding="utf-8"))
    steps = {
        step["name"]: step
        for step in workflow["jobs"]["container-scan"]["steps"]
    }

    assert steps["Build the production image"]["with"]["no-cache"] is True


def test_quality_gates_run_once_in_the_quality_job() -> None:
    """Lint, types and contracts run once, independently of the four suites."""
    quality = _workflow()["jobs"]["quality"]
    steps = {step.get("name"): step for step in quality["steps"]}

    for name in (
        "Run Ruff against the shrinking baseline",
        "Run Mypy on the configured scope",
        "Check the Toolbox capability contract",
        "Report the Toolbox's docstruct pin",
        "Verify GitHub Action pins",
    ):
        assert "if" not in steps[name], name
    assert "scripts/check_ruff_baseline.py" in steps[
        "Run Ruff against the shrinking baseline"
    ]["run"]
    assert "scripts/check_docstruct_pin.py" in steps[
        "Report the Toolbox's docstruct pin"
    ]["run"]
    assert "scripts/check_action_pins.py" in steps["Verify GitHub Action pins"]["run"]


def test_the_tests_check_aggregates_all_component_jobs() -> None:
    """The required name stays, but it is green only when every provider succeeded."""
    job = _workflow()["jobs"]["tests"]

    assert set(job["needs"]) == {
        "quality",
        "benchmark-adapter",
        "component-tests",
        "planning-backends",
        "app-integration",
    }
    assert job["if"] == "always()"
    steps = {step.get("name"): step for step in job["steps"]}
    verify = steps["Verify provider jobs"]
    assert "needs.quality.result" in verify["env"]["QUALITY"]
    assert "needs.benchmark-adapter.result" in verify["env"]["BENCHMARK_ADAPTER"]
    assert "needs.component-tests.result" in verify["env"]["COMPONENTS"]
    assert "needs.planning-backends.result" in verify["env"]["BACKENDS"]
    assert "needs.app-integration.result" in verify["env"]["APP_INTEGRATION"]
    assert verify["env"]["EVENT_NAME"] == "${{ github.event_name }}"
    # The loop entry is what makes a failed backend job fail the aggregator.
    assert '"planning-backends:$BACKENDS"' in verify["run"]
    assert "APP_INTEGRATION" in verify["run"]
    assert '!= "success"' in verify["run"]
    # A skipped integration suite is tolerated only on pull requests; every
    # other event must have run it.
    assert 'if [ "$EVENT_NAME" != "pull_request" ]' in verify["run"]
    assert '&& [ "$APP_INTEGRATION" != "success" ]' in verify["run"]
    assert "scripts/check_coverage_thresholds.py" in steps[
        "Check per-component coverage thresholds"
    ]["run"]


def test_benchmark_and_app_jobs_share_the_pinned_dataset_checkout() -> None:
    jobs = _workflow()["jobs"]
    checkout = "./.github/actions/checkout-benchmark-dataset"
    app_steps = jobs["component-tests"]["steps"]
    app_index = next(i for i, step in enumerate(app_steps) if step.get("uses") == checkout)
    suite_index = next(i for i, step in enumerate(app_steps) if "test suite" in step["name"])
    assert app_steps[app_index]["if"] == "matrix.component == 'app'"
    assert app_index < suite_index

    bench_steps = jobs["benchmark-adapter"]["steps"]
    bench_index = next(i for i, step in enumerate(bench_steps) if step.get("uses") == checkout)
    smoke_index = next(i for i, step in enumerate(bench_steps) if "Dataset reference readers" in step["name"])
    assert bench_index < smoke_index

    action = yaml.safe_load((ROOT / checkout / "action.yml").read_text(encoding="utf-8"))
    read_lock, clone = action["runs"]["steps"]
    assert "scripts/bench/dataset.lock.json" in read_lock["run"]
    assert 'Path("external/acessilia-dataset")' in read_lock["run"]
    assert "ACESSILIA_TEST_DATASET_DIR=" in read_lock["run"]
    assert clone["with"] == {
        "repository": "${{ steps.dataset-lock.outputs.repository }}",
        "ref": "${{ steps.dataset-lock.outputs.revision }}",
        "path": "${{ steps.dataset-lock.outputs.path }}",
        "persist-credentials": False,
    }


def test_every_tests_dependency_is_verified_by_the_aggregator() -> None:
    """A new provider cannot join tests.needs without Verify reading its result."""
    job = _workflow()["jobs"]["tests"]
    steps = {step.get("name"): step for step in job["steps"]}
    verify = steps["Verify provider jobs"]
    results = " ".join(verify["env"].values())
    missing = [
        dependency for dependency in job["needs"]
        if f"needs.{dependency}.result" not in results
    ]
    assert missing == []


def test_both_planning_backends_run_on_the_current_domain() -> None:
    """#790: Fast Downward from one pinned image, and every listed case must pass."""
    job = _workflow()["jobs"]["planning-backends"]
    steps = {step.get("name"): step for step in job["steps"]}
    pinned = (ROOT / "scripts/planning/fast_downward.env").read_text(encoding="utf-8")
    report = "var/test-results/planning-backends.xml"

    # One source for the image, exported to the job so a runner variable
    # cannot replace it; the script reads the same file.
    assert "FAST_DOWNWARD_IMAGE=aibasel/downward@sha256:" in pinned
    assert "FAST_DOWNWARD_VERSION=" in pinned
    assert "scripts/planning/fast_downward.env" in steps["Read the pinned Fast Downward image"]["run"]
    assert "GITHUB_ENV" in steps["Read the pinned Fast Downward image"]["run"]
    script = (ROOT / "scripts/planning/fast_downward_docker.sh").read_text(encoding="utf-8")
    assert "fast_downward.env" in script

    cache = steps["Restore the Fast Downward image"]
    assert "hashFiles('scripts/planning/fast_downward.env')" in cache["with"]["key"]
    assert 'docker pull --quiet "$FAST_DOWNWARD_IMAGE"' in steps["Load or pull the Fast Downward image"]["run"]
    assert 'Fast Downward ${FAST_DOWNWARD_VERSION}' in steps["Check the Fast Downward version"]["run"]

    compare = steps["Compare the backends on the current domain"]
    assert "fast_downward_docker.sh" in compare["env"]["ACESSILIA_FAST_DOWNWARD"]
    assert "-m fast_downward" in compare["run"]
    assert 'mkdir -p "$GITHUB_WORKSPACE/var/test-results"' in compare["run"]
    assert report in compare["run"]

    timeout = steps["Verify a planning timeout removes the container"]
    assert "check_fast_downward_timeout.py" in timeout["run"]
    assert "fast_downward_docker.sh" in timeout["env"]["ACESSILIA_FAST_DOWNWARD"]

    reject = steps["Reject skipped or missing backend tests"]["run"]
    assert report in reject
    assert "raise SystemExit" in reject
    assert "if passed != EXPECTED" in reject
    collected = {
        line.split("::", 1)[1]
        for line in subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--collect-only", "-m", "fast_downward",
             "tests/test_fast_downward_domain.py"],
            cwd=ROOT / "libs/core", capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        if "::" in line
    }
    # The job expects exactly the cases the test file has: adding a case
    # means listing it in the job too.
    assert collected and all(f'"{name}"' in reject for name in collected)
    assert reject.count('"test_fast_downward_') == len(collected)
    assert steps["Upload the backend test report"]["with"]["name"] == "test-report-planning-backends"


def test_the_profile_comparison_runs_with_the_pinned_planner_and_is_verified() -> None:
    """#934 PR 4a: both profiles compared on the differential cases; a missing or skipped one fails the job."""
    job = _workflow()["jobs"]["planning-backends"]
    steps = {step.get("name"): step for step in job["steps"]}
    report = "var/test-results/profile-comparison.xml"

    compare = steps["Compare the 2.4 and causal profiles on the differential cases"]
    assert "fast_downward_docker.sh" in compare["env"]["ACESSILIA_FAST_DOWNWARD"]
    assert "uv sync --locked --extra dev" in compare["run"]
    assert "-m fast_downward" in compare["run"] and "tests/test_profile_comparison.py" in compare["run"]
    assert report in compare["run"]

    reject = steps["Reject skipped or missing backend tests"]["run"]
    assert report in reject
    collected = {
        line.split("::", 1)[1]
        for line in subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--collect-only", "-m", "fast_downward",
             "tests/test_profile_comparison.py"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        if "::" in line
    }
    # The job derives the expected names from the same cases and scenarios.
    expected = {
        f"test_the_profiles_are_compared_with_fast_downward[{case}-{scenario}]"
        for case in ("formulas", "inline-math", "degraded") for scenario in ("catalogue", "unavailable", "failing")
    }
    assert collected == expected
    assert '("formulas", "inline-math", "degraded")' in reject
    assert '("catalogue", "unavailable", "failing")' in reject
    assert "profile-comparison" in steps["Upload the backend test report"]["with"]["path"]
    # The nine JSON reports are checked, not only the JUnit names.
    assert 'Path("var/test-results/profile-comparison") / f"{case}-{scenario}.json"' in reject
    assert '"profile-comparison@1", case, scenario' in reject and 'report["experiment"]["valid"]' in reject


def test_component_jobs_keep_the_bounded_app_parallelism() -> None:
    job = _workflow()["jobs"]["component-tests"]
    steps = {step.get("name"): step for step in job["steps"]}
    run = steps["Run ${{ matrix.component }} test suite"]["run"]

    # The Fast Downward comparisons run in the planning job; here they are
    # deselected, never collected and skipped (#934 PR 4a).
    # The pinned external adapter runs in its own job.
    expected_app_args = (
        'app) args=(-m "not e2e and not integration and not fast_downward '
        'and not external_adapter" -n 4 --dist worksteal)'
    )
    assert expected_app_args in run
    assert "coverage=(backend frontend)" in run
    assert '--junitxml="$GITHUB_WORKSPACE/var/test-results/$COMPONENT.xml"' in run
    assert "Collect complete test suite" not in steps


def test_ci_publishes_the_test_timing_baseline_without_changing_the_gate() -> None:
    """#644 instruments the same JUnit reports; the summary never masks a failure."""
    job = _workflow()["jobs"]["tests"]
    steps = {step.get("name"): step for step in job["steps"]}

    timing = steps["Summarize test timings"]
    assert timing["continue-on-error"] is True
    assert "scripts/tests/collect_timings.py" in timing["run"]
    for label in ("app", "docstruct", "sdk", "core"):
        assert f"--report {label}=var/test-results/" in timing["run"]
    assert "--coverage-dir var/coverage" in timing["run"]
    assert "--output var/timings/baseline.json" in timing["run"]

    upload = steps["Upload timing baseline"]
    assert upload["with"]["path"] == "var/timings/baseline.json"


def test_component_jobs_pin_the_matrix_thresholds_and_artifacts() -> None:
    jobs = _workflow()["jobs"]
    component = jobs["component-tests"]
    include = component["strategy"]["matrix"]["include"]
    assert {(item["component"], item["directory"]) for item in include} == {
        ("app", "."),
        ("docstruct", "libs/docstruct"),
        ("sdk", "libs/sdk"),
        ("core", "libs/core"),
    }
    steps = {step.get("name"): step for step in component["steps"]}
    assert '--components "$COMPONENT"' in steps[
        "Check ${{ matrix.component }} coverage threshold"
    ]["run"]
    assert steps["Upload component test report"]["with"]["name"] == (
        "test-report-${{ matrix.component }}"
    )
    assert steps["Upload component coverage report"]["with"]["name"] == (
        "coverage-${{ matrix.component }}"
    )
    assert steps["Upload component test report"]["if"] == "always()"
    assert steps["Upload component coverage report"]["if"] == "always()"

    aggregate = {step.get("name"): step for step in jobs["tests"]["steps"]}
    assert "--components" not in aggregate[
        "Check per-component coverage thresholds"
    ]["run"]
    assert aggregate["Download component coverage reports"]["with"]["pattern"] == (
        "coverage-*"
    )
    assert aggregate["Download component test reports"]["with"]["pattern"] == (
        "test-report-*"
    )
    assert aggregate["Download component coverage reports"]["with"][
        "merge-multiple"
    ] is True


def test_the_aggregator_publishes_evidence_even_when_a_provider_fails() -> None:
    steps = _workflow()["jobs"]["tests"]["steps"]
    names = [step.get("name") for step in steps]
    assert names[-1] == "Verify provider jobs"
    by_name = {step.get("name"): step for step in steps}
    for name in (
        "Download component coverage reports",
        "Download component test reports",
        "Check per-component coverage thresholds",
        "Summarize test timings",
        "Summarize per-component coverage",
        "Upload combined reports",
        "Upload combined coverage reports",
        "Upload timing baseline",
        "Verify provider jobs",
    ):
        assert by_name[name]["if"] == "always()", name
def test_the_impact_selection_runs_in_shadow_mode_without_touching_the_gate() -> None:
    jobs = _workflow()["jobs"]
    job = jobs["detect-changes"]
    steps = {step.get("name"): step for step in job["steps"]}

    assert job["if"] == "github.event_name == 'pull_request'"
    assert steps["Check out repository"]["with"]["fetch-depth"] == 0
    assert steps["Fetch the base branch"]["continue-on-error"] is True
    assert steps["Select impacted suites in shadow mode"]["continue-on-error"] is True
    assert "scripts/tests/select_suites.py" in steps[
        "Select impacted suites in shadow mode"
    ]["run"]
    assert "--summary" in steps["Select impacted suites in shadow mode"]["run"]
    assert steps["Upload the shadow selection"]["with"]["name"] == (
        "test-selection-shadow"
    )
    assert "detect-changes" not in jobs["tests"].get("needs", [])
    assert "detect-changes" not in jobs["delivery"]["needs"]





def test_the_integration_filter_matches_the_shadow_selector() -> None:
    from scripts.tests import select_suites

    workflow = _workflow()
    changes = {step.get("name"): step for step in workflow["jobs"]["changes"]["steps"]}
    filters = changes["Filter integration paths"]["with"]["filters"]
    parsed = yaml.safe_load(filters)
    assert set(parsed) == {"integration"}
    assert set(parsed["integration"]) == set(select_suites.INTEGRATION_GLOBS)


def test_app_integration_runs_only_for_relevant_pull_requests() -> None:
    jobs = _workflow()["jobs"]
    changes = jobs["changes"]
    app = jobs["app-integration"]

    assert changes["if"] == "github.event_name == 'pull_request'"
    assert app["needs"] == "changes"
    assert app["if"] == (
        "!cancelled() && (github.event_name != 'pull_request' || "
        "needs.changes.outputs.integration == 'true')"
    )
    filter_step = changes["steps"][1]
    assert filter_step["uses"].startswith("dorny/paths-filter@")
    for path in (
        "backend/**",
        "frontend/**",
        "libs/core/**",
        "libs/sdk/**",
        "libs/docstruct/**",
        "tests/test_provider_choice_methods.py",
        "tests/conftest.py",
        "tests/toolbox_render_fake.py",
    ):
        assert path in filter_step["with"]["filters"]
    steps = {step.get("name"): step for step in app["steps"]}
    assert steps["Upload integration report"]["with"]["name"] == (
        "test-report-app-integration"
    )
    assert "-m integration" in steps["Run application integration tests"]["run"]
    assert "skipped" in steps["Reject unexpected skipped tests"]["run"]
    assert changes["permissions"]["pull-requests"] == "read"


def test_the_integration_marker_is_registered() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"integration: expensive in-process handler/pipeline test' in pyproject


def test_delivery_waits_for_tests_and_isolation_jobs() -> None:
    """Images are published only after the core, SDK-alone and docstruct-alone jobs."""
    jobs = _workflow()["jobs"]
    delivery = jobs["delivery"]

    # The security call is part of the gate: a delivery without the scan would
    # publish an image the security job has not seen.
    assert set(delivery["needs"]) == {
        "tests", "sdk-isolated", "core-isolated", "docstruct-isolated", "security",
    }
    # `changes` and `detect-changes` are PR-only. A `needs` edge to either
    # would autoskip delivery on pushes, the exact #644 regression.
    assert "changes" not in delivery["needs"]
    assert "detect-changes" not in delivery["needs"]
    condition = " ".join(delivery["if"].split())
    assert condition == (
        "!cancelled() && github.event_name == 'push' && ( "
        "github.ref_name == 'main' || "
        "github.ref_name == 'develop' || "
        "startsWith(github.ref_name, 'release/') ) && "
        "needs.tests.result == 'success' && "
        "needs.sdk-isolated.result == 'success' && "
        "needs.core-isolated.result == 'success' && "
        "needs.docstruct-isolated.result == 'success' && "
        "needs.security.result == 'success'"
    )
    # `changes` is the PR-only ancestor skipped on pushes; app-integration and
    # tests override it, but GitHub still propagates the skip to delivery
    # unless the caller removes the default success check. The relationship is
    # pinned by test_app_integration_runs_only_for_relevant_pull_requests and
    # test_the_tests_check_aggregates_all_component_jobs.


def test_docstruct_runs_alone_from_its_wheel() -> None:
    """docstruct installs from its wheel and its own lock, on the standard library alone."""
    job = _workflow()["jobs"]["docstruct-isolated"]
    steps = {step.get("name"): step for step in job["steps"]}

    assert _rendered_job_names(job) == {"docstruct alone (Python 3.12)"}
    install = steps["Install docstruct alone from its lock"]["run"]
    assert "uv lock --check --project libs/docstruct" in install
    assert (
        "uv sync --locked --extra dev --project libs/docstruct --no-editable" in install
    )
    assert "libs/sdk" not in install and '".[dev]"' not in install
    check = steps["Check that no other project package or accelerator is importable"]
    assert check["working-directory"] == "libs/docstruct"
    assert "uv run --locked --extra dev --no-editable" in check["run"]
    assert '--project "$GITHUB_WORKSPACE/libs/docstruct"' in check["run"]
    for name in ("backend", "acessilia_core", "acessilia_sdk", "acessilia_toolbox", "rapidfuzz"):
        assert f'"{name}"' in check["run"]
    assert "site-packages" in check["run"]
    suite = steps["Run the docstruct test suite"]
    assert suite["working-directory"] == "libs/docstruct"
    assert "--junitxml=docstruct-isolated-results.xml" in suite["run"]
    assert "skipped" in steps["Reject unexpected skipped tests"]["run"]


def test_sdk_runs_alone_with_docstruct_only() -> None:
    """The SDK installs with docstruct, its one project dependency (ADR-0017), and nothing else."""
    job = _workflow()["jobs"]["sdk-isolated"]
    steps = {step.get("name"): step for step in job["steps"]}

    install = steps["Install the SDK alone from its lock"]["run"]
    assert "uv lock --check --project libs/sdk" in install
    assert "uv sync --locked --extra dev --project libs/sdk --no-editable" in install
    assert '".[dev]"' not in install
    check = steps["Check that the core is not importable"]["run"]
    assert '"$GITHUB_WORKSPACE/libs/sdk"' in check
    for name in ("backend", "acessilia_core", "acessilia_toolbox", "agno", "fastapi"):
        assert f'"{name}"' in check
    assert '"docstruct"' not in check
    assert "skipped" in steps["Reject unexpected skipped tests"]["run"]


def test_core_runs_alone_from_its_wheel() -> None:
    """The core installs from its own lock, without the service, and its full
    suite plus the smoke test run from the wheel (ADR-0016, step 6)."""
    job = _workflow()["jobs"]["core-isolated"]
    steps = {step.get("name"): step for step in job["steps"]}

    install = steps["Install the core alone from its lock"]["run"]
    assert "uv lock --check --project libs/core" in install
    assert "uv sync --locked --extra dev --project libs/core --no-editable" in install
    check = steps["Check that the service is not importable"]
    for name in ("backend", "frontend", "fastapi", "acessilia_toolbox"):
        assert f'"{name}"' in check["run"]
    assert "site-packages" in check["run"]
    suite = steps["Run the core library test suite from the wheel"]
    assert suite["working-directory"] == "libs/core"
    assert "pytest -rs --junitxml=core-isolated-results.xml tests" in suite["run"]
    smoke = steps["Run the smoke test outside the checkout"]["run"]
    assert '"$RUNNER_TEMP/core-smoke"' in smoke and "cp libs/core/tests/test_smoke.py" in smoke
    assert '--project "$GITHUB_WORKSPACE/libs/core"' in smoke
    assert "skipped" in steps["Reject unexpected skipped tests"]["run"]
    example = steps["Run the table stage from a script"]["run"]
    assert "libs/core/examples/table_stage.py" in example
    # Since #1135 the stage's computations are Toolbox capabilities and no
    # Toolbox runs in this job: the script must still run and degrade each
    # table explicitly, keeping its text and inventing no structure.
    assert "tables_manifest.json" in example
    assert "normalization_failed" in example and '"table_ast" not in metadata' in example


def test_ci_installs_the_root_environment_from_the_lock() -> None:
    """The component and quality jobs use the shared root environment (#405)."""
    action = yaml.safe_load(SETUP_ACTION.read_text(encoding="utf-8"))
    assert action["runs"]["using"] == "composite"
    assert action["inputs"]["lock-hash"]["required"] is True
    steps = {step.get("name"): step for step in action["runs"]["steps"]}
    assert "Set up Python ${{ inputs.python-version }}" in steps
    uv = steps["Set up uv"]
    assert uv["uses"].startswith("astral-sh/setup-uv@")
    assert uv["with"]["version"] == "0.11.17"
    assert uv["with"]["enable-cache"] is True
    assert "Restore uv cache" not in steps
    install = steps["Check the lock and install from it"]["run"]
    assert "lock-hash is empty" in install
    assert "uv lock --check" in install
    assert "uv sync --locked --extra dev" in install

    jobs = _workflow()["jobs"]
    for job_id in ("quality", "component-tests", "app-integration"):
        steps = {step.get("name"): step for step in jobs[job_id]["steps"]}
        setup = steps["Set up root environment"]
        assert setup["uses"] == "./.github/actions/setup-root"
        assert setup["with"]["python-version"] == "3.12"
        assert setup["with"]["lock-hash"] == "${{ hashFiles('uv.lock') }}"
        assert not any("pip install" in (step.get("run") or "") for step in jobs[job_id]["steps"])

    component = jobs["component-tests"]
    steps = {step.get("name"): step for step in component["steps"]}
    run = steps["Run ${{ matrix.component }} test suite"]["run"]
    assert "uv run --locked --extra dev" in run
    assert '--project "$GITHUB_WORKSPACE"' in run

    aggregate = {step.get("name"): step for step in jobs["tests"]["steps"]}
    assert "Set up uv" not in aggregate
    assert "Set up root environment" not in aggregate


def test_the_release_image_is_scanned_before_publishing() -> None:
    workflow = yaml.safe_load(RELEASE.read_text(encoding="utf-8"))
    assert workflow["permissions"]["security-events"] == "write"
    steps = {step.get("name"): step for step in workflow["jobs"]["publish"]["steps"]}
    build = steps["Build production image for verification"]
    assert build["with"]["no-cache"] is True
    assert build["with"]["labels"] == "${{ steps.meta.outputs.labels }}"
    table = steps["List the release image findings for the log"]
    assert table["with"]["trivyignores"] == ".trivyignore"
    assert table["with"]["severity"] == "HIGH,CRITICAL"
    scan = steps["Scan the release image for high and critical vulnerabilities"]
    assert scan["with"]["image-ref"] == "acessilia:release"
    assert scan["with"]["exit-code"] == "1"
    assert scan["with"]["severity"] == "HIGH,CRITICAL"
    assert scan["with"]["ignore-unfixed"] is True
    assert scan["with"]["format"] == "sarif"
    assert scan["with"]["limit-severities-for-sarif"] is True
    assert scan["with"]["trivyignores"] == ".trivyignore"
    upload = steps["Upload the release image scan report"]
    assert upload["with"]["category"] == "release"
    assert upload["if"] == "!cancelled()"
    publish = steps["Publish verified release image"]
    assert "uses" not in publish
    assert "docker push" in publish["run"]
    assert publish["env"]["TAGS"] == "${{ steps.meta.outputs.tags }}"
    names = [step.get("name") for step in workflow["jobs"]["publish"]["steps"]]
    assert names.index(scan["name"]) < names.index("Publish verified release image")


def test_production_container_installs_dev_deps_into_the_uv_venv() -> None:
    """The runtime venv has no pip; install test deps with the base pip."""
    workflow = yaml.safe_load(PRODUCTION.read_text(encoding="utf-8"))
    step = next(
        step
        for step in workflow["jobs"]["container-tests"]["steps"]
        if step.get("name", "").startswith("Run the main, core library")
    )
    run = step["run"]

    assert "BASE_PYTHON=/usr/local/bin/python3" in run
    assert '"$BASE_PYTHON" -m pip --python /app/.venv/bin/python install' in run
    assert "python -m pytest libs/core/tests" in run
    assert "core-library-results.xml" in run


def test_ruleset_templates_require_the_full_gate() -> None:
    jobs = _workflow()["jobs"]
    rendered = _rendered_job_names(jobs["tests"]) | _rendered_job_names(
        jobs["sdk-isolated"]
    )
    expected = {"tests (Python 3.12)", "SDK alone (Python 3.12)"}
    assert expected <= rendered
    for template in ("main.json.example", "develop.json.example"):
        ruleset = json.loads((RULESETS / template).read_text(encoding="utf-8"))
        checks = next(
            rule["parameters"]["required_status_checks"]
            for rule in ruleset["rules"]
            if rule["type"] == "required_status_checks"
        )
        assert {check["context"] for check in checks} == expected
        assert {check.get("integration_id") for check in checks} == {15368}


def test_scheduled_workflow_installs_from_the_lock() -> None:
    """The weekly monitor uses the same shared root environment as the gate (#405)."""
    workflow = yaml.safe_load(SCHEDULED.read_text(encoding="utf-8"))
    for name in ("monitor", "e2e"):
        steps = {step.get("name"): step for step in workflow["jobs"][name]["steps"]}
        setup = steps["Set up root environment"]
        assert setup["uses"] == "./.github/actions/setup-root"
        assert setup["with"]["python-version"] == "3.12"
        assert setup["with"]["lock-hash"] == "${{ hashFiles('uv.lock') }}"
        runs = [step.get("run", "") for step in workflow["jobs"][name]["steps"]]
        assert not any("pip install" in run for run in runs)
        assert all("uv run --locked" in run for run in runs if "pytest" in run)


def test_scheduled_workflow_runs_serial_and_parallel() -> None:
    workflow = yaml.safe_load(SCHEDULED.read_text(encoding="utf-8"))
    runs = [
        step.get("run", "")
        for step in workflow["jobs"]["monitor"]["steps"]
        if step.get("run")
    ]
    assert any(
        "--junitxml=serial-results.xml" in run and "-n 4" not in run for run in runs
    )
    assert any(
        "-n 4 --dist worksteal" in run and "--junitxml=parallel-results.xml" in run
        for run in runs
    )
    assert any("scripts/test_report.py" in run for run in runs)
    assert "schedule:" in SCHEDULED.read_text(encoding="utf-8")


def test_scheduled_workflow_covers_both_branches_and_library_results() -> None:
    workflow = yaml.safe_load(SCHEDULED.read_text(encoding="utf-8"))
    monitor = workflow["jobs"]["monitor"]

    assert monitor["strategy"]["fail-fast"] is False
    assert monitor["strategy"]["matrix"]["ref"] == ["main", "develop"]
    steps = monitor["steps"]
    checkout = next(
        step for step in steps if step.get("name", "").startswith("Check out")
    )
    assert checkout["with"]["ref"] == "${{ matrix.ref }}"
    assert any(step.get("name") == "Check library reports" for step in steps)
    for name in (
        "Run docstruct library test suite",
        "Run SDK library test suite",
        "Run core library test suite",
    ):
        step = next(step for step in steps if step.get("name") == name)
        assert step.get("continue-on-error") is True


def test_scheduled_workflow_notifies_scheduled_failures() -> None:
    workflow = yaml.safe_load(SCHEDULED.read_text(encoding="utf-8"))
    notify = workflow["jobs"]["notify"]

    assert "always()" in notify["if"]
    assert "failure()" in notify["if"]
    assert "github.event_name == 'schedule'" in notify["if"]
    assert set(notify["needs"]) >= {"monitor", "e2e"}
    assert notify["permissions"]["issues"] == "write"
    run = next(step["run"] for step in notify["steps"] if step.get("run"))
    assert "gh issue create" in run
    assert "gh issue comment" in run


def test_scheduled_workflow_runs_e2e_only_when_configured() -> None:
    workflow = yaml.safe_load(SCHEDULED.read_text(encoding="utf-8"))
    e2e = workflow["jobs"]["e2e"]

    assert "vars.TOOLBOX_BASE_URL" in e2e["if"]
    assert "vars.CORE_BASE_URL" in e2e["if"]
    step = next(
        step for step in e2e["steps"] if step.get("name") == "Run end-to-end tests"
    )
    assert step["env"]["TOOLBOX_BASE_URL"] == "${{ vars.TOOLBOX_BASE_URL }}"
    assert step["env"]["TOOLBOX_API_KEY"] == "${{ secrets.TOOLBOX_API_KEY }}"
    assert step["env"]["CORE_BASE_URL"] == "${{ vars.CORE_BASE_URL }}"
    assert "--timeout=900" in step["run"]


def test_ruleset_templates_keep_live_review_settings() -> None:
    ruleset = json.loads((RULESETS / "main.json.example").read_text(encoding="utf-8"))
    pull_request = next(
        rule for rule in ruleset["rules"] if rule["type"] == "pull_request"
    )

    assert pull_request["parameters"] == {
        "required_approving_review_count": 1,
        "dismiss_stale_reviews_on_push": True,
        "required_reviewers": [],
        "require_code_owner_review": False,
        "dismissal_restriction": {"enabled": False, "allowed_actors": []},
        "require_last_push_approval": True,
        "required_review_thread_resolution": True,
        "require_extra_approval_for_unattributed_changes": True,
        "allowed_merge_methods": ["merge", "squash", "rebase"],
    }


def test_ruleset_bypass_filter_is_idempotent_and_keeps_template_mode() -> None:
    for template in ("main.json.example", "develop.json.example"):
        transformed = _apply_bypass(
            json.loads((RULESETS / template).read_text(encoding="utf-8"))
        )
        admins = [
            actor
            for actor in transformed["bypass_actors"]
            if actor["actor_id"] == 5 and actor["actor_type"] == "RepositoryRole"
        ]
        assert len(admins) == 1
        assert admins[0]["bypass_mode"] == "always"

    added = _apply_bypass({"bypass_actors": []})
    assert added["bypass_actors"] == [
        {
            "actor_id": 5,
            "actor_type": "RepositoryRole",
            "bypass_mode": "always",
        }
    ]

    preferred = [
        {
            "actor_id": 5,
            "actor_type": "RepositoryRole",
            "bypass_mode": "pull_request",
        }
    ]
    assert _apply_bypass({"bypass_actors": preferred})["bypass_actors"] == preferred


def test_develop_template_keeps_parallel_pull_requests_mergeable() -> None:
    ruleset = json.loads(
        (RULESETS / "develop.json.example").read_text(encoding="utf-8")
    )
    status_checks = next(
        rule["parameters"]
        for rule in ruleset["rules"]
        if rule["type"] == "required_status_checks"
    )
    assert status_checks["strict_required_status_checks_policy"] is False
    assert not any(rule["type"] == "pull_request" for rule in ruleset["rules"])


def test_docstruct_pin_is_reported_in_pull_requests_and_enforced_on_schedule() -> None:
    """Only the Toolbox can move its docstruct pin (#470, P8): warn, then enforce weekly."""
    steps = _workflow()["jobs"]["quality"]["steps"]
    report = next(step for step in steps if step.get("name") == "Report the Toolbox's docstruct pin")
    assert "scripts/check_docstruct_pin.py" in report["run"]
    assert "--report-only" in report["run"]
    assert report["env"]["TARGET_BRANCH"] == "${{ github.base_ref || github.ref_name }}"

    workflow = yaml.safe_load(SCHEDULED.read_text(encoding="utf-8"))
    monitor = workflow["jobs"]["monitor"]["steps"]
    strict = next(step for step in monitor if step.get("name") == "Check the Toolbox's docstruct pin")
    assert "scripts/check_docstruct_pin.py" in strict["run"]
    assert "--report-only" not in strict["run"]
    assert strict["if"] == "always()"
    assert strict["env"]["TARGET_BRANCH"] == "${{ matrix.ref }}"


def test_the_security_audit_pins_uv_and_checks_the_lock() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8")
    )
    steps = {
        step.get("name"): step
        for step in workflow["jobs"]["dependency-audit"]["steps"]
    }
    uv = steps["Set up uv"]
    assert uv["uses"].startswith("astral-sh/setup-uv@")
    assert uv["with"]["version"] == "0.11.17"
    assert "uv lock --check" in steps["Check the lock is current"]["run"]
    assert "uv export --locked" in steps["Export locked dependencies"]["run"]


@pytest.mark.parametrize(
    ("today", "ignored"),
    [("2026-12-23", True), ("2027-01-22", True), ("2027-01-23", False), ("2028-01-01", False)],
)
def test_the_audit_exception_covers_one_advisory_until_its_date(tmp_path, today, ignored) -> None:
    """After the date the audit runs without the exception, so it fails again."""
    workflow = yaml.safe_load(SECURITY.read_text(encoding="utf-8"))
    (audit,) = [
        step for step in workflow["jobs"]["dependency-audit"]["steps"]
        if step.get("name") == "Audit known vulnerabilities"
    ]
    for name, body in {"date": f"echo {today}", "uvx": 'echo "uvx $*"; exit 7'}.items():
        command = tmp_path / name
        command.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        command.chmod(0o755)
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", audit["run"]],
        env={**audit["env"], "PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True, text=True, check=False,
    )
    expected = "uvx pip-audit --requirement requirements-audit.txt"
    if ignored:
        expected += " --ignore-vuln CVE-2026-137940"
    assert result.stdout.splitlines()[-1] == expected, result.stderr
    assert result.returncode == 7  # the audit's own verdict still decides


def test_the_container_scan_runs_for_release_pulls_and_pushes() -> None:
    """The scan is scoped to release pulls; pushes and schedules still scan.

    Removing the image-path detector also removes the reusable-workflow skip
    trap that autoskipped `publish verified images` on develop (2026-11-23).
    The scan still skips on ordinary PRs, which is safe while no PR job needs
    the `security` call; the workflow comment keeps that caveat visible.
    """
    workflow = yaml.safe_load(SECURITY.read_text(encoding="utf-8"))
    scan = workflow["jobs"]["container-scan"]
    caller = _workflow()["jobs"]["security"]

    assert "image-changes" not in workflow["jobs"]
    assert "needs" not in scan
    assert workflow["permissions"].get("pull-requests") is None
    assert caller["permissions"].get("pull-requests") is None
    condition = " ".join(scan["if"].split())
    assert condition == (
        "!cancelled() && ( "
        "github.event_name != 'pull_request' || "
        "startsWith(github.base_ref, 'release/') || "
        "startsWith(github.head_ref, 'release/') )"
    )
    audit = workflow["jobs"]["dependency-audit"]
    assert "if" not in audit


def test_codeql_actions_are_pinned_to_commit_shas() -> None:
    pattern = re.compile(
        r"github/codeql-action/(?P<action>[a-z-]+)@(?P<ref>\S+)"
        r"(?:\s*#\s*(?P<version>\S+))?"
    )
    actions: set[str] = set()
    files = sorted(
        path
        for path in (ROOT / ".github").rglob("*")
        if path.is_file() and path.suffix in {".yml", ".yaml"}
    )
    for workflow in files:
        text = workflow.read_text(encoding="utf-8")
        for match in pattern.finditer(text):
            ref = match.group("ref")
            assert re.fullmatch(r"[0-9a-f]{40}", ref), (
                f"{workflow.name}: {match.group(0)} does not pin a full SHA"
            )
            assert ref == CODEQL_ACTION_SHA, (
                f"{workflow.name}: {match.group(0)} does not use the shared pin"
            )
            assert match.group("version") == CODEQL_ACTION_VERSION, (
                f"{workflow.name}: {match.group(0)} has a stale version comment"
            )
            actions.add(match.group("action"))

    assert actions >= {"init", "autobuild", "analyze", "upload-sarif"}


def test_the_image_scan_reads_the_recorded_exception() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8")
    )
    scans = [
        step
        for step in workflow["jobs"]["container-scan"]["steps"]
        if step.get("uses", "").startswith("aquasecurity/trivy-action@")
    ]
    assert len(scans) == 2
    assert all(step["with"]["trivyignores"] == ".trivyignore" for step in scans)
