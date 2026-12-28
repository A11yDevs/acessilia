# Human Ratification Record — Single-Host Pilot Scope (Recoverable Identified Operations)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](HUMAN-RATIFICATION.pt-br.md)

- **Parent ADR:** [ADR-0044](../0044-recoverable-identified-operations.md) ([português brasileiro](../0044-recoverable-identified-operations.pt-br.md))
- **Candidate ADR Status:** `Proposed` when this record was written (PR #1083); Accepted on 2026-12-28 for the single-host pilot
- **Ratification Scope:** Single-host pilot only (`0.3.0`)
- **Date:** 2026-12-06
- **Related Issues:** Toolbox [#255](https://github.com/A11yDevs/acessilia-toolbox/issues/255); Core [#632](https://github.com/A11yDevs/acessilia/issues/632), [#639](https://github.com/A11yDevs/acessilia/issues/639), [#640](https://github.com/A11yDevs/acessilia/issues/640), [#735](https://github.com/A11yDevs/acessilia/issues/735), [#908](https://github.com/A11yDevs/acessilia/issues/908), [#1068](https://github.com/A11yDevs/acessilia/issues/1068)
- **Supporting Package:** [package/README.md](package/README.md) ([provenance.json](package/provenance.json), [experimental-evidence-summary.md](package/experimental-evidence-summary.md), [decision-register.md](package/decision-register.md))

> **EXPLICIT BOUNDARY OF THIS RATIFICATION:**
>
> - This human ratification applies **exclusively to the single-host pilot scope**.
> - It is **NOT full approval of the candidate ADR**; the candidate ADR remains strictly **`Proposed`** with an **unallocated identifier** and is **NOT `Accepted`**.
> - Recording the ratification does **not** mandate merging, which requires maintainer approval (route adoption is settled by Decision 3, G07/G08/P3, 2026-12-12); it does **NOT authorize production deployment**, does **NOT declare release gates**, and does **NOT publish U1/U2/U4 or experiment branches**.

## 1. Twelve Ratified Decisions (Single-Host Pilot Scope)

1. **SQLite WAL as preferred operational persistence:** Adopt SQLite in WAL mode as the preferred operational persistence for both Core and Toolbox, using **independent databases** and preserving strict component state ownership (Core owns its logical/journal state; Toolbox owns its operational record; no shared cross-component database).
2. **SQLite-first policy:** Do **not** introduce PostgreSQL, Redis/Valkey, or external message brokers without empirical evidence of a material limitation **and** specific human approval.
3. **Upstream SQLite version floor `>= 3.51.3`:** Require upstream SQLite **`>= 3.51.3`** via a corrected and pinned container build with verifiable provenance, paired with a mandatory **startup guard inspecting the effective loaded SQLite library** (`sqlite3.sqlite_version_info`). Relying on vendor backports in place of upstream `>= 3.51.3` requires specific human approval.
4. **Window-bounded deduplication; no `UUIDv7`/watermark in this release:** Keep deduplication explicitly bounded by the retention window, preserve legacy compatibility, and prohibit automatic replay after expiry. **Do NOT implement `UUIDv7` or retention watermarks in this release (`0.3.0`).**
5. **Persisted authority and intent before first submission (fail-closed):** Persist operational authority and submission intent **before** the first remote submission, operate **fail-closed** on persistence or lookup uncertainty, and strictly block silent cross-authority failover under uncertainty.
6. **Single-host Toolbox topology on shared local POSIX storage:** Run the Toolbox in a single-host topology backed by shared persistent local POSIX storage, with explicit verification of file locking and WAL/SHM (`-wal`/`-shm`) coherence (never NFS/SMB/EFS or multi-host shared storage).
7. **Direct worker acquisition via durable transactional record (`DO-01`), no broker:** Acquire operational work directly from the durable transactional operational record without introducing an independent message broker (`DO-01`).
8. **Ratify `DO-08`:** Ratify `DO-08` — explicit recording of guarantees, limitations, exclusions, residual risks, and deployment conditions.
9. **Require correction of `DO-03`:** Require correcting `DO-03` so that lease or deadline expiration **never** confirms physical termination without evidence; physical capacity reservations must remain conservative (accounting for possibly active work until termination is confirmed or reconciled).
10. **Explicit retention and recovery policies:** Specify explicit retention and recovery policies that clearly distinguish (a) result payloads, (b) deduplication markers (tombstones), (c) live input/output artifacts, and (d) operational states.
11. **Minimum observability:** Require minimum observability covering write/lock contention, transaction latency, WAL file growth, checkpoint progress/stalls, disk usage/headroom, worker leases, and uncertain/unresolved operational states.
12. **Separate process-crash and host-reboot/power-loss qualification:** Keep process-crash qualification (`SIGKILL` / `os._exit(137)`) strictly separate from host-reboot and power-loss qualification; isolated experimental runs (`W1`/`W2`) **do not certify production durability**.

## 2. Continuity Authorization and Execution Governance

- **Parallel continuation of `#255` and `#639`:** Implementation work on Toolbox `#255` and Core `#639` is authorized to proceed in parallel **once contractual dependencies are satisfied**, respecting local execution limits (`<= 2` local workers).
- **Sequencing of `#640`:** Core `#640` proceeds after its dependencies are satisfied.
- **ADR-0040 validation mode:** Keep `observe` as the deployment default ([ADR-0040](../0040-provider-output-validation.md)); activating `enforce` requires separate explicit authorization and evidence.
- **Lifecycle separation:** Maintain strict separation across **experiment -> implementation -> staging/homologation -> production**.
- **Review, traceability, and merge discipline:** All implementations require **architectural review** and full **traceability**. **No automatic merges** and **no premature release gates** are permitted.

## 3. Evolutionary Principle

- **Evidence-driven replacement:** Replace SQLite **only** when backed by measurable empirical evidence of a material limitation that SQLite WAL cannot satisfy.
- **Domain-oriented persistence boundaries:** Keep persistence abstractions oriented around the domain without introducing premature multi-database adapters or speculative repository layers.
- **Guiding design principles:** Uphold **KISS**, **YAGNI**, **component autonomy**, **recoverability**, and **evidence-driven evolution**.

## 4. Pending Conditions (Blocking Before Full ADR Adoption or Production Promotion)

This ratification does **not** clear any of the following conditions, all of which remain pending:

1. **Qualified SQLite `>= 3.51.3` build + startup guard:** Reproducible, pinned container build with verifiable provenance delivering effective SQLite `>= 3.51.3` (or specifically human-approved backport) plus mandatory startup guard over the effective library.
2. **Explicit retention and recovery policy:** Written and verified policy distinguishing result payloads, deduplication markers, live artifacts, and operational states.
3. **Minimum observability:** Implemented and verified instrumentation for contention, latency, WAL growth, checkpoints, disk headroom, leases, and uncertain operational states.
4. **Correction of `DO-03`:** Conservative physical capacity reservation logic ensuring lease/deadline expiry does not confirm physical termination without evidence.
5. **Host-reboot and power-loss qualification:** Dedicated durability qualification on target local POSIX storage, separate from process-crash tests.
6. **Separate `enforce` authorization:** Independent decision and evidence before activating ADR-0040 `enforce` mode (keeping `observe` as default).
7. **Architectural review of implementations:** Formal architectural review of the `#255`, `#639`, and `#640` implementations prior to any ADR acceptance, merge, or gate declaration.
