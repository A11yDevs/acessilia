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
run_token="acessilia-fd-run-$(date +%s)-$$-${RANDOM}"
cleanup_timeout="${ACESSILIA_FD_CLEANUP_SECONDS:-10}"
cidfile_dir="$(mktemp -d "${TMPDIR:-/tmp}/acessilia-fd-cid.XXXXXX" 2>/dev/null || true)"
cidfile=""
if [ -n "$cidfile_dir" ]; then cidfile="$cidfile_dir/cid"; fi
container_id=""
docker_pid=""
create_attempted=0
created=0
cleanup_needed=1

cleanup_error() {
  printf 'acessilia-fast-downward-cleanup-error: %s\n' "$*" >&2
}

cleanup_budget_exhausted() {
  local stage=$1
  if [ "$create_attempted" -eq 1 ] && [ "$created" -eq 0 ]; then
    cleanup_error "cleanup budget exhausted $stage for $container; creation result is unknown"
  else
    cleanup_error "cleanup budget exhausted $stage for $container"
  fi
}

# Wait for a child, escalating to SIGKILL if it ignores the cooperative signal.
wait_limited() {
  local pid=$1
  local seconds=$2
  local status=0
  if [ "$seconds" -le 0 ]; then
    kill -KILL "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    return 143
  fi
  # The watcher must not hold the caller's pipes: in ids=$(docker_limited ...)
  # its sleep kept the command substitution open, so every probe cost the
  # whole limit even when Docker answered at once (#1061). It also stops its
  # own sleep when it is cancelled: a sleep in the foreground would outlive
  # the watcher, and probes every 0.1 s would pile them up. The builtin wait
  # is interrupted by the trapped TERM; a plain foreground sleep is not.
  (
    sleeper=""
    trap 'if [ -n "$sleeper" ]; then kill "$sleeper" 2>/dev/null; fi; exit 0' TERM
    sleep "$seconds" & sleeper=$!
    wait "$sleeper"
    kill "$pid" 2>/dev/null || true
    sleep 1 & sleeper=$!
    wait "$sleeper"
    kill -KILL "$pid" 2>/dev/null || true
  ) </dev/null >/dev/null 2>&1 &
  local watcher=$!
  wait "$pid" || status=$?
  kill "$watcher" 2>/dev/null || true
  wait "$watcher" 2>/dev/null || true
  return "$status"
}

# A hanging daemon request must not consume the whole cleanup budget.
docker_limited() {
  local seconds=$1
  shift
  "$@" &
  local pid=$!
  wait_limited "$pid" "$seconds"
}

# 0: present, 1: confirmed absent, 2: could not ask the daemon.
container_present() {
  local seconds=$1
  local ids
  ids=$(docker_limited "$seconds" docker container ls -a \
    --filter "name=^/${container}$" --format '{{.ID}}' 2>/dev/null) || return 2
  [ -n "$ids" ]
}

container_present_id() {
  local seconds=$1 ref=$2
  local ids
  ids=$(docker_limited "$seconds" docker container ls -a --no-trunc \
    --filter "id=$ref" --format '{{.ID}}' 2>/dev/null) || return 2
  [ -n "$ids" ]
}

# "<full id>|<ownership token>" for a name or full ID. A non-zero status means
# the resource is absent or the daemon could not be asked; callers establish
# absence with container_present/container_present_id before using this.
inspect_identity() {
  local seconds=$1 ref=$2
  docker_limited "$seconds" docker inspect \
    --format '{{.Id}}|{{ index .Config.Labels "acessilia.fast-downward.run" }}' \
    "$ref" 2>/dev/null
}

# Resolve a name to a full ID and pin it only when the label proves ownership.
# 0: pinned, 2: cannot verify, 3: another run owns it.
resolve_identity_by_name() {
  local seconds=$1
  local info
  local id
  local owner
  info=$(inspect_identity "$seconds" "$container") || return 2
  id=${info%%|*}
  owner=${info#*|}
  if [ -z "$id" ]; then return 2; fi
  if [ "$owner" != "$run_token" ]; then return 3; fi
  container_id=$id
  return 0
}

# 0: own container present (ID pinned), 1: absent, 2: cannot verify, 3: another run owns it.
container_owned_present() {
  local seconds=2
  local probe=0
  container_present "$seconds" || probe=$?
  if [ "$probe" -eq 1 ]; then return 1; fi
  if [ "$probe" -eq 2 ]; then return 2; fi
  resolve_identity_by_name "$seconds" || return $?
  return 0
}

cleanup() {
  status=$?
  if [ "$cleanup_needed" -eq 1 ]; then
    deadline=$((SECONDS + cleanup_timeout))
    # Stop the client first; include this wait in the same global budget.
    if [ -n "$docker_pid" ]; then
      kill "$docker_pid" 2>/dev/null || true
      remaining=$((deadline - SECONDS))
      if [ "$remaining" -le 0 ]; then
        cleanup_budget_exhausted "while stopping the Docker client"
        kill -KILL "$docker_pid" 2>/dev/null || true
      else
        wait_limited "$docker_pid" 1 || true
      fi
      docker_pid=""
    fi
    # Reconcile only a resource whose ownership label proves it belongs to this
    # run. A name is not ownership: an override may collide with another job.
    while :; do
      remaining=$((deadline - SECONDS))
      if [ "$remaining" -le 0 ]; then
        cleanup_budget_exhausted "before confirming removal"
        break
      fi
      limit=$remaining
      if [ "$limit" -gt 2 ]; then limit=2; fi
      if [ -z "$container_id" ] && [ -n "$cidfile" ] && [ -s "$cidfile" ]; then
        container_id=$(cat "$cidfile")
      fi
      probe=0
      if [ -n "$container_id" ]; then
        container_present_id "$limit" "$container_id" || probe=$?
      else
        container_present "$limit" || probe=$?
      fi
      if [ "$probe" -eq 0 ]; then
        if [ -z "$container_id" ]; then
          resolved=0
          resolve_identity_by_name "$limit" || resolved=$?
          if [ "$resolved" -eq 3 ]; then
            cleanup_error "refusing to remove $container: it belongs to another run"
            break
          elif [ "$resolved" -ne 0 ]; then
            cleanup_error "cannot verify ownership of $container: Docker command failed"
            break
          fi
        else
          info=$(inspect_identity "$limit" "$container_id") || {
            cleanup_error "cannot verify ownership of $container: Docker command failed"
            break
          }
          owner=${info#*|}
          if [ "$owner" != "$run_token" ]; then
            cleanup_error "refusing to remove $container: it belongs to another run"
            break
          fi
        fi
        created=1
        if [ -z "$container_id" ]; then
          cleanup_error "cannot remove $container: no owned container ID was confirmed"
          break
        fi
        remaining=$((deadline - SECONDS))
        if [ "$remaining" -le 0 ]; then
          cleanup_budget_exhausted "after confirming ownership"
          break
        fi
        limit=$remaining
        if [ "$limit" -gt 2 ]; then limit=2; fi
        docker_limited "$limit" docker kill "$container_id" >/dev/null 2>&1 || true
        remaining=$((deadline - SECONDS))
        if [ "$remaining" -le 0 ]; then
          cleanup_budget_exhausted "after docker kill"
          break
        fi
        limit=$remaining
        if [ "$limit" -gt 2 ]; then limit=2; fi
        docker_limited "$limit" docker rm -f "$container_id" >/dev/null 2>&1 || true
      elif [ "$probe" -eq 1 ] && [ "$created" -eq 1 ]; then
        break
      elif [ "$probe" -eq 2 ]; then
        if [ "$SECONDS" -ge "$deadline" ]; then
          cleanup_error "cannot confirm removal of $container: Docker command failed"
          break
        fi
      fi
      if [ "$SECONDS" -ge "$deadline" ]; then
        if [ "$probe" -eq 0 ]; then
          cleanup_error "container $container still exists after ${cleanup_timeout}s"
        elif [ "$probe" -eq 2 ]; then
          cleanup_error "cannot confirm removal of $container: Docker command failed"
        elif [ "$create_attempted" -eq 1 ] && [ "$created" -eq 0 ]; then
          cleanup_error "cannot confirm whether $container was created: cleanup budget exhausted"
        fi
        break
      fi
      sleep 0.1
    done
  fi
  if [ -n "$cidfile" ]; then rm -f "$cidfile" || true; fi
  if [ -n "$cidfile_dir" ]; then rmdir "$cidfile_dir" 2>/dev/null || true; fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Create and start separately: a timeout during create is a distinct state from
# one during the planner, and the cleanup loop above handles both.
create_attempted=1
cid_args=()
if [ -n "$cidfile" ]; then cid_args=(--cidfile "$cidfile"); fi
docker create --rm "${cid_args[@]}" --name "$container" \
  --label "acessilia.fast-downward.run=$run_token" --init \
  --platform linux/amd64 --user "$(id -u):$(id -g)" \
  "${mounts[@]}" -w "$PWD" "$FAST_DOWNWARD_IMAGE" "$@" >/dev/null &
docker_pid=$!
create_status=0
wait "$docker_pid" || create_status=$?
docker_pid=""
if [ "$create_status" -ne 0 ]; then
  cleanup_error "docker create failed with status $create_status"
  exit "$create_status"
fi
created=1
if [ -n "$cidfile" ] && [ -s "$cidfile" ]; then
  container_id=$(cat "$cidfile")
fi

docker start -a "$container" &
docker_pid=$!
status=0
wait "$docker_pid" || status=$?
docker_pid=""

# `docker run` reserves 125 for CLI/daemon errors; `docker start -a` does not
# follow that convention. A non-zero planner exit and an attach/stream failure
# can both return 1. Confirm ownership/absence for ambiguous statuses, and mark
# a surviving container as infrastructure failure instead of a planner result.
if [ "$status" -eq 0 ]; then
  cleanup_needed=0
elif [ "$status" -lt 125 ]; then
  owned=0
  container_owned_present || owned=$?
  if [ "$owned" -eq 0 ] || [ "$owned" -eq 2 ]; then
    cleanup_error "docker start -a returned $status while the container still existed"
    status=125
  else
    cleanup_needed=0
  fi
elif [ "$status" -ge 125 ]; then
  cleanup_error "docker start failed with status $status"
fi
exit "$status"
