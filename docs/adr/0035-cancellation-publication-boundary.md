# 0035. Cancellation commits a logical outcome without rolling back publication

Brazilian Portuguese: [português brasileiro](0035-cancellation-publication-boundary.pt-br.md).

- **Status:** Accepted
- **Date:** 2026-11-30
- **Components:** core, SDK, Toolbox
- **Issues:** [Toolbox #184](https://github.com/A11yDevs/acessilia-toolbox/issues/184), [Core #1003](https://github.com/A11yDevs/acessilia/issues/1003)
- **Amends:** the publication/cancellation guarantees in [ADR-0019](0019-operation-identifiers-and-cancellation.md), including its Toolbox-state definitions and corresponding consequences. Identifiers, authentication and job/operation ownership remain unchanged.

## Context

ADR-0019's accepted text says cancelled results are never stored or cached and
that non-interruptible work is discarded. That categorical physical guarantee
cannot hold: artifact writes, cache writes and the operation registry's terminal
transition are separate actions. Deleting completed writes could remove content
shared with another operation. Cache presence also does not prove that a named
operation completed successfully.

[Toolbox #203](https://github.com/A11yDevs/acessilia-toolbox/pull/203) merged first
as `ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc`. Its implementation and operational
guide now distinguish logical cancellation from physical publication. This ADR
records the correction without rewriting ADR-0019's historical decision.

## Decision

### Terminal transition and retries

The transition under the owning Toolbox registry's lock decides the logical
operation outcome. Provider completion, an artifact write and receipt of an HTTP
response are not this commit boundary. These definitions replace ADR-0019's
corresponding state descriptions:

| State | Meaning |
|---|---|
| `cancel_requested` | The request was acknowledged; this does not confirm computation stopped. |
| `cancelled` | Cancellation won the terminal transition; no successful operation result is retained or returned. |
| `finished` | Success committed at the terminal transition. |
| `failed` | Failure committed at the terminal transition without a winning cancellation. |

| Registry order | Terminal outcome |
|---|---|
| Cancellation wins before success or failure commits | `cancelled` |
| Success commits before cancellation | `finished`; a later cancel leaves it intact. |
| Failure commits before cancellation | `failed`; a later cancel leaves it intact. |

On **REST**, a winning cancellation returns `409 operation_cancelled` to the
owner and matching retries. A retry joins that outcome only on the owning
replica while its entry is retained, and only when the complete request identity
matches. Eviction, restart and independent replicas are outside this guarantee.
There is no claim of distributed deduplication or exactly-once execution.
[ADR-0027](0027-mcp-core-toolbox-contract.md), still Proposed, specifies future
semantic parity over MCP; this ADR neither treats an HTTP status as a universal
transport outcome nor claims that MCP cancellation parity is implemented.

### Publication and worker lifetime

Cooperative checks before publication, between output artifacts and after
artifact/cache calls stop subsequent publication once cancellation is observed.
One adapter call is one boundary: an in-flight call may complete internal
failover or conditional S3 retries after a cancel arrives. A check cannot close
the race with the next write, interrupt an unsupported provider or roll back a
write already started.

Expected normalized availability/timeout failures re-check cancellation at
publication boundaries. Unexpected programming/control exceptions preserve the
direct executor's error behavior. Registry arbitration describes registered
terminal transitions, not blanket exception conversion for every direct caller.

Completed or in-flight artifacts/cache values may remain after logical
cancellation. Shared content is not automatically deleted, and valid cache may
be reused by a new operation without turning the cancelled operation into a
success. No partial successful result is retained for the cancelled operation.
The earlier prohibition on all storage/cache/publication effects is withdrawn;
withholding the logical result does not mean removing persisted data.

Cancellation is neither a request nor a guarantee of data deletion. Retention,
authorization, expiration and collection are separate policies, tracked in
[Toolbox #208](https://github.com/A11yDevs/acessilia-toolbox/issues/208).

A cancellation acknowledgement does not release an execution slot. Blocking
work keeps its slot until the worker actually ends; queue shutdown joins active
work. Withheld operation results and remaining physical objects are distinct.

### Compatibility and consumer limits

This corrects an unimplementable **documented behavioral guarantee**, not merely
a typo. Capability/schema versions remain unchanged: no identifier, state name,
error code, payload field, reference format or cache-key contract changes. It
introduces no distributed transaction, durable Toolbox registry or new runtime
responsibility in the Core.

The SDK still maps REST `409 operation_cancelled` to a generic `ToolboxError`;
dual extraction can classify it as provider failure and call the secondary when
no local task-cancel marker is set. [Core #1003](https://github.com/A11yDevs/acessilia/issues/1003)
tracks typed cancellation and consumer short-circuiting separately. The service
already marks tasks cancelled before enumerating active operations and atomically
checks cancellation when registering new ones; those protections must remain.
This decision does not claim the consumer follow-up is implemented.

## Consequences

- The current integration guide and Toolbox guide use the logical guarantee;
  ADR-0019 retains its original wording with an explicit amendment pointer.
- Conformance is checked by Toolbox's publication fault-injection and HTTP
  barrier suites: [`test_artifact_publication_cancellation.py`](https://github.com/A11yDevs/acessilia-toolbox/blob/ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc/tests/unit/test_artifact_publication_cancellation.py),
  [`test_artifact_persistence.py`](https://github.com/A11yDevs/acessilia-toolbox/blob/ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc/tests/integration/test_artifact_persistence.py)
  and operation completion/identity tests. The [final CI](https://github.com/A11yDevs/acessilia-toolbox/actions/runs/46340885627)
  passed its no-unexpected-skip gate, 2,170 unit, 125 REST/persistence/readiness,
  32 Compose and 10 failover/statelessness tests, plus Core/SDK/Toolbox HTTP
  storage-outage integration and production lifecycle checks.
- Review checks EN/pt-BR equivalence, the local documentation-link suite and the
  external anchors. The [merged publication guide](https://github.com/A11yDevs/acessilia-toolbox/blob/ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc/docs/operation-identity.md#artifact-publication-and-cancellation)
  is the historical evidence; the [current guide](https://github.com/A11yDevs/acessilia-toolbox/blob/develop/docs/operation-identity.md#artifact-publication-and-cancellation)
  describes later implementation changes. Relative-link tests do not validate
  external anchors.
- Core #1003 and Toolbox #208 remain independent follow-ups. A durable Toolbox
  operation registry is distinct from the Core coordination journal in
  [ADR-0020](0020-job-resumption-and-operation-journal.md)/#407; durability alone
  would not make publication atomic or execution exactly once. Cancellation
  windows and worker-drain metrics belong in the broader #385/#370 observability
  planning, without instrumentation or new services in this documentary change.
