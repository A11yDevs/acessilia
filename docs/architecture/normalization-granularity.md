# Page normalization qualification (#948)

Brazilian Portuguese: [português brasileiro](normalization-granularity.pt-br.md).

[ADR-0033](../adr/0033-page-normalization-goals.md) chooses page cohorts for
Core 0.3.35. The detector now plans assessment for all supplied nonempty prose
on each page, without running `norm_fix`. The bounded remote acceptance protocol, SDK
0.7.1, `document.text.normalize@1`, Docstruct 0.5.8 and provider 1.0.0 remain
unchanged. Review fixes add coordination evidence, not an algorithm. The legacy fusion wrapper is still separate migration debt.

## Scope and acceptance

Eligible types remain `paragraph`, `heading`, `title`, `list_item` and `caption`.
Empty/null text, code, tables, formulas, footnotes and running headers/footers
are outside this prose assessment. Formula detection is unchanged. Page `None`
forms one cohort. Each target retains its id and independent text: no string
concatenation, cross-target algorithm execution or content-based local prediction.

One `normalize-text` goal represents the supplied page cohort, including clean
targets. Selecting it selects that cohort; another page is not prefetched.
Existing ordinary-obligation target rules collect all shared document-step
prerequisites before planning. Discovery over restored content creates a cohort
over its uncovered targets only, without reopening previously processed content.
Targets are ordered by `(reading_order, id)`; goal ids remain immutable creation
identities. Pruning synchronizes the paired observation and its count. Open
coverage and accepted output revisions prevent duplicate assessment across
partially overlapping discoveries, including clean results. Changed text may
receive a fresh identity; old closed cohorts without revision evidence retain
conservative coverage. Revision hashes are coordination evidence, not RPC
fingerprints. `normalize-text-detected` means eligibility, not a proven error. An open
cohort loses removed/retyped/empty targets before replanning; an empty one and
dependencies on it are removed. Closed history retains existing references;
structural removals prune nonexistent targets and drop empty cohorts.

The semantic failure/acceptance boundary is one cohort. Technical requests
still obey **256 targets / 1,048,576 serialized UTF-8 bytes**. The
handler prepares requests, validates every observation and checks the current
context before applying the whole cohort. No successful prefix is applied if
a later batch fails. Counts/messages describe all nonempty assessed targets;
messages distinguish assessed and changed counts. Unchanged text is success
and does not acquire `norm_fixed`. Other element metadata
and the one-pass algorithm are preserved. Normalization remains non-critical. A single invalid/oversized target refuses
all targets before dispatch. A permanently invalid observation or second-batch
failure applies no prefix; failed cohorts produce degradation warnings and
non-cacheable delivery. Even a clean page now requires the remote provider;
unavailability follows the same failure policy, without omitting its goal.

Old accepted checkpoints keep their existing per-element/multi-target goals,
ids, dependencies, attempts and committed results. They are not silently
regrouped. A file-checkpoint upgrade regression interrupts a frozen 0.3.34
detector plan after its first non-fixed-point result, then resumes under the
new detector: the completed result is not normalized again. Another regression
keeps the existing source restart when provider identities are incompatible.
Serialized-graph tests cover legitimate and obsolete implicit dependencies on
replanning and preserve closed history. No PDDL hash change or blanket
checkpoint invalidation is used as a substitute for these checks.

## Real-plan HTTP measurements

The [driver](../../scripts/bench/normalization_plans.py) runs the detector,
planner and executor through real authenticated HTTP to an isolated Toolbox.
The old detector is compiled from immutable Core `0dc033a4` (0.3.34); it is a
benchmark oracle, never a runtime fallback. Both policies use the same remote
handler from original reviewed commit `bd2af16b6711b2e5b0074a2c538ed9b85de3132a`.
The artifact binds that consumer ref and its source hashes. Subsequent cohort
lifecycle review fixes are qualified by correctness regressions, not remeasured
in this historical timing sample. This is a detector-policy comparison on one
consumer, not a comparison of two complete releases. The Toolbox checkout is clean at `ddfad29ae187883b7323d9252d9a20faf5527d90`.
Filesystem storage and Redis 8.6.1 are real. Raw inputs, versions, source hashes,
all three runs, bytes, CPU, peak RSS and journal rows are in the shared
[measurement artifact](normalization-granularity-measurements.json).

Three runs per policy/case, one fresh Core worker process per profile, with
an explicit **5 ms synthetic delay per RPC**. Medians below include detector,
planning and execution; extraction/export and Python process startup are
excluded. This is controlled loopback evidence, not production latency.

| Case | Goals old → page | RPCs/run old → page | Median ms old → page | Isolated Core peak MiB old → page |
|---|---:|---:|---:|---:|
| 64 changed targets, one page | 64 → 1 | 64 → 1 | 2,441.4 → 56.2 | 78.9 → 71.2 |
| 1 changed + 63 clean targets | 1 → 1 | 1 → 1 | 45.4 → 53.0 | 71.2 → 71.2 |
| 64 clean targets | 0 → 1 | 0 → 1 | 9.6 → 54.1 | 64.7 → 71.2 |
| 64 changed targets, four pages | 64 → 4 | 64 → 4 | 2,317.0 → 150.7 | 78.5 → 72.6 |
| 257 changed targets, count partition | 257 → 1 | 257 → 2 | 9,450.4 → 109.5 | 84.8 → 73.7 |
| Two large targets, near byte ceiling | 2 → 1 | 2 → 1 | 334.6 → 283.9 | 98.6 → 91.3 |

The dense case sends 37,036 → 6,544 multipart request bytes and receives
90,604 → 15,071 response bytes per run. Its journal records 64 → 1 rows. The
mixed case instead sends 577 → 6,544 bytes and receives 1,414 → 15,385 bytes.
Removing local prediction therefore has a real clean-text cost; batching is
not a universal speedup. Near the byte ceiling the new multipart body is
1,049,014 bytes; its JSON part remains below the 1,048,576-byte contract limit.
Multipart overhead is not part of that JSON ceiling.

For four concurrent jobs, each with three dense-page runs, old → page dispatch
uses 768 → 12 RPCs; total wall time including worker startup is 10,319 → 2,006
ms. These are concurrent isolated processes, not a thread-only RSS estimate.
Peak RSS includes Python/imports and the worker's three runs. A page is not a
hard memory ceiling; no whole-document memory bound is claimed.

Cache lookups were bypassed for those profiles. Toolbox `no_cache` skips the
lookup but still publishes cacheable results. The later warm-cache probe got
three hits in three calls; it was already warm, not a cold/warm comparison.
After the main benchmark, the isolated cache had 268 keys, 3,714,048 used bytes
and a 5,725,088-byte process-lifetime peak. Initial cache memory was not sampled.
Filesystem storage grew from 2 files / 14,875 bytes after the setup probe to
536 / 2,370,614 after the benchmark. Totals include both policies and repeated
jobs, so they do not establish per-policy storage amplification. Retention
changes remain #956/#958.

## Consistency evidence and limits

- Whole-pipeline differential canonical and interrupted/resumed tests pass
  without changing `HARNESS_FILES`, cases or historical references. Manifest
  wire goldens intentionally add page-assessment goals and their observations;
  service/Core fixture copies remain identical.
- A 257-target real-detector pipeline case dies at the second technical batch,
  verifies that no target was accepted, resumes from file checkpoints and
  produces the uninterrupted canonical document. Selection tests execute only
  the chosen page; restored-content tests exclude old completed targets.
- The existing real-HTTP resume probe separately confirms atomicity, file
  rehydration, SQLite journal ids stable across restart, and joining the first
  batch's original outcome with cache lookup bypassed. That probe uses the
  same multi-target acceptance protocol; full pipeline tests supply detector/plan
  coverage. The raw artifact preserves both scopes of evidence.
- Real reclassification of the middle target, actual structural removal,
  reversed/overlapping discovery, non-fixed-point output, and changed inputs
  have lifecycle regressions with graph/JSON validation. Representative Unicode
  repair and tail-join examples yield identical text in both operation orders;
  this is bounded evidence, not proof of universal commutativity (#934).
- Cancellation after the final cohort response still waits for the worker,
  may commit the whole step, and never publishes the cancelled job. This
  preserves the existing policy; it does not promise rollback of remote writes.
- Coalescing independent executor invocations was rejected because durable
  group membership and separate checkpoint acceptance would need another
  protocol. A whole-document goal would enlarge selection, failure and memory
  scope. Reusing one HTTP client per run was not needed for this change; the
  existing per-obligation client already serves all technical batches.
- This does not transfer causal composition into PDDL (#934), remove the
  legacy fusion wrapper (#804), change compatibility policy (#955), qualify
  arbitrary corpora or establish production SLOs.

## Reproduction

Use the pinned Toolbox environment with its cache extra, Redis and a separate
terminal for each server. Start Redis without persistence, bound to loopback:

```bash
redis-server --bind 127.0.0.1 --port 18795 --save '' --appendonly no
```

Run the [qualification-only server](../../scripts/bench/normalization_toolbox.py)
with the Toolbox interpreter, using an empty temporary storage directory:

```bash
TOOLBOX_API_KEY=normalization-benchmark /path/to/acessilia-toolbox/.venv/bin/python scripts/bench/normalization_toolbox.py \
  --toolbox-root /path/to/acessilia-toolbox \
  --storage-root /tmp/normalization-qualification \
  --pid-file /tmp/normalization-qualification.pid
```

Then, from the Core repository:

```bash
uv run python scripts/bench/normalization_plans.py \
  --base-url http://127.0.0.1:18794 \
  --legacy-ref 0dc033a4d5d5a8d410b79faf7d1b0081bd310f43 \
  --storage-root /tmp/normalization-qualification \
  --iterations 3 --delay-ms 5 --out /tmp/normalization-plans.json
redis-cli -p 18795 dbsize
redis-cli -p 18795 info memory
```

Optionally pass the pid file's number as `--server-pid` to sample server CPU/RSS.
The setup probe, added resume probe and cache samples in the published artifact
are separately identified; a clean rerun need not reproduce their aggregate
storage totals. Both servers use development-only loopback defaults. Stop them
after qualification. No Toolbox package is added to Core dependencies.
