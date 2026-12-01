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
# Keep the container name so a timeout can stop the daemon-side container even
# after the docker client is gone (the client's process group does not own it).
container="acessilia-fd-$(date +%s)-$$-${RANDOM}"
docker_pid=""

cleanup() {
  status=$?
  docker kill "$container" >/dev/null 2>&1 || true
  if [ -n "$docker_pid" ]; then
    kill "$docker_pid" 2>/dev/null || true
    wait "$docker_pid" 2>/dev/null || true
  fi
  # The container may have appeared after the first kill; remove it if so.
  docker rm -f "$container" >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT
trap 'exit 143' INT TERM

docker run --rm --name "$container" --init --platform linux/amd64 \
  --user "$(id -u):$(id -g)" "${mounts[@]}" -w "$PWD" "$FAST_DOWNWARD_IMAGE" "$@" &
docker_pid=$!
status=0
wait "$docker_pid" || status=$?
exit "$status"
