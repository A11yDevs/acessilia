# F9: suspend recovery when retained outcome evidence is missing

Contract reference: `c5f75142383c1b9c0ce7a62aa76cb4a7fa34d298`, human
ratification decision 4. This change does not activate durable operations,
authority verification or ADR-0040 enforcement, declare release gates, or
qualify a deployment. Deduplication remains bounded by retention; no UUIDv7,
retention watermark, new service or permanent expired-identity index is added.

A pending job can retain its upload and a usable media checkpoint after the
Toolbox has removed an extraction's outcome marker. Before this correction,
restart recovery could POST the extraction again with the old operation ID.
If the Core journal had also expired, it could allocate a fresh ID. Either
path could execute the provider again after the ratified window.

## Recovery and a new execution

The worker marks jobs reconstructed from durable requests as automatic
recovery. The stored request cannot turn this flag off. Its execution context
propagates through the pipeline and the worker's executor threads. A newly
submitted job has a distinct task ID and remains a new execution.

During automatic recovery:

- The journal reservation atomically requires the existing slot correlation.
  Missing, expired, unreadable or conflicting correlation suspends recovery;
  it never allocates an operation ID.
- An identified capability can only GET its retained result at the first
  configured endpoint with the journal's original expected authority. The
  response must confirm authority, operation, capability/version, provider,
  candidate contract profile and successful result. A conflicting task echo
  is refused; the current strict response does not require that echo.
- A missing/expired result or marker (404/410), a pending result, an outage,
  unverified authority, substitution or malformed answer suspends recovery.
  No retry, provider degradation, failover or new admission follows the read.
- A GET preflight followed by an ordinary execution POST is deliberately
  excluded: pruning between those requests could make that POST a new
  admission. No POST capable of executing the recovered capability is sent.
- Content-addressed, unidentified artifact staging remains available for the
  existing verified extraction path. Other REST submissions are refused.

Suspension is persisted as the existing local `error` status with an explicit
`recovery_required` reason, and the attempt is marked `interrupted`. This is
not a remote failure, cancellation or proof of physical drain. It stops the
existing polling UI and prevents another startup from automatically enqueuing
that job. Uploads, checkpoints and journal evidence are preserved at suspension
and remain subject to their existing bounded cleanup policies.

To request a new execution, the caller explicitly submits a **new job** using
the existing submission flow. The old task/operation is not silently reset,
rebound or assigned a replacement identity. This change adds no same-task
operator override or reconciliation UI.

## Availability limits

Conservative suspension also applies to recovered legacy operations whose
original authority cannot be verified, and to a previously unattempted slot
for which recovery has no durable correlation. This includes queue recovery:
a missing row cannot prove that a prior identity was never expired. New legacy
submissions keep the existing default-off behavior; automatic recovery does
not infer permission for a fresh execution from a missing record.

Non-terminal retained operations suspend rather than poll or acquire work.
Only the first configured endpoint is read; routing to another endpoint that
might host the same authority remains outside this change. Reference-only
results remain limited by the Toolbox's current result endpoint. No automatic
reconciliation policy, dispatcher, retention scheduler, provider/model policy,
operator authorization API or retention-window negotiation is introduced.

## Regression evidence

`tests/test_automatic_recovery.py` exercises `recover_pending_jobs`, its actual
worker callback, service, checkpoint loader, extractor and SDK with mocked
Toolbox HTTP outcomes. The normative cases require **zero execution POSTs**:

| Retained evidence | Result | Provider delta |
| --- | --- | --- |
| Payload and marker | GET 200, reuse result | 0 |
| Payload expired, marker retained | GET 410, suspend | 0 |
| Marker expired | GET 404, suspend | 0 |
| Journal expired | Suspend before allocating an ID or reading a result | 0 |

Additional cases cover wrong authority/result, outage, pending state, legacy
correlation, preservation across repeated recovery, explicit new submission,
UUID-allocation refusal and context propagation into executor threads.
`libs/sdk/tests/test_automatic_recovery.py` covers read errors without retries
or independent-endpoint fallback, direct transport bypass and concurrent scope
isolation. Existing journal, worker/checkpoint, cancellation, SDK and architecture
checks remain applicable; complexity ceilings only decrease.

Run focused tests through the machine-wide lock, with one pytest process:

```sh
test-heavy uv run --locked --extra dev pytest -n 0 tests/test_automatic_recovery.py
test-heavy uv run --locked --extra dev pytest -n 0 libs/sdk/tests/test_automatic_recovery.py
```

These committed tests are regression evidence, not homologation or E2E.
A separate local investigation can run the same recovery path against the real
Toolbox ASGI API and SQLite store with deterministic provider execution counts.
That does not establish TCP/process-crash behavior, external provider behavior,
host reboot/power-loss durability or production storage qualification. Those
integrated qualifications remain pending.
