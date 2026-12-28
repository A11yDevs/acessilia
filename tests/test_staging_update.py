import fcntl
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT_DIR = Path(__file__).resolve().parents[1]


# A daemon with the containers of ``containers.json``: name -> state, image, project.
# ``docker-args.txt`` records the calls and ``docker-fail.txt`` lists, one per line,
# the beginnings of the calls that fail.
_DOCKER = r"""#!/usr/bin/env python3
import json, os, pathlib, sys
args, root = sys.argv[1:], pathlib.Path(os.environ["STAGING_DIR"])
call, store = " ".join(args), root / "containers.json"
with (root / "docker-args.txt").open("a") as output:
    output.write(call + "\n")
found = json.loads(store.read_text()) if store.exists() else {}
failures = root / "docker-fail.txt"
if failures.exists() and any(call.startswith(line) for line in failures.read_text().splitlines()):
    sys.exit("simulated Docker failure")
name, image = "acessilia-staging", "sha256:" + "1" * 64
if args[0] == "ps":
    for key, item in found.items():
        print("|".join([key, item["state"], item.get("project", "staging"), item.get("service", "acessilia")]))
elif args[0] == "inspect":
    if name not in found:
        sys.exit(1)
    print(found[name].get("image", image))
elif args[:2] == ["image", "inspect"]:
    print(image if args[-1] == "{{.Id}}" else "[ghcr.io/a11ydevs/acessilia@sha256:" + "a" * 64 + "]")
elif args[0] == "rename":
    found[args[2]] = found.pop(args[1])
elif args[0] == "rm":
    del found[args[1]]
elif args[0] == "start":
    found[args[1]]["state"] = "running"
elif args[0] == "compose" and "up" in args:
    if any(key.endswith("_" + name) for key in found):
        sys.exit("name conflict")
    found[name] = {"state": "running"}
store.write_text(json.dumps(found))
"""


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(0o755)


def test_staging_update_reads_track_branch_from_dotenv_with_env_token(tmp_path):
    staging_dir = tmp_path / "staging"
    bin_dir = tmp_path / "bin"
    staging_dir.mkdir()
    bin_dir.mkdir()
    (staging_dir / "var" / "data").mkdir(parents=True)
    (staging_dir / "docker-compose.staging.yml").write_text("services: {}\n")
    (staging_dir / ".env").write_text("TRACK_BRANCH=release/0.0.1\n")

    script_path = staging_dir / "staging-update.sh"
    shutil.copy(ROOT_DIR / "scripts" / "staging-update.sh", script_path)
    script_path.chmod(0o755)

    _write_executable(
        bin_dir / "curl",
        """#!/usr/bin/env bash
printf '%s\n' "$*" > "$STAGING_DIR/curl-args.txt"
printf '{"sha":"1234567890abcdef"}'
""",
    )
    _write_executable(
        bin_dir / "docker",
        _DOCKER,
    )

    env = os.environ.copy()
    env.update(
        {
            "GHCR_TOKEN": "token-do-ambiente",
            "PATH": f"{bin_dir}:{env['PATH']}",
            "STAGING_DIR": str(staging_dir),
        }
    )

    subprocess.run([str(script_path)], env=env, check=True, capture_output=True, text=True)

    assert "/commits/release/0.0.1" in (staging_dir / "curl-args.txt").read_text()
    assert "pull ghcr.io/a11ydevs/acessilia:release-0.0.1" in (
        staging_dir / "docker-args.txt"
    ).read_text()


def test_staging_update_env_track_branch_overrides_dotenv(tmp_path):
    staging_dir = tmp_path / "staging"
    bin_dir = tmp_path / "bin"
    staging_dir.mkdir()
    bin_dir.mkdir()
    (staging_dir / "var" / "data").mkdir(parents=True)
    (staging_dir / "docker-compose.staging.yml").write_text("services: {}\n")
    (staging_dir / ".env").write_text("TRACK_BRANCH=release/0.0.1\n")

    script_path = staging_dir / "staging-update.sh"
    shutil.copy(ROOT_DIR / "scripts" / "staging-update.sh", script_path)
    script_path.chmod(0o755)

    _write_executable(
        bin_dir / "curl",
        """#!/usr/bin/env bash
printf '%s\n' "$*" > "$STAGING_DIR/curl-args.txt"
printf '{"sha":"1234567890abcdef"}'
""",
    )
    _write_executable(
        bin_dir / "docker",
        _DOCKER,
    )

    env = os.environ.copy()
    env.update(
        {
            "GHCR_TOKEN": "token-do-ambiente",
            "PATH": f"{bin_dir}:{env['PATH']}",
            "STAGING_DIR": str(staging_dir),
            "TRACK_BRANCH": "release/0.0.2",
        }
    )

    subprocess.run([str(script_path)], env=env, check=True, capture_output=True, text=True)

    assert "/commits/release/0.0.2" in (staging_dir / "curl-args.txt").read_text()
    assert "pull ghcr.io/a11ydevs/acessilia:release-0.0.2" in (
        staging_dir / "docker-args.txt"
    ).read_text()


def test_staging_update_writes_digests_when_no_new_commit(tmp_path):
    """The health check needs both digests even when there is nothing to update.

    /api/v1/health derives `up_to_date` from `latest_digest` and
    `running_digest`; writing them only on the update path left the status file
    with empty digests, so "up to date" could never be reported. The published
    and running digests must also come from the same representation: the local
    image records the manifest-list digest, while `docker manifest inspect
    --verbose` returns the platform manifest digest.
    """
    staging_dir = tmp_path / "staging"
    bin_dir = tmp_path / "bin"
    staging_dir.mkdir()
    bin_dir.mkdir()
    (staging_dir / "var" / "data").mkdir(parents=True)
    (staging_dir / "docker-compose.staging.yml").write_text("services: {}\n")
    (staging_dir / ".env").write_text("TRACK_BRANCH=develop\n")

    image_digest = "sha256:" + "a" * 64
    platform_digest = "sha256:" + "b" * 64
    (staging_dir / "var" / "data" / ".last_sha").write_text(
        "develop 1234567890abcdef"
    )

    script_path = staging_dir / "staging-update.sh"
    shutil.copy(ROOT_DIR / "scripts" / "staging-update.sh", script_path)
    script_path.chmod(0o755)

    _write_executable(
        bin_dir / "curl",
        """#!/usr/bin/env bash
printf '{"sha":"1234567890abcdef"}'
""",
    )
    _write_executable(
        bin_dir / "docker",
        f"""#!/usr/bin/env bash
case "$*" in
  *"manifest inspect --verbose"*) printf '{{"Descriptor":{{"digest":"{platform_digest}"}}}}\\n' ;;
  "ps -a"*) echo "acessilia-staging|running||" ;;
  *"{{{{.Image}}}}" | *"{{{{.Id}}}}") echo "sha256:{'1' * 64}" ;;
  *"image inspect"*) printf 'ghcr.io/a11ydevs/acessilia@{image_digest} {image_digest}\\n' ;;
esac
exit 0
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "GHCR_TOKEN": "token-do-ambiente",
            "PATH": f"{bin_dir}:{env['PATH']}",
            "STAGING_DIR": str(staging_dir),
        }
    )

    subprocess.run(
        [str(script_path)], env=env, check=True, capture_output=True, text=True
    )

    status = json.loads(
        (staging_dir / "var" / "data" / "staging-status.json").read_text()
    )
    assert status["latest_sha"] == "1234567890abcdef"
    assert status["running_sha"] == "1234567890abcdef"
    assert status["latest_digest"] == image_digest
    assert status["running_digest"] == image_digest


def test_staging_update_switches_image_when_track_branch_changes(tmp_path):
    """A new tracked branch at the cached commit still switches the image.

    At the start of BHS release/x.y.z can point at the same commit develop was
    deployed from; comparing only the SHA left staging on the develop image.
    """
    staging_dir = tmp_path / "staging"
    bin_dir = tmp_path / "bin"
    staging_dir.mkdir()
    bin_dir.mkdir()
    (staging_dir / "var" / "data").mkdir(parents=True)
    (staging_dir / "docker-compose.staging.yml").write_text("services: {}\n")
    (staging_dir / ".env").write_text("TRACK_BRANCH=release/0.0.1\n")
    cache_file = staging_dir / "var" / "data" / ".last_sha"
    cache_file.write_text("develop 1234567890abcdef")

    script_path = staging_dir / "staging-update.sh"
    shutil.copy(ROOT_DIR / "scripts" / "staging-update.sh", script_path)
    script_path.chmod(0o755)

    _write_executable(
        bin_dir / "curl",
        """#!/usr/bin/env bash
printf '{"sha":"1234567890abcdef"}'
""",
    )
    _write_executable(
        bin_dir / "docker",
        _DOCKER,
    )

    env = os.environ.copy()
    env.update(
        {
            "GHCR_TOKEN": "token-do-ambiente",
            "PATH": f"{bin_dir}:{env['PATH']}",
            "STAGING_DIR": str(staging_dir),
        }
    )

    subprocess.run([str(script_path)], env=env, check=True, capture_output=True, text=True)

    docker_calls = (staging_dir / "docker-args.txt").read_text()
    assert "pull ghcr.io/a11ydevs/acessilia:release-0.0.1" in docker_calls
    assert "pull ghcr.io/a11ydevs/acessilia:sha-" not in docker_calls
    assert "compose -f docker-compose.staging.yml up -d --no-deps acessilia" in docker_calls
    assert cache_file.read_text().strip() == "release/0.0.1 1234567890abcdef"


NAME = "acessilia-staging"
TEMPORARY = f"e9511265530f_{NAME}"


class _Staging:
    """A deployment with no new commit; ``containers`` are what Docker has."""

    def __init__(self, tmp_path: Path) -> None:
        self.dir = tmp_path / "staging"
        self.data = self.dir / "var" / "data"
        self.data.mkdir(parents=True)
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        (self.dir / "docker-compose.staging.yml").write_text("services: {}\n")
        (self.dir / ".env").write_text("COMPOSE_PROJECT_NAME=staging\n")
        self.cache = self.data / ".last_sha"
        self.cache.write_text("develop 1234567890abcdef")
        # What the last good run recorded.
        (self.data / "staging-status.json").write_text(
            '{"latest_sha": "1234567890abcdef", "running_sha": "1234567890abcdef"}'
        )
        _write_executable(
            self.bin / "curl",
            """#!/usr/bin/env bash
[ -z "${API_DOWN:-}" ] || exit 22
printf '{"sha":"1234567890abcdef"}'
""",
        )
        _write_executable(self.bin / "docker", _DOCKER)
        self.env = os.environ | {
            "GHCR_TOKEN": "token",
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "PULL_ATTEMPTS": "1",
            "STAGING_DIR": str(self.dir),
        }
        self.env.pop("TRACK_BRANCH", None)
        self.env.pop("COMPOSE_PROJECT_NAME", None)

    def has(self, **containers) -> None:
        """``name=state``, or a dictionary; ``temporary`` is the replacement's name."""
        self.containers = {
            {"named": NAME, "temporary": TEMPORARY}.get(key, key):
            item if isinstance(item, dict) else {"state": item}
            for key, item in containers.items()
        }

    @property
    def containers(self) -> dict:
        return json.loads((self.dir / "containers.json").read_text())

    @containers.setter
    def containers(self, value: dict) -> None:
        (self.dir / "containers.json").write_text(json.dumps(value))

    def fails(self, *calls: str) -> None:
        (self.dir / "docker-fail.txt").write_text("\n".join(calls))

    def update(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        (self.dir / "docker-args.txt").write_text("")
        return subprocess.run(
            [str(ROOT_DIR / "scripts" / "staging-update.sh"), *args],
            env=self.env | env, capture_output=True, text=True,
        )

    def changes(self) -> list[str]:
        calls = (self.dir / "docker-args.txt").read_text().splitlines()
        return [call for call in calls if call.startswith(("rename", "rm", "start", "compose", "pull"))]

    def running_sha(self) -> str:
        return json.loads((self.data / "staging-status.json").read_text())["running_sha"]


@pytest.fixture
def staging(tmp_path) -> _Staging:
    return _Staging(tmp_path)


UP = "compose -f docker-compose.staging.yml up -d --no-deps acessilia"
RESUME = "compose -f docker-compose.staging.yml up -d --no-deps --pull never acessilia"
RENAME = f"rename {TEMPORARY} {NAME}"
START = f"start {NAME}"


@pytest.mark.parametrize(
    ("containers", "expected"),
    [
        ({"named": "running"}, []),
        # A manual `docker compose up` in progress looks like this: hands off.
        ({"named": "running", "temporary": "created"}, []),
        ({"temporary": "running"}, [RENAME]),
        ({"temporary": "created"}, [RENAME, START]),
        ({"named": "created"}, [START]),
        ({"named": "exited", "temporary": "created"}, [f"rm {TEMPORARY}", RESUME]),
    ],
    ids=["running", "leftover", "renamed", "unstarted", "killed-before-start", "killed-before-removal"],
)
def test_an_interrupted_recreation_ends_running(staging, containers, expected):
    """Without a new commit; a container that already runs is never recreated."""
    staging.has(**containers)

    result = staging.update()

    assert result.returncode == 0, result.stderr
    assert staging.changes() == expected
    assert staging.containers[NAME]["state"] == "running"
    assert staging.running_sha() == "1234567890abcdef"


@pytest.mark.parametrize("api_down", ["", "1"])
def test_a_start_that_fails_after_the_rename_is_retried(staging, api_down):
    """The temporary name is gone after the first run; the second still recovers."""
    staging.has(temporary="created")
    staging.fails("start", "compose")

    for expected in (RENAME, START):
        failed = staging.update(API_DOWN=api_down)
        assert failed.returncode == 1
        assert staging.changes()[0] == expected
        assert staging.containers[NAME]["state"] == "created"
        assert staging.running_sha() == ""

    staging.fails("nothing")
    recovered = staging.update()

    assert recovered.returncode == 0, recovered.stderr
    assert staging.containers[NAME]["state"] == "running"
    assert staging.running_sha() == "1234567890abcdef"


@pytest.mark.parametrize(
    ("containers", "said"),
    [
        ({"named": "exited"}, "is not running (stopped exited)"),
        ({"named": "restarting"}, "is not running (stopped restarting)"),
        ({}, "is not running (missing)"),
        ({"temporary": "running", f"f1122334455a_{NAME}": "created"}, "More than one container"),
        ({"named": "running", "temporary": "running"}, "More than one container"),
        ({"named": {"state": "running", "project": "other"}}, "belongs to compose project 'other'"),
        ({f"other_{NAME}": "running"}, "is not running (missing)"),
        ({"temporary": {"state": "running", "service": "worker"}}, "is not running (missing)"),
    ],
)
def test_what_is_not_an_interrupted_recreation_fails_untouched(staging, containers, said):
    """Nothing is started, renamed or removed, and no commit is said to run."""
    staging.has(**containers)
    before = staging.containers

    result = staging.update()

    assert result.returncode == 1
    assert said in result.stderr
    assert staging.changes() == []
    assert staging.containers == before
    assert staging.running_sha() == ""


@pytest.mark.parametrize("call", ["ps", "rename", "manifest inspect", "pull"])
def test_no_commit_is_said_to_run_after_a_docker_failure(staging, call):
    staging.has(temporary="exited")
    staging.cache.unlink()
    staging.fails(call)

    result = staging.update()

    assert result.returncode == 1
    assert staging.running_sha() == ""


def test_a_new_commit_replaces_an_unstartable_container(staging):
    """A start that keeps failing must not keep the image that fixes it away."""
    staging.has(named="created")
    staging.cache.unlink()
    staging.fails("start")

    result = staging.update()

    assert result.returncode == 0, result.stderr
    assert staging.changes()[-1] == UP
    assert staging.running_sha() == "1234567890abcdef"


def test_the_cached_commit_is_no_proof_of_the_image_that_runs(staging):
    staging.has(named={"state": "running", "image": "sha256:" + "9" * 64})

    result = staging.update()

    assert result.returncode == 0, result.stderr
    assert staging.changes() == ["pull ghcr.io/a11ydevs/acessilia:develop", UP]


def test_staging_update_removes_an_unstarted_replacement_before_its_own_up(staging):
    staging.has(named="running", temporary="created")
    staging.cache.unlink()

    assert staging.update().returncode == 0
    assert staging.changes()[1:] == [f"rm {TEMPORARY}", UP]


def test_container_state_only_reads(staging):
    """``ops.sh auto-update check`` asks for it, even while an update runs."""
    staging.has(temporary="created")
    with (staging.data / ".update.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = staging.update("container-state", COMPOSE_PROJECT_NAME="staging")

    assert result.stdout == f"temporary {TEMPORARY} created\n"
    assert staging.changes() == []


def test_staging_update_skips_while_another_update_runs(staging):
    staging.has(named="running")
    with (staging.data / ".update.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = staging.update()

    assert result.returncode == 0
    assert "Another update is already running" in result.stdout
    assert (staging.dir / "docker-args.txt").read_text() == ""


def test_track_waits_for_a_running_update(staging):
    """``ops.sh track`` sets UPDATE_LOCK_WAIT: a skipped run would not be an update."""
    staging.has(named="running")
    with (staging.data / ".update.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = staging.update(UPDATE_LOCK_WAIT="1")

    assert result.returncode == 1
    assert "still running after 1 s" in result.stderr
    assert (staging.dir / "docker-args.txt").read_text() == ""


def _path_without(command: str, folder: Path) -> str:
    """A PATH with every command of the system but one."""
    folder.mkdir()
    for directory in reversed(os.environ["PATH"].split(os.pathsep)):
        for tool in Path(directory).glob("*"):
            if tool.name != command:
                (folder / tool.name).unlink(missing_ok=True)
                (folder / tool.name).symlink_to(tool)
    return str(folder)


def test_nothing_is_deployed_without_the_lock(staging, tmp_path):
    staging.has(temporary="created")

    missing = staging.update(PATH=f"{staging.bin}:{_path_without('flock', tmp_path / 'tools')}")
    assert missing.returncode == 1
    assert "flock not found" in missing.stderr

    # An I/O error is not another update.
    _write_executable(staging.bin / "flock", "#!/usr/bin/env bash\nexit 71\n")
    broken = staging.update()
    assert broken.returncode == 1
    assert "flock exit 71" in broken.stderr
    assert staging.changes() == []


def test_staging_update_retries_a_transient_pull_failure(tmp_path):
    """A pull that fails once is retried, and the Docker error reaches stderr.

    006.pdf staging: the manifest for the sha tag existed, the branch tag had
    already been pulled, and the redundant sha-tag pull failed. The script now
    pulls once and retries a bad response instead of leaving the deployment
    behind on the first error.
    """
    staging_dir = tmp_path / "staging"
    bin_dir = tmp_path / "bin"
    staging_dir.mkdir()
    bin_dir.mkdir()
    (staging_dir / "var" / "data").mkdir(parents=True)
    (staging_dir / "docker-compose.staging.yml").write_text("services: {}\n")
    (staging_dir / ".env").write_text("TRACK_BRANCH=release/0.0.1\n")

    script_path = staging_dir / "staging-update.sh"
    shutil.copy(ROOT_DIR / "scripts" / "staging-update.sh", script_path)
    script_path.chmod(0o755)

    _write_executable(
        bin_dir / "curl",
        """#!/usr/bin/env bash
printf '{"sha":"1234567890abcdef"}'
""",
    )
    _write_executable(
        bin_dir / "docker",
        """#!/usr/bin/env bash
count_file="$STAGING_DIR/pull-count"
case "$*" in
  "ps -a"*) echo "acessilia-staging|running||" ;;
  *"{{.Image}}" | *"{{.Id}}") echo "sha256:1" ;;
  pull*)
    count=$(cat "$count_file" 2>/dev/null || echo 0)
    count=$((count + 1))
    printf '%s' "$count" > "$count_file"
    if [ "$count" -eq 1 ]; then
      echo "registry returned 500" >&2
      exit 1
    fi
    ;;
esac
exit 0
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "GHCR_TOKEN": "token-do-ambiente",
            "PATH": f"{bin_dir}:{env['PATH']}",
            "PULL_RETRY_DELAY": "0",
            "STAGING_DIR": str(staging_dir),
        }
    )

    result = subprocess.run(
        [str(script_path)], env=env, check=True, capture_output=True, text=True
    )

    assert (staging_dir / "pull-count").read_text() == "2"
    assert "registry returned 500" in result.stderr
    assert "Falha ao puxar" in result.stderr


def test_staging_update_falls_back_when_github_request_fails(tmp_path):
    staging_dir = tmp_path / "staging"
    bin_dir = tmp_path / "bin"
    staging_dir.mkdir()
    bin_dir.mkdir()
    (staging_dir / "var" / "data").mkdir(parents=True)
    (staging_dir / "docker-compose.staging.yml").write_text("services: {}\n")
    (staging_dir / ".env").write_text("TRACK_BRANCH=release/0.0.1\n")

    script_path = staging_dir / "staging-update.sh"
    shutil.copy(ROOT_DIR / "scripts" / "staging-update.sh", script_path)
    script_path.chmod(0o755)

    _write_executable(
        bin_dir / "curl",
        """#!/usr/bin/env bash
exit 22
""",
    )
    _write_executable(
        bin_dir / "docker",
        _DOCKER,
    )

    env = os.environ.copy()
    env.update(
        {
            "GHCR_TOKEN": "token-do-ambiente",
            "PATH": f"{bin_dir}:{env['PATH']}",
            "STAGING_DIR": str(staging_dir),
        }
    )

    subprocess.run([str(script_path)], env=env, check=True, capture_output=True, text=True)

    docker_calls = (staging_dir / "docker-args.txt").read_text()
    assert "pull ghcr.io/a11ydevs/acessilia:release-0.0.1" in docker_calls
    assert "compose -f docker-compose.staging.yml up -d --no-deps acessilia" in docker_calls


@pytest.mark.parametrize("mode", [
    "success", "pinned", "unhealthy", "compose-failed", "github-down", "wrong-revision", "wrong-image",
    "cached", "cached-vlm-down", "cached-drift", "cached-stopped", "cached-missing-status",
    "cached-wrong-sha", "cached-bad-digest", "cached-other-branch",
])
def test_production_update_accepts_only_verified_healthy_commit_images(tmp_path, mode):
    production_dir = tmp_path / "production"
    scripts_dir = tmp_path / "scripts"
    bin_dir = tmp_path / "bin"
    production_dir.mkdir()
    scripts_dir.mkdir()
    bin_dir.mkdir()
    (production_dir / "var/data").mkdir(parents=True)
    cache = production_dir / "var/data/.last_production_sha"
    status = production_dir / "var/data/production-status.json"
    cache.write_text("previous")
    status.write_text('{"previous":true}')
    if mode.startswith("cached"):
        cache.write_text(("develop " if mode == "cached-other-branch" else "main ") + "a" * 40)
        status.write_text(json.dumps({
            "running_sha": "c" * 40 if mode == "cached-wrong-sha" else "a" * 40,
            "running_digest": "invalid" if mode == "cached-bad-digest" else "sha256:" + "a" * 64,
            "last_update": "2026-10-30T10:00:00Z", "last_check": "2026-10-30T10:00:00Z",
        }))
        if mode == "cached-missing-status":
            status.unlink()
    pin = "ghcr.io/a11ydevs/acessilia@sha256:" + "a" * 64
    (production_dir / ".deploy.env").write_text(
        "PRODUCTION_IMAGE=" + (pin if mode == "pinned" else "") + "\n"
    )
    compose = yaml.safe_load((ROOT_DIR / "docker-compose.production.yml").read_text())
    compose["name"] = "production"
    service = compose["services"]["acessilia"]
    service["environment"] = {
        "AI_CLIENT": "toolbox", "PIPELINE_ENGINE": "pddl", "TOOLBOX_API_KEY": "test-only",
        "PDDL_EXECUTE_DRY_RUN": "false", "ENABLED_INTERFACES": "api",
        "API_HOST": "0.0.0.0", "API_PORT": "8000",
        "TEMP_DIR": "/app/var/temp", "DATA_DIR": "/app/var/data", "LOGS_DIR": "/app/var/logs",
        "MODEL_CALL_TIMEOUT_SECONDS": "3000", "DATA_AGENT_TIMEOUT_SECONDS": "3600",
        "TOOLBOX_TIMEOUT_SECONDS": "3600",
    }
    service["volumes"][0]["source"] = str(production_dir / "var")
    (production_dir / "resolved.json").write_text(json.dumps(compose))
    for name in ("staging-update.sh", "production-update.sh", "production_deploy.py"):
        shutil.copy(ROOT_DIR / "scripts" / name, scripts_dir / name)
        (scripts_dir / name).chmod(0o755)
    _write_executable(bin_dir / "curl", """#!/usr/bin/env bash
printf '%s\n' "$*" > "$DEPLOY_DIR/curl-args.txt"
[ "$TEST_MODE" != github-down ] || exit 1
printf '{"sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}'
""")
    _write_executable(bin_dir / "docker", r"""#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
root = pathlib.Path(os.environ["DEPLOY_DIR"])
with (root / "docker-args.txt").open("a") as output:
    output.write(" ".join(args) + "\n")
mode = os.environ["TEST_MODE"]
started = (root / "started").exists()
if args[0] == "compose" and "config" in args:
    config = json.loads((root / "resolved.json").read_text())
    config["services"]["acessilia"]["image"] = os.environ.get("PRODUCTION_IMAGE") or "ghcr.io/a11ydevs/acessilia:main"
    print(json.dumps(config))
elif args[0] == "compose" and "up" in args:
    (root / "started").touch()
    sys.exit(1 if mode == "compose-failed" else 0)
elif args[:2] == ["image", "inspect"]:
    if "org.opencontainers.image.revision" in args[-1]:
        print("wrong" if mode == "wrong-revision" else "a" * 40)
    elif args[-1] == "{{.Id}}":
        print("sha256:" + "b" * 64)
    else:
        digest = "c" if args[2] == "sha256:" + "c" * 64 else "a"
        print("[ghcr.io/a11ydevs/acessilia@sha256:" + digest * 64 + "]")
elif args[0] == "inspect":
    if args[-1] == "{{.State.Running}}":
        print("false" if mode == "cached-stopped" and not started else "true")
    else:
        changed = mode == "wrong-image" or (mode in {"cached-drift", "unhealthy"} and not started)
        print("sha256:" + ("c" if changed else "b") * 64)
elif args[0] == "exec":
    sys.stdin.read()
    sys.exit(1 if mode in {"unhealthy", "cached-vlm-down"} else 0)
""")
    env = os.environ | {"PATH": f"{bin_dir}:{os.environ['PATH']}",
                       "PRODUCTION_DIR": str(production_dir), "TEST_MODE": mode}
    env.pop("PRODUCTION_IMAGE", None)
    result = subprocess.run([str(scripts_dir / "production-update.sh")], env=env,
                            capture_output=True, text=True)
    calls_file = production_dir / "docker-args.txt"
    calls = calls_file.read_text() if calls_file.exists() else ""
    if mode in {"cached", "cached-vlm-down"}:
        assert result.returncode == 0, result.stderr
        assert "pull " not in calls
        assert "manifest inspect" not in calls
        assert "up -d" not in calls
        assert "exec " not in calls
        assert calls.count("config --format json") == 1
        assert "Novo commit detectado" not in result.stdout
        assert cache.read_text() == "main " + "a" * 40
        current_status = json.loads(status.read_text())
        assert current_status["last_update"] == "2026-10-30T10:00:00Z"
        assert current_status["last_check"] != "2026-10-30T10:00:00Z"
        assert current_status["running_digest"] == "sha256:" + "a" * 64
    elif mode == "success" or mode.startswith("cached"):
        assert result.returncode == 0, result.stderr
        assert "/commits/main" in (production_dir / "curl-args.txt").read_text()
        assert "pull ghcr.io/a11ydevs/acessilia:sha-aaaaaaa" in calls
        assert "pull ghcr.io/a11ydevs/acessilia:main" not in calls
        assert "--wait --wait-timeout 120" in calls
        assert "image prune" not in calls
        assert cache.read_text().strip() == "main " + "a" * 40
        assert json.loads(status.read_text())["running_digest"] == "sha256:" + "a" * 64
    else:
        assert result.returncode != 0
        assert cache.read_text() == "previous"
        assert status.read_text() == '{"previous":true}'
        if mode in {"pinned", "github-down"}:
            assert "pull " not in calls
            assert "up -d" not in calls
        if mode in {"unhealthy", "compose-failed", "wrong-image"}:
            assert "new image may already be serving traffic" in result.stderr
            assert "manual rollback" in result.stderr
            assert "Previous image ID: sha256:" in result.stderr
            assert calls.count("up -d") == 1
        if mode == "unhealthy":
            assert "Previous image ID: sha256:" + "c" * 64 in result.stderr


def test_setup_producao_help_is_available():
    result = subprocess.run(
        [str(ROOT_DIR / "scripts" / "setup-producao.sh"), "--help"],
        check=True,
        capture_output=True,
        text=True,
    )

    assert "--production-dir" in result.stdout
    assert "--no-timer" in result.stdout
    assert "--prepare-only" in result.stdout
