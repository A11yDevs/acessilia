# C-10 (#1135) Core Migration — Ownership and Sequencing Decision Package

**Status:** Decision package for maintainer review. Does not change any ADR, AEP, Project, code, or issue. Read-only analysis.
**Author:** Acessilia Architect (role per `SOUL.md`). Skill loaded: `acessilia-architecture-review` **v1.4**. ACP loaded: `acessilia-agent-protocol.md` v1.0.0 (candidate) — this package is **not** an ACP envelope: there is no PR, no HEAD/base pair under review, and nothing is published. Its evidence conventions (`provenance: OBSERVED/REPORTED/INFERRED`, explicit `limitations`) are followed informally, in prose.
**Baseline:** Core `A11yDevs/acessilia` worktree `1135-decision`, `develop` `f75c06341185e38a82aa9fa147fb5a16f11b75f6` (current HEAD; all code citations below are OBSERVED against this exact SHA). Toolbox `A11yDevs/acessilia-toolbox` `develop` `6425c9bcab834b986c42bfa5fe84142fb36aead4` (contents read via `gh api`, not cloned — see §7 Limitations).
**Inputs:** ratified R4 addendum `core-804-c08-c09-implementation-addendum.md`; F2/F3 accepted design §2.8; the C-09 decision package (`c09-decision-package.md`); issue #1135 and its recorded decisions OQ-3/OQ-4/OQ-5; and two prior Architect documents that already cover most of C-10's Core-phase ground in detail: `core-1135-c10-oracle-and-toolbox-contract.md` (fase 1, ratified 2026-12-10) and `core-1135-c10-phase2-implementation-spec.md` (fase 2/Core, D1–D12 ratified 2026-12-10). This package does not re-derive what those already settled; it **re-verifies their status against the current HEAD and the GitHub state one day later**, and answers the five questions the dispatch asks, several of which those documents answered only conditionally (pending C-10 Toolbox merge, pending C-05's helper, pending C-09's own readiness) that condition has now partly resolved.

---

## 0. What changed since the phase-2 spec was written (2026-12-10 → now)

| Item | 2026-12-10 state (phase2 spec) | Verified now (OBSERVED) |
|---|---|---|
| Toolbox PR #292 (`document.visual.context@1`/`document.table.normalize@1`) | Open, HEAD `755a9979`, precondition for everything | **MERGED** 2026-12-10T18:55Z. `document.visual.context.yaml`/`document.table.normalize.yaml` present on Toolbox `develop` at `6425c9b` |
| Toolbox PR #307 (pre-cache validation of both envelopes) | Not mentioned | **MERGED** 2026-12-10T20:55Z (issue #1135 comment, verified) |
| D9 — C-05 observability helper (`RunPorts.capability_records`) | "O C-05 ainda está em implementação... bloqueia o C-10" | **Resolved.** `capability_records.py` (six-state vocabulary), `attempt_capability_records` table (`backend/services/job_store.py:116-130,556-633`), and live wiring `backend/services/run_ports.py:68-76` (`JobCapabilityRecords(task_id, attempt_id) if task_id and attempt_id else None`) are all on `develop` now. **C-10 is no longer blocked on C-05.** |
| Repetition-collapsed oracle (19 cases) | Drafted in the fase-1 contract, not yet shipped | **Shipped.** `tests/fixtures/visual_context/deduplicate_description_oracle.json` and `tests/unit/test_visual_context_oracle.py` (4737 bytes) confirmed present on Toolbox `develop` via PR #292 |
| C-09 (#1132) | Toolbox publication not started; R4 ratified, no R5 yet | **Still not started.** No `document.math.mark_inline` capability on Toolbox `develop` (capability directory listing checked exhaustively). R5 addendum PR **#1159 is OPEN**, zero reviews, not ratified. No Core PR for #1132 exists |
| Call-site files (`pictures.py`, `vision_agent.py`, `enrichment/tables.py`, `output_schemas.py`, `handlers/content.py`, `handlers/tables.py`) | Spec's §5 line-level mapping, baseline `9d91f3b0` | `git log 9d91f3b0..f75c0634 -- <those 6 files>` is **empty** — the spec's call-site inventory, line numbers and the shared-file analysis (§3 below) are still accurate, unchanged |
| D7 pre-existing defect (`_TextSpanReader` collapsing `ArtifactNotFound`/`ProviderUnavailable` into "unavailable", `inline_math.py:85-108`, flagged by the C-09 package) | Live defect | **Still present**, unchanged (now at `inline_math.py:75-109`, same logic). Independent of both migrations; not addressed here (see `c09-decision-package.md` D7) |
| D12 batch-size-ceiling measurement (§5.3.1 of the phase2 spec) | Not run, named as a pre-implementation task | **Still not run.** No report, script output or fixture for it found anywhere in the repo or in this bot's `design-proposals/` |

**Net effect: the single biggest asymmetry driving every answer below is that C-10's Toolbox phase is fully merged and its only cross-cutting blocker (D9) is resolved, while C-09 has not even reached its own Toolbox publication — R5 is still an open, unratified PR.** C-10 Core is now the more-ready side of the pair the issue's acceptance criterion treats as coupled.

---

## 1. Decision D1 — single declared owner of `pipeline/handlers/tables.py`

### 1.1 What each side actually touches in the file (confirmed against current content, 162 lines)

| Caller | Lines | What it does today |
|---|---|---|
| C-09 Core (not started) | `:43-47` (import of `_mark_table_inline_math`, `inline_math_detection_status`, `run_text_spans` from `enrichment.inline_math`), `:96-102` (the `_mark_table_inline_math(...)` call inside `_enrich_tables`) | Per the phase2 spec §10 and re-confirmed by reading the file: C-09 changes the import and the call's internals (the function moves from local text-spans marking to `document.math.mark_inline@1`), not the surrounding control flow |
| C-10 Core, tables slice (PR-I2, not started) | `:84-95` (the `_enrich_table_structures(...)` call and how its result feeds `_mark_table_inline_math`'s `targets`), `:132-133` (the `_tables_to_read(...)` call, whose signature the phase2 spec §5.3 splits into a remote `assess_tables(...)` plus a pure selector) | Changes the *shape* of what's computed before and around line 96, without touching line 96's call itself |

`:96` (the C-09 call) and the C-10-affected lines (`:84`, `:132`) are adjacent but not overlapping statements in the same ~30-line function (`_enrich_tables`) and the same handler module. A sequential (not interleaved) edit by whichever side lands first is mechanically fine; a *concurrent* edit by two different PRs against the same base risks a merge conflict in a 30-line function and, worse, a silent logical mismatch if one side's refactor of `_tables_to_read` changes assumptions the other side's `_mark_table_inline_math` call depends on (e.g., ordering or targets semantics). This is why the issue itself requires a single declared owner rather than "both edit independently and rebase."

### 1.2 Options

- **A — Readiness order (recommended).** The owner of the next change to `pipeline/handlers/tables.py` is whichever of {C-09 Core, C-10 Core's tables slice (PR-I2)} is ready to open a PR against `develop` **first**; the other rebases its own delta onto the merged result. This is not a permanent assignment to one capability — it is a rule for resolving the current race, decided now instead of left to whichever branch happens to open first. Given §0 above, C-10's PR-I2 will in practice be the first side ready (C-09 cannot open a Toolbox PR before R5 is ratified, let alone a Core PR), so in practice **C-10 PR-I2 is the declared owner for the immediate next change**, and C-09 Core's later PR must rebase onto its merged state and add its own `:96`/import delta on top.
- **B — C-09-first, fixed order.** Keep the addendum's original framing ("Core-migration phase lands after the C-09 Core migration") literally: C-10's tables slice simply waits. Rejected as the default: it would gate C-10's already-unblocked tables slice on C-09's Toolbox publication, which has not even started and depends on an R5 ratification this package cannot predict the timing of. Available as a fallback only if the maintainer wants C-09 to keep structural priority regardless of readiness.
- **C — Joint PR.** Merge both deltas into one PR touching `handlers/tables.py` once both capabilities are otherwise ready, authored/reviewed as one unit specifically for this file. Avoids the rebase step in A but requires coordinating two otherwise-independent migrations' timing around one PR, and currently has no plausible timeline since C-09 is far behind.
- **D — Leave undecided.** Rejected — this is the exact ambiguity #1135's acceptance criterion ("the Core migration phase lands after the C-09 Core migration **or** under a single declared owner for `pipeline/handlers/tables.py`") asks the maintainer to resolve, and leaving it open is what already stalled both migrations' tables slice from starting.

### 1.3 Does the ownership decision need to precede *both* migrations?

**No.** Only whichever PR is the second to touch `pipeline/handlers/tables.py` needs the ownership rule to know it must rebase. Concretely:
- C-10's **images+pandoc slice (PR-I1)** never touches `pipeline/handlers/tables.py` at all (its call sites are `pictures.py` S1-S3 and `handlers/content.py` S8) — it needs **no** ownership decision and can start immediately (§2).
- C-10's **tables slice (PR-I2)** and C-09 Core both touch the file — this decision gates whichever of the two is opened second, and (recommendation A) should be settled now so neither author has to guess.

### 1.4 Recommendation

**Adopt Option A.** Declare that the next PR to merge against `pipeline/handlers/tables.py` from either migration owns the current state of the file; the other migration's author reads the merged diff and rebases their own, smaller delta on top. Record this as the answer to #1135's "single declared owner" acceptance clause. Given current readiness, communicate explicitly to whoever picks up C-09 Core later that C-10 PR-I2 is expected to land first and their import/line-96 delta must be written against its result, not against the current file.

---

## 2. Decision D2 — can C-10 Core start before C-09, and before C-09's R5 is ratified? Which slices are safe now?

### 2.1 Answer: yes, and the two phases are independent capabilities with no code dependency on each other

`document.visual.context@1`/`document.table.normalize@1` (C-10) and `document.math.mark_inline@1` (C-09) are different Toolbox capabilities, published independently, with independent schemas, providers and SHAs. Nothing in C-10's ratified fase-1 contract (`core-1135-c10-oracle-and-toolbox-contract.md`) or fase-2 spec references C-09's contract content, and R5 is purely about correcting C-09's own schema (span shape, fingerprinting, `spans_unavailable` semantics) — none of which C-10 reads or writes. **C-10 Core has no technical dependency on C-09's readiness or on R5's ratification.** The only coupling between the two is the shared file addressed in §1, and the addendum's original "C-10 depends on C-09, F4" framing was already narrowed by the C-06/C-10/C-11 addendum (§8 reconciliation table: *"Toolbox phase has no dependency on C-09; only the Core-migration phase shares `handlers/tables.py` with C-09"*) — confirmed still true here.

### 2.2 Slice-by-slice readiness, verified now

| Slice | Call sites | Touches `handlers/tables.py`? | Blocked on C-09/R5? | Blocked on anything else? | **Safe to start now?** |
|---|---|---|---|---|---|
| **PR-I1** — images + pandoc (S1 ownership, S2 context, S3 dedup, S8 pandoc validation) | `pictures.py` (S1-S3), `handlers/content.py` (S8) | No | No | No — Toolbox merged (§0), D9 resolved (§0), oracle shipped (§4) | **Yes, fully unblocked** |
| **PR-I2** — tables (S4 `assess_garble`, S5 `compare_reread`, S6 `backfill_from_text`, S7 `normalize_structured`) | `enrichment/tables.py` (S4-S7), feeds into `handlers/tables.py:84,132` | Yes | No (same independence argument as §2.1) | **Yes — two independent blockers**: (a) §1's ownership decision; (b) D12 batch-ceiling measurement not yet run (§4) | **No — blocked, but not by C-09** |

**Conclusion:** PR-I1 should start now; nothing about C-09's state, including R5's ratification timeline, has any bearing on it. PR-I2 is blocked today, but by its own two prerequisites (§1 and D12), not by C-09 — even if C-09 reached full readiness tomorrow, PR-I2 would still need the measurement task and the ownership rule settled first.

---

## 3. Decision D3 — exact dependency and sequencing between C-09 and C-10 Core, including the shared handler and the F4 boundary

```mermaid
graph TD
    subgraph "C-09 (#1132) — behind"
        R5PR["PR #1159: R5 addendum (OPEN, 0 reviews)"] --> R5RAT["Maintainer ratifies R5"]
        R5RAT --> C09TB["C-09 Toolbox: publish document.math.mark_inline@1 (not started)"]
        C09TB --> C09CORE["C-09 Core: migrate _mark_table_inline_math (not started)"]
    end
    subgraph "C-10 (#1135) — ahead"
        TB292["PR #292 + #307: Toolbox publication (MERGED)"] --> I1["PR-I1: images + pandoc (ready now, no shared file)"]
        TB292 --> D12["D12 measurement task (not run)"]
        D12 --> I2["PR-I2: tables (blocked on D12 + ownership)"]
    end
    OWN["D1: ownership decision for handlers/tables.py"] --> I2
    OWN --> C09CORE
    I2 -.rebase target, if it lands first.-> C09CORE
    C09CORE -.rebase target, if it lands first.-> I2
    I1 --> F4["F4 adapter agreement (payload.py) — separate, future, not opened"]
    I2 --> F4
    C09CORE --> F4
```

**Sequencing rules, stated exactly:**
1. C-10 PR-I1 depends on nothing from C-09 and can merge independently, in any order relative to C-09's progress.
2. C-10 PR-I2 and C-09 Core both depend on §1's ownership decision before either opens a PR touching `pipeline/handlers/tables.py`. Whichever is ready first (currently, almost certainly PR-I2, since C-09 has not even started its own Toolbox phase) merges first under Option A; the other rebases.
3. C-09's Toolbox publication (its own PR-D) cannot start before R5 is ratified — this is purely internal to C-09 and has zero effect on C-10.
4. **The F4 boundary:** the design document's original claim that C-10 "depends on... acordo F4" was already narrowed by the C-06/C-10/C-11 addendum to apply *only* in the sense that C-10 Core must not implement F4's cross-capability reconciliation itself — `pipeline/payload.py` (where ownership is recalculated, dedup applied a second time locally, and both capabilities' outputs would eventually be reconciled together) is explicitly **out of scope** for C-10 Core (D6, phase2 spec §2.2 and CA15: "`_element_bbox`/`payload.py` inalterados"), and the phase2 spec's own divergence table (§15) lists "Consumo de `visual.context` pelo F4 (`payload.py`)" as *"previsto [no design]... não nesta fase"*. Concretely: **F4 is not a precondition for C-10 Core to start or merge; it is a precondition C-10 Core must not quietly satisfy early.** F4 becomes relevant only once *both* C-09 Core and C-10 Core (PR-I1 and PR-I2) have merged, each leaving `payload.py` untouched, and it is its own future decision package — not opened, not scoped here, and not gated by anything in this package beyond "don't touch `payload.py` yet."

---

## 4. Decision D4 — contracts/decisions still missing before implementation

The dispatch names three specific items. Verified against the current HEAD, **none of the three is actually missing** — all three were already decided and, where applicable, already shipped:

| Named item | Status | Evidence |
|---|---|---|
| **Reread constants** (`_TABLE_REREAD_MIN_SHARED = 0.5`, `_TABLE_REREAD_ATTEMPTS = 3`) | **Resolved — stay in Core, no gap.** Already a ratified decision (phase2 spec §2.9 "público × implementação": these are "detalhe de implementação... política do Core"; D11 confirms the Toolbox never gains a grade/batch ceiling the Core would need these for). Confirmed still present, unchanged, at `enrichment/tables.py:462,466` | `grep` of current file; issue #1135's own acceptance text: *"reread constants remain Core constants"* |
| **`repetition_collapsed` oracle** | **Resolved — shipped.** 19-case oracle (`O01`-`O15`, `E325a`-`c`, `E398u`, `E658`) fully specified in `core-1135-c10-oracle-and-toolbox-contract.md` §1, and both the fixture and the parametrized test are confirmed present on Toolbox `develop` via PR #292 | `tests/fixtures/visual_context/deduplicate_description_oracle.json`, `tests/unit/test_visual_context_oracle.py` (4737 bytes), OBSERVED via `gh api …?ref=develop` |
| **Placeholders target discovery** (`docstruct.placeholders.{is_mostly_visual,is_placeholder_visual}`) | **Resolved — OQ-5, decided 2026-12-10, stays in Core.** Recorded verbatim in issue #1135's body ("OQ-5 keep docstruct.placeholders target discovery in Core") and in phase2 spec D6. Confirmed still imported and used unchanged at `pictures.py:64,402,406` | `grep` of current file; issue #1135 body |

**What genuinely still is missing or outstanding**, found while re-verifying the above:

1. **D12 — the batch-size-ceiling measurement task (§5.3.1 of the phase2 spec).** Not run. This is the one concrete pre-implementation gap for the **tables** slice specifically: the phase2 spec makes the tables PR (PR-I2) conditionally blocked on it by construction ("Sem ela a PR de tabelas não avança"), and no report, script output, or fixture exists anywhere in the repository or in this bot's own `design-proposals/` directory for it. It requires profiling `assess_garble` on a representative deployment host with real and synthetic inputs (§5.3.1) — a heavy, host-dependent measurement, not a quick local check, and per global policy it needs explicit authorization (and, if run locally, the `test-heavy` wrapper) before anyone executes it. **This package does not run it** and flags it as the actual remaining prerequisite, distinct from the three named-but-already-resolved items above.
2. **§1's ownership decision itself** — not previously declared anywhere; this package's §1 is the proposed resolution, pending the maintainer's confirmation.
3. **Gate wiring (§5.9 of the phase2 spec)** — `picture-description`, `table-enrichment` and `pandoc-table` need to declare the two new capabilities as requirements. Not a maintainer decision (it was already settled by the fase-1/fase-2 contract), but it is unimplemented code that belongs inside PR-I1/PR-I2 respectively and is called out here so it is not dropped from either PR's scope.

---

## 5. Decision D5 — recommended incremental PR split for the C-10 Core phase, and its acceptance tests

The top-level split into two PRs (images+pandoc vs. tables) is **already ratified** (D8, phase2 spec §10, 2026-12-10) and is not reopened here. What follows refines each of those two PRs into smaller, independently reviewable increments, and restates the acceptance criteria (`CA1`-`CA18`, phase2 spec §12) each increment is responsible for.

### 5.1 PR-I1 — images + pandoc (safe to start now, §2)

| Increment | Scope | Acceptance (from phase2 spec §12, condensed) |
|---|---|---|
| I1.0 — plumbing | SDK bindings/clients for both capabilities, `settings.py`/`run_identity.py` provider keys, fixture/catalogue updates, fakes (`visual_context_fake.py`, `table_normalize_fake.py`), allowlist rows for S1-S3/S8, gate requirement for `picture-description`/`pandoc-table` (§5.9) | CA14 (gate requires capability without extra Toolbox calls); no behavior change yet — capabilities registered, not yet called |
| I1.1 — S1/S2 ownership + context | `_prepare_pictures`/`_enrich_picture_descriptions` call `analyze_ownership`; `ExceptionGroup`/`TaskGroup` unwrap fix (the "armadilha obrigatória" in phase2 spec §8.1); D2/D4 degradation markers; RC-1 cache-ability wiring (`_RETRYABLE_VISUAL_FAILURES`, `_visual_failures`) | CA1 (no local docstruct compute for these sites), CA8 (cancellation survives `ExceptionGroup`), CA9/CA16 (no silent failure, `cacheable=false` on transitory failure), CA17 (six-state vocabulary enforced) |
| I1.2 — S3 dedup | `_fold_picture_description` calls `deduplicate_description` with `collapse_repetition=false`; guard on `repetition_collapsed != false` | CA6 (flag always `false` out, guard fails closed on `true` back), CA7 (fold stays synchronous) |
| I1.3 — S8 pandoc validation | `handlers/content.py` calls `normalize_structured(table_ast, verify_linearizable=true)`, reading `linearizable` **and** `error_reason` per the table in phase2 spec §5.8 | CA18 (limit-exceeded never reported as "not linearizable") |

### 5.2 PR-I2 — tables (blocked on D12 + §1 ownership; sequence internally once unblocked)

| Increment | Scope | Acceptance |
|---|---|---|
| I2.0 — prerequisite | D12 measurement report accepted (not code) | Gate for the rest of PR-I2 |
| I2.1 — S4/S6, lower risk | `assess_garble` (once per method execution, §5.3) and `backfill_from_text`; `handlers/tables.py:132` adapts to the `assess_tables`/pure-selector split | CA10 (backfill success ⇒ zero `pdf.render`/VLM calls), CA11 (garble computed once per method run) |
| I2.2 — S5 compare_reread | `_table_reread_disqualified` consumes `compare_reread{id, misread_ast, candidate_rows}`, same precedence order and messages | CA5 (precedence/messages unchanged, tabled test) |
| I2.3 — S7 + `handlers/tables.py` glue | `normalize_structured(structured_rows=...)` replaces `DataOutput.table_ast()`; `handlers/tables.py:84` wiring to `_enrich_table_structures`'s result — **this is the increment that needs §1's ownership rule applied** | CA2 (`DataOutput.table_ast()` removed), CA3 (differential references untouched), CA4 (parity test against real providers) |

Cross-cutting across both PRs, re-stated from phase2 spec §12 and still applicable: CA12/CA13 (observability records via the now-merged D9 helper, never via `extractor.configuration`), CA15 (`payload.py`/`elements.py` diff-clean — the F4 boundary from §3 made concrete as a test), CA9/CA16 (RC-1 cache-ability).

---

## 6. Summary of decisions requested from the maintainer

| # | Decision | Recommendation | If rejected |
|---|---|---|---|
| **MD1** | Single owner of `pipeline/handlers/tables.py`: readiness order (Option A, §1.2) | Approve | Default to Option B (C-09-first, fixed order) — stalls PR-I2 on C-09's Toolbox publication, which has not started |
| **MD2** | Confirm PR-I1 may start immediately, independent of C-09/R5 (§2) | Approve | No technical basis found for withholding start; would need a reason beyond this package's evidence |
| **MD3** | Confirm PR-I2 remains blocked only by D12 + MD1, not by C-09 (§2, §3) | Approve | — |
| **MD4** | Authorize the D12 batch-ceiling measurement task (§4, heavy/host-dependent) | Approve, under `test-heavy` or equivalent authorization | PR-I2 (tables) cannot proceed per the phase2 spec's own gate |
| **MD5** | Confirm F4 stays unopened/out of scope for both C-09 Core and C-10 Core (§3) | Approve | Would require reopening the already-narrowed C-06/C-10/C-11 addendum reconciliation |
| **MD6** | Adopt the PR-I1/PR-I2 sub-split in §5 as the working plan | Approve, or adjust granularity | Developer proceeds with the coarser D8 two-PR split only |

No decision here authorizes code, ADR, AEP, Project, or issue changes. The maintainer decides.

---

## 7. Limitations

- Toolbox repository content was read via `gh api …/contents/...?ref=develop` (file/directory existence, names, sizes) and `gh pr/issue view`, not by cloning or reading full file bodies; the oracle fixture's and schema files' *contents* were not re-diffed against the fase-1 contract's JSON, only confirmed present under the expected names and a non-trivial size for the test file.
- `docstruct` module internals (`visual_text.py`, `tables/*.py`, `placeholders.py`, `geometry/*.py`) were not independently re-verified in this pass; this package relies on the two prior Architect documents' own verification of them, explicitly preserving their stated limitation.
- The D12 measurement task was not executed by this package; its absence is reported, not resolved.
- No code, test, ADR, AEP, Project, or issue was changed to produce this package.
