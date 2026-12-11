# Differential fixtures of the canonical output (#849)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](README.pt-br.md)

The #640 migrations moved the enrichment steps into the plan, one step per
pull request (M2, M1, M3, M4a, M4b). Each kept a step-level differential
test, which shows the step is equivalent once planned. It does not show that
the whole pipeline is: M1's formula LaTeX gap (#846) was a regression between
steps. These fixtures compare the **final canonical document** of a run of
this tree with the one the core produced before each migration.

A reference is a golden master, not ground truth: it can keep a bug of its
release. Semantic quality is measured elsewhere, against ground truth (the
benchmarks of #619).

## Scope

What the cases establish is limited to what they run:

- nine synthetic documents, of one to three pages;
- one extraction provider, except `dual-provider` (`FUSION_MODE=dual`),
  which exercises the page adjudication, `select-table-source`, and a page
  routed to the secondary provider with `rescue-omitted`. `fuse-providers`
  and the text fusion (`dual-provider-fusion`) are not exercised;
- a Toolbox that answers, except in `degraded`, where `math.recognize` and
  `document.text.spans` are unavailable and the vision model fails on one
  picture. These are failures at call time (HTTP 503); the availability
  gate is off, so a capability the catalogue reports unavailable before
  planning (#848) is not exercised;
- pages that exist in the extraction only: every case runs on the same
  one-page `source.pdf`, and the fake answers the page count and the
  renders, so `multi-page` tests the pipeline's handling of pages and
  elements, not the extraction or rendering of a real multi-page PDF (the
  e2e tests on the dataset's documents cover that);
- the normalized canonical document: not the exports, not the number of
  calls.

The equivalence the references show holds for these cases only. A resume
from a checkpoint is tested apart, against the same tree (see below).

## How a case runs

`runner.py` runs a case the way `backend/service.py` runs a job: the PDDL
orchestrator's `execute` with a structured output, the paragraph merge, then
`build_canonical_document`. It uses only what core 0.3.11 already had, so the
same runner works on an older tree.

**The run is hermetic** (`hermetic_environment`). Every variable the
backend's settings can read is removed first, including what `.env` loaded
into the process, and the server and task locale are pinned to `en_US`,
so the messages an output carries (a warning, a fallback alt text) do not
follow `LANG` or an earlier test. The settings then get their defaults plus the harness's
`ENVIRONMENT`, with `DATA_DIR` and `TEMP_DIR` in a temporary directory, and
the whole environment is restored afterwards. A reference recorded in a bare
worktree and a run in a developer's tree therefore see the same
configuration.

**The Toolbox is a fake.** Every call the core makes leaves it over HTTP: the
SDK's capability clients and, with `AI_CLIENT=toolbox`, the agents' chats
through the Toolbox VLM gateway. `fake_toolbox.py` answers that boundary in
process: it routes every `httpx` client to a `MockTransport`, so nothing
inside the core is patched. Its answers come from the case:

| Case key | Answers |
|---|---|
| `document` | `document.structure.extract`: a ProcessingManifest-compatible document |
| `vision` | the VLM, per element id (or `page-<n>`): a description, a region's `kind` and `formula_latex`, a table's `rows` |
| `latex` | `math.recognize`, per formula id (`""`: it reads nothing) |
| `text_spans` | `document.text.spans`, per page |
| `secondary_document` | the secondary provider's extraction, with `FUSION_MODE=dual`. Only the primary provider (`primary_provider`, `docling`) and the secondary (`FUSION_SECONDARY_PROVIDER`, else `secondary_provider`, else `mineru`) get one; any other is unhandled. A region only the secondary extracted is matched against its boxes |
| `judge` | per page (`page-<n>`), the `pB` of `document.adjudicate.page` for that page's image |
| `failures` | what fails on purpose: `capabilities` answered 503, `vision` element ids the model refuses; recorded in `refused`. The test and the recording both require exactly the declared failures |
| `environment` | settings the case sets over the harness's (`FUSION_MODE=dual`) |

**Regions are matched by colour.** A rendered image does not say which region
it shows, and a newer core may downscale or re-encode it. So each `pdf.render`
returns a solid colour that indexes the clip it rendered (up to 512 per
case). The VLM and `math.recognize` decode the colour back to the clip:
- a clip covering the page is `page-<n>`;
- a smaller clip is the element it overlaps most (intersection over union).

**The fake is strict.** It refuses, and records as unhandled, any of these:
- an image it did not render;
- a clip no element matches, or that two elements match equally;
- an element the case gives no answer for;
- an answer the agent's own response schema rejects;
- a capability it does not serve.

Only the fields a case's answer leaves out get a default, and the whole
answer is still validated. The test fails on any unhandled call.

`math.convert` and `math.verbalize` echo the LaTeX (`spoken <latex>`), so a
change in what is sent shows in the output.

## The cases

`build_cases.py` writes `cases/<name>/case.json` from the core's models:

| Case | What it covers |
|---|---|
| `text-and-picture` | a picture described (M1) |
| `text-normalization` | one-pass normalization, metadata and protected text |
| `tables` | a table read from its image, and one already structured (M2) |
| `formulas` | a formula without LaTeX markup, classified and read (M4a, M3); one with LaTeX; a picture the vision model reads as a formula (M1, #846) |
| `mostly-visual` | a page with no text content, whose placeholder visuals are described |
| `inline-math` | prose marked from the text layer's fonts (M4b), and a formula that reads its variables |
| `multi-page` | a picture, a formula and a table read from its image, each on its own page |
| `dual-provider` | two providers on three pages: a page adjudicated, a table adopted from the secondary and marked again (M4b's `inline_math_stale`), a page routed to the secondary whose primary-only paragraph, with inline math, `rescue-omitted` puts back (#887) |
| `degraded` | `math.recognize` and `document.text.spans` unavailable, and the vision model failing on one of two pictures: the formula falls back to the vision model, the inline math is unavailable, one picture is left undescribed with a warning |

## The references

`references/<label>/` holds each case's normalized output recorded on the core
before a migration:

| Label | Commit | Before |
|---|---|---|
| `core-0.3.11` | `9d433476` | M2 |
| `core-0.3.13` | `0cc303b5` | M1 |
| `core-0.3.14` | `da5c97b8` | M3 |
| `core-0.3.18` | `6781ff58` | M4a |
| `core-0.3.19` | `d2714cdf` | M4b |

**Normalization** drops only these JSON pointers:
- `/source/path`, the run's temporary path;
- the plan, execution and manifest ids and the expected cost under
  `/metadata`, which identify or price the planning state and change with
  every migration by design;
- the document's `/id`, which hashes them.

A field of the same name anywhere else is still compared.

**`refused`** and **`cacheable`** are recorded too. `refused` must equal
the case's `failures` when a reference is recorded and on this tree;
`cacheable` (whether the backend would cache the result) is checked on this
tree only, since its contract may evolve: `degraded` must not be cached.

**`calls`** counts the capabilities each run asked for. It is diagnostic only
and is not compared: a later core may call less on purpose. For example, M4b
stopped reading the text layer of a document with no prose to mark.

**`served`** lists, for each vision or `math.recognize` answer the fake gave
once it passed its schema, the kind and the element it was for. Like
`calls`, it is diagnostic in the references and never compared across
cores; the resume test below asserts on it, on this tree only.
`converted` (conversions per LaTeX expression) is the same.

The #929 re-recording changed only completion order in the `served` diagnostics
of two historical `formulas` and two `mostly-visual` references. Independent
formula/picture tasks run concurrently; scheduling is not a semantic order
guarantee. The raw recordings are preserved. Dedicated tests compare their
answer multisets (including multiplicity) with frozen pre-#929 observations;
all other fields and the 40 existing canonical documents remained identical.
The #926 re-recording (strict JSON) likewise changed only completion order in
two `formulas` and one `mostly-visual` reference; every canonical document
remained identical.

**`SOURCE.json`** names the commit and core version, and the harness's
identity (`runner.identity`): SHA-256 digests of the runner, the fake, the
strict JSON helpers (`jsonio.py`), the cases and the source PDF, and the
versions of the packages the fake adds (Pillow and jsonschema, pinned). The
test refuses a reference whose identity differs from this tree's, so a
harness change calls for recording again. The comparison (`compare.py`) is
not part of the identity.

## Declared differences

`tests/test_differential_canonical.py` runs each case once on this tree and
compares it with every reference. A difference that a later release made on
purpose is declared in the reference's `intended.json`, **with the value it
allows**:

```json
{
  "*": [{"kind": "added", "path": "/metadata/pddl_toolbox_availability/optional",
         "expected": {}, "reason": "core 0.3.16 (#848): ..."}],
  "formulas": [{"kind": "changed", "path": "/metadata/pddl_manifest_revision",
                "expected": 3, "reason": "core 0.3.14 (M1): ..."}]
}
```

The fields of an entry:

- `kind` is `added`, `removed` or `changed`.
- `path` is a JSON pointer in which `*` matches any run of characters. Use
  `*` only where the position, not the field, varies. Matching uses
  `fnmatchcase`: `*` includes `/`, so `/blocks/*/text` also matches
  `/blocks/0/children/1/text`. Use restricted patterns or exact paths when
  depth matters; id binding does not change these wildcard rules.
  The empty pointer `""` names the whole document, including root type
  changes and root-list reordering. `"/"` names an empty property key;
  it is not an alias for the root. Older declarations using `"/"` for a
  whole-document change must use `""` instead. A root difference has no
  enclosing list member, so an id-bound declaration cannot explain it.
- `expected` is required for `added` and `changed`: a later change of the
  same field is not accepted with it.
- `was` is optional for `removed`, and checks the value that went.
- `id` is optional: it additionally requires the nearest enclosing member
  of a list whose ids are distinct, non-empty strings to have that id.
  Nested identified members take precedence over outer ones; an `id` in
  ordinary metadata does not override the containing block's identity.
  For `changed`, both trees must prove the same member in the same list
  context. Corresponding identified ancestors must have equal ids; plain
  arrays remain positional. A list advertising invalid or ambiguous ids
  blocks the binding, even when the other side is valid or an outer id
  matches. `added` uses the current tree and `removed` the reference.
  A missing/different identity leaves the difference
  unexplained and the declaration unused. An invalid binding (not a
  non-empty string) is rejected even when there are no differences.
- Entries under `*` are candidates for every case. An `id` restricts which
  differences they match; it does not suppress unused-declaration reporting.
  `explain` returns the entry as unused in a case without a matching change.
  The corpus allows a common entry to be unused in individual cases, but
  requires it to explain at least one difference across the cases. Entries
  under a case name must be used in that case. Prefer a case-specific entry
  for a change intended only for that case.

Every declaration is validated before computing differences, even when the
documents are equal or its path would match nothing. An entry must be an
object with a valid `kind` and a string `path` (including `""`). `added` and
`changed` require the presence of `expected`; null, false and empty values
are valid. `was` remains optional for `removed`; an optional `id` must be a
non-empty string. Invalid entries raise `ValueError` identifying the field
and the entry. Declaration paths remain glob patterns, not concrete paths.
Unknown fields are rejected, as are `expected` on removals and `was` on
added/changed entries. A supplied `reason` must be a nonblank string;
low-level synthetic calls to `explain` may omit it.

The `intended.json` loader validates the entire file: an object whose keys
are known case names or `*`, with lists of valid entries and a nonblank
`reason` on every stored entry. Errors include the file and, when applicable,
the group and zero-based entry index. A missing file still means no declarations.
No historical declaration needs rewriting to meet this contract.

Usage bookkeeping tracks entries by identity and position, not Python
dictionary equality. `explain` returns unused entries as the original objects
in input order. This distinguishes common and case-specific entries even
when their values differ only between a boolean and a number.

Concrete paths consumed by `resolve` are either empty or start with `/`.
List indices must be `0` or ASCII decimal digits without leading zeroes;
signs, whitespace, underscores and non-ASCII digits are rejected. An invalid
prefix/index or a missing value raises `KeyError` with the original pointer.
These checks apply to concrete paths, not the declaration patterns matched
by `fnmatchcase`. Within a concrete token, only `~0` and `~1` encode tilde and
slash. Other tilde escapes and a trailing bare tilde raise `KeyError` with
the original pointer, even if the decoded key exists. Validation precedes
decoding: `~01` names the literal key `~1`, not `/`, and `~02` names `~2`.

Difference detection and `expected`/`was` use the same recursive JSON
equality rule. Booleans differ from numbers: `true` is not `1`, and `false`
is not `0`, including inside objects and arrays. Numbers compare by exact
value, so `1` and `1.0` (also `0` and `-0.0`) are equivalent; there is no
rounding, tolerance or string coercion. Object key order does not matter;
array order does. Identity alignment and list-order detection still apply.
This rule assumes valid JSON values after deserialization. It adds no
rounding: the JSON decoder may already map `0.10000000000000001` and `0.1`
to the same float. Arbitrary decimal precision and arbitrary Python objects
are outside that guarantee.

The fixture boundaries are strict (#926). `jsonio.py` rejects `NaN`,
`Infinity`, `-Infinity` and a float that deserializes to infinity (such as
`1e9999`), naming the source file in the error, and writers use
`allow_nan=False`, so a reference or case never carries a non-finite number.
Finite integers and floats keep the exact type and value the decoder
returned.

An undeclared difference fails. A case-specific declaration that explains
nothing in that case fails; a common declaration that explains no case
also fails.

Lists of objects that all carry a distinct, non-empty string `id` (blocks,
elements) are aligned by id: an inserted block is one `added`, and the same
blocks in another order are one `changed` of the list. A difference inside a
block that moved also names its `reference_path`: the identity check follows
that historical path to prove correspondence, while declaration patterns
still use the current `path` (the reference's, for `removed`).
An id binding (#895) adds a condition; it never replaces the path or value
checks. For example:

```json
{"kind": "changed", "path": "/sections/*/blocks/*/text", "id": "block-a",
 "expected": "Corrected text", "reason": "Intentional correction to block-a"}
```

This entry cannot explain the same text in another block moved to that
position. Use a positional wildcard when that object's position can vary:
the same id at another position still has to match `path`. Ids are scoped
to their containing list; keep `path` specific enough to distinguish lists
that reuse ids. Entries without
`id` retain their positional meaning. A whole-list order change remains one
`changed` difference; binding to one of that list's members cannot explain
it, because identity lookup examines enclosing objects, not descendants.
One declaration may explain several matching differences: a local id is
neither a global identity nor a cardinality limit.

For scientific evaluation (#619), record the evaluation commit or hashes
of `compare.py` and the `intended.json` files along with the pipeline commit,
configuration and harness/dependency identity. The recorded outputs and
`SOURCE.json` describe execution evidence; the comparison policy describes
its evaluation. Differential agreement measures preservation relative to
historical outputs, not absolute document quality or superiority of a
planning approach; those claims need separate ground-truth evaluation.

## What the references show

When this harness was added (core 0.3.20):

- **M4a and M4b** changed no output: this tree matches `core-0.3.18` and
  `core-0.3.19` exactly.
- **Against `core-0.3.11` and `core-0.3.13`**, the differences are:
  - the availability report of #848 (core 0.3.16);
  - one more manifest revision where a description retypes an element (M1,
    core 0.3.14).
- **Against `core-0.3.14`**, the differences are:
  - the same availability report of #848;
  - the picture the vision model reads as a formula has its formula LaTeX
    again (`formula_recognition`, `formula_text_layer`). That is the gap of
    M1 (#846), which M3 closed in 0.3.15: `core-0.3.14` is the one release
    without it;
  - the surrounding text of that picture has the nearby formula's extracted
    text again, since M3 runs the formula LaTeX after the descriptions, as
    before 0.3.14.

Reintroducing the #846 gap fails the test against every other reference.

The cases added for #876 (core 0.3.23) show:

- **`multi-page`** matches every reference.
- **`dual-provider`**:
  - the adopted table's math cell is marked again (`$s_0\in\mathbb{R}$`) by
    every release since 0.3.12, where the pass of #599 marked it after the
    plan; M4b (0.3.20) does it as a planned step, at the cost of one more
    manifest revision. `core-0.3.11`, before #599, left the cell unmarked:
    declared;
  - the formula of the page routed to the secondary is read from the
    secondary's region the same way by every release;
  - every recorded release loses the paragraph that only the primary
    provider kept on the routed page; core 0.3.24 (#887) rescues it, with
    its inline math, and every reference declares it.
- **`degraded`** matches every reference but `core-0.3.14`, where the
  pictures' surrounding text differs, the same M3 difference as in
  `formulas`.

## A resume from a checkpoint (#874)

`text-normalization` also checks the #929 consumer against historical local
execution. The fake serves the published one-pass contract using Docstruct only
inside the test server, with input-bound provenance. An interruption before the
second normalization obligation resumes from the first committed step, preserving
its non-fixed-point result (`a-\nb-\nc` becomes `ab-\nc`, not `abc`). Within one
multi-batch obligation, no observation is applied/checkpointed until all validate;
an interruption there retries the original immutable batches, with journalled
operation ids where the host provides the port. This does not claim distributed
exactly-once execution. Existing obligation granularity is preserved.

A resume compares a run with itself, so the oracle is the same case run
without interruption, not an older core (the checkpoint format also
changed across the references, #836). `tests/test_differential_resume.py`:

- runs a case once, whole;
- runs it again as a job, with the service's checkpoints
  (`FileJobCheckpoints`, files under a temporary data directory), and the
  fake interrupts it at its N-th vision or `math.recognize` request with
  `Interrupted`, a `BaseException` no step handler catches;
- reads the execution checkpoint back from the files: the step is still
  open, and its `step_progress` holds exactly the answers the interrupted
  run was served (the first picture described, the first formula read);
- runs it a third time, with a new `FileJobCheckpoints` over the same
  files and the same fake store (the artifacts, as a real Toolbox keeps
  them, and the renders the fake needs to tell what an image shows), and
  requires the canonical document of the whole run, no unsatisfied
  obligation, the same cache and failure outcome, and every answer, of every
  kind, served once across the interrupted and the resumed run: the formula
  case's VLM classifications are not asked for again either.

It covers the two steps that save their progress inside the step: the
picture descriptions (M1) and the formula LaTeX (M3), one at a time
(`VISION_CONCURRENCY=1`). A control run without checkpoints asks for every
answer again.

The resume test makes the injected interruption terminal. A queued picture
can acquire the semaphore while the interrupted picture saves progress in
`finally`, before TaskGroup cancels its siblings. Such a late request also
raises `Interrupted`, preserving the exact comparison between saved and
served answers. A regression forces this request sequence without sleeps
(#900). This guard belongs to the resume test; recorded runs use the shared
harness directly.

What it also covers (#900, independent of the 0.3.0 durable-operation path):

- **Abrupt process death (`SIGKILL`):** a worker subprocess is killed with
  `SIGKILL` mid-step after `pic1`'s `step_progress` is durably persisted
  (proving `finally` blocks do not run and no in-memory state survives), and a
  brand-new OS process resumes strictly from the persisted checkpoint files
  and fake Toolbox store.
- **Answer received, not yet saved:** interruption after the Toolbox answers
  `pic2` but before `step_progress` is written; checkpoints do not give
  exactly-once delivery, so the resume asks again for `pic2` only while keeping
  `pic1` and finishing `pic3`.
- **Other interruption points:** before a step's first answer, after its last
  answer but before the step commits, between steps, during a discovery replan
  transition (new plan saved before the old execution checkpoint is removed),
  and across multiple resumes including during a second resume (#857).
- **Concurrency:** three in-flight vision requests synchronized with a barrier
  and events (no sleeps), finishing strictly out of order (`pic3` then `pic2`)
  before interrupting `pic1` and `pic4`; the resume asks only for `pic1` and
  `pic4`.
- **Degraded resume (#882):** capability and VLM failures committed before the
  interruption are not repeated on resume, yet the resumed run preserves
  warnings, unsatisfied obligations, and `cacheable=False`.
- **Invalidation (#840):** a table's committed `inline_math_detection` is
  invalidated when `select-table-source` adopts the secondary table on resume,
  so the resumed run legitimately replans and calls `document.text.spans` again
  without repeating unchanged earlier steps.

What remains pending here: the store's own integrity guarantees (schema version,
payload hash, corrupt file) are tested in `tests/test_job_resume.py`.

The 0.3.0 durable-operation proof lives in
`tests/test_core_process_recovery.py` (see `docs/f9-automatic-recovery.md`): a
Core subprocess is killed with `SIGKILL` after the Toolbox answered the
structure extraction and retained its result but before the Core committed the
manifest checkpoint, and a new process resumes in the worker's recovery scope.
It reads that result at the original authority under the journal's operation id
(one read, no admission, one provider execution across the whole proof), keeps
the committed media checkpoint, and suspends at the first work without durable
correlation instead of minting an identity. Multiple fault placements,
concurrency and broader profiles remain later work.

## Recording

```bash
uv run python -m tests.differential.build_cases       # after editing a case
uv run python scripts/record_differential_references.py --ref 9d433476 --label core-0.3.11
```

The script checks the commit out in a temporary git worktree, copies the
harness into it, and runs the cases there with that tree's own locked
environment, plus the pinned packages the fake needs. Nothing is published
until every case ran and the fake answered every call; then the reference is
swapped whole.

- **Recording every case** replaces the reference and drops the cases that no
  longer exist. It keeps `intended.json`, which is written by hand.
- **Recording some cases** (`... core-0.3.11 formulas`) replaces only those,
  and is refused when the reference was recorded with another commit or
  harness.

## Maintaining the references

- **Adding a reference.** Add one before each later migration, or any change
  that could move the output. Record it from the commit just before the
  change merges.
- **Updating a reference.** Record again only when the harness or a case
  changes (the identity check says when). Never record again to turn the CI
  green: a new difference is either a regression to fix or an intended
  change to declare, with its value and the release that made it.
- **Retiring a reference.** Retire one once a newer reference covers the
  same migration and its declarations only repeat the newer one's. Say so in
  the pull request.
