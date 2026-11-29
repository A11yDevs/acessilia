# 0034. Model-call admission metrics owned by the service

Brazilian Portuguese: [português brasileiro](0034-model-call-admission-metrics.pt-br.md).

- **Status:** Accepted
- **Date:** 2026-11-28
- **Components:** core, service (backend)
- **Issues:** [#829](https://github.com/A11yDevs/acessilia/issues/829), [#590](https://github.com/A11yDevs/acessilia/issues/590), [#370](https://github.com/A11yDevs/acessilia/issues/370), [#385](https://github.com/A11yDevs/acessilia/issues/385)
- **Builds on:** [ADR-0021](0021-bounded-model-call-execution.md), [ADR-0016](0016-core-package.md)

## Context

ADR-0021 bounds model-call admission: a call waits in a bounded pending FIFO
and is rejected once the workers and that FIFO are full. Sizing
`QUEUE_MAX_CONCURRENT`, `MODEL_CALL_WORKERS` and `MODEL_CALL_MAX_PENDING` from
production currently means reading logs, and the runner's `snapshot()` was
internal: no route, exporter or aggregation consumed it.

The signals span two owners. Occupancy, capacity and queue depth belong to the
service that runs the runner and the `UnifiedQueue`. Admission retries,
recovered calls, deferred steps and the objects a run leaves degraded belong
to the Core's policy, but the service must aggregate them per process. #370
and #385 plan the broader performance/observability work; #829 only needs a
read-only surface that operators and benchmarks can use now, without a new
telemetry service.

## Decision

1. **The service exports a process-local snapshot.** `GET /api/v1/metrics`
   returns `model_calls`, `admission`, `queue` and `capacity`, protected by the
   existing `OBSERVABILITY_API_TOKEN` and the same read-only rules as
   `/history`, `/stats` and `/logs`. The read never creates or replaces the
   executor owner; before startup it reports zeros with `closed=true`.
2. **Counters are monotonic per process; gauges are instantaneous.** The
   `model_calls` object reports `active`, `pending`, `abandoned`, `workers`,
   `max_pending` and its own `uptime_seconds`, and cumulative `submitted`,
   `admitted`, `completed`, `failed`, `expirations` and `rejections`. Capacity
   rejections (`rejected_capacity`) are counted apart from shutdown rejections
   (`rejected_closed`): a deploy must not look like admission pressure.
   `admitted` counts calls that got a worker or a pending slot; `completed` and
   `failed` are provider outcomes, so `admitted` does not equal their sum when
   calls expire, are abandoned or the executor closes.
3. **The Core reports policy events through ports, not through a global.** A
   method that defers work on `admission_rejected` calls
   `RunPorts.admission.record_deferred_step(method, kind, targets)`. The agents
   call the optional `record_admission_retry(..., recovered=...)` method when
   the runner provides it. A runner or a run without a service keeps the
   existing no-op behavior. The observer calls are best effort: an ordinary
   exception is logged at debug level and never changes the call, the deferred
   result or the replan; cancellation is not swallowed.
4. **Degradation is counted at the payload boundary.** The service reads
   `canonical_metadata.pddl_visual_failures` after a live run and counts only
   the objects whose reason is `admission_rejected`; transient deferrals are
   counted separately. A cached payload is not recounted. This is an occurrence
   in a built payload, not proof of delivery: a run that fails before building
   a payload is visible through the deferred counters and the failure.
5. **Labels stay bounded.** Counters use the agent kind (`vision`, `data`), the
   method and the object kind (`pictures`, `tables`, `formulas`, `inspection`).
   An unknown payload category folds into `other`. Page numbers, document ids
   and image content never become metric labels.
6. **The surface is additive and optional.** A failure to collect or read the
   metrics never changes a run. Multi-replica deployments aggregate the same
   document per instance; the endpoint does not pretend to be a cross-replica
   counter. Long-term retention and alerting remain in #370/#385.
7. **The queue reports nominal and observed depth.** `queue` reports `queued`,
   `active`, `started`, `processing`, `max_concurrent`, cumulative
   `completed`/`failed`/`cancelled`/`cancelled_queued`/`interrupted`, and total
   wait/run seconds. The callback owns the job outcome: the worker returns
   `done`, `error`, `cancelled` or `interrupted` instead of letting a handled
   error or a graceful shutdown look like success. `cancelled_queued` counts
   items removed before their coroutine started. `active` may exceed
   `max_concurrent` by one while a cancelled job is still finishing, matching
   the nominal limit documented in ADR-0021.
8. **Durations use a monotonic clock.** Queue wait and run totals use
   `time.monotonic()`, so a system clock adjustment cannot distort them; the
   queue does not persist these timestamps.
9. **The endpoint is a consistent-enough snapshot, not a transaction.** The
   three groups are read separately; they may not describe the exact same
   instant. This is acceptable for operational sizing and avoids a global lock
   in the processing path.
10. **Counter generations are observable.** The executor reports its own
    `uptime_seconds`; a replacement owner resets its counters, and an operator
    can detect it by the uptime dropping. `admission.uptime_seconds` belongs to
    the independent process counters.

## Metrics contract

All fields are process-local and read-only. Maps use bounded keys and an
unknown category folds into `other`; no page, document or image id is a key.

| Field | Type | Unit | Population / increment | Reset |
|---|---|---|---|---|
| `model_calls.active` | gauge | calls | worker reservations now, including abandoned threads | replacement owner |
| `model_calls.pending` | gauge | calls | calls waiting for a worker now | replacement owner |
| `model_calls.abandoned` | gauge | calls | active reservations whose awaiter is gone | replacement owner |
| `model_calls.submitted` | counter | calls | every `run()` call | replacement owner |
| `model_calls.admitted` | counter | calls | calls that got a worker or pending slot | replacement owner |
| `model_calls.completed`/`failed` | counter | calls | provider success / provider or validation failure | replacement owner |
| `model_calls.expirations` | counter | calls | deadline expirations | replacement owner |
| `model_calls.rejected_capacity`/`rejected_closed` | counter | calls | capacity rejection / call after close | replacement owner |
| `model_calls.uptime_seconds` | gauge | seconds | life of this owner generation | replacement owner |
| `admission.admission_retries`/`retry_recovered` | counter | events | immediate agent retry / retry that got an answer | process |
| `admission.deferred_steps`/`deferred_targets` | counter | step attempts / target occurrences | deferred method step / its rejected targets | process |
| `admission.degraded_targets` | counter | objects | terminal `admission_rejected` objects in a built live payload | process |
| `queue.queued`/`active` | gauge | jobs | waiting / started-not-finished jobs | process |
| `queue.completed`/`failed`/`cancelled`/`interrupted` | counter | callbacks | callback outcome returned by the worker | process |
| `queue.cancelled_queued` | counter | jobs | removed before the coroutine started | process |
| `queue.wait_seconds_total`/`run_seconds_total` | counter | seconds | monotonic wait / run totals | process |

## Consequences

Operators can size the admission knobs from `rejected_capacity`,
`pending`/`active`, `admission_retries`, `admission_retry_recovered`,
`degraded_targets` and queue wait/run totals instead of guessing from logs.
Benchmarks can compare concurrency configurations from the same document.

Recovery in `admission_retry_recovered` is the agent's one immediate admission
retry. A later document-level retry pass or a replan recovers an obligation,
not the same call, and remains the cross-replan provenance of #952.
`deferred_targets` counts target occurrences per deferred step attempt, so it
can exceed the number of unique objects across replans; `degraded_targets`
counts the terminal objects of a built payload. A job that fails before
building a payload is visible through the deferred counters and the failure,
not as degradation.

The counters reset with the process and are not persisted; a restart loses the
rates but not the contract. Multi-process or multi-host aggregation needs the
collector planned in #385. The endpoint is a new public, authenticated surface;
its response model is versioned with the service, and the docs list the fields.
Adding a signal must keep the label set bounded and must not parse localized
messages. Tests cover the capacity/shutdown split, the retry counters, the
deferred/degraded counts, the queue snapshot and the authenticated route.

Follow-ups keep this PR's scope bounded: #973 counts degradation on runs that
fail before a payload, #974 adds cumulative abandonment counters and the
population relations, and #975 decides unique-object versus occurrence
semantics for the degraded categories.
