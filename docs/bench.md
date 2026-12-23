# Benchmark harness

> Brazilian Portuguese version: [versão pt-BR](bench.pt-br.md)

`python -m scripts.bench` measures page structure extraction. It calls
`document.structure.extract` in Toolbox, converts the response to canonical
form, and writes Markdown. Its scores cover those steps. The 036 and 006
scorecards cover product outputs. Public campaigns and official evaluators
belong in `acessilia-benchmark`.

## Where things live

| Piece | Location | Dataset-specific? |
|---|---|---|
| Metrics (text edit distance, reading order, TEDS, CDM, overall) | `docstruct.evaluation.metrics` | no |
| Page scoring (pairs tables and formulas by order) | `docstruct.evaluation.markdown` | no |
| Local tune/holdout improvement gate | `docstruct.evaluation.holdout` | no |
| Canonical document → benchmark markdown | `docstruct.export.markdown` | no |
| Toolbox payload → canonical document | `scripts/bench/core.py` | no |
| Download, page layout, submission format | `scripts/bench/datasets/<name>.py` | yes |
| Public campaigns, official evaluators, campaign comparisons and Slurm workflows | `acessilia-benchmark` | yes |

The Core metrics are local approximations for tracking changes between runs.
For a number to report publicly, use the benchmark's official evaluator. The
local `scripts.bench compare` is only the Core structure harness's tune/holdout
improvement gate. It is not a parity check, public campaign comparison, or
official benchmark verdict; campaign comparisons belong in
`acessilia-benchmark`.

### Table headers in benchmark markdown

`docstruct.export.markdown` is a benchmark prediction format, not an accessible
output. It keeps provider HTML verbatim; otherwise it renders each table section
exactly as the canonical table AST carries it: `header` becomes `<thead>`,
`body` becomes `<tbody>` and `footer` becomes `<tfoot>`, so a table with only
body rows stays body-only. The accessible exporters (HTML, TXT and the Pandoc
AST behind DOCX/PDF/UA) additionally call `split_header_and_body`, which may
promote a non-blank first body row to a legacy header when the table has no
explicit header, at least two body rows, no row-header column and no explicit
row scope on the first row. Benchmark markdown deliberately does not run that
inference: the markdown is scored
against the parsed structure, and a synthesized header would change what is
scored. If markdown is ever delivered as an accessible artifact, use HTML, TXT,
DOCX or PDF/UA instead (or apply the inference first).
`libs/docstruct/tests/test_markdown_export.py` pins the two behaviours.

## Workflow

The Toolbox must be reachable. The harness configures its SDK clients itself
(`scripts/bench/toolbox.py`), from the environment or `.env`, with the core's
variable names and defaults: `TOOLBOX_BASE_URLS` (else `TOOLBOX_BASE_URL`),
`TOOLBOX_API_KEY`, `TOOLBOX_TIMEOUT_SECONDS`, `TOOLBOX_RETRIES`,
`TOOLBOX_RETRY_BACKOFF_SECONDS`, `TOOLBOX_PROVIDER`, `TOOLBOX_PDF_PROVIDER`,
`TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER` and `TOOLBOX_MATH_PROVIDER`. Formula
enrichment and evaluation call the SDK's atomic clients
(`scripts/bench/formula_chain.py`), without importing the core.

```bash
# 1. Materialize a split locally: var/bench/<dataset>/<split>/data
uv run python -m scripts.bench download --dataset drdocbench --split dev --limit 100

# 2. Run structure extraction and write predictions plus run-manifest.json
uv run python -m scripts.bench run --dataset drdocbench --split dev --run baseline

# 3. Score: report.json, pages.jsonl and drilldown.csv (worst pages first) in the run directory
uv run python -m scripts.bench score --dataset drdocbench --split dev --run baseline

# 4. After a change, run and score again under another name and compare
uv run python -m scripts.bench compare var/bench/drdocbench/dev/baseline var/bench/drdocbench/dev/candidate

# 5. Run the full test split and package its predictions for EvalAI
uv run python -m scripts.bench download --dataset drdocbench --split test
uv run python -m scripts.bench run --dataset drdocbench --split test --run submission
uv run python -m scripts.bench submit --dataset drdocbench --split test --run submission
```

`--root` points at an existing local tree instead of `var/bench/.../data`;
`run` also takes `--sample N`, `--item <id>`, `--provider` and `--save-raw`.
Keep the dataset root separate from the run directory and its predictions.
Each run writes `run-manifest.json` with selected input and reference hashes,
Dr.DocBench submission subjects, Core and package identity, effective Toolbox
configuration, output hashes, per-page status and observed durations. It never
records the API key or raw
document contents in that manifest. The optional `.provider.json` payload is
content and stays with the run artifacts under `BENCH_VAR`.

Predictions and optional raw payloads can contain document content. Restrict
access to `BENCH_VAR` and apply the dataset's retention policy; this harness
does not expire or delete saved artifacts automatically. Keep `--save-raw` off
unless the raw provider response is needed.

For a materialized dataset tree that is not itself the root of a Git checkout,
pass its pinned source commit with `run --dataset-revision`. The value must be a
full 40- or 64-character commit SHA; mutable names such as `main` are rejected.
If no revision is available,
the manifest records that explicitly and `compare`
rejects an accepted verdict;
input hashes still identify the exact local bytes but do not identify their
upstream dataset release. The structure protocol records image media type and
size, declares that Core applies no crop or image transform, and marks any
Toolbox-internal transform as unobserved.

A fresh `run` replaces predictions and records the selection in `pages.txt` for
compatibility. `score` scores the selection in the run manifest, so a
`--sample` run is not scored against the whole split. `score` exits 1 when no
page has ground truth (the `test` split, for instance). `--resume` requires the
same dataset, input and reference hashes, source identity, software, hardware
and effective configuration as the saved run. It verifies output hashes before
reusing a completed page. Endpoint paths are fingerprinted without storing the
path text. If a new response contradicts the reported capability, provider or
model versions of completed pages, the page fails before writing predictions.
Old manifests without endpoint path fingerprints or Dr.DocBench subjects can be
scored for diagnosis. The gate requires both and consistent reported provenance. A
Markdown file without a manifest remains `legacy_unverified`. A completed call
must report its capability and version, provider and version, a `sha256:` hash
of its parameters, and a `model_versions` mapping. That mapping may be empty
for providers such as MinerU, whose version is reported as the provider version.

`run`, `score`, and `submit` take an exclusive lock on the run directory. `compare`
locks both run directories while checking the artifacts and writing the report.
If another process holds a required lock, the command exits with code 1.
Retry after that process exits.

The manifest reports caller-observed Toolbox-call duration, the post-call input
integrity-check duration, and page wall duration (including canonical
conversion and artifact writes). The Toolbox response does not currently expose
the waiting time, cache lookup duration, actual provider attempts/retries or
effective cache policy. When the response includes provenance, each call
records the reported provider and model versions, reported duration and cache
hit separately. On a hit, the reported duration belongs to the cached result.

Scoring computes two Levenshtein distances per page. Without `rapidfuzz`
(installed by the `dev` extra) docstruct falls back to pure Python, which takes
about 20 s for a 3,000-character page.

`report.json` records expected, executed, failed and scorable coverage for each
local metric. `compare` applies the improvement gate of
`docstruct.evaluation.holdout`:
the split is per document (1/3 held out), and a candidate is accepted only if it
gains on tune, does not lose on holdout and no metric drops beyond the
tolerance. It exits 1 when the candidate is rejected, including when one of the
subsets has no scorable pages (too small a sample) or when gate-metric coverage
differs between the runs. Values that cannot be computed are printed as `null`.

The local evaluator v4 pairs tables and display formulas by appearance.
TEDS and CDM measure extraction on pages whose references contain the
corresponding element. Each unmatched element contributes zero, including when
a page omits only part of the reference. The per-page denominator counts valid
pairs plus unmatched elements. On pages without a reference table or formula,
the corresponding specificity metric is 100 if no such element was predicted
and zero if one or more were predicted. Table specificity uses the gate's
regression tolerance in both subsets and is excluded from the Overall. CDM
and formula specificity are diagnostic. Local TEDS ignores cell spans and
local CDM compares bags of tokens. Rescore both runs offline for evaluator
v4. The gate requires structure protocol `toolbox-structure@2`, which
disables remote formula enrichment.

The comparison is written to `comparison.json` and records whether compatibility
allowed the improvement gate to run. A comparison is rejected when either run
lacks a completed, artifact-verified manifest, or the dataset revision, selection, references,
unit, scoring protocol or gate-metric coverage differs. Diagnostic metric
coverage appears in `metric_coverage_differences`. The report compares observed
provider and model identity in `environment_differences` alongside software,
hardware and effective configuration. Each score report binds its page rows
to the exact prediction and reference hashes read during scoring. If a resume
regenerates the predictions, rescore the run before comparing. Duplicate
item/page IDs invalidate a comparison.

`submit` packages verified predictions from a completed run covering the full
local split and publishes the ZIP atomically. Replacing a run or regenerating
its predictions removes the previous ZIP.

Run state is checkpointed every 16 pages. Cancellation and producer-identity
failures checkpoint immediately; a forced process termination can cause up to
15 recent pages to be retried. Their unverified prediction files are not
accepted as completed results.

Use an isolated environment for runs. A shared gateway requires an admission
policy, an execution window and a stop condition.

## Compatibility adapter and migration

The pinned Benchmark adapter (`810c748`) uses a compatibility factory in
`backend/tools/toolbox_client.py`. For new Core callers, use
`acessilia_core.toolbox.toolbox_client.make_toolbox_client` with an explicit
`ToolboxConfig`.

[ADR-0042](adr/0042-benchmark-adapter-compatibility.md) proposes the temporary
exception and its exit criteria. Migration follows the accepted Core package
and SDK boundaries in [ADR-0016](adr/0016-core-package.md) and
[ADR-0018](adr/0018-core-uses-sdk-public-api.md). Benchmark maintainers own
the external adapter migration.

## On a Slurm cluster

`scripts/bench/slurm/` has three jobs; each sources `env.sh`, which needs `WS`
(the workspace that holds `repos/acessilia`, `repos/acessilia-toolbox` and
`data/`) and keeps every cache and run under it (`BENCH_VAR=$WS/bench`).
Submit from `$WS` and pass the partition with `-p`.
These existing jobs are compatibility tooling for isolated local runs; public
campaign execution and official reporting belong in `acessilia-benchmark`.

| Job | What |
|---|---|
| `setup.sbatch` | Toolbox, docling-serve and MinerU venvs and models, this repo's venv; optionally a HuggingFace dataset snapshot (`HF_DATASET`, `HF_PATTERN`, `DATASET_DIR`) |
| `bench.sbatch` | reserves job-derived ports on the node, starts the provider (`PROVIDER=docling\|mineru`) and the Toolbox, then runs `scripts.bench run --resume` and scores a successful run when `SCORE=1` |
| `eval_official.sbatch` | validates and snapshots each completed full-split run under lock, then scores it with `$WS/repos/DrDocBench` (`CONFIG` is the evaluator config; `cdm_env.sh` for CDM) |

`bench.sbatch` uses `flock` to reserve ports among jobs in the same workspace
on the same node. It fails before starting services if the port slot is
reserved or a required port is already listening. On cancellation, it waits
for the Python process to save its checkpoint. Score failures fail the job.

Each official evaluation writes raw outputs to its own directory under
`official/`. Before publishing `official_metric_result.json`, the job
reacquires the run lock and verifies that the current run and its artifacts
still match the evaluated snapshot. The result includes the run ID and the
snapshot and file inventory hashes in `acessilia_snapshot`. Replacing the run
or regenerating its predictions invalidates the shared result.

The local Toolbox port can change between jobs. Resuming the same `RUN` still
requires the same Toolbox commit, tracked changes, provider configuration and
other run identity fields. If Git cannot verify the Core source identity, the
harness stops before reusing any run artifacts. The manifest also captures
installed package versions in the Toolbox and provider environments, hashes of
effective provider configuration after the job sets its environment and before
services start, local model file inventory metadata for the selected provider
(`DOCLING_ARTIFACTS_PATH` for Docling or `models-dir` for MinerU), and CPU/GPU
models and GPU driver versions when available.
Large model weights are not content-hashed. For a materialized dataset, set
`DATASET_REVISION` to the full source commit SHA so the job can record it for
comparison. When the dataset root is a Git checkout, any explicit revision
must match its current commit.

```bash
cd $WS
sbatch -p <partition> -c 8 --mem 32G --time 04:00:00 --job-name mineru-dev \
  --export=ALL,WS=$PWD,DATASET=drdocbench,ROOT=$PWD/data/drdocbench/dev,RUN=mineru,PROVIDER=mineru,DATASET_REVISION=$DATASET_REVISION \
  repos/acessilia/scripts/bench/slurm/bench.sbatch
```

## Adding a dataset

Write `scripts/bench/datasets/<name>.py` with a class that implements
`scripts.bench.datasets.base.Dataset`, and register it in
`scripts/bench/datasets/__init__.py`:

- `download(split, root, limit)` writes the split under `root`;
- `pages(root)` returns a `BenchPage` per page (image, ground-truth markdown
  path, metadata the submission needs);
- `build_submission(pages, predictions, out)` packages a run.

Predictions and scoring are shared: when the dataset's ground truth is not
markdown, convert it to markdown in `download` so that `score` applies as is.

## Dataset references

Cases 036 and 006 use `references/manifest.csv` v1.2.0. CI verifies the
revision and digest in the [Dataset lock](../scripts/bench/dataset.lock.json).
Use `--dataset` or `ACESSILIA_TEST_DATASET_DIR` to select another checkout
or export. When a revision declares the versioned layout, its manifest and
required references must be valid.

Scorecards record the task, page and object scope, the criteria and the
reference identity. An export verified against the lock records the SHA in
`expected_revision`. Reports distinguish missing artifacts, execution
failures and criteria without evaluation. See [ADR-0043](adr/0043-dataset-reference-contract.md)
for the contract.

## Math reference case

`python -m scripts.bench.math_case` scores outputs for
`velocidade-instantanea.pdf` (Dataset case 036). References in
`references/math/036/` cover display formulas, inline math, table headers
and cells, and selected text, structure and speech rules. The speech rules
check lexical markers and leave full verbalization quality unevaluated.

```bash
# Process the PDF through the core, then score it (Toolbox and model provider needed)
uv run python -m scripts.bench.math_case run --out var/bench/math-reference/<run>

# Evaluate display formulas with the atomic capabilities (Toolbox only, no core)
uv run python -m scripts.bench.math_case formulas --out var/bench/math-reference/<run>

# Score outputs you already have: the canonical document JSON and the TXT,
# optionally the PDF/UA (needs pdftotext)
uv run python -m scripts.bench.math_case score --canonical doc.json --txt doc.txt --pdf-ua doc.pdf_ua.pdf
```

`formulas` recognizes with `math.recognize@2`. Its provider is
`--recognize-provider`, else `TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER`, else the
SDK's default, and the run's configuration records the one used. A provider
that does not serve version 2 fails with the Toolbox's typed error; the harness
never switches to another one. A Toolbox error does not fail the command: the
result is partial, the formula keeps the extractor's text and records the error,
`technical_warnings` lists it, and the exit code is still 0. Unless the Toolbox
only refused that input, the remaining formulas are skipped and marked
`skipped_after_outage`.
`TOOLBOX_MATH_RECOGNIZE_PROVIDER` selects the
provider of version 1, which the harness does not call.

The dataset clone is read from `tests/dataset` or `ACESSILIA_TEST_DATASET_DIR`.
The scorecard (`scorecard.md`, `scorecard.json`) reports:

- display formulas, paired with the ground truth on the same page: CDM, the
  recall of structural tokens (`\frac`, `^`, `_`, `\lim`, `\mathbb`...), MathML,
  spoken form and where the LaTeX came from (`extractor`, `math.recognize`,
  `vision`). The structure recall is the number to watch: a formula flattened
  from the PDF text layer keeps its letters, so its bag-of-token CDM stays
  high, but it loses every structural token;
- inline expressions and table headers/cells delivered as math;
- the text, structure and speech checks, with each failure listed.

With `--pdf-ua` (and with `run`, unless `--no-pdf-ua`) the text checks run on both outputs
and the auto-numbered-headings check is added, so the scorecard starts with
the outputs it scored: compare two scorecards only when that row matches.

A PR that changes how math, text repair or structure reach the outputs pastes
the scorecard before and after in its description. `tests/test_math_case_e2e.py`
(`-m e2e`) runs the case and locks what already passes.

### Parity of a change that should not alter the output

`compare` checks two outputs of the case field by field, for a refactoring
that must leave them as they were (ADR-0017's parity of the formula chain):

```bash
uv run python -m scripts.bench.math_case compare base/canonical.json candidate/canonical.json --out var/bench/math-reference/<compare>
```

It compares every formula's LaTeX, MathML, spoken form, recognition method,
text agreement, text layer and equation number; the text and inline
expressions of each block, tables included; each table's shape and cells; the
block structure; and the technical warnings. It exits with 1 on a difference.
Its JSON and Markdown reports identify the parity gate. The slide-case
comparison for 006 is diagnostic only and does not automatically accept or
reject a candidate.

What a vision model wrote may differ between any two runs, so it is listed
apart and does not fail the comparison:
- the LaTeX of a formula it read, and what the core derives from that LaTeX
  (MathML, spoken form, text agreement, equation number) only when the LaTeX
  itself differs;
- a picture's description that the picture stage marks as the model's
  (`vision_description_complete`, `vision_confidence`);
- a table the data agent read again from its image (`table_review`).

Everything else counts, even when a vision model's answer caused it: the
recognition method, a fallback alt text, the block structure (a formula the
model took for a picture) and the technical warnings. Inspect those. Run the
base twice to see how much varies on its own.

The core and the Toolbox cache results by the source's hash, not by the code
that produced them, so each run needs a source no run has seen: append a
comment after `%%EOF` (a PDF reader ignores it). The case lives in
acessilia-dataset's `main` branch (`input/math-reference/`); point
`ACESSILIA_TEST_DATASET_DIR` at a checkout of it, since a worktree of this
repository has no `tests/dataset`.

```bash
export ACESSILIA_TEST_DATASET_DIR=/path/to/acessilia-dataset   # on its main branch
for run in base candidate; do
  cp "$ACESSILIA_TEST_DATASET_DIR/input/math-reference/velocidade-instantanea.pdf" "/tmp/036-$run.pdf"
  printf '%% %s %s\n' "$run" "$(date +%s)" >> "/tmp/036-$run.pdf"
done
# In a checkout of each commit (git worktree add ../base <commit>):
uv run python -m scripts.bench.math_case run --pdf /tmp/036-base.pdf --out var/bench/math-reference/base
```

## Presentation reference case

`python -m scripts.bench.slide_case` uses `references/presentation/006/`
to score TXT or PDF/UA output for the 42 slides of case 006. It covers text,
images, tables, formulas and selected structure and output-safety checks.

```bash
# Score the TXT or PDF/UA a job delivered (PDF/UA needs pdftotext)
uv run python -m scripts.bench.slide_case score --pdf-ua 006.pdf_ua.pdf --out var/bench/slides/<run>
uv run python -m scripts.bench.slide_case score --txt 006.txt --out var/bench/slides/<run>

# The slides that got worse between two outputs
uv run python -m scripts.bench.slide_case compare base.pdf_ua.pdf candidate.pdf_ua.pdf
```

The scorecard splits the output into one section per slide heading and checks
every object inside its slide: text passages, the terms a picture's
description must hold, table headers and rows whole and in order, formulas,
and the forbidden patterns. A table row the layout interleaves may still be
found in the PDF/UA's content-stream order, and the report counts those
separately. Like the other cases, the numbers track deltas between runs.

The text reader checks slide content, forbidden patterns and titles. Table
dimensions, object semantics and cache behavior are outside this scorecard's
scope. For partial selections, deck title and total slide count remain
unevaluated. Comparison requires compatible references, criteria, protocol
and scope. To compare TXT with PDF/UA, pass
`--cross-format-method pdftotext-layout-raw-v1`.

## Historical comparator

`scripts/compare_pipelines.py` uses `historical-heuristic-v1` and the
[versioned fixtures](../tests/fixtures/pipeline-comparison/manifest.json).
Its verdict compares token sets and block counts. Use the matching Dataset
inputs. The report credits the historical source when the fixture hash
matches the manifest. A failure in single-file mode writes a diagnostic
report and exits with status 1.

## Dr.DocBench experiment snapshot

The shared-task experiment code (fusion variants, Slurm jobs, frozen replay)
is preserved at the tag `drbench-2026-snapshot`: what each script did and where
its algorithm went is in [CODE.md](drbench/experiments/CODE.md), and how to run
it in the [runbook](drbench/experiments/RUNBOOK.md).
