# Experimental Evidence Summary — W1 (Toolbox SQLite WAL) and W2 (Core Recoverable Journal)

> **Scope & Evidence Class: EXPERIMENTAL MEASUREMENTS AND ORACLES ONLY — NOT PRODUCTION DURABILITY PROOF.**
>
> - Both experiments ran in isolated, disposable local worktrees without modifying production runtime or publishing experiment branches.
> - Results provide empirical feasibility and risk measurements informing the **Proposed** candidate ADR ([recoverable-identified-operations.candidate.md](../recoverable-identified-operations.candidate.md)). They **do not prove production runtime durability**, **do not accept the ADR**, **do not authorize runtime implementation**, and **do not declare or satisfy G07/G08 release gates**.
> - Toolbox experimental artifacts remain under `A11yDevs/acessilia-toolbox` ownership (Toolbox #255 / [ADR-0004](../../0004-single-source-of-truth-for-contracts.md)).

## Source Report Provenance

| Experiment | Repository & Base Commit | Disposable Worktree Label | Report Path (in worktree) | Bytes | SHA-256 | Verdict |
| --- | --- | --- | --- | ---: | --- | --- |
| **W1 — Toolbox SQLite WAL** | `A11yDevs/acessilia-toolbox` @ `47be63e17b362210f15d1ff90801e816a8723891` | `acessilia-toolbox/exp-w1-sqlite-wal` | `experiments/w1_sqlite_wal/REPORT.md` | `24216` | `26d1c6572cad2bfd8ef3bcd1b216a4d0c852a994c6b554848b12cb0957d75838` | **CONDITIONAL GO** |
| **W2 — Core Journal (#639)** | `A11yDevs/acessilia` @ `f5fab9d21ed0ebe6b302b711409fcaf6ae605a99` | `acessilia/exp-w2-journal` | `var/w2/exp-w2-report.md` | `17571` | `977737486a5b4fd15b59767d398a6f112d8e97be266e742a0700d6c9a77d0273` | **CONDITIONAL GO** |

Machine-readable references are also recorded in [provenance.json](provenance.json) under `experimental_evidence_refs`.

## W1 — Toolbox SQLite WAL (`CONDITIONAL GO`)

Isolated prototype evaluating a single-host transactional operational record with direct worker acquisition (`DO-01`, zero external dependencies beyond Python standard-library `sqlite3`, no broker, no PostgreSQL/Redis/RabbitMQ, no multi-DB abstraction):

- **Scenario matrix:** `13/13` scenarios (`E01`–`E13`) passed across macOS host and Linux `python:3.12-slim` container.
- **Deduplication and write contention (`E01`, `E02`, `E13`):** `0` duplicate acquisitions/executions; `0` `SQLITE_BUSY` errors with `isolation_level=None` + `BEGIN IMMEDIATE` (120/120 ops in `E02`, 40/40 cross-container ops in `E13`), versus `16` (host) to `30` (container) immediate `SQLITE_BUSY` errors and `3/60` stuck operations under `BEGIN DEFERRED`.
- **Throughput (`E09`):** `~1,012 commits/s` (`p50 1.128 ms`) with `synchronous=FULL` in Linux container (`1,631 commits/s` on macOS host), with concurrent status reads at `0.023–0.030 ms` p50 — dispensing with an independent broker (`DO-01`) for 0.3.0 single-host scope.
- **Restart & cross-container recovery (`E05`, `E07`, `E13`):** `40/40` operations succeeded across API + worker container restarts sharing a local Docker volume (`PRAGMA integrity_check=ok`, `0` duplicates, `0` `SQLITE_BUSY`); abrupt `os._exit(137)` worker crashes recovered under fenced ownership generation.
- **Disk exhaustion (`E08`):** Under real Linux 1 MiB `tmpfs` `ENOSPC`, `17` committed operations remained intact (`PRAGMA integrity_check=ok`) after `database or disk is full`.
- **WAL growth and retention (`E10`, `E12`):** Under a single long-lived open read transaction, `-wal` grew `~7.4x` (`4.14 MiB` to `30.53 MiB`) blocking checkpoints until the reader closed (`wal_checkpoint(TRUNCATE)` -> `0 B`). Purged tombstones occupied `~1.31 KiB/op` in container (`~1.31–1.39 KiB/op`). `UUIDv7` + monotonic watermark (`E12`) deterministically rejected post-window late IDs.
- **Critical container integrity finding (blocking prerequisite):** The current base container image `python:3.12-slim` (Debian 13.8 Trixie) ships `libsqlite3-0` `3.46.1-7+deb13u2` (`sqlite3.sqlite_version == "3.46.1"`), whose Debian changelog confirms **absence of the upstream SQLite `3.51.3` WAL-reset corruption fix**. Promoting SQLite WAL to production requires upgrading container SQLite to **`>= 3.51.3`** (or a verified backport) plus a **mandatory startup version guard** (`sqlite3.sqlite_version_info >= (3, 51, 3)`).

### W1 Mandatory Conditions Before Production Adoption

1. Container SQLite `>= 3.51.3` (or verified backport) enforced by a startup version guard.
2. Strict `isolation_level=None` + `BEGIN IMMEDIATE` for all writes; no long-lived open read transactions.
3. Strictly single-host local POSIX volume (`ext4`/`xfs`, local Docker volume or bind mount); never NFS/SMB/EFS or multi-host shared storage.
4. Explicit post-window late-ID policy (e.g., server-verifiable timestamp-bearing IDs such as `UUIDv7` + watermark, or explicit non-perpetual boundary for opaque IDs).

## W2 — Core Recoverable Journal (`CONDITIONAL GO`)

Isolated prototype reusing Core's existing SQLite `history.db` (`operation_journal` evolved additively from 5 to 12 columns in `WAL + synchronous=FULL` with `BEGIN IMMEDIATE`), hardened `operation_registry.py`, `job_checkpoint.py`, and `checkpointing.py` (no second journal, no new packages or services, logical authority retained in Core):

- **Baseline U2 defect reproduction:** `12/12` U2 failure scenarios (`F1.1`–`F3.1`) reproduced deterministically against unmodified baseline `f5fab9d2`.
- **Mitigation verification:** `8/8` combined mitigation checks passed, covering all `12` reproduced scenarios (`0` submissions under SQLite write failure, `100%` silent authority-switch attempts blocked, `0` duplicate UUIDs under concurrent slot races, fail-closed `lookup="unknown"` distinct from proven absence, strict checkpoint envelope/phase/task validation and `EACCES` classification).
- **Abrupt crash recovery:** `30/30` child processes terminated abruptly via `os._exit(137)` after pre-submit reservation and admission recovered with `30/30` (`100%`) `operation_id` and `authority` preservation, `0` duplicate provider executions, `0` newly minted IDs, and `PRAGMA integrity_check=ok`.
- **Reconciliation and historical compatibility:** `6/6` post-submission reconciliation scenarios (`finished`, `running`, `409 operation_cancelled`, `503` unavailable, `410` expired, `404` uncertain) passed with `0` new IDs and `0` authority switches; historical 5-column journal rows and v1 checkpoints remained compatible.
- **Multi-process contention benchmark:** `541.6 write-tx/s` under `WAL + synchronous=FULL` (2 worker processes sharing `history.db` with `job_store.py`; `300/300` rows persisted, `0` errors, `reserve()` p50 `0.962 ms`, `PRAGMA integrity_check=ok`; note W2 tested `busy_timeout=10000` ms under shared `history.db` contention, compared against the `5000` ms candidate baseline).
- **Existing Core regression suites:** `199/199` existing Core tests passed (`ruff` and `mypy` clean in the isolated prototype).

### W2 Residual Limitations and Conditions

1. Production wiring across Core callers, `ToolboxCapabilityClient` (`libs/sdk` — no silent cross-authority failover after uncertain admission), and `recover_pending_jobs()` remains pending separate authorized implementation (#639).
2. W2 simulated the Toolbox authority in-process; real HTTP interoperability against Toolbox (#255) and integrated qualification (#639/#640/#735) remain pending.
3. Local SQLite limits remain: strictly single-host local POSIX storage (no NFS/FUSE, no multi-replica shared state); `WAL + FULL` latency must be re-measured on target Linux production storage; distributed `exactly-once` remains out of scope.
