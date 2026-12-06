# Core #639 reconciled issue body — English rendering

This is the English documentation counterpart of [S639, the preserved source snapshot](core-639-reconciled.pt-br.md). It reproduces the reconciled English scope in S639 and translates the embedded Portuguese historical record. The active reconciled scope and the earlier proposals remain separate. The archived wording records the plan as it stood at that time. Consult [Core #639](https://github.com/A11yDevs/acessilia/issues/639) for the governing plan.

The source that carries the name S639 is the untouched 28,217-byte snapshot, with SHA-256 `b68fbaca8232512ca4e924701f377d9fa2b2f078bdd03c7e6633febcf6fb2395`. Source line references and checksums in the [traceability matrix](core-639-traceability.md) identify that original. The English rendering has its own content identity, recorded in the PR review record.

## Objective and authority

Deliver a separately installable client SDK and integrate one representative durable Toolbox operation for the Core 0.3.0 milestone. Apply release strategy v1.1, DN-01–DN-07 in [Core #1068] and DO-01–DO-08 in [Toolbox #255]. [Core #735] owns integrated release acceptance. The constitutions and accepted ADRs retain architectural authority. Proposed ADRs retain their status. Recording this plan does not authorize implementation or default enablement.

## Scope and delivery ownership

| Owner | Deliverable |
| --- | --- |
| Core #639 | The distributed client, its dependencies, bindings, entry points and aliases. Implement submission, authoritative status lookup, result retrieval, cancellation, typed errors and correlated delivery. Integrate with the Core-owned journal and prove HTTP interoperability against a compatible published Toolbox revision. |
| [Core #632] | Coordinate the public REST boundary, interoperable contracts and fixtures with their owners. REST is the primary supported transport. MCP HTTP remains a non-blocking evolution. |
| [Toolbox #255] | Own and publish the operational contracts. Own admission, durable operational authority, persistence, workers, attempts, fencing, resource accounting, cancellation, recovery, retention and terminal publication. Provide independently verifiable runtime and contract evidence. |
| [Core #640] | Own observation validation against the current operation, target and context; durable idempotent application of the logical effect; symbolic state; and bounded replanning. |
| [Core #804] | Identify actual consumers and migrate or retire their operational paths. Supply differential and path-retirement evidence used to complete the client split. |
| [Core #908] | Own the distinct logical contract identity, historical checkpoints and plan bindings, and explicit adapters where the slice crosses that boundary. |
| [Core #1003] | Own the existing typed-cancellation correction in the SDK and affected consumers. Reuse its implementation and regression evidence here. |

## SDK-01 — Recoverable operational identity

Require a recoverable operation identity and operation-to-command correlation **before first submission**. The Core component that owns the journal persists the correlation between the logical work and its remote operation. #639 owns the integration of that persistence boundary with the client and its recovery behavior. Workflow state, plan bindings and logical decisions remain under Core authority.

A journal read or write failure, a lost response, an unavailable or inconclusive authoritative lookup, or expiry does not by itself authorize a new identity. Distinguish a contractually authoritative proof of absence from inability to recover state. After uncertain admission, preserve the original identity and reconcile with the operational authority. If the identity cannot be recovered or correlation cannot be verified, suspend execution through this path and return an explicit unresolved outcome. Apply only the recovery actions permitted by the published contract and the Core workflow. A stale or expired lookup cannot stand in for proven pre-admission refusal.

The current journal can fall back to a fresh identity after a failed lookup. This risk was identified by source inspection and remains pending reproduction and correction. Add negative tests that inject journal read and persistence failures before submission and after remote admission, including restart after a lost response. Before admission, verify that the client cannot submit without recoverable identity. After possible admission, verify that a failed journal or lookup cannot trigger a new identity, a duplicate execution or a switch to an independent authority. See the [existing Core journal](https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/backend/services/operation_journal.py).

## SDK-02 — Client package and operational boundary

Classify each symbol by purpose and reachable consumer. Verify the installed distribution and the actual Core and CLI entry points, including aliases, fallback and recovery paths. #804 owns migration or retirement of operational consumers. #639 owns the distribution, dependencies, entry points, bindings and compatibility aliases after that migration.

| Surface in the current SDK | Disposition to verify |
| --- | --- |
| `operations/formula.py` | Formula composition, crop preparation, local geometry and LaTeX candidate ranking. Identify the consumers and retire client operational execution after migration. Preserve legitimate Core decisions. |
| `operations/fusion.py` | Dual extraction composition and local Docstruct fusion. #804 covers client and direct Core consumers. Verify the distributed client and aliases no longer reach that operation. |
| `operations/page_judge.py` | Operational render-and-judge composition. Retain thin remote bindings and relocate or retire the composition through #804. |
| `cli.py` | Public formula and judgement commands currently reach the operational modules. Test the actual executable and every retained command or alias. |
| `toolbox/clients/pdf.py` | Classify `plan_downscale` and `downscale_image` separately. The former reads dimensions and derives a size locally; the latter delegates rendering. Justify retained transport or boundary preparation, or route operational derivation through #804. Preserve input validation and legitimate no-op behavior. |
| `toolbox/results/layout.py` | Binding and validation for the structured-document boundary. Preserve justified Docstruct contract and vocabulary dependencies, with #908's distinct logical identity where applicable. |
| `runtime.py` | Sync bridge for client coroutines. Preserve legitimate caller integration; it is not a capability worker. |
| REST client, transport, catalogue, DTOs and artifact references | Preserve thin transport, serialization, binding validation and interoperable references. Apply the durable client's error and failover rules to every supported entry point. |

G04 requires isolated installation **and** behavioral verification that no operational document composition is reachable, directly or indirectly, in the distributed client. Inventory legitimate and transitional dependencies and preserve justified contract dependencies. For each alias retained, demonstrate routing to the supported remote path and document consumers, compatibility and exit criteria. G05 requires independent Toolbox and Docstruct boundaries with directional dependency guards. Reference the independently owned Toolbox runtime evidence.

## SDK-03 — Cancellation and compatibility

Reuse [Core #1003]. Preserve the contractual mapping for `409 operation_cancelled`, distinguish it from other conflicts and from a provider failure, and verify behavior with and without an existing local task-cancel marker. A cancelled operation must not be treated as recoverable failure or automatically cause an execution retry, endpoint failover, a secondary-provider call or a vision fallback.

Distinguish a **cancellation request** from the **terminal cancellation of an operation**, from **workflow cancellation**, and from **physical termination** of the worker or provider. Preserve authorized status queries and retrieval of the terminal outcome. A cancellation acknowledgement does not prove physical work ended or that capacity was released. Apply [ADR-0035] when cancellation races publication. Preserve legitimate later Core decisions for a still-active workflow under a valid plan. Such a decision is separate from automatically retrying or substituting the cancelled operation.

## SDK-04 — Operational authority and version compatibility

Consume the lifecycle contracts published through [Toolbox #255] and the fixtures coordinated by [Core #632]. Exercise the compatible Toolbox revision over real HTTP. Identified synchronous and asynchronous calls of the selected capability use the same operational authority. Prevent silent failover to endpoints with independent authorities, including across mixed versions. An endpoint that cannot participate in the same authority must not become an implicit route to new execution.

Preserve [ADR-0019]: `attempt_id` identifies an HTTP attempt. A transport retry preserves `operation_id` and is distinct from redelivery of a persisted result and a new operational attempt. The Toolbox decides whether a new operational attempt is safe and permitted. Require authoritative status and result recovery after response loss. Apply the published recovery, deduplication and expiry windows. Test both cross-mode directions, endpoint incompatibility, explicit expiry, and rollout and rollback with pending operations. Keep a compatible recovery path, drain pending work, or refuse unsupported transitions explicitly. Verify that no path silently reexecutes under either the original or a new identity. Distributed exactly-once execution is outside the contract.

## SDK-05 — Incremental delivery and independent acceptance

1. Inventory the package, compatibility surface and reachable consumers with #804. Retire operational paths from the distribution as the corresponding published capabilities and consumer evidence become available.
2. Reuse the #1003 cancellation correction. Agree interoperable fixtures with #632 and Toolbox #255 for success, conflicting identity, uncertain admission, lookup unavailability, expiry and cancellation. Use #908 adapters and historical fixtures only where the slice crosses the changed logical contract.
3. Verify the client against those fixtures independently. Use the published Toolbox revision to demonstrate real HTTP submission, query, retrieval, cancellation, supported mixed-version and cross-mode behavior, and compatibility for supported synchronous and public paths. Exercise journal failure, response loss, restart and supported transition or rollback without implicit reexecution.
4. Provide the correlated result and evidence to #640 and the integrated record in #735. The shared G07/G08 run exercises the actual planned capability, operational recovery, logical application and bounded replanning. #639 contributes client evidence. #640 owns the logical checks and #735 owns the shared run and integrated acceptance.

**Own acceptance for #639:** G04 requires the installed client, entry points and retained aliases to be free of operational document composition and tested under failure and recovery. G05 requires dependency guards and independent runtime evidence from the respective owners. G06 requires versioned contract and validator compatibility, including synchronous paths and the applicable historical adapters. The client contribution to G07 requires real HTTP interoperability with a compatible Toolbox revision, durable recovery, correlated result delivery, cancellation and absence of unintended execution. These are dependencies on deliverables and observed behavior. Formal closure of #255 or #640, the joint qualification outcome and release publication are separate from #639 closure.

The preliminary preferred candidate is `math.recognize@1` through `formula-recognizer`. Demonstrate actual remote recognition and a recoverable typed result with provider provenance. Preserve `obligations@2.4`, bootstrap and the accepted ADR-0036 behavior. `document.structure.extract` may qualify asynchronous bootstrap recovery while remaining a bootstrap operation. Keep the final capability, provider, versions, persistence, topology, retention, numeric limits, rollout and rollback policy, any complementary scenario and default enablement pending approval.

## SDK-06 — Historical traceability

Preserve the [November review](https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7081737028), the [0.3.0 milestone decision](https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7087286488) and the [reconstruction of the original PR plan](https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7087800078). The earlier body is translated below. The linked original preserves the source verbatim. It records the rationale and earlier criteria. The active scope above records the current dispositions.

| Former delivery | Reconciled disposition |
| --- | --- |
| PR 1 — Client SDK and MCP client | Retain client separation. Use the supported REST boundary and thin bindings. Retain tested aliases with an explicit compatibility and retirement policy. |
| PR 2 — Toolbox runtime and local compositions | Retain runtime independence. Track operational consumers and migration in #804, and distribution, dependency and alias removal in #639. |
| PR 3 — Asynchronous contracts and events | Reuse ADR-0019 transport identities and consume Toolbox-owned versioned REST lifecycle contracts and fixtures coordinated by #632. |
| PR 4 — Durable queue and workers | Transfer operational durability, admission, workers and recovery to Toolbox #255. Evaluate the approved alternatives there without assuming a broker or final technology. |
| PR 5 — Asynchronous Core coordinator | Keep client submission, tracking and correlated delivery in #639. Assign logical application and replanning to #640 and shared qualification to #735. |

Reconciliation baselines are Core `f5ee6c730158d0244be738ac91a797dc280e01b1` and Toolbox `9043b0b30f192339277468e410389829af01526c`. Record separately the versions exercised for qualification.

<details>
<summary>Previous issue body — English translation of the entry archived on 2026-12-05 UTC</summary>

- **Previous title (translation):** [Refactor][0.3.0] Separate the Core and Toolbox SDKs and implement asynchronous capability execution
- **Previous original body SHA-256 (UTF-8):** `7daa5783b4fb1d1f5ef45e5688e37661902f1e02b670836de2725d5944be1af6`
- **Last recorded body revision:** 2026-11-23T00:24:04Z

# [Refactor][0.3.0] Separate the Core and Toolbox SDKs and implement asynchronous capability execution

> **Note (2026-11-22):** The original issue text was cut off after the responsibilities table, and sections 4 and 5 were lost. Both sections were rewritten and are marked as additions. They follow the consolidated plan (#735) and proposed ADRs 0027–0029 in #739. In the event of a conflict, #735 prevails.
>
> **Update (2026-11-23), following the [#735 review](https://github.com/A11yDevs/acessilia/issues/735#issuecomment-7088189117):** The "Toolbox SDK" becomes the operational runtime owned by the Toolbox. The default is an internal package, `acessilia_toolbox.operations`. A separately distributed `acessilia-toolbox-sdk` will be created only if a concrete external consumer emerges. Sections 2, 4 (PR 2), 5 and 8 were adjusted accordingly.

## 1. Context and motivation

This issue specifies the **second refactoring stage of the 0.3.0 cycle**, continuing #632 and preparing the architecture for the neuro-symbolic experiments in #619.

The first stage establishes architectural boundaries, contracts and responsibilities. This stage is intended to deliver two changes:

1. Physically separate the libraries for integration and operational execution.
2. Introduce asynchronous capability execution in the Toolbox while keeping workflow coordination in the Core.

The fundamental architectural decision remains:

> **The Core owns the workflow; the Toolbox owns capability execution.**

The Toolbox should not take on strategic planning, overall plan coordination or replanning decisions.

**Related issues:** #632 (first stage) and #619 (neuro-symbolic research).

## 2. Objectives

- [ ] Physically separate `acessilia-core-sdk` from the Toolbox operational runtime (`acessilia_toolbox.operations` by default, or `acessilia-toolbox-sdk` if an external consumer emerges, see §4, PR 2), with independent distribution and testing.
- [ ] Preserve the public compatibility of `acessilia-sdk` through a transition layer.
- [ ] Introduce versioned contracts for asynchronous commands, states, results and events.
- [ ] Implement durable queues and workers in the Toolbox for operational capability execution.
- [ ] Adapt the Core workflow coordinator to track asynchronous results.
- [ ] Preserve existing processing flows and the Web, Telegram and CLI interfaces.

**Release scope:** All these activities belong to the **0.3.0** cycle rather than 0.4.0.

## 3. Target architecture

```
Frontend / Backend API
          |
          v
CORE
  +-- PlanningEngine (PDDL / future LLM)
  +-- Workflow Coordinator
  |      +-- Logical workflow state
  |      +-- Dependencies and subplans
  |      +-- Replanning
  |
  +-- Core SDK / ToolboxClient
          |
          v
Toolbox API (REST/MCP)
          |
          v
Capability Command
          |
          v
Asynchronous execution queue
          |
          v
Toolbox Workers
  +-- Toolbox SDK
  +-- Docstruct
  +-- Providers
          |
          v
Execution Result / Event
          |
          v
Core Workflow Coordinator
```

### Responsibilities

| Component | Responsibility |
|---|---|
| Core | Planning, coordination, logical state, delegation and replanning |
| Core SDK | Toolbox integration, discovery, submission and tracking |
| Toolbox API | Validation and publication of operational commands |
| Queue | Durable delivery and distribution of commands |
| Workers | Capability execution, technical retries and results |
| Toolbox SDK | Reusable operational functions |
| Docstruct | Independent document algorithms and structures |

## 4. Scope and PRs

> *Section added on 2026-11-22 (the original text was lost).*

Implementation will be divided across five PRs. Each PR may be split into smaller slices, all linked to this issue.

### PR 1 — `acessilia-core-sdk`: integration with the Toolbox

**Repository:** `acessilia` (`libs/`)

- [ ] Create the `acessilia-core-sdk` package with what the Core and external clients consume: contracts, configuration, transport, typed errors, artifact references (ADR-0015) and failover (ADR-0006).
- [ ] Include the **generic capability client** from ADR-0027: catalog discovery, `invoke(capability_id, version, inputs, identifiers)`, progress and cancellation over MCP on HTTP.
- [ ] Keep the existing typed clients as thin wrappers around the generic client. Freeze that wrapper set without adding new ones.
- [ ] Require no heavyweight dependencies (constitution, P2). Provide isolated installation and tests in CI.

**Acceptance criteria:** The package can be installed and tested independently. The Core imports it in place of `acessilia_sdk.toolbox`. `tests/test_architecture_layers.py` covers imports.

### PR 2 — Toolbox operational runtime: reusable operational functions

**Repository:** `acessilia-toolbox` (runtime owner). Work in `acessilia` is limited to removing operations and providing the compatibility layer.

- [ ] Create the operational runtime **inside the Toolbox**, by default as `acessilia_toolbox.operations` (Alternative A from the #735 review). The migrated operations have no consumers outside the Core, benchmarks and tests. Distribute a separate `acessilia-toolbox-sdk` only if a concrete external consumer emerges (Alternative B).
- [ ] Move the operations in `acessilia_sdk.operations` (`formula`, `fusion`, `page_judge`) there and expose them as composite capabilities.
- [ ] Separate pure transformations, delegated to a pinned version of Docstruct, from I/O operations such as calls to providers.
- [ ] The runtime must not plan or coordinate workflows or depend on the Core or Core SDK.
- [ ] The Core stops executing these operations in-process (ADR-0028). `acessilia-sdk` keeps only a deprecated alias during the transition.

**Acceptance criteria:**
- The runtime can be tested without installing the Core.
- Composite capabilities produce the same results as the existing operations in differential tests.
- CI prevents the runtime from depending on the Core or Core SDK.

### PR 3 — Versioned asynchronous contracts

**Repositories:** `acessilia-toolbox` (contract owner, ADR-0004) and `acessilia`

- [ ] Define the command, operational state, result and event of a capability execution by **extending** existing mechanisms instead of creating parallel models:
  - `task_id`, `operation_id` and `attempt_id`, plus remote cancellation (ADR-0019).
  - The Core operations journal and checkpoints (ADR-0020).
  - The Toolbox result envelope and provenance.
- [ ] Define the mappings for MCP (`_meta`, progress and cancellation per ADR-0027) and for REST.
- [ ] Define operational states and transitions: accepted, running, completed, failed and cancelled. Keep these distinct from the logical workflow states (#632).
- [ ] Publish versioned schemas and a contract fixture consumed by the SDK (`scripts/check_capability_contract.py`).

**Acceptance criteria:** Publish and version schemas. Test serialization and compatibility. Recognize a duplicate command carrying the same `operation_id`.

### PR 4 — Durable queues and workers in the Toolbox

**Repository:** `acessilia-toolbox`

- [ ] Write an ADR about a stateful Toolbox covering the queue backend, retention, recovery and security. At the time, the Toolbox describes itself as *stateless*.
- [ ] Provide asynchronous capability submission, dispatch to workers and bounded technical retries.
- [ ] Deduplicate by `operation_id` and recover in-flight commands after worker failure.
- [ ] Provide concurrency limits and backpressure, plus cooperative cancellation.
- [ ] Retain the queue-free synchronous mode for development, testing and fast capabilities.
- [ ] Keep asynchronous execution **disabled by default** until durability and recovery are validated (§6).

**Acceptance criteria:** Test duplicate delivery, worker death and Toolbox restart without result loss. Document deployment and rollback.

### PR 5 — Core coordinator for asynchronous results

**Repository:** `acessilia`

- [ ] The coordinator submits commands and tracks results and events through the Core SDK, using the ADR-0020 journal for correlation.
- [ ] A result updates logical state once per `operation_id`. Duplicate or late results are ignored (ADR-0029).
- [ ] Tracking resumes after the Core restarts.
- [ ] Public job contracts and the Web, Telegram and CLI interfaces remain compatible.

**Acceptance criteria:** Integration tests between the Core and Toolbox in synchronous and asynchronous modes, resumption after restart and staging validation.

## 5. Dependencies and organization

> *Section added on 2026-11-22 (the beginning of the original text was lost. The final three paragraphs are original).*

| PR | Scope | Repository | Priority | Dependency |
|---|---|---|---|---|
| PR 1 | `acessilia-core-sdk` and generic MCP client | acessilia | P0 | ADR-0027 and MCP over HTTP in the Toolbox |
| PR 2 | Toolbox operational runtime and composite operations | acessilia-toolbox (owner), acessilia | P0 | ADR-0028 |
| PR 3 | Versioned asynchronous contracts | acessilia-toolbox, acessilia | P0 | ADRs 0019/0020/0027 |
| PR 4 | Durable queues and workers | acessilia-toolbox | P0 | PR 3 and an ADR for a stateful Toolbox |
| PR 5 | Asynchronous Core coordinator | acessilia | P0 | PR 1, PR 3 and PR 4 |

PRs 1 and 2 can be developed in parallel.

PR 3 should establish the contracts before PRs 4 and 5 are integrated.

Changes in the Core and Toolbox should use compatible contract versions and avoid one repository depending on changes that the other has yet to publish.

## 6. Scope and schedule for version 0.3.0

**This issue will be implemented in the same 0.3.0 cycle as issue #632.**

Dividing the work into stages does not change the milestone.

The suggested sequence is:

1. Complete or stabilize the contracts and interfaces required from #632.
2. Separate the SDKs and define the asynchronous contracts.
3. Implement queues and workers in the Toolbox.
4. Integrate the Core workflow coordinator.
5. Run tests, validate in staging and prepare the release.

The release date should account for completion of both stages and compatibility testing.

**The release must not ship with asynchronous execution enabled by default without validation of durability, recovery and operational safety.**

## 7. Out of scope

- [ ] Move the workflow coordinator into the Toolbox.
- [ ] Implement a second planner or strategic executor in the Toolbox.
- [ ] Introduce full neuro-symbolic planning or HTN/HDDL.
- [ ] Introduce dynamic synthesis of capabilities by LLMs.
- [ ] Execute dynamically generated code without dedicated safety mechanisms.
- [ ] Fully refactor the SDK and Docstruct towards functional programming and immutability.
- [ ] Require independent Git repositories for each SDK.
- [ ] Replace REST entirely with MCP.
- [ ] Rewrite the existing frontends.

Further development of the SDKs and Docstruct will be addressed in a later cycle, in line with the architecture established in #632.

## 8. General completion criteria

- [ ] `acessilia-core-sdk` can be installed and tested independently.
- [ ] The Toolbox operational runtime can be tested separately without installing the Core, and belongs to the Toolbox.
- [ ] `acessilia-sdk` remains functional during the compatibility period.
- [ ] Docstruct remains independent.
- [ ] The asynchronous contracts are versioned and shared.
- [ ] The Toolbox executes capabilities through queues and workers.
- [ ] Duplicate commands and worker failures are handled correctly.
- [ ] Operational states and results are recoverable.
- [ ] The Core coordinates workflows using asynchronous execution.
- [ ] Logical tracking can resume after restarts.
- [ ] Public job contracts remain compatible.
- [ ] Unit, integration and regression tests pass.
- [ ] Deployment and rollback documentation is available.
- [ ] The implementation is validated in staging.
- [ ] The PRs are linked to this issue and milestone 0.3.0.

## 9. Expected outcome

By the end of this second stage, Acessilia should have:

1. Two physically independent and reusable SDKs.
2. Temporary compatibility with the previous interface.
3. Explicit contracts for asynchronous execution.
4. Capabilities executed by Toolbox workers.
5. Workflows coordinated and tracked by the Core.
6. Recoverable and traceable operational results.
7. An architecture prepared for hierarchical planning, replanning and dynamic capability composition.

The delivery should reduce coupling between intelligence and execution, improve operational scalability and provide a verifiable basis for the experiments in #619.

**Final architectural principle:**

> **The Core plans and coordinates. The Toolbox executes asynchronously.**

---

- **Related issues:** #632 and #619. Consolidated plan: #735.
- **Cycle/milestone:** `0.3.0`
- **Type:** Architectural refactoring
- **Priority:** High
- **Repositories:** `A11yDevs/acessilia` and `A11yDevs/acessilia-toolbox`
- **Suggested labels:** `refactor`, `architecture`, `enhancement`

</details>

[Core #735]: https://github.com/A11yDevs/acessilia/issues/735
[Core #1068]: https://github.com/A11yDevs/acessilia/issues/1068
[Core #632]: https://github.com/A11yDevs/acessilia/issues/632
[Core #640]: https://github.com/A11yDevs/acessilia/issues/640
[Core #804]: https://github.com/A11yDevs/acessilia/issues/804
[Core #908]: https://github.com/A11yDevs/acessilia/issues/908
[Core #1003]: https://github.com/A11yDevs/acessilia/issues/1003
[Toolbox #255]: https://github.com/A11yDevs/acessilia-toolbox/issues/255
[ADR-0019]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0019-operation-identifiers-and-cancellation.md
[ADR-0035]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0035-cancellation-publication-boundary.md
