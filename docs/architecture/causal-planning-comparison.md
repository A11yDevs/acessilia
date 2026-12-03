# Comparing the 2.4 and causal profiles (#934 PR 4a, #1010)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](causal-planning-comparison.pt-br.md)

ADR-0037 ("Pilot and acceptance") lets the causal profile replace the 2.4 default for a family only when, on equivalent cases and policies, two conditions hold:
- the delivered documents are semantically equivalent, under a comparator and a list of volatile fields fixed before comparing;
- capability calls, counted by family, capability, attempt and result, do not grow; the family's calls outside the plan drop to zero or are listed exceptions.

This page is the method. It is implemented in `tests/differential/profiles.py`, with its CLI at `scripts/bench/profile_comparison.py`. It **measures** and never turns a profile on. Whether to switch is decided from its reports in #934 PR 4c.

## What it reuses, unchanged

The recorded differential harness (`tests/differential/runner.py`, `fake_toolbox.py`, `jsonio.py`) is reused and never edited: its digest is part of every reference. A case runs as `runner.run_case` runs it, with two changes:
- the orchestrator is built by patch for the profile under test, with `planning_profile` and `fast_downward`;
- the fake is **subclassed**, not edited (`CatalogueToolbox`), so it can publish a catalogue and record each call.

## Scenarios

Both profiles run every case in the same scenario.

| Scenario | Availability gate | Catalogue | Failures |
|---|---|---|---|
| `offline` (control) | `off` | none | the case's own |
| `catalogue` | `enforce` | the versioned staging snapshot (`libs/core/tests/fixtures/toolbox-contract.json`) | the case's own |
| `unavailable` | `enforce` | the snapshot without `math.convert` | the case's own |
| `failing` | `enforce` | the full snapshot | `math.verbalize` answers 503 |

## A valid experiment

A report says whether the causal profile **actually ran** (`experiment`):

| `causal_result` | Valid | Meaning |
|---|---|---|
| `completed` | yes | The stage planned and its loop completed. |
| `incomplete` | yes | The loop ended without completing (a bound, no plan). This is the causal profile's own result in an adverse scenario: the stage falls back by design. |
| `fallback` | no | The stage could not run: no catalogue, as in `offline`. |
| `error` | no | An infrastructure error, a handler defect or an untrusted checkpoint. |
| `skipped` | no | A dry run. |
| `missing` | no | No record of the causal stage. |

A document from an invalid experiment is the 2.4 profile's document and says nothing about the causal one, so it never counts toward acceptance. The `offline` control is invalid by design. `eligible` is true only for `completed`: an `incomplete` run is a valid **negative** result and never, by itself, a reason to switch a family.

## Volatile fields

`tests/differential/profile_volatile.json` lists the fields that may differ without changing what a reader gets. The list is fixed before any comparison; any change goes in its own commit, never after seeing a result. Each entry is a `Volatile` and is checked **whenever it is built**, not only when the file is read, so no caller can bypass the check. An entry must:
- name **one technical metadata pointer** (`/metadata/...`, no wildcards) from the closed list of reviewed pointers (`REVIEWED_VOLATILE`). Any other metadata, such as the execution status, `validation_only`, the availability record or the planner comparison verdict, is compared. A new pointer is added to that list in its own reviewed change, before it is used;
- carry a justification;
- not reach a field a reader gets (`PROTECTED`).

`PROTECTED` covers the sections and their blocks (text, LaTeX, MathML, speech, alt text, structure, order), the technical warnings, the accessibility flags, the title, language, audit, schema and verbosity, and these metadata fields: the unsatisfied obligations and their summary, the visual failures, `accessibility_verified`, the page count and the pages. Today the list holds one entry: `/metadata/pddl_causal_formulas`, the causal stage's own record.

The harness already drops a few pointers of its own before anything is compared (`runner.VOLATILE_POINTERS`: the source path, the plan, execution and manifest ids, and the expected cost). Every report records them as `inherited_volatile`, with their justification.

## The comparator

`compare_profiles` reuses `compare.differences`, which aligns blocks by id and reports JSON pointers. It returns three fields:
- `equivalent`;
- `differences`, the differences that count;
- `volatile`, the differences ignored, each with its justification.

The comparison is structural. It does not claim mathematical equivalence.

## Counting calls

Every call is recorded **once**, under the fake's lock, with the phase the pipeline was in when it arrived and its transport answer. The phases are enrichment, executor, causal stage and canonical. The recorded calls are checked against the fake's own count, so a call lost or doubled fails the run instead of skewing it. The harness runs one case and one stage at a time, so a stage's concurrent calls share its phase.

- **Family:** `math.recognize`, `math.convert`, `math.verbalize`, and anything the causal stage calls, count as `formulas`. This is an explicit list: a new capability is classified when it is added, never by its name. `pdf.render` and `vlm` outside the causal stage are `unattributed`: the call alone does not say which family it serves, so it is never guessed. The report also gives the totals by capability and overall, so a cost moved from one family to another is visible.
- **`transport_ok`:** the fake answered 200. This is **not** whether the core accepted the result, which the simulator cannot observe. It is never used alone for acceptance.
- **Outside the plan:** a call in any phase other than the executor and the causal stage, enrichment included.

## The call criteria

The report gives each criterion separately:
- `grew`: raw growth, whatever explains it;
- `do_not_grow`: whether every growth is explained;
- `outside_plan_zero_or_listed`.

Growth is judged **per family and capability**, as ADR-0037 counts by family. The totals per capability and overall are diagnostics. A call moved between families with an unchanged capability total, such as `pdf.render` counted as formulas inside the causal stage and as unattributed outside it, is flagged `reallocated`; it is a family's growth, never hidden by the total.

A **growth exception** names its family, capability, case and scenario, a reason from a closed list, the largest delta it allows (a positive integer, never a bool), a justification and the evidence (non-empty text). It explains only that delta, for that family and capability, in that case and scenario. An incomplete, mistyped or unknown entry is refused. The reasons are:
- `strict-rederivation`: strict mode derives again a result that has no provenance;
- `recovery`: an alternative route after a failure;
- `better-result`.

An **outside-the-plan exception** follows ADR-0037. It gives a family, a capability, **the phase it covers** (one outside the plan), a scope (its description), a justification, an owner and an exit criterion. It lists that phase only: an exception for the canonical build does not cover the same capability in enrichment. The criteria are reported here; whether they pass is judged in 4c.

## Identity of a report

Each report records:
- the commit and the core version;
- the harness identity (`runner.identity()`) and the case digest;
- the scenario and its definition;
- the digests of the volatile list and of the catalogue, plus the inherited volatile pointers;
- each profile's backend: `internal` for 2.4; for the causal profile, Fast Downward with its driver and its `astar(blind())` search.

This identifies the experiment. It is not the latency protocol, which is #1009 (PR 4b).

## Running it

```bash
uv run python -m scripts.bench.profile_comparison --fast-downward scripts/planning/fast_downward_docker.sh \
    --case formulas --scenario catalogue --out var/bench/profile-comparison.json
```

CI runs `catalogue`, `unavailable` and `failing` on `formulas`, `inline-math` and `degraded` in the `planning backends (Fast Downward)` job, with the pinned image, and handles the results as follows:
- Each test requires a valid experiment and writes its report before asserting, so a failing run still leaves its evidence.
- The verification step checks the nine JSON reports (case, scenario, schema, a valid experiment, no unhandled call), not only the JUnit names.
- The common app job deselects these tests (`not fast_downward`); it does not collect and skip them.
- The method's own checks run offline (`tests/test_profile_comparison.py`).

## Limits, and what #1010 still needs

- **Simulator:** the fake Toolbox counts calls and transport answers. It does not give production latency, provider quality or result acceptance.
- **Call linkage:** a call is tied to a phase, not to a plan step or operation.
- **Remaining #1010 items:**
  - #934 PR 4b (#1009) covers the PDDL requirements, fragment validation, grounding growth and the latency protocol.
  - #934 PR 4c covers the `math-reference` case on the staging Toolbox and the matrix of formula states.

  #1010 stays open until those are delivered.
