"""scripts/ops.sh against a local git origin and stubbed system commands."""

import datetime
import fcntl
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]

# Stands in for scripts/staging-update.sh: records how ops.sh invoked it. Reading
# the container's state is the real script's.
_ENGINE = f"""#!/usr/bin/env bash
[ "${{1:-}}" != container-state ] || exec "{ROOT_DIR}/scripts/staging-update.sh" "$@"
"""
_ENGINE += """
printf 'STAGING_DIR=%s DEPLOY_DIR=%s\\n' "$STAGING_DIR" "${DEPLOY_DIR:-}" >> "$STAGING_DIR/engine-calls.txt"
"""

_LOGGING_STUB = """#!/usr/bin/env bash
printf '%s %s\\n' "$(basename "$0")" "$*" >> "$OPS_LOG"
"""

_STUBS = {
    # Remembers `docker rm -f`, so a later inspect no longer finds the container.
    "docker": _LOGGING_STUB
    + """case "$*" in
  inspect*Config.Image*)
    [ -n "${DOCKER_PROJECT:-}" ] || exit 1
    printf '%s\\n' "${DOCKER_IMAGE:-}" ;;
  inspect*project.working_dir*)
    [ -n "${DOCKER_PROJECT:-}" ] && [ ! -e "$OPS_LOG.rm" ] || exit 1
    printf '%s\\n' "${DOCKER_DIR:-/old/install}" ;;
  inspect*)
    [ -n "${DOCKER_PROJECT:-}" ] && [ ! -e "$OPS_LOG.rm" ] || exit 1
    printf '%s\\n' "$DOCKER_PROJECT" ;;
  "rm -f"*) touch "$OPS_LOG.rm" ;;
  "ps -a --filter name="*)
    [ -z "${DOCKER_PS_FAIL:-}" ] || exit 1
    [ -z "${DOCKER_PROJECT:-}" ] || echo "acessilia-staging|${DOCKER_STATE:-running}|$DOCKER_PROJECT|acessilia"
    printf '%b' "${DOCKER_CONTAINERS:-}" ;;
  "image inspect"*) [ -z "${DOCKER_NO_IMAGE:-}" ] || exit 1 ;;
  info) [ -z "${DOCKER_DOWN:-}" ] || exit 1 ;;
  "ps -a"*) printf '%b' "${DOCKER_PS:-}" ;;
  *"config --services"*) printf '%s\\n' "${COMPOSE_SERVICES:-}" ;;
  *) [ "$1" = compose ] && printf 'TRACK_TAG=%s\\n' "${TRACK_TAG:-}" >> "$OPS_LOG" ;;
esac
exit 0
""",
    # `--user <command> <unit> [-p <property> --value]`; SC_* variables set
    # what the timer reports, the legacy staging-update.timer is gone unless
    # SC_LEGACY_ACTIVE says otherwise.
    "systemctl": _LOGGING_STUB
    + """case "$2" in
  show-environment)
    [ -z "${SYSTEMD_DOWN:-}" ] || exit 1
    [ -z "${REQUIRE_XDG:-}" ] || [ -n "${XDG_RUNTIME_DIR:-}" ] || exit 1 ;;
  disable) [ -z "${LEGACY_FAIL:-}" ] || exit 1 ;;
  is-enabled)
    v="${SC_ENABLED:-enabled}"
    [ "$3" = staging-update.timer ] && v=not-found
    echo "$v"; [ "$v" = enabled ] || exit 1 ;;
  is-active)
    v="${SC_ACTIVE:-active}"
    [ "$3" = staging-update.timer ] && v="${SC_LEGACY_ACTIVE:-inactive}"
    echo "$v"; [ "$v" = active ] || exit 1 ;;
  show)
    case "${5:-}" in
      Result) echo "${SC_RESULT:-success}" ;;
      ExecMainStatus) echo "${SC_STATUS:-0}" ;;
      ExecMainExitTimestamp) echo "${SC_EXIT_TS-Tue 2026-10-20 20:38:55 -03}" ;;
      NextElapseUSecRealtime) echo "Tue 2026-10-20 20:43:55 -03" ;;
      NeedDaemonReload) echo "${SC_RELOAD:-no}" ;;
    esac ;;
esac
exit 0
""",
    "journalctl": _LOGGING_STUB + "exit 0\n",
    "loginctl": '#!/usr/bin/env bash\necho "Linger=${LINGER:-yes}"\n',
    # GitHub REST API fixtures for bhs status; anything else is unreachable.
    "curl": _LOGGING_STUB
    + """url="${*: -1}"
case "$url" in
  *api.github.com*workflows/ci.yml/runs*) printf '%s' "${GH_CI_RUNS:?}" ;;
  *api.github.com*actions/runs*) cat "$GH_FIXTURES/runs.json" ;;
  *api.github.com*base=main*) cat "$GH_FIXTURES/main.json" ;;
  *api.github.com*base=develop*) cat "$GH_FIXTURES/develop.json" ;;
  *api.github.com*pulls*) cat "$GH_FIXTURES/open.json" ;;
  *health*) [ -n "${HEALTH_UP:-}" ] || exit 7; echo '{"status": "healthy"}' ;;
  *ready*) [ -n "${READY_UP:-}" ] || exit 7; echo '{"status": "ready"}' ;;
  *) exit 7 ;;
esac
""",
    # ops.sh never escalates, and bhs status does not need the GitHub CLI.
    "sudo": _LOGGING_STUB + "exit 99\n",
    "gh": _LOGGING_STUB + "exit 99\n",
}


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _real_git() -> str:
    git = shutil.which("git")
    assert git is not None
    return git


def _make_toolbox_repo(server, path: Path, real_git: str) -> Path:
    """A local Toolbox bare repo carrying the release branch BHS looks up."""
    subprocess.run(
        [real_git, "clone", "--quiet", "--bare", str(server["origin"]), str(path)],
        check=True,
        env=server["env"],
    )
    subprocess.run(
        [real_git, "--git-dir", str(path), "branch", "release/0.3.0", "develop"],
        check=True,
        env=server["env"],
    )
    return path


@pytest.fixture
def server(tmp_path):
    """A clone of a repository whose develop and release/0.2.0 carry ops.sh."""
    home = tmp_path / "home"
    bin_dir = tmp_path / "bin"
    home.mkdir()
    bin_dir.mkdir()
    for name, content in _STUBS.items():
        (bin_dir / name).write_text(content)
        (bin_dir / name).chmod(0o755)

    env = os.environ.copy()
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("TRACK_BRANCH", None)
    env.pop("XDG_RUNTIME_DIR", None)
    env.pop("GITHUB_TOKEN", None)
    env.update(
        {
            "HOME": str(home),
            "PATH": f"{bin_dir}:{env['PATH']}",
            "OPS_LOG": str(tmp_path / "ops.log"),
            "OPS_RUN_USER_DIR": str(tmp_path / "run"),
            # The stubbed services never come up unless a test says so.
            "OPS_STARTUP_TIMEOUT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        }
    )

    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, env=env)
    subprocess.run(["git", "init", "-q", "-b", "develop", str(seed)], check=True, env=env)
    (seed / "scripts").mkdir()
    shutil.copy(ROOT_DIR / "scripts" / "ops.sh", seed / "scripts" / "ops.sh")
    (seed / "scripts" / "staging-update.sh").write_text(_ENGINE)
    (seed / "scripts" / "staging-update.sh").chmod(0o755)
    (seed / ".gitignore").write_text(".env\nvar/\nengine-calls.txt\n")
    (seed / "docker-compose.staging.yml").write_text("services: {}\n")
    for args in (
        ["add", "-A"],
        ["commit", "-q", "-m", "seed"],
        ["remote", "add", "origin", str(origin)],
        ["push", "-q", "origin", "develop", "develop:release/0.2.0"],
    ):
        subprocess.run(["git", *args], cwd=seed, check=True, env=env)

    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "-b", "develop", str(origin), str(clone)], check=True, env=env)
    (clone / ".env").write_text("GHCR_TOKEN=secret\nCOMPOSE_PROJECT_NAME=test-staging\n")

    def run(*args: str, check: bool = True, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(clone / "scripts" / "ops.sh"), *args],
            env={**env, **extra},
            stdin=subprocess.DEVNULL,
            check=check,
            capture_output=True,
            text=True,
        )

    return {
        "bin": bin_dir,
        "clone": clone,
        "origin": origin,
        "seed": seed,
        "home": home,
        "env": env,
        "run": run,
        "log": tmp_path / "ops.log",
    }


def _env_lines(clone: Path) -> list[str]:
    return (clone / ".env").read_text().splitlines()


def test_track_release_moves_clone_and_env_together(server):
    clone = server["clone"]

    server["run"]("track", "release/0.2.0")

    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "release/0.2.0"
    lines = _env_lines(clone)
    assert "TRACK_BRANCH=release/0.2.0" in lines
    assert "TRACK_TAG=release-0.2.0" in lines
    assert "GHCR_TOKEN=secret" in lines
    assert (clone / "engine-calls.txt").read_text().strip() == f"STAGING_DIR={clone} DEPLOY_DIR="


def test_track_develop_removes_the_override(server):
    clone = server["clone"]
    server["run"]("track", "release/0.2.0")

    server["run"]("track", "develop")

    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "develop"
    assert _env_lines(clone) == ["GHCR_TOKEN=secret", "COMPOSE_PROJECT_NAME=test-staging"]


def test_track_without_branch_pulls_the_tracked_one(server):
    clone, seed, env = server["clone"], server["seed"], server["env"]
    server["run"]("track", "release/0.2.0")
    subprocess.run(["git", "checkout", "-q", "-b", "rel", "origin/release/0.2.0"], cwd=seed, check=True, env=env)
    (seed / "NEW").write_text("x")
    subprocess.run(["git", "add", "NEW"], cwd=seed, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "fix"], cwd=seed, check=True, env=env)
    subprocess.run(["git", "push", "-q", "origin", "HEAD:release/0.2.0"], cwd=seed, check=True, env=env)

    server["run"]("track")

    assert (clone / "NEW").exists()
    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "release/0.2.0"


def test_track_refuses_local_changes_to_tracked_files(server):
    clone = server["clone"]
    (clone / "docker-compose.staging.yml").write_text("services: {edited: {}}\n")

    result = server["run"]("track", "release/0.2.0", check=False)

    assert result.returncode == 1
    assert "local changes" in result.stderr
    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "develop"


def test_track_refuses_a_branch_without_ops(server):
    seed, env = server["seed"], server["env"]
    subprocess.run(["git", "checkout", "-q", "-b", "old"], cwd=seed, check=True, env=env)
    subprocess.run(["git", "rm", "-q", "scripts/ops.sh"], cwd=seed, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "old"], cwd=seed, check=True, env=env)
    subprocess.run(["git", "push", "-q", "origin", "old"], cwd=seed, check=True, env=env)

    result = server["run"]("track", "old", check=False)

    assert result.returncode == 1
    assert "has no scripts/ops.sh" in result.stderr
    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=server["clone"]) == "develop"


def test_status_warns_when_clone_and_tracked_branch_differ(server):
    clone = server["clone"]
    server["run"]("track", "release/0.2.0")
    _git("checkout", "-q", "develop", cwd=clone)

    result = server["run"]("auto-update", "status")

    assert "Tracks:    release/0.2.0" in result.stdout
    assert "differs from the clone's branch" in result.stdout
    assert "(unreachable)" in result.stdout


def test_setup_installs_units_that_run_from_the_clone(server):
    clone, home = server["clone"], server["home"]
    server["run"]("track", "release/0.2.0")
    unit_dir = home / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "staging-update.service").write_text(
        "[Unit]\nDescription=Update acessilia staging container\n"
    )
    (unit_dir / "staging-update.timer").write_text("[Timer]\n")
    env_file = clone / ".env"
    env_file.write_text(
        "".join(f"{line}\n" for line in _env_lines(clone) if not line.startswith("COMPOSE_PROJECT_NAME="))
    )

    server["run"]("auto-update", "setup")

    service = (unit_dir / "acessilia-staging-update.service").read_text()
    assert f"ExecStart={clone}/scripts/ops.sh auto-update start" in service
    assert (unit_dir / "acessilia-staging-update.timer").exists()
    assert not (unit_dir / "staging-update.service").exists()
    assert "COMPOSE_PROJECT_NAME=acessilia-staging" in _env_lines(clone)
    log = server["log"].read_text()
    assert "systemctl --user disable --now staging-update.timer" in log
    assert "systemctl --user enable --now acessilia-staging-update.timer" in log
    assert "docker compose -f docker-compose.staging.yml up -d\nTRACK_TAG=release-0.2.0" in log


def test_setup_requires_an_env_file(server):
    (server["clone"] / ".env").unlink()

    result = server["run"]("auto-update", "setup", check=False)

    assert result.returncode == 1
    assert "cp .env.example .env" in result.stderr


def test_migrate_moves_to_its_own_project_with_env_and_data(server, tmp_path):
    clone = server["clone"]
    (clone / ".env").unlink()
    old = tmp_path / "opt-staging"
    (old / "var" / "data").mkdir(parents=True)
    (old / "var" / "data" / "jobs.db").write_text("data")
    (old / ".env").write_text("GHCR_TOKEN=old-secret\nTRACK_BRANCH=release/0.2.0\n")

    server["run"]("auto-update", "migrate", str(old), DOCKER_PROJECT="staging")

    lines = _env_lines(clone)
    assert "GHCR_TOKEN=old-secret" in lines
    # Acessilia's data is in ./var: it leaves the shared project and replaces
    # the old container instead of inheriting the project name.
    assert "COMPOSE_PROJECT_NAME=acessilia-staging" in lines
    assert "docker rm -f acessilia-staging" in server["log"].read_text()
    assert "TRACK_TAG=release-0.2.0" in lines
    assert (clone / "var" / "data" / "jobs.db").read_text() == "data"
    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "release/0.2.0"
    assert (server["home"] / ".config/systemd/user/acessilia-staging-update.service").exists()
    assert (old / ".env").exists()


def _old_install(tmp_path, track_branch="release/0.2.0"):
    old = tmp_path / "opt-staging"
    (old / "var" / "data").mkdir(parents=True)
    (old / "var" / "data" / "jobs.db").write_text("data")
    (old / ".env").write_text(f"GHCR_TOKEN=old-secret\nTRACK_BRANCH={track_branch}\n")
    return old


def _assert_nothing_changed(server):
    assert not (server["clone"] / ".env").exists()
    assert not (server["clone"] / "var").exists()
    log = server["log"].read_text() if server["log"].exists() else ""
    assert "docker stop" not in log
    assert "disable --now" not in log


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_migrate_refuses_unreadable_files_before_changing_anything(server, tmp_path):
    (server["clone"] / ".env").unlink()
    old = _old_install(tmp_path)
    secret = old / "var" / "data" / "jobs.db"
    secret.chmod(0)
    try:
        result = server["run"]("auto-update", "migrate", str(old), check=False)
    finally:
        secret.chmod(0o644)

    assert result.returncode == 1
    assert str(secret) in result.stderr
    assert "nothing was changed" in result.stderr
    _assert_nothing_changed(server)


def test_migrate_refuses_an_untrackable_branch_before_changing_anything(server, tmp_path):
    (server["clone"] / ".env").unlink()
    old = _old_install(tmp_path, track_branch="develop-without-ops")

    result = server["run"]("auto-update", "migrate", str(old), check=False)

    assert result.returncode == 1
    assert "does not exist on origin" in result.stderr
    _assert_nothing_changed(server)


def test_migrate_resumes_after_a_partial_run(server, tmp_path):
    clone = server["clone"]
    old = _old_install(tmp_path)
    # A previous run copied .env and part of var/, then stopped.
    (clone / ".env").write_text((old / ".env").read_text())
    (clone / "var").mkdir()

    server["run"]("auto-update", "migrate", str(old))

    assert (clone / "var" / "data" / "jobs.db").read_text() == "data"
    assert "TRACK_TAG=release-0.2.0" in _env_lines(clone)


def test_setup_warns_without_linger_and_never_escalates(server):
    result = server["run"]("auto-update", "setup", LINGER="no")

    assert "Linger is off" in result.stdout
    assert "loginctl enable-linger" in result.stdout
    assert "sudo" not in server["log"].read_text()


def test_setup_requires_docker_access(server):
    result = server["run"]("auto-update", "setup", check=False, DOCKER_DOWN="1")

    assert result.returncode == 1
    assert "cannot reach the Docker daemon" in result.stderr


def _legacy_description() -> str:
    script = (ROOT_DIR / "scripts" / "ops.sh").read_text()
    return script.split('LEGACY_DESCRIPTION="', 1)[1].split('"', 1)[0]


def test_track_refuses_a_container_of_another_project(server):
    clone = server["clone"]

    result = server["run"](
        "track", "release/0.2.0", check=False, DOCKER_PROJECT="staging", DOCKER_DIR="/opt/x/staging"
    )

    assert result.returncode == 1
    assert "belongs to compose project 'staging' (/opt/x/staging)" in result.stderr
    assert "auto-update migrate /opt/x/staging" in result.stderr
    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "develop"
    assert not (clone / "engine-calls.txt").exists()


def test_setup_refuses_a_container_of_another_project(server):
    result = server["run"]("auto-update", "setup", check=False, DOCKER_PROJECT="staging")

    assert result.returncode == 1
    assert "belongs to compose project 'staging'" in result.stderr
    assert "compose -f" not in server["log"].read_text()


def test_setup_refuses_without_the_user_systemd_instance(server):
    result = server["run"]("auto-update", "setup", check=False, SYSTEMD_DOWN="1")

    assert result.returncode == 1
    assert "cannot reach the systemd user instance" in result.stderr
    assert "compose -f" not in server["log"].read_text()


def test_setup_finds_the_user_systemd_instance_without_xdg(server, tmp_path):
    (tmp_path / "run" / str(os.getuid())).mkdir(parents=True)

    server["run"]("auto-update", "setup", REQUIRE_XDG="1")

    assert "enable --now" in server["log"].read_text()


def test_migrate_stops_when_the_old_timer_cannot_be_disabled(server, tmp_path):
    (server["clone"] / ".env").unlink()
    old = _old_install(tmp_path)
    unit_dir = server["home"] / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    legacy = unit_dir / "staging-update.service"
    legacy.write_text(f"[Unit]\nDescription={_legacy_description()}\n")

    result = server["run"]("auto-update", "migrate", str(old), check=False, LEGACY_FAIL="1")

    assert result.returncode == 1
    assert "could not disable staging-update.timer" in result.stderr
    assert legacy.exists()
    assert "docker stop" not in server["log"].read_text()


def test_bhs_status_uses_the_rest_api_without_gh(server, tmp_path):
    fixtures = tmp_path / "gh"
    fixtures.mkdir()
    (fixtures / "runs.json").write_text(
        '{"workflow_runs": [{"name": "CI", "status": "completed", "conclusion": "success"}]}'
    )
    (fixtures / "open.json").write_text('[{"number": 5, "title": "Fix x", "head": {"ref": "fix/x"}}]')
    (fixtures / "main.json").write_text("[]")
    (fixtures / "develop.json").write_text('[{"state": "closed", "merged_at": "2026-10-20T00:00:00Z"}]')

    result = server["run"]("bhs", "status", GH_FIXTURES=str(fixtures))

    assert "## release/0.2.0 @ " in result.stdout
    assert "    CI: completed success" in result.stdout
    assert "    #5 fix/x: Fix x" in result.stdout
    assert "Closing PRs: main NONE, develop MERGED" in result.stdout
    log = server["log"].read_text()
    assert "Authorization: token secret" in log
    assert "\ngh " not in f"\n{log}"


def _healthy_install(server, **extra):
    """A clone set up from origin, as `check` expects to find it."""
    clone, home = server["clone"], server["home"]
    server["run"]("track", "release/0.2.0")
    unit_dir = home / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    (unit_dir / f"{_unit_name()}.service").write_text(
        f"[Service]\nExecStart={clone}/scripts/ops.sh auto-update start\n"
    )
    sha = _git("rev-parse", "HEAD", cwd=clone)
    now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    status = clone / "var" / "data" / "staging-status.json"
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text(
        f'{{"latest_sha": "{sha}", "running_sha": "{sha}", "last_check": "{now}"}}'
    )
    env = {
        "DOCKER_PROJECT": "test-staging",
        "DOCKER_IMAGE": "ghcr.io/a11ydevs/acessilia:release-0.2.0",
        "HEALTH_UP": "1",
        "READY_UP": "1",
    }
    env.update(extra)
    return env


def _unit_name() -> str:
    script = (ROOT_DIR / "scripts" / "ops.sh").read_text()
    return script.split('\nUNIT="', 1)[1].split('"', 1)[0]


def test_check_passes_on_a_healthy_install(server):
    env = _healthy_install(server)

    result = server["run"]("auto-update", "check", **env)

    assert "❌" not in result.stdout
    assert "Auto-update OK" in result.stdout
    assert "next run Tue 2026-10-20 20:43:55 -03" in result.stdout
    assert "running the latest commit of release/0.2.0" in result.stdout


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"SC_RESULT": "exit-code", "SC_STATUS": "1"}, "last run failed at"),
        ({"SC_ENABLED": "disabled", "SC_ACTIVE": "inactive"}, "timer is disabled/inactive"),
        ({"SC_LEGACY_ACTIVE": "active"}, "the old staging-update.timer is still active"),
        ({"DOCKER_STATE": "exited"}, "the timer does not start a container that was stopped"),
        ({"DOCKER_STATE": "created"}, "is not running (interrupted recreation): the next timer run recovers it"),
        ({"DOCKER_PS_FAIL": "1"}, "Docker did not list the containers"),
        ({"DOCKER_PROJECT": ""}, "does not exist"),
        ({"DOCKER_IMAGE": "ghcr.io/a11ydevs/acessilia:develop"}, "expected ghcr.io/a11ydevs/acessilia:release-0.2.0"),
        ({"DOCKER_PROJECT": "staging"}, "belongs to project 'staging', .env says 'test-staging'"),
        ({"HEALTH_UP": ""}, "health endpoint does not answer"),
        ({"READY_UP": ""}, "readiness endpoint does not answer or reports unavailable"),
        ({"SYSTEMD_DOWN": "1"}, "cannot reach the systemd user instance"),
    ],
)
def test_check_reports_each_problem(server, extra, expected):
    env = _healthy_install(server, **extra)

    result = server["run"]("auto-update", "check", check=False, **env)

    assert result.returncode == 1
    assert expected in result.stdout


OLD, OTHER = "e9511265530f_acessilia-staging", "f1122334455a_acessilia-staging"


def _replacement(name: str = OLD, state: str = "running", service: str = "acessilia") -> str:
    return f"{name}|{state}|test-staging|{service}\\n"


@pytest.mark.parametrize(
    ("containers", "expected"),
    [
        (_replacement(), f"is named {OLD} (interrupted recreation): the next timer run recovers it"),
        (_replacement(state="created"), "the next timer run recovers it"),
        (_replacement(state="exited"), "gives it its name back, then ./scripts/ops.sh auto-update recreate starts it"),
        (_replacement() + _replacement(OTHER, "created"), f"({OLD} {OTHER}): the updater changes nothing"),
        (_replacement(service="worker"), "does not exist"),
    ],
    ids=["running", "unstarted", "stopped", "two", "another-service"],
)
def test_check_announces_only_the_recovery_the_updater_does(server, containers, expected):
    env = _healthy_install(server, DOCKER_PROJECT="", DOCKER_CONTAINERS=containers)

    result = server["run"]("auto-update", "check", check=False, **env)

    assert result.returncode == 1
    assert expected in result.stdout
    # Never a change outside the lock.
    assert "docker rename" not in result.stdout
    assert "docker rm" not in result.stdout


def test_recreate_applies_env_without_pulling(server):
    server["run"]("auto-update", "recreate", DOCKER_PROJECT="test-staging")

    calls = server["log"].read_text()
    assert (
        "compose -f docker-compose.staging.yml up -d --no-deps --force-recreate --pull never acessilia"
        in calls
    )
    assert " pull\n" not in calls


def test_recreate_refuses_when_the_image_is_not_local(server):
    result = server["run"](
        "auto-update", "recreate", check=False, DOCKER_PROJECT="test-staging", DOCKER_NO_IMAGE="1"
    )

    assert result.returncode == 1
    assert "ghcr.io/a11ydevs/acessilia:develop is not on this machine" in result.stderr
    assert "docker compose" not in server["log"].read_text()


@pytest.mark.parametrize("command", ["recreate", "setup"])
def test_no_command_deploys_beside_an_update(server, command):
    """The pull of ``setup`` too: it moves the tag that the updater starts."""
    lock = server["clone"] / "var" / "data" / ".update.lock"
    lock.parent.mkdir(parents=True)
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = server["run"]("auto-update", command, check=False, OPS_LOCK_TIMEOUT="1")

    assert result.returncode == 1
    assert "an update is still running" in result.stderr
    assert "compose -f" not in server["log"].read_text()


def test_setup_pulls_and_starts_once_the_update_ends(server):
    lock = server["clone"] / "var" / "data" / ".update.lock"
    lock.parent.mkdir(parents=True)
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with ThreadPoolExecutor(max_workers=1) as pool:
            setup = pool.submit(server["run"], "auto-update", "setup")
            deadline = time.monotonic() + 20
            while not (waiting := server["log"].exists()) and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(0.5)
            assert waiting
            assert "compose -f" not in server["log"].read_text()
            fcntl.flock(held, fcntl.LOCK_UN)
            setup.result(timeout=60)

    calls = [line for line in server["log"].read_text().splitlines() if "compose -f" in line]
    assert calls == [
        "docker compose -f docker-compose.staging.yml pull",
        "docker compose -f docker-compose.staging.yml up -d",
    ]


@pytest.mark.parametrize("command", ["recreate", "setup"])
def test_no_command_deploys_when_the_lock_fails(server, command):
    flock = server["bin"] / "flock"
    flock.write_text("#!/usr/bin/env bash\nexit 71\n")
    flock.chmod(0o755)

    result = server["run"]("auto-update", command, check=False)

    assert result.returncode == 1
    assert "flock exit 71" in result.stderr
    assert "compose -f" not in server["log"].read_text()


def test_check_reports_a_stale_last_check(server):
    env = _healthy_install(server)
    status = server["clone"] / "var" / "data" / "staging-status.json"
    status.write_text(status.read_text().replace('"last_check": "', '"last_check": "2020-01-01T00:00:00Z", "x": "'))

    result = server["run"]("auto-update", "check", check=False, **env)

    assert result.returncode == 1
    assert "longer than three timer intervals" in result.stdout


def test_check_reports_a_timer_running_another_clone(server):
    env = _healthy_install(server)
    unit = server["home"] / ".config" / "systemd" / "user" / f"{_unit_name()}.service"
    unit.write_text("[Service]\nExecStart=/somewhere/else/scripts/ops.sh auto-update start\n")

    result = server["run"]("auto-update", "check", check=False, **env)

    assert result.returncode == 1
    assert "runs /somewhere/else/scripts/ops.sh auto-update start, not this clone" in result.stdout


def test_check_only_warns_while_the_latest_image_builds(server):
    env = _healthy_install(server)
    status = server["clone"] / "var" / "data" / "staging-status.json"
    status.write_text(status.read_text().replace('"running_sha": "', '"running_sha": "old'))

    result = server["run"]("auto-update", "check", **env)

    assert "not deployed yet" in result.stdout
    assert "Auto-update OK (1 warning(s))" in result.stdout


def test_ops_never_calls_sudo():
    assert "sudo" not in (ROOT_DIR / "scripts" / "ops.sh").read_text()


def test_migrate_refuses_a_different_env_in_the_clone(server, tmp_path):
    old = tmp_path / "opt-staging"
    old.mkdir()
    (old / ".env").write_text("GHCR_TOKEN=old-secret\n")

    result = server["run"]("auto-update", "migrate", str(old), check=False)

    assert result.returncode == 1
    assert "differs from" in result.stderr
    assert _env_lines(server["clone"]) == ["GHCR_TOKEN=secret", "COMPOSE_PROJECT_NAME=test-staging"]


def test_bhs_start_cuts_the_release_with_the_version_bump(server, tmp_path):
    seed, env = server["seed"], server["env"]
    (seed / "pyproject.toml").write_text('[project]\nname = "acessilia"\nversion = "0.1.0"\n')
    (seed / "uv.lock").write_text('[[package]]\nname = "acessilia"\nversion = "0.1.0"\n')
    subprocess.run(["git", "add", "-A"], cwd=seed, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "project"], cwd=seed, check=True, env=env)
    subprocess.run(["git", "push", "-q", "origin", "develop"], cwd=seed, check=True, env=env)

    real_git = _real_git()
    toolbox_repo = _make_toolbox_repo(server, tmp_path / "toolbox.git", real_git)
    toolbox_lookup = tmp_path / "toolbox-lookup"
    (server["bin"] / "git").write_text(
        """#!/usr/bin/env bash
if [ "$1" = "ls-remote" ]; then
  # BHS uses: git ls-remote --exit-code --heads|--tags <remote> <ref>.
  case "$4" in
    origin) ;;
    "$OPS_TEST_TOOLBOX_REPO") printf '%s\\n' "$@" > "$OPS_TEST_TOOLBOX_LOOKUP" ;;
    *) printf 'Unexpected remote: %s\\n' "$4" >&2; exit 1 ;;
  esac
fi
exec "$OPS_TEST_REAL_GIT" "$@"
"""
    )
    (server["bin"] / "git").chmod(0o755)
    run_env = {
        "OPS_TOOLBOX_REPO": str(toolbox_repo),
        "OPS_TEST_TOOLBOX_REPO": str(toolbox_repo),
        "OPS_TEST_TOOLBOX_LOOKUP": str(toolbox_lookup),
        "OPS_TEST_REAL_GIT": real_git,
    }

    result = server["run"]("bhs", "start", "0.3.0", **run_env)

    assert toolbox_lookup.is_file(), result.stderr
    assert toolbox_lookup.read_text().splitlines() == [
        "ls-remote", "--exit-code", "--heads", str(toolbox_repo), "release/0.3.0",
    ]
    assert "The Toolbox has no release/0.3.0 yet" not in result.stdout
    origin = server["origin"]
    assert _git("log", "-1", "--format=%s", "release/0.3.0", cwd=origin) == "chore(release): bump to 0.3.0"
    assert 'version = "0.3.0"' in _git("show", "release/0.3.0:pyproject.toml", cwd=origin)
    assert 'version = "0.3.0"' in _git("show", "release/0.3.0:uv.lock", cwd=origin)
    assert "ops.sh track release/0.3.0" in result.stdout

    again = server["run"]("bhs", "start", "0.3.0", check=False, **run_env)
    assert again.returncode == 1
    assert "already exists" in again.stderr


@pytest.mark.parametrize("launcher_cache", [False, True], ids=["native-git", "launcher-cache"])
def test_bhs_start_removes_its_temp_dir_when_the_worktree_fails(server, tmp_path, launcher_cache):
    bin_dir = server["bin"]
    real_git = _real_git()
    toolbox_repo = _make_toolbox_repo(server, tmp_path / "toolbox.git", real_git)
    toolbox_lookup = tmp_path / "toolbox-lookup"
    git_temp = tmp_path / "git-temp"
    git_temp.mkdir()
    launcher = real_git
    if launcher_cache:
        # Exercise the macOS developer-tool cache behavior on Linux too.
        cached_launcher = tmp_path / "cached-git"
        cached_launcher.write_text(
            '#!/usr/bin/env bash\nprintf cache > "$TMPDIR/simulated-launcher-cache"\n'
            'exec "$OPS_TEST_REAL_GIT" "$@"\n'
        )
        cached_launcher.chmod(0o755)
        launcher = str(cached_launcher)
    attempted_worktree = tmp_path / "attempted-worktree"
    attempted_partial = tmp_path / "attempted-partial"
    (bin_dir / "git").write_text(
        """#!/usr/bin/env bash
if [ "$1" = "ls-remote" ]; then
  # BHS uses: git ls-remote --exit-code --heads|--tags <remote> <ref>.
  case "$4" in
    origin) ;;
    "$OPS_TEST_TOOLBOX_REPO") printf '%s\\n' "$@" > "$OPS_TEST_TOOLBOX_LOOKUP" ;;
    *) printf 'Unexpected remote: %s\\n' "$4" >&2; exit 1 ;;
  esac
fi
if [ "$1 $2" = "worktree add" ]; then
  # ops.sh calls: git worktree add --quiet --detach <path> origin/develop.
  worktree="${@: -2:1}"
  printf '%s\\n' "$worktree" > "$OPS_TEST_WORKTREE"
  if mkdir -p "$worktree/partial-checkout"; then
    printf '%s\\n' "$worktree/partial-checkout" > "$OPS_TEST_PARTIAL"
  fi
  exit 1
fi
# Keep Git/xcrun's own cache separate from the BHS scratch space under test.
TMPDIR="${OPS_TEST_GIT_TMPDIR:?}" exec "$OPS_TEST_GIT_LAUNCHER" "$@"
"""
    )
    (bin_dir / "git").chmod(0o755)
    temp = tmp_path / "temp"
    temp.mkdir()

    result = server["run"](
        "bhs", "start", "0.3.0", check=False, TMPDIR=str(temp),
        OPS_TOOLBOX_REPO=str(toolbox_repo),
        OPS_TEST_TOOLBOX_REPO=str(toolbox_repo), OPS_TEST_TOOLBOX_LOOKUP=str(toolbox_lookup),
        OPS_TEST_REAL_GIT=real_git, OPS_TEST_GIT_LAUNCHER=launcher,
        OPS_TEST_GIT_TMPDIR=str(git_temp), OPS_TEST_WORKTREE=str(attempted_worktree),
        OPS_TEST_PARTIAL=str(attempted_partial),
    )

    assert result.returncode != 0
    assert toolbox_lookup.is_file(), result.stderr
    assert toolbox_lookup.read_text().splitlines() == [
        "ls-remote", "--exit-code", "--heads", str(toolbox_repo), "release/0.3.0",
    ]
    assert "The Toolbox has no release/0.3.0 yet" not in result.stdout
    assert attempted_worktree.is_file(), result.stderr
    worktree = Path(attempted_worktree.read_text().strip())
    assert worktree.parent == temp
    assert worktree.name.startswith("bhs-worktree.")
    assert attempted_partial.is_file(), result.stderr
    partial = Path(attempted_partial.read_text().strip())
    assert partial == worktree / "partial-checkout"
    assert not partial.exists()
    assert not worktree.exists()
    assert list(temp.iterdir()) == []
    if launcher_cache:
        assert (git_temp / "simulated-launcher-cache").read_text() == "cache"


@pytest.mark.parametrize("remove_fails", [False, True], ids=["remove-succeeds", "remove-fails"])
def test_bhs_start_cleans_a_registered_worktree_when_the_worktree_fails(
    server, tmp_path, remove_fails
):
    real_git = _real_git()
    toolbox_repo = _make_toolbox_repo(server, tmp_path / "toolbox.git", real_git)
    git_temp = tmp_path / "git-temp"
    git_temp.mkdir()
    attempted_worktree = tmp_path / "attempted-worktree"
    attempted_metadata = tmp_path / "attempted-metadata"
    (server["bin"] / "git").write_text(
        """#!/usr/bin/env bash
if [ "$1 $2" = "worktree add" ]; then
  # Create a real worktree registration, then fail as a checkout failure would.
  worktree="${@: -2:1}"
  printf '%s\\n' "$worktree" > "$OPS_TEST_WORKTREE"
  TMPDIR="${OPS_TEST_GIT_TMPDIR:?}" "$OPS_TEST_REAL_GIT" "$@" || exit 1
  printf '%s\\n' "$OPS_TEST_CLONE/.git/worktrees/$(basename "$worktree")" > "$OPS_TEST_METADATA"
  exit 1
fi
if [ "$1 $2" = "worktree remove" ] && [ -n "${OPS_TEST_FAIL_REMOVE:-}" ]; then
  exit 1
fi
# Keep Git/xcrun's own cache separate from the BHS scratch space under test.
TMPDIR="${OPS_TEST_GIT_TMPDIR:?}" exec "$OPS_TEST_REAL_GIT" "$@"
"""
    )
    (server["bin"] / "git").chmod(0o755)
    temp = tmp_path / "temp"
    temp.mkdir()

    run_env = {
        "OPS_TOOLBOX_REPO": str(toolbox_repo),
        "OPS_TEST_REAL_GIT": real_git,
        "OPS_TEST_GIT_TMPDIR": str(git_temp),
        "OPS_TEST_WORKTREE": str(attempted_worktree),
        "OPS_TEST_METADATA": str(attempted_metadata),
        "OPS_TEST_CLONE": str(server["clone"]),
    }
    if remove_fails:
        run_env["OPS_TEST_FAIL_REMOVE"] = "1"
    result = server["run"](
        "bhs", "start", "0.3.0", check=False, TMPDIR=str(temp), **run_env
    )

    assert result.returncode != 0
    assert attempted_worktree.is_file(), result.stderr
    worktree = Path(attempted_worktree.read_text().strip())
    assert worktree.parent == temp
    assert worktree.name.startswith("bhs-worktree.")
    assert attempted_metadata.is_file(), result.stderr
    metadata = Path(attempted_metadata.read_text().strip())
    assert metadata == server["clone"] / ".git" / "worktrees" / worktree.name
    assert not metadata.exists()
    assert not worktree.exists()
    assert list(temp.iterdir()) == []


def test_bhs_rejects_an_invalid_version(server):
    result = server["run"]("bhs", "start", "v0.3.0", check=False)

    assert result.returncode == 1
    assert "expected a version x.y.z" in result.stderr


@pytest.mark.parametrize("missing", ["develop", "main", "recorded-merge", None])
def test_bhs_cleanup_requires_current_release_ancestry_before_tagging_or_deleting(server, missing):
    seed, origin = server["seed"], server["origin"]

    def git(*args):
        return subprocess.run(
            ["git", *args],
            cwd=seed,
            env=server["env"],
            check=True,
            text=True,
            capture_output=True,
        ).stdout.strip()

    base = git("rev-parse", "HEAD")
    git("checkout", "-b", "main")
    git("checkout", "-b", "release/0.2.0")
    (seed / "last-fix").write_text("release fix")
    git("add", "last-fix")
    git("commit", "-m", "fix: last release correction")
    git("checkout", "main")
    git("merge", "--no-ff", "-m", "release: 0.2.0", "release/0.2.0")
    recorded = git("rev-parse", "HEAD")

    if missing == "recorded-merge":
        git("checkout", "release/0.2.0")
        (seed / "last-fix").write_text("later release fix")
        git("commit", "-am", "fix: later release correction")
        git("checkout", "main")
        git("merge", "--no-ff", "-m", "release: later fix", "release/0.2.0")
    git("checkout", "develop")
    if missing != "develop":
        git("merge", "--ff-only", "release/0.2.0")
    if missing == "main":
        git("branch", "-f", "main", base)
    git(
        "push",
        "origin",
        "main",
        "develop",
        "release/0.2.0",
        "release/0.2.0:chore/sync-release-0.2.0",
    )

    gh = server["home"].parent / "bin" / "gh"
    gh.write_text("""#!/usr/bin/env bash
case "$*" in
  *mergeCommit.oid*) echo "$BHS_MERGE_SHA" ;;
  "pr list"*) echo MERGED ;;
  "api "*) echo 2 ;;
  *) exit 99 ;;
esac
""")

    result = server["run"](
        "bhs", "finish", "0.2.0", "--cleanup", check=False, BHS_MERGE_SHA=recorded
    )
    tags = _git("tag", "--list", cwd=origin)
    branches = _git("for-each-ref", "--format=%(refname)", "refs/heads", cwd=origin)
    if missing:
        assert result.returncode != 0
        assert "lacks fixes" in result.stderr
        assert tags == ""
        assert "refs/heads/release/0.2.0" in branches
        assert "refs/heads/chore/sync-release-0.2.0" in branches
    else:
        assert result.returncode == 0, result.stderr
        assert _git("rev-parse", "v0.2.0", cwd=origin) == recorded
        assert "refs/heads/release/0.2.0" not in branches
        assert "refs/heads/chore/sync-release-0.2.0" not in branches


def _advance_release(server) -> None:
    """A fix merged into release/0.2.0 that develop does not have."""
    seed, env = server["seed"], server["env"]
    for args in (
        ["checkout", "-q", "--detach", "origin/release/0.2.0"],
        ["commit", "-q", "--allow-empty", "-m", "fix: only in the release"],
        ["push", "-q", "origin", "HEAD:refs/heads/release/0.2.0"],
        ["checkout", "-q", "develop"],
    ):
        subprocess.run(["git", *args], cwd=seed, env=env, check=True)


def test_bhs_sync_pr_description_requires_preserving_release_history(server):
    _advance_release(server)
    gh = server["home"].parent / "bin" / "gh"
    gh.write_text("""#!/usr/bin/env bash
case "$*" in
  "pr list"*) echo NONE ;;
  "pr create"*) printf '%s\\n' "$@" >> "$OPS_LOG" ;;
  *) exit 99 ;;
esac
""")
    server["run"]("bhs", "finish", "0.2.0")
    description = server["log"].read_text()
    assert description.count("Create a merge commit") == 2
    assert "develop` and `main` must share the release commits" in description


def test_bhs_finish_can_reopen_sync_after_main_was_already_merged(server):
    _advance_release(server)
    seed = server["seed"]
    subprocess.run(
        ["git", "push", "origin", "origin/release/0.2.0:refs/heads/main"],
        cwd=seed,
        env=server["env"],
        check=True,
        capture_output=True,
    )
    gh = server["home"].parent / "bin" / "gh"
    gh.write_text("""#!/usr/bin/env bash
case "$*" in
  "pr list"*) echo MERGED ;;
  "pr create"*) printf '%s\\n' "$@" >> "$OPS_LOG" ;;
  *) exit 99 ;;
esac
""")
    result = server["run"]("bhs", "finish", "0.2.0")
    assert "main already contains" in result.stdout
    description = server["log"].read_text()
    assert "--base\ndevelop\n" in description
    assert "--base\nmain\n" not in description


def test_bhs_finish_opens_no_sync_pr_when_develop_has_the_release(server):
    """GitHub refuses a pull request without commits; it used to fail the script."""
    gh = server["home"].parent / "bin" / "gh"
    gh.write_text("""#!/usr/bin/env bash
case "$*" in
  "pr list"*) echo NONE ;;
  "pr create"*) printf '%s\\n' "$@" >> "$OPS_LOG" ;;
  *) exit 99 ;;
esac
""")

    result = server["run"]("bhs", "finish", "0.2.0")

    assert "develop already contains release/0.2.0; no sync PR needed" in result.stdout
    assert "track develop" in result.stdout
    calls = server["log"].read_text()
    assert "--base\nmain\n" in calls
    assert "--base\ndevelop\n" not in calls
    branches = _git("for-each-ref", "--format=%(refname)", "refs/heads", cwd=server["origin"])
    assert "chore/sync-release-0.2.0" not in branches


def _merged_release(server, *, fix_only_in_release: bool = False) -> str:
    """release/0.2.0 merged into main, and gh reporting no sync PR."""
    seed, env = server["seed"], server["env"]
    if fix_only_in_release:
        _advance_release(server)

    def git(*args):
        subprocess.run(["git", *args], cwd=seed, env=env, check=True, capture_output=True)

    git("fetch", "-q", "origin")
    git("checkout", "-q", "--orphan", "main")
    git("commit", "-q", "-m", "main")
    git("merge", "-q", "--no-ff", "--allow-unrelated-histories", "-m", "release: 0.2.0", "origin/release/0.2.0")
    git("push", "-q", "origin", "main")
    gh = server["home"].parent / "bin" / "gh"
    gh.write_text("""#!/usr/bin/env bash
case "$*" in
  *mergeCommit.oid*) echo "$BHS_MERGE_SHA" ;;
  "pr list"*"--base main"*) echo MERGED ;;
  "pr list"*) echo "${BHS_SYNC_STATE:-NONE}" ;;
  "api "*) echo 2 ;;
  *) exit 99 ;;
esac
""")
    return _git("rev-parse", "main", cwd=seed)


def test_bhs_cleanup_closes_a_release_that_took_no_fix(server):
    merge = _merged_release(server)

    result = server["run"]("bhs", "finish", "0.2.0", "--cleanup", BHS_MERGE_SHA=merge)

    assert "no sync PR needed" in result.stdout
    assert result.stdout.index("Staging must already track develop") < result.stdout.index("Deleting")
    assert _git("rev-parse", "v0.2.0", cwd=server["origin"]) == merge
    branches = _git("for-each-ref", "--format=%(refname)", "refs/heads", cwd=server["origin"])
    assert "refs/heads/release/0.2.0" not in branches


@pytest.mark.parametrize("state", ["NONE", "OPEN", "CLOSED"])
def test_bhs_cleanup_still_requires_the_sync_of_a_fix(server, state):
    merge = _merged_release(server, fix_only_in_release=True)

    result = server["run"](
        "bhs", "finish", "0.2.0", "--cleanup", check=False, BHS_MERGE_SHA=merge, BHS_SYNC_STATE=state
    )

    assert result.returncode == 1
    assert "still pending" in result.stderr
    assert _git("tag", "--list", cwd=server["origin"]) == ""


@pytest.mark.parametrize("annotated", [False, True], ids=["lightweight", "annotated"])
@pytest.mark.parametrize("at_merge", [False, True], ids=["elsewhere", "at-the-merge"])
def test_bhs_cleanup_checks_where_an_existing_tag_points(server, annotated, at_merge):
    merge = _merged_release(server)
    origin = server["origin"]
    target = merge if at_merge else "develop"
    options = ["-a", "-m", "tag"] if annotated else []
    subprocess.run(
        ["git", "tag", *options, "v0.2.0", target], cwd=origin, env=server["env"], check=True
    )

    result = server["run"](
        "bhs", "finish", "0.2.0", "--cleanup", check=False, BHS_MERGE_SHA=merge
    )

    branches = _git("for-each-ref", "--format=%(refname)", "refs/heads", cwd=origin)
    if at_merge:
        assert result.returncode == 0, result.stderr
        assert "refs/heads/release/0.2.0" not in branches
    else:
        assert result.returncode == 1
        assert "not to the merge of the release into main" in result.stderr
        assert "refs/heads/release/0.2.0" in branches


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ('{"workflow_runs": [{"status": "completed", "conclusion": "success"}]}', "CI passed on develop"),
        ('{"workflow_runs": [{"status": "completed", "conclusion": "failure"}]}', "has not passed: failure"),
        ('{"workflow_runs": [{"status": "in_progress", "conclusion": null}]}', "has not passed: in_progress"),
        ('{"workflow_runs": []}', "has not passed: not run"),
        ("", "Could not check the CI of develop"),
    ],
)
def test_bhs_start_reports_the_ci_of_develop(server, runs, expected):
    # The seed has no pyproject.toml: the cut stops after the report.
    result = server["run"]("bhs", "start", "0.4.0", check=False, GH_CI_RUNS=runs, OPS_TOOLBOX_REPO=str(server["origin"]))

    assert expected in result.stdout


def _status_fixtures(tmp_path) -> str:
    fixtures = tmp_path / "gh"
    fixtures.mkdir()
    (fixtures / "runs.json").write_text('{"workflow_runs": []}')
    (fixtures / "open.json").write_text("[]")
    (fixtures / "main.json").write_text('[{"state": "closed", "merged_at": null}]')
    (fixtures / "develop.json").write_text("[]")
    return str(fixtures)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ("", " published"),
        ("manifest unknown", "not published yet"),
        ("no such manifest: ghcr.io/x", "not published yet"),
        ("unauthorized", "could not be checked"),
    ],
)
def test_bhs_status_tells_a_missing_image_from_a_failed_lookup(server, tmp_path, error, expected):
    docker = server["home"].parent / "bin" / "docker"
    docker.write_text(f"#!/usr/bin/env bash\n[ -z '{error}' ] || {{ echo '{error}' >&2; exit 1; }}\n")

    result = server["run"]("bhs", "status", GH_FIXTURES=_status_fixtures(tmp_path))

    image = next(line for line in result.stdout.splitlines() if "Image:" in line)
    assert image.endswith(expected) or expected in image
    # A pull request closed without a merge is not a closing PR.
    assert "Closing PRs: main NONE, develop NONE" in result.stdout


def test_track_refuses_an_earlier_branch_of_the_same_name(server):
    clone, env = server["clone"], server["env"]
    for args in (
        ["checkout", "-q", "-b", "release/0.2.0"],
        ["commit", "-q", "--allow-empty", "-m", "earlier cut"],
        ["checkout", "-q", "develop"],
    ):
        subprocess.run(["git", *args], cwd=clone, env=env, check=True)
    before = _env_lines(clone)

    result = server["run"]("track", "release/0.2.0", check=False)

    assert result.returncode == 1
    assert "git branch -m release/0.2.0 old-release-0.2.0" in result.stderr
    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "develop"
    assert _env_lines(clone) == before


def test_track_updates_a_local_branch_without_upstream(server):
    clone = server["clone"]
    _git("branch", "--no-track", "release/0.2.0", "origin/release/0.2.0", cwd=clone)
    _advance_release(server)

    server["run"]("track", "release/0.2.0")

    assert _git("log", "-1", "--format=%s", cwd=clone) == "fix: only in the release"


def test_track_waits_until_the_services_answer(server):
    flag = server["home"] / "up"
    curl = server["home"].parent / "bin" / "curl"
    curl.write_text(f"#!/usr/bin/env bash\n[ -e '{flag}' ] || {{ touch '{flag}'; exit 7; }}\n")

    result = server["run"]("track", "develop", OPS_STARTUP_TIMEOUT="20", OPS_STARTUP_POLL="0.1")

    assert "Services up" in result.stdout


def test_track_fails_when_the_services_never_answer(server):
    result = server["run"](
        "track", "develop", check=False, OPS_STARTUP_TIMEOUT="1", OPS_STARTUP_POLL="0.2"
    )

    assert result.returncode == 1
    assert "did not answer within 1 s" in result.stderr


def test_track_waits_for_a_running_update_and_the_timer_does_not(server):
    engine = server["seed"] / "scripts" / "staging-update.sh"
    engine.write_text('#!/usr/bin/env bash\necho "wait=${UPDATE_LOCK_WAIT:-none}"\n')
    for args in (["commit", "-qam", "engine"], ["push", "-q", "origin", "develop"]):
        subprocess.run(["git", *args], cwd=server["seed"], env=server["env"], check=True)

    assert "wait=600" in server["run"]("track", "develop").stdout
    assert "wait=none" in server["run"]("auto-update", "start").stdout


def test_scripts_avoid_extended_globs():
    """macOS ships bash 3.2, which parses them only with extglob on: one of them
    makes the whole script a syntax error there, and CI runs a newer bash."""
    for name in ("ops.sh", "staging-update.sh"):
        script = (ROOT_DIR / "scripts" / name).read_text()
        assert not re.search(r"[@?+*!]\((?=[^)\n]*\|)", script), name


def test_bhs_cleanup_ignores_a_pr_closed_without_a_merge(server):
    """An abandoned PR newer than the merged one must not hide it."""
    merge = _merged_release(server)
    gh = server["home"].parent / "bin" / "gh"
    gh.write_text("""#!/usr/bin/env bash
case "$*" in
  "api "*) echo 2; exit ;;
  *"--base main"*)
    merged='{"state": "MERGED", "mergeCommit": {"oid": "'"$BHS_MERGE_SHA"'"}}'
    prs='[{"state": "CLOSED"}, '"$merged"']' ;;
  *) prs='[{"state": "CLOSED"}]' ;;
esac
jq -r "${*: -1}" <<< "$prs"
""")

    server["run"]("bhs", "finish", "0.2.0", "--cleanup", BHS_MERGE_SHA=merge)

    assert _git("rev-parse", "v0.2.0", cwd=server["origin"]) == merge
