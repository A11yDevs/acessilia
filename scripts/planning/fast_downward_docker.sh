#!/usr/bin/env bash
# Fast Downward from the pinned aibasel/downward image, as a drop-in
# executable for FastDownwardPlanner (#790). Needs Docker; on an ARM machine
# the amd64 image runs under emulation.
#
#   ACESSILIA_FAST_DOWNWARD="$PWD/scripts/planning/fast_downward_docker.sh" \
#     uv run --extra dev pytest -m fast_downward tests/test_fast_downward_domain.py
#
# The planner passes the domain and the problem as absolute paths and reads
# sas_plan from its working directory, so the working directory and the
# directory of each file argument are mounted at the same paths.
# The image comes from fast_downward.env; FAST_DOWNWARD_IMAGE overrides it, e.g.
# to try a newer release (CI sets it from that file explicitly).
set -euo pipefail

if [ -z "${FAST_DOWNWARD_IMAGE:-}" ]; then
  env_file="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fast_downward.env"
  FAST_DOWNWARD_IMAGE=$(sed -n 's/^FAST_DOWNWARD_IMAGE=//p' "$env_file")
fi
test -n "$FAST_DOWNWARD_IMAGE"

seen=" $PWD "
mounts=(-v "$PWD:$PWD")
for arg in "$@"; do
  if [ -f "$arg" ]; then
    dir=$(cd "$(dirname "$arg")" && pwd)
    case "$seen" in
      *" $dir "*) ;;
      *) mounts+=(-v "$dir:$dir:ro"); seen="$seen$dir " ;;
    esac
  fi
done

# Files written in the mounted working directory belong to the caller.
# The container has its own identity and cleanup protocol: the runner's SIGKILL
# reaches only the client's process group, not the daemon-side container.
container="${ACESSILIA_FD_CONTAINER_NAME:-acessilia-fd-$(date +%s)-$$-${RANDOM}}"
cleanup_timeout="${ACESSILIA_FD_CLEANUP_SECONDS:-10}"
docker_pid=""
created=0
cleanup_needed=1

cleanup_error() {
  printf 'acessilia-fast-downward-cleanup-error: %s\n' "$*" >&2
}

# A hanging daemon request must not consume the whole cleanup budget.
docker_limited() {
  local seconds=$1
  shift
  "$@" &
  local pid=$!
  (sleep "$seconds"; kill "$pid" 2>/dev/null || true) &
  local watcher=$!
  local status=0
  wait "$pid" || status=$?
  kill "$watcher" 2>/dev/null || true
  wait "$watcher" 2>/dev/null || true
  return "$status"
}

# 0: present, 1: confirmed absent, 2: could not ask the daemon.
container_present() {
  local ids
  ids=$(docker_limited 2 docker container ls -a \
    --filter "name=^/${container}$" --format '{{.ID}}' 2>/dev/null) || return 2
  [ -n "$ids" ]
}

cleanup() {
  status=$?
  if [ "$cleanup_needed" -eq 1 ]; then
    # Stop the client first; then reconcile the daemon-side name, including a
    # create that completed after the timeout reached the wrapper.
    if [ -n "$docker_pid" ]; then
      kill "$docker_pid" 2>/dev/null || true
      wait "$docker_pid" 2>/dev/null || true
    fi
    deadline=$((SECONDS + cleanup_timeout))
    while :; do
      docker_limited 2 docker kill "$container" >/dev/null 2>&1 || true
      docker_limited 2 docker rm -f "$container" >/dev/null 2>&1 || true
      probe=0
      container_present || probe=$?
      if [ "$probe" -eq 0 ]; then
        created=1
      elif [ "$probe" -eq 1 ] && [ "$created" -eq 1 ]; then
        break
      fi
      if [ "$SECONDS" -ge "$deadline" ]; then
        if [ "$probe" -eq 0 ]; then
          cleanup_error "container $container still exists after ${cleanup_timeout}s"
        elif [ "$probe" -eq 2 ]; then
          cleanup_error "cannot confirm removal of $container: Docker command failed"
        fi
        break
      fi
      sleep 0.2
    done
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Create and start separately: a timeout during create is a distinct state from
# one during the planner, and the cleanup loop above handles both.
docker create --rm --name "$container" \
  --label "acessilia.fast-downward.run=$container" --init \
  --platform linux/amd64 --user "$(id -u):$(id -g)" \
  "${mounts[@]}" -w "$PWD" "$FAST_DOWNWARD_IMAGE" "$@" >/dev/null &
docker_pid=$!
create_status=0
wait "$docker_pid" || create_status=$?
if [ "$create_status" -ne 0 ]; then
  cleanup_error "docker create failed with status $create_status"
  exit "$create_status"
fi
created=1

docker start -a "$container" &
docker_pid=$!
status=0
wait "$docker_pid" || status=$?
# 125 is the Docker CLI's daemon/command error. A container exit (including
# Fast Downward's documented codes) removed itself because of --rm.
if [ "$status" -ge 125 ]; then
  cleanup_error "docker start failed with status $status"
else
  cleanup_needed=0
fi
exit "$status"
