#!/bin/bash
# Score a Dr.DocBench run with the official evaluator ($WS/repos/DrDocBench,
# one-page windows). CONFIG is the evaluator's end-to-end config, e.g. the
# no-CDM one of the experiments (end2end_nocdm.yaml, kept in the evaluator fork
# marcospaulo429/DrDocBench); for CDM, install TeX Live under $OPT and source
# cdm_env.sh first.
# Submit from $WS:
#   sbatch -p <partition> --export=ALL,WS=$PWD,ROOT=$PWD/data/drdocbench/dev,RUNS="docling-v1 mineru-v1",CONFIG=<yaml>[,SPLIT=dev] \
#     repos/acessilia/scripts/bench/slurm/eval_official.sbatch
#SBATCH --job-name=bench-eval-official
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G
#SBATCH --time=01:30:00
#SBATCH --output=logs/slurm/%x_%j.log
set -euo pipefail
source "$WS/repos/acessilia/scripts/bench/slurm/env.sh"
: "${ROOT:?}"; : "${RUNS:?}"; : "${CONFIG:?evaluator config yaml}"
SPLIT=${SPLIT:-dev}
EVAL=$WS/repos/DrDocBench
CONFIG=$(realpath -- "$CONFIG")

VENV=$EVAL/.venv
if [[ ! -x $VENV/bin/python ]]; then
  uv venv --python 3.12 "$VENV"
  uv pip install --python "$VENV/bin/python" \
    "apted==1.0.3" "beautifulsoup4==4.11.1" "evaluate==0.4.3" "func-timeout==4.3.5" \
    "Levenshtein==0.25.1" "loguru==0.7.2" "lxml" "matplotlib" "nltk==3.9.1" \
    "numpy<2" "pandas" "Pillow" "pylatexenc==2.10" "PyYAML==6.0.2" "scipy" \
    "tabulate==0.9.0" "tqdm" "rapidfuzz" "mmeval" "scikit-image" || { echo "PIP FAILED"; exit 1; }
fi

read -r -a RUN_NAMES <<< "$RUNS"
for r in "${RUN_NAMES[@]}"; do
  if [[ $r == */* || $r == "." || $r == ".." ]]; then
    echo "invalid run name: $r" >&2
    exit 2
  fi
  RUN_DIR=$BENCH_VAR/drdocbench/$SPLIT/$r
  echo "[$(date +%T)] === $r"
  (cd "$WS/repos/acessilia" && uv run --frozen python -m scripts.bench.slurm.official_evaluation \
      "$ROOT" "$RUN_DIR" "$SPLIT" "$VENV/bin/python" \
      "$EVAL/tools/multipage_pdf_validation.py" "$CONFIG" \
      2>&1 | tail -60)
done
echo "[$(date +%T)] done"
