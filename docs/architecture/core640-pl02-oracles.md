# Independent PL-02 commitment oracles (#640)

[Brazilian Portuguese](core640-pl02-oracles.pt-br.md)

Status: private synthetic test/specification artifacts, based on Core
`0b6351dd5fbf81384816a1209c44f64b36771d70` after #1091. The production commitment
protocol, logical consumption key, record format, storage and recovery adapter
remain **UNDECIDED**. This work implements no commitment, journal or dispatcher.

## Observable boundary and independence

The versioned corpus is `libs/core/tests/fixtures/core640-pl02/v1`. It freezes
independent expected decisions, semantic effects, progress and counts, plus
example witness projections. The private helper `pl02_oracle_support.py` only
evaluates supplied snapshots. It does not produce a decision or mutate any
state. Positive examples are synthetic input; deliberately invalid snapshots
prove that the oracle rejects safety violations. Passing those examples does
not prove that a production implementation can produce the evidence.

A fixture consumption alias identifies a scenario participant. It is not a
production key, UUID, slot, hash recipe or record schema. The future #640 adapter
must map independently authorized logical work to these labels and demonstrate
that two distinct consumptions really are distinct. The two-target example is
parametric evidence against deduplication by operation ID alone, not permission
to reuse any result across arbitrary targets. Both logical consumers receive
the original operational envelope; the test does not rewrite its target/seal or
allocate a second operational slot.

`decision`, `effect` and `progress` are independent semantic projections, not
three required database rows or a required write order. A protocol can be atomic
or recoverable. During uncertainty, any visible facet must agree with the
intended authorized outcome, and acceptance/dependent work stay blocked.
`committed` requires all facets and counters; `not_committed` requires evidence
of absence of all semantic effects; `uncertain` is safe suspension, not completed
recovery. A failed acknowledgement alone proves neither commitment nor absence.

Counters observe semantic effect applications, progress advances, goal updates,
artifact publications, budget charges and dependent releases relative to the
pre-consumption baseline. They are not SQL writes, handler calls, HTTP attempts
or a newly chosen budget policy. Fixture values are parameters for synthetic
cases. A real adapter must justify charging points and independent baselines;
it cannot substitute the implementation's own success flag for the counters.

## Scenario catalogue

| Scenario | Independent oracle |
| --- | --- |
| Committed replay | Return the same decision and preserve effect/progress/counters, including after current revision advances. |
| Conflicting result | Report conflict without replacing the prior decision, content or progress. |
| Competing deliveries | Independently observe overlap, one semantic application, equivalent committed decisions for both deliveries; do not choose a winner, lock or response vocabulary. |
| Two authorized consumptions | The same original operation serves two separately authorized logical effects; neither is lost to a global operation-ID dedupe. |
| Failure before commitment | Demonstrate absence at that boundary, then recover the same authorized logical work. |
| Failure during decision/effect/progress | Partial observations remain uncertain and cannot acknowledge or release dependent work; reconcile/finish the same effect. |
| Atomic interruption | No partially visible facet is required; expose uncertainty and then a complete commitment. |
| Lost acknowledgement | Independently observed committed state survives acknowledgement loss and replay without additional effect/budget/progress. |
| Checkpoint replacement | A replacement checkpoint does not erase committed work or allocate a new logical effect. |
| Plan replacement | A replacement plan/step is context, not a new consumption. |
| Independent noncommit proof | Recovery may establish noncommit with evidence of absence; it must not claim success or silently allocate new remote work. |
| Continued uncertainty | Suspend with no acceptance or dependent work. This is a safety result, with liveness/bounded resolution still open. |

The catalogue has fourteen cases: the decision/effect/progress interruption
boundaries are separate cases. Tests also reject duplicate effects, goals,
artifacts or budget, wrong committed content, incomplete commitment, false
absence, changed authority/operation, new provider execution presented as
recovery, missing overlap and a changed result presented as replay.

## Correlated observations and #639 handoff

The corpus consumes the integrated `acessilia_core.observations` API:
`read_correlated_observation`, `compare_result_deliveries` and
`validate_new_consumption_binding`. Original/replay/conflict envelopes are valid
`correlated-observation:1.0.0` inputs with pinned fixture provenance; they are
not historical checkpoints or captures of a provider response.

Authenticity and authorization precede decision lookup. An identical replay of
an authorized committed decision must not be rejected just because the current
revision advanced. Current-context validation applies to new consumption after
that lookup. Operational authority, task, operation and immutable original call
binding still apply to delivery. A new HTTP attempt or replacement plan does not
turn the original result into a different result.

The Coordinator published the #639 surface from candidate PR #1092 (inspected
at `cdddfd97ca7df2384cc0eb37c9f0cb4f08da5714`):

- `operation_call_binding(CallBinding)` returns the operational journal slot
  and immutable seal, not the logical consumption identity.
- `deliver_operation_outcome(...)` wraps observed outcome data with the
  original journal correlation.
- `deliver_correlated_observation(...)` validates the envelope and original
  task/slot/operation/authority/seal, without current-revision checking or
  applying a logical effect.

These symbols describe delivery/validation only. They are not imported from an
unmerged worktree by this PR. The future authorized adapter must consume their
compatible integrated revisions and retain raw ingress/attempt/result evidence.
The W4 synchronous tests use the actual SDK/journal with a retained HTTP double;
they do not replace real Toolbox HTTP/provider evidence for G07/G08.
No W4 file, shared observation contract, port, registry or journal is changed.

## Future execution evidence, not an implemented adapter

For each checkpoint, retain raw evidence and independently project:

- exact SHAs/contracts, original envelope, task/call/operation/authority and
  actual delivered content; distinguish request retry, remote execution and
  result redelivery;
- authorized logical scope for each alias, current context where applicable,
  recorded decision and independently visible target effect/progress;
- semantic counters and returned decision, plus whether dependent work was
  released, with PIDs/transaction boundaries and checkpoint/plan identity;
- genuine overlap of competing deliveries before resolution, or the actual
  crash/failure boundary, independent persistence/inspection and fresh-process
  recovery; a synthetic boolean or a sequential trace is not concurrency proof.

Snapshots and counters may not be generated from the same implementation path
being accepted. In particular, a restored checkpoint or a self-reported
`committed` flag is not the independent effect oracle. For a noncommit claim,
provide the chosen protocol's evidence of noncommit. Compensation, partial
visibility, stable consumption identity and reconciliation semantics need an
explicit owner decision and adapter; this corpus does not choose them.

Actual commitment/store failure injection, threads/process crashes, persistence,
provider work and integration remain pending authorization and implementation
under #640. Heavy tests, if separately authorized, use `test-heavy`, one at a
time and no more than two local workers. No execution outside synthetic unit
tests is performed by this PR.

## Versioning, open decisions and limits

Keep v1 data and source identity. Changing acceptance rules, semantic projections
or protocol-specific interpretation requires reviewed versioned fixtures, with
an explicit adapter and provenance. Do not rewrite the existing #1089 or #1091
fixtures into historical production evidence.

Open: production consumption key/collision rule; decision/effect/progress
representation and atomic/recoverable protocol; store and recovery cuts;
authorization for distinct consumptions; budget/goal/artifact policy; actual
failure barriers and witnesses; supported checkpoint/plan replacement/rollback;
bounded reconciliation/termination and retention windows; real #639/#640
integration and G07/G08 evidence. The oracle must not be called with Python
optimization that disables helper assertions; these are pytest-only helpers.

SQLite-first and the existing operational journal remain authoritative where
applicable. No parallel journal, UUIDv7, watermark, unlimited retention, default
enablement, ADR ratification or gate change is introduced. Observe and durable-off
defaults remain unchanged. CI success here means the private oracle/specification
corpus passes, not that logical commitment, durability or release is qualified.
