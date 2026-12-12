#!/bin/bash
# Run the core on a dataset with scripts.bench. The provider and the Toolbox
# run INSIDE the job, on ports derived from the job id, so several jobs can
# share a node. Re-submitting the same RUN resumes where it stopped.
# Submit from $WS:
#   sbatch -p <partition> -c 8 --mem 32G --time 04:00:00 --job-name X \
#     --export=ALL,WS=$PWD,DATASET=drdocbench,ROOT=$PWD/data/drdocbench/dev,RUN=docling-v1,PROVIDER=docling[,DATASET_REVISION=<commit>,SPLIT=dev,SAMPLE=20,SCORE=1] \
#     repos/acessilia/scripts/bench/slurm/bench.sbatch
#SBATCH --signal=B:SIGUSR1@300
#SBATCH --output=logs/slurm/%x_%j.log
set -uo pipefail
source "$WS/repos/acessilia/scripts/bench/slurm/env.sh"

: "${DATASET:?}"; : "${ROOT:?}"; : "${RUN:?}"; : "${PROVIDER:?docling|mineru}"
SPLIT=${SPLIT:-dev}; SAMPLE=${SAMPLE:-}; SCORE=${SCORE:-1}
HEALTH_TIMEOUT=${HEALTH_TIMEOUT:-600}
TB=$WS/repos/acessilia-toolbox; ACC=$WS/repos/acessilia

# The service port is job-specific. Identify the local deployment by its
# source and provider configuration so a new job can reuse verified pages.
toolbox_identity=$(
  cd "$TB" || exit 1
  {
    git rev-parse HEAD &&
      git diff --no-ext-diff --no-textconv --binary HEAD &&
      sha256sum < "$TOOLBOX_PROVIDERS_CONFIG"
  } | sha256sum
) || exit 1
export BENCH_SLURM_TOOLBOX_SHA256=${toolbox_identity%% *}
B=$(( (SLURM_JOB_ID % 100) * 10 ))
DOCLING_PORT=$((5001 + B)); MINERU_PORT=$((5002 + B)); TOOLBOX_PORT=$((8002 + B))
export DOCLING_SERVE_URL=http://localhost:$DOCLING_PORT
export MINERU_SERVE_URL=http://localhost:$MINERU_PORT
export TOOLBOX_BASE_URL=http://localhost:$TOOLBOX_PORT
export TOOLBOX_BASE_URLS=
export TOOLBOX_PROVIDER=$PROVIDER
export TOOLBOX_TIMEOUT_SECONDS=3600
export NO_PROXY="localhost,127.0.0.1,${no_proxy:-${NO_PROXY:-}}"
export no_proxy=$NO_PROXY
if [[ -z "${CUDA_VISIBLE_DEVICES:-}" || -z "${SLURM_JOB_GPUS:-}" ]]; then
  export CUDA_VISIBLE_DEVICES="" DOCLING_DEVICE=cpu MINERU_DEVICE_MODE=cpu
  echo "DEVICE=cpu"
else
  echo "DEVICE=gpu CUDA_VISIBLE_DEVICES=$CUDA_VISIBLE_DEVICES"
fi
export OMP_NUM_THREADS=${SLURM_CPUS_PER_TASK:-8} DOCLING_NUM_THREADS=${SLURM_CPUS_PER_TASK:-8}
export DOCLING_SERVE_ENABLE_UI=0 DOCLING_SERVE_ENG_LOC_NUM_WORKERS=1 MINERU_MODEL_SOURCE=local
# Resolve relative provider paths from the directory where services will run.
BENCH_SLURM_DEPLOYMENT_JSON=$(
  cd "$TB" && .venv/bin/python "$ACC/scripts/bench/slurm/deployment_identity.py" "$TB" "$PROVIDER"
) || exit 1
export BENCH_SLURM_DEPLOYMENT_JSON

case "$PROVIDER" in
  docling) PROVIDER_PORT=$DOCLING_PORT ;;
  mineru) PROVIDER_PORT=$MINERU_PORT ;;
  *) echo "unknown PROVIDER=$PROVIDER"; exit 2 ;;
esac
# Jobs on a node can have the same port slot when their IDs differ by 100.
node=${SLURMD_NODENAME:-$(hostname)}
exec {PORT_LEASE}>"$WS/logs/slurm/.ports_${node}_${TOOLBOX_PORT}.lock" || exit 1
if ! flock -n "$PORT_LEASE"; then
  echo "Port slot $TOOLBOX_PORT is reserved by another benchmark on $node" >&2
  exit 1
fi
for port in "$PROVIDER_PORT" "$TOOLBOX_PORT"; do
  if ( : > "/dev/tcp/127.0.0.1/$port" ) 2>/dev/null; then
    echo "Port $port already has a listener on $node" >&2
    exit 1
  fi
done

(cd "$ACC" && uv sync --frozen --inexact) || exit 1
echo "JOB=$SLURM_JOB_ID DATASET=$DATASET SPLIT=$SPLIT RUN=$RUN PROVIDER=$PROVIDER ROOT=$ROOT"
echo "acessilia=$(git -C "$ACC" rev-parse --short HEAD) toolbox=$(git -C "$TB" rev-parse --short HEAD)"

PIDS=(); CHILD=; STOP=0; FORWARDED=0; WAIT_INTERRUPTED=0
cleanup() {
  for p in "${PIDS[@]:-}"; do [[ -n "$p" ]] && kill "$p" 2>/dev/null; done
  sleep 3; for p in "${PIDS[@]:-}"; do [[ -n "$p" ]] && kill -9 "$p" 2>/dev/null; done
}
stop_child() {
  if [[ -n "$CHILD" ]] && (( ! FORWARDED )); then
    FORWARDED=1
    kill -TERM "$CHILD" 2>/dev/null
  fi
}
on_signal() {
  WAIT_INTERRUPTED=1
  (( STOP )) && return
  STOP=1
  echo "[$(date -u +%T)] signal received, stopping (resubmit to resume)"
  stop_child
}
run_child() {
  local rc
  FORWARDED=0
  "$@" {PORT_LEASE}>&- &
  CHILD=$!
  if (( STOP )); then stop_child; fi
  while :; do
    WAIT_INTERRUPTED=0
    wait "$CHILD"; rc=$?
    # A trapped signal can interrupt wait while the child is saving its checkpoint.
    if (( ! WAIT_INTERRUPTED || rc <= 128 )); then break; fi
  done
  CHILD=
  return "$rc"
}
trap on_signal SIGUSR1 SIGTERM SIGINT
trap cleanup EXIT

SVCLOG=$WS/logs/slurm/${SLURM_JOB_NAME}_${SLURM_JOB_ID}
cd "$TB" || exit 1
case "$PROVIDER" in
  docling) .venv-docling/bin/docling-serve run --host 0.0.0.0 --port "$DOCLING_PORT" {PORT_LEASE}>&- > "${SVCLOG}_docling.log" 2>&1 &
           PROV_URL=$DOCLING_SERVE_URL/health ;;
  mineru)  .venv-mineru/bin/mineru-api --host 0.0.0.0 --port "$MINERU_PORT" {PORT_LEASE}>&- > "${SVCLOG}_mineru.log" 2>&1 &
           PROV_URL=$MINERU_SERVE_URL/openapi.json ;;
esac
PROVIDER_PID=$!
PIDS+=("$PROVIDER_PID")
.venv/bin/uvicorn acessilia_toolbox.api.app:create_app --factory --host 0.0.0.0 --port "$TOOLBOX_PORT" \
    {PORT_LEASE}>&- > "${SVCLOG}_toolbox.log" 2>&1 &
TOOLBOX_PID=$!
PIDS+=("$TOOLBOX_PID")

wait_health() {
  local url=$1 timeout=$2 pid=$3 started=$SECONDS
  while (( SECONDS - started < timeout )); do
    (( ! STOP )) || return 130
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "Process $pid exited before becoming healthy: $url" >&2
      return 1
    fi
    if curl --max-time 5 -sf -o /dev/null "$url" && kill -0 "$pid" 2>/dev/null; then
      echo "[$(date -u +%T)] healthy: $url ($((SECONDS - started))s)"
      return 0
    fi
    sleep 5
  done
  echo "health timeout: $url" >&2
  return 1
}
wait_health "$PROV_URL" "$HEALTH_TIMEOUT" "$PROVIDER_PID" || exit $?
wait_health "$TOOLBOX_BASE_URL/v1/health" 120 "$TOOLBOX_PID" || exit $?
(( ! STOP )) || exit 130
kill -0 "$PROVIDER_PID" "$TOOLBOX_PID" 2>/dev/null || exit 1

cd "$ACC" || exit 1
# Start Python directly so the job signal reaches the process writing checkpoints.
BENCH=("${UV_PROJECT_ENVIRONMENT:-.venv}/bin/python" -m scripts.bench)
RUN_ARGS=(run --dataset "$DATASET" --split "$SPLIT" --root "$ROOT" --run "$RUN"
          --provider "$PROVIDER" --resume)
if [[ -n "${SAMPLE:-}" ]]; then RUN_ARGS+=(--sample "$SAMPLE"); fi
if [[ -n "${DATASET_REVISION:-}" ]]; then RUN_ARGS+=(--dataset-revision "$DATASET_REVISION"); fi
run_child "${BENCH[@]}" "${RUN_ARGS[@]}"; rc=$?
echo "[$(date -u +%T)] run exit=$rc"
if (( ! STOP && rc == 0 )) && [[ "$SCORE" == 1 ]]; then
  run_child "${BENCH[@]}" score --dataset "$DATASET" --split "$SPLIT" --root "$ROOT" --run "$RUN"
  rc=$?
fi
exit $rc
