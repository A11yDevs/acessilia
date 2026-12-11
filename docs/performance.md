# Performance baseline — Core 0.3.0 viability slice

> A Brazilian Portuguese translation is available in
> [performance.pt-br.md](performance.pt-br.md).

This is the phase-0 record of [issue #370](https://github.com/A11yDevs/acessilia/issues/370),
scoped to the viability slice of Core 0.3.0. It adds **instrumentation and a
reproducible method**: the service now records what each phase of a job spent,
the repository records which documents a baseline measures, and the commands
below repeat the measurement. It changes no behaviour: the same pipeline runs,
with extra records in the log file.

The choices the issue left open are decided as follows:

| Decision | Choice | Why |
|---|---|---|
| Where the numbers live | Structured log lines for the per-stage and per-cache numbers; `GET /api/v1/metrics` for the queue and model calls | The endpoint already exists and is owned by [ADR-0034](../adr/0034-model-call-admission-metrics.md); stages and cache have no wider surface than their own log |
| Where the corpus lives | Metadata (identifier, hash, page count) in this repository | No user document and no dataset copy is stored here |
| SLOs | None | A target is set only after a baseline exists, and that is later work (#238) |
| Optimization, load campaigns, profiling | Out of scope | This slice only makes a measurement repeatable |

This document does not extend ADR-0034: it reads the endpoint it defines. The
wider workstream stays in #238, and the alerting side shares this
instrumentation with [#349](https://github.com/A11yDevs/acessilia/issues/349).

## What is recorded

`acessilia_core.telemetry` writes one JSON object per line through the log the
service already has (`acessilia_core.logger`), at `DEBUG`: the daily file sink
keeps `DEBUG` always, so a baseline is measured from `logs/bot_<date>.log`
without raising what an operator sees on stderr. There is no counter, no
public function and no state in production code.

| `event` | Written by | Fields |
|---|---|---|
| `stage` | `backend/service.py` (`job`, `cache_lookup`, `pipeline`, `canonical`, `cache_store`) and `backend/api/worker.py` (`export`, `audit`, `audio`, `package`) | `stage`, `duration_ms`, `outcome` (`ok`, `error`, `cancelled`, `skipped`), `task_id`, and the phase's own `bytes`, `page_count`, `provider`, `cache_hit`, `format` |
| `cache` | `backend/services/cache.py`, per lookup and per store | `phase`, `layer` (`processing` for a document, `region` for one region image), `outcome` (`hit`, `miss`, `expired`, `error`, `stored`, `failed`), `cache_hit`, `lookup_ms` or `store_ms`, `bytes` |

A record omits a field it does not know instead of guessing: a `stage` that
failed before the pipeline knew the page count carries no `page_count`.

Per job, the vocabulary the issue asks for is therefore complete: `task_id` on
every `stage`, `stage` and `duration_ms` on every `stage`, `page_count` and
`bytes` on the `pipeline` and `job` records, `provider` on `pipeline` and
`job`, and `cache_hit` on `cache_lookup`, `cache` and `job`.

### Queue and model calls

The queue and the model-call numbers are **not** duplicated in the log. The
service exports them at `GET /api/v1/metrics`, protected by the observability
token, as ADR-0034 defines:

| Group | What it answers |
|---|---|
| `queue` | Jobs waiting, active and completed, the outcomes (`failed`, `cancelled`, `interrupted`), items cancelled before they started, and monotonic total wait and run seconds |
| `model_calls` | Workers and pending capacity, submitted and admitted calls, provider outcomes, expirations, capacity and shutdown rejections, abandoned/cancelled/closed calls, and the owner's uptime |
| `admission` | Admission retries and their recovery, deferred method steps, and objects left degraded by `admission_rejected` |
| `capacity` | The workers, pending budget, queue concurrency and vision concurrency the process actually runs |

Those counters are process-local and reset with it, and they carry no per-job
percentile: the analysis reports them as they are, with the two averages the
queue totals allow.

### What this instrumentation does not see

| Observation | Status | Why |
|---|---|---|
| The core's internal phases (media inspection, manifest, enrichment, planning, execution) as separate times | Not recorded | Timing them needs calls inside `pipeline/orchestrator.py`, which is at the module-size limit (`tests/fixtures/module_size_allowlist.json`, decision D4). The service records the whole pipeline as one `pipeline` stage |
| Retries | Not counted in the log | The retry decisions live in the agents and in the SDK transport; the endpoint reports the admission retries the Core reports through its ports (ADR-0034) |
| Toolbox capability latency per capability | Not recorded from the core | The transport is the SDK's; the service sees the `export` stage and the pipeline as a whole |
| A scanner capture | Not in the corpus | The dataset has no scan; the degraded renders stand in and are marked in the corpus |

## The corpus

Fifteen documents of [A11yDevs/acessilia-dataset](https://github.com/A11yDevs/acessilia-dataset),
pinned at revision `05da99a139795a265895dfe6eda22e52b78872a9`. The record is
[`performance/corpus.json`](performance/corpus.json): identifier, file name,
SHA-256, byte size, page count and the categories each document covers. No
document is stored in this repository — a document that is also a test fixture
is listed with its local copy, so its hash can be verified without the clone.

| ID | File | Category | Pages | Bytes | SHA-256 |
|---|---|---|---:|---:|---|
| 001 | `java-oo-3pgs.pdf` | text-only | 3 | 193,244 | `2ec8bda39e8d…` |
| 002 | `java-oo-369pgs.pdf` | mixed | 369 | 10,429,830 | `0cdfa28247fc…` |
| 003 | `java-oo-caps-9-11-39pgs.pdf` | mixed | 39 | 978,279 | `822dbccf6ffe…` |
| 004 | `java-oo-tables-pg26.pdf` | table-heavy | 1 | 358,314 | `b5dbe02e17dd…` |
| 005 | `sunset-skyline.jpeg` | image-heavy | 1 | 130,493 | `efe4501b2bf0…` |
| 006 | `grandezas-e-medidas-42pgs.pdf` | mixed | 42 | 2,260,430 | `ce9874fd3219…` |
| 007 | `grandezas-e-medidas-pg3-42.pdf` | formula-heavy | 1 | 648,946 | `965a50c5055c…` |
| 008 | `grandezas-e-medidas-pg7-42.pdf` | image-heavy | 1 | 642,162 | `6480e5093b89…` |
| 021 | `simples_limpa.pdf` | formula-heavy | 1 | 11,890 | `36284f5a095c…` |
| 022 | `simples_degradada.pdf` | formula-heavy, scanned proxy | 1 | 4,928 | `7a403815d6a9…` |
| 023 | `bhaskara_limpa.pdf` | formula-heavy | 1 | 52,087 | `8534407e604d…` |
| 025 | `integral_limpa.pdf` | formula-heavy | 1 | 49,109 | `c541e310084c…` |
| 031 | `maxwell_limpa.pdf` | formula-heavy | 1 | 63,738 | `cd57c234de7b…` |
| 035 | `grafico_barras.png` | image-heavy | 1 | 9,489 | `d1d0ea0d3bcc…` |
| 036 | `velocidade-instantanea.pdf` | formula-heavy, table-heavy | 5 | 53,109 | `ab72d5c0b524…` |

Coverage of the categories the issue names, as the corpus records it: text-only
(001, 002, 003), table-heavy (002, 003, 004, 008, 036), image-heavy (005, 006,
007, 008, 035), formula-heavy (006, 007, 021, 022, 023, 025, 031, 036) and
scanned (022, as a degraded render). Every document runs under both fusion
configurations of `corpus.json` (`single` and `dual`).

## Reproduce

```bash
# 1. Materialize the corpus at the pinned revision and check it against the
#    committed metadata: 15/15 documents verified.
git clone https://github.com/A11yDevs/acessilia-dataset.git tests/dataset
git -C tests/dataset checkout 05da99a139795a265895dfe6eda22e52b78872a9
uv run python scripts/performance_baseline.py verify --root tests/dataset --strict

# 2. Run the service on the corpus and submit each document once, waiting for
#    the job to reach a terminal state before sending the next one:
#      curl -F document_file=@tests/dataset/input/001.pdf \
#           -F source=benchmark http://localhost:8000/api/v1/jobs
#    Repeat for every document of corpus.json, once with FUSION_MODE=single and
#    once with FUSION_MODE=dual (restarting the service so the setting applies).
#    Clear the cache (var/temp/cache) before each cold sequence and keep the log
#    of each sequence: logs/bot_<date>.log holds every record, because the file
#    sink is always DEBUG. Submit one document at a time: QUEUE_MAX_CONCURRENT
#    above one would mix queueing with execution in the same record set.

# 3. Save the endpoint's snapshot at the end of the sequence (ADR-0034).
curl -H "Authorization: Bearer $OBSERVABILITY_API_TOKEN" \
     http://localhost:8000/api/v1/metrics > var/perf/metrics-<configuration>.json

# 4. Turn the log and the snapshot into the baseline tables (text, Markdown and
#    machine-readable).
uv run python scripts/performance_baseline.py analyze logs/bot_<date>.log \
    --metrics var/perf/metrics-<configuration>.json \
    --markdown --json var/perf/baseline-<configuration>.json
```

`analyze` prints per-stage duration (p50, p95 and max; the JSON also carries
the page count of each run), the cache hit ratio per layer with the lookup and
store time and the stored bytes, and — from the snapshot — the queue counters
with the mean wait and run per completed job, and the model-call counters with
their ratios over `submitted`. Percentiles are nearest-rank, so every printed
value is one that was measured.

A run counts as a record of the baseline only with the environment written
beside it: the commit of the core, the Toolbox and the provider versions, the
`TOOLBOX_*` and `AI_CLIENT` settings, the machine's CPU count and memory, and
whether the cache was cold.

## The record

### Instrumentation check

The records work end to end. One local run of `service.process` on two fixture
documents, each once with a cold cache and once warm, 22 records, analyzed by
the command above, on the revision that adds this document (macOS, Python
3.12.13, one process). The pipeline is a stub in that run — it returns a small
payload instead of extracting a document — so the `pipeline` and `job` rows
measure the service's own cost around it, and are **not** a document baseline.

| Stage | Outcome | Runs | p50 (ms) | p95 (ms) | max (ms) |
|---|---|---:|---:|---:|---:|
| `cache_lookup` | ok | 4 | 3.7 | 5.5 | 5.5 |
| `cache_store` | ok | 2 | 4.6 | 6.2 | 6.2 |
| `canonical` | ok | 4 | 0.2 | 3.4 | 3.4 |
| `job` | ok | 4 | 8.4 | 19.1 | 19.1 |
| `pipeline` | ok | 2 | 1.5 | 3.4 | 3.4 |

| Layer | Phase | Count | Hit ratio | Outcomes | p50 (ms) | p95 (ms) | Bytes |
|---|---|---:|---:|---|---:|---:|---:|
| processing | lookup | 4 | 0.5 | `{"hit": 2, "miss": 2}` | 0.7 | 1.4 | 497 |
| processing | store | 2 | — | `{"stored": 2}` | 2.1 | 2.6 | 497 |

The job cache-hit ratio is 0.5, as the two warm runs imply. The queue and
model-call groups of the endpoint were not read in this check.

### Document baseline

**Not recorded in this slice.** Producing it needs a Toolbox and a model
provider reachable from the measuring environment; the phase-0 implementation
was delivered without one, and a number invented here would be worse than a
gap. The tables are filled by running §Reproduce and pasting the `--markdown`
output of each configuration beside the environment record; the
machine-readable form goes to `var/perf/baseline-<configuration>.json`.

Until then, the numbers above are the only measured evidence, and they cover
the service's own phases and the cache, not the extraction.

## Limits of the record

- A measurement is one run on one machine: the corpus and the commands make it
  repeatable, not statistically significant. Sample size and variance are
  later work (#238).
- The `dual` configuration needs two healthy structure providers on the
  Toolbox; without them the records of that configuration describe a degraded
  run, so its `outcome` fields must be read before its timings.
- The cache is a file cache shared by the process; a warm run measures the
  cache, a cold run measures the pipeline. Both are useful and are recorded
  separately.
- The endpoint's counters are process-local: a restart resets them, and
  `model_calls.uptime_seconds` is how a replacement owner is recognised. A
  multi-replica deployment aggregates per instance; this document does not
  pretend to a cross-replica total.
- No SLO follows from this document. A threshold set on one machine's numbers
  would not survive another.
