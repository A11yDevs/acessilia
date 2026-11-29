# Benchmark harness

> Brazilian Portuguese version: [versão pt-BR](bench.pt-br.md)

`python -m scripts.bench` runs the core on a document-parsing dataset, scores
the result and compares runs. It is how the core's structure extraction is
measured on Dr.DocBench, and how it will be measured on OmniDocBench and later
datasets.

## Where things live

| Piece | Location | Dataset-specific? |
|---|---|---|
| Metrics (text edit distance, reading order, TEDS, CDM, overall) | `docstruct.evaluation.metrics` | no |
| Page scoring (pairs tables and formulas by order) | `docstruct.evaluation.markdown` | no |
| Tune/holdout acceptance | `docstruct.evaluation.holdout` | no |
| Canonical document → benchmark markdown | `docstruct.export.markdown` | no |
| Toolbox payload → canonical document | `scripts/bench/core.py` | no |
| Download, page layout, submission format | `scripts/bench/datasets/<name>.py` | yes |

The metrics are local approximations for tracking deltas between runs. For a
number you report, run the benchmark's official evaluator on the predictions.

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
`TOOLBOX_MATH_RECOGNIZE_PROVIDER` and `TOOLBOX_MATH_PROVIDER`. Formula
enrichment and evaluation call `acessilia_sdk.operations.formula` directly,
without importing the core.

```bash
# 1. Materialize a split locally: var/bench/<dataset>/<split>/data
uv run python -m scripts.bench download --dataset drdocbench --split dev --limit 100

# 2. Run the core: var/bench/<dataset>/<split>/<run>/predictions/<item>.md (+ .blocks.json)
uv run python -m scripts.bench run --dataset drdocbench --split dev --run baseline

# 3. Score: report.json, pages.jsonl and drilldown.csv (worst pages first) in the run directory
uv run python -m scripts.bench score --dataset drdocbench --split dev --run baseline

# 4. After a change, run and score again under another name and compare
uv run python -m scripts.bench compare var/bench/drdocbench/dev/baseline var/bench/drdocbench/dev/candidate

# 5. Package a run for the benchmark (Dr.DocBench: EvalAI submission.zip)
uv run python -m scripts.bench submit --dataset drdocbench --split test --run baseline
```

`--root` points at an existing local tree instead of `var/bench/.../data`;
`run` also takes `--sample N`, `--item <id>`, `--provider` and `--save-raw`.
`run` replaces the run's previous predictions and records the pages it covered
in `pages.txt`; `score` scores only those pages, so a `--sample` run is not
scored against the whole split. `score` exits 1 when no page has ground truth
(the `test` split, for instance). `--resume` continues an interrupted run
instead: earlier predictions stay and `pages.txt` keeps covering every page the
selection included.

Scoring computes two Levenshtein distances per page. Without `rapidfuzz`
(installed by the `dev` extra) docstruct falls back to pure Python, which takes
about 20 s for a 3,000-character page.

`compare` applies the acceptance criterion of `docstruct.evaluation.holdout`:
the split is per document (1/3 held out), and a candidate is accepted only if it
gains on tune, does not lose on holdout and no metric drops beyond the
tolerance. It exits 1 when the candidate is rejected, including when one of the
subsets has no scorable pages (too small a sample) and when a metric scored in
the base has no value in the candidate (for example, it stopped emitting
tables): the metric would otherwise leave the mean and count as a gain. Values
that cannot be computed are printed as `null`.

A metric that disappears only on some pages still leaves those pages out of
its mean; in `drilldown.csv` that component is blank on those pages.

## On a Slurm cluster

`scripts/bench/slurm/` has three jobs; each sources `env.sh`, which needs `WS`
(the workspace that holds `repos/acessilia`, `repos/acessilia-toolbox` and
`data/`) and keeps every cache and run under it (`BENCH_VAR=$WS/bench`).
Submit from `$WS` and pass the partition with `-p`.

| Job | What |
|---|---|
| `setup.sbatch` | Toolbox, docling-serve and MinerU venvs and models, this repo's venv; optionally a HuggingFace dataset snapshot (`HF_DATASET`, `HF_PATTERN`, `DATASET_DIR`) |
| `bench.sbatch` | starts the provider (`PROVIDER=docling\|mineru`) and the Toolbox inside the job, on ports derived from the job id, then `scripts.bench run --resume` and `score`; resubmitting the same `RUN` resumes |
| `eval_official.sbatch` | builds the official evaluator's one-page tree for each run in `RUNS` and scores it with `$WS/repos/DrDocBench` (`CONFIG` is the evaluator config; `cdm_env.sh` for CDM) |

```bash
cd $WS
sbatch -p <partition> -c 8 --mem 32G --time 04:00:00 --job-name mineru-dev \
  --export=ALL,WS=$PWD,DATASET=drdocbench,ROOT=$PWD/data/drdocbench/dev,RUN=mineru,PROVIDER=mineru \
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

## Math reference case

`python -m scripts.bench.math_case` scores one whole document instead of a
page dataset: `velocidade-instantanea.pdf` (id `036` in
[acessilia-dataset](https://github.com/A11yDevs/acessilia-dataset), under
`input/math-reference/`), a five-page pdfTeX calculus handout with inline and
display math, a numbered equation and math in table headers. Its ground truth
lists the expected LaTeX of every formula (`ground_truth.csv`) and the text,
structure and speech checks formulas do not cover (`expectations.json`).

```bash
# Process the PDF through the core, then score it (Toolbox and model provider needed)
uv run python -m scripts.bench.math_case run --out var/bench/math-reference/<run>

# Evaluate display formulas directly via the SDK's formula_chain operation (Toolbox only, no core)
uv run python -m scripts.bench.math_case formulas --out var/bench/math-reference/<run>

# Score outputs you already have: the canonical document JSON and the TXT,
# optionally the PDF/UA (needs pdftotext)
uv run python -m scripts.bench.math_case score --canonical doc.json --txt doc.txt --pdf-ua doc.pdf_ua.pdf
```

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

`python -m scripts.bench.slide_case` scores the accessible outputs of
`006.pdf`, a 42-slide chemistry deck (id `006` in
[acessilia-dataset](https://github.com/A11yDevs/acessilia-dataset), under
`input/presentation-reference/`). The ground truth lists the text, pictures,
tables and formulas expected on each slide; `expectations.json` holds the
slide count, the deck and slide titles, and the patterns that must never reach
a reader (an undescribed picture, folded labels, raw LaTeX, a collapsed table
row, text read across two slides). The input copy in
`tests/fixtures/presentations/grandezas-e-medidas-42pgs.pdf` is byte-identical
to the dataset's.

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

The reference is the audited dataset revision `8e51a1f` (acessilia-dataset#12):
304 annotations, 292 evaluable by the legacy scorer. The scorer does not yet
consume `audit.chart_data`, `audit.table_semantics`, `audit.object_associations`
or the twelve `table` objects; its results are lexical/structural proxies, not
semantic approval. `tests/test_slide_case_e2e.py` is a manual/slow case
(`CORE_SLIDE_CASE=1`) against the deployed core, pinned by dataset and PDF
hashes; it applies per-format regression floors and tracks the known product
gaps in #868, #869 and #870. See
[tests/README.md](../tests/README.md#end-to-end-tests).

## Dr.DocBench experiment snapshot

The shared-task experiment code (fusion variants, Slurm jobs, frozen replay)
is preserved at the tag `drbench-2026-snapshot`: what each script did and where
its algorithm went is in [CODE.md](drbench/experiments/CODE.md), and how to run
it in the [runbook](drbench/experiments/RUNBOOK.md).
