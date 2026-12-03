# Comparing the 2.4 and causal profiles (#934 PR 4a, #1010)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](causal-planning-comparison.pt-br.md)

ADR-0037 ("Pilot and acceptance") lets the causal profile replace the 2.4 default for a family only when, on equivalent cases and policies:
- the delivered documents are semantically equivalent, under a comparator and a list of volatile fields fixed before comparing;
- capability calls, counted by family, capability, attempt and accepted result, do not grow;
- the family's calls outside the plan drop to zero, or are listed exceptions.

This page is that method. It is implemented in `tests/differential/profiles.py`, and the CLI is `scripts/bench/profile_comparison.py`. It **measures**; whether the profile is turned on is decided from its reports, in #934 PR 4c.

## What it reuses, unchanged

The recorded differential harness (`tests/differential/runner.py`, `fake_toolbox.py`, `jsonio.py`) is reused, never edited: its digest is part of every reference, so editing it would mean recording them all again. The comparison runs a case as `runner.run_case` does, with two additions:
- the orchestrator is built for the profile under test, with `planning_profile` and `fast_downward`;
- the fake is extended by composition (`CatalogueToolbox`) to publish a catalogue.

## Scenarios

Both profiles run every case in the same scenario.

| Scenario | Availability gate | Catalogue | Failures |
|---|---|---|---|
| `offline` (control) | `off` | none | the case's own |
| `catalogue` | `enforce` | the versioned staging snapshot (`libs/core/tests/fixtures/toolbox-contract.json`) | the case's own |
| `unavailable` | `enforce` | the snapshot without `math.convert` | the case's own |
| `failing` | `enforce` | the full snapshot | `math.verbalize` answers 503 |

`offline` is the control the earlier baseline used. With no catalogue, the causal stage falls back to the 2.4 delivery (#1063). The document is then the 2.4 one plus the fallback warning, and the calls are the same.

## Volatile fields and what they may never reach

`tests/differential/profile_volatile.json` lists the fields that may differ without changing what a reader gets. Each entry is a JSON-pointer pattern with a justification. The list is fixed before any comparison; a change is recorded in its own commit, never made after seeing a result. Today it holds one entry: `/metadata/pddl_causal_formulas`, the causal stage's own record of how it delivered.

An entry is **refused** when it could reach a field a reader gets (`PROTECTED`):
- the sections and their blocks: text, LaTeX, MathML, speech, alt text, structure and order;
- the technical warnings, accessibility flags, title, language, audit, schema and verbosity;
- in the metadata: the unsatisfied obligations and their summary, the visual failures, `accessibility_verified`, the page count and the pages.

The check is conservative: a pattern is refused when its literal prefix, before any wildcard, and a protected pointer are prefixes of one another. So `/*` and `/meta*` are refused too. Normalization therefore never masks an accessibility difference.

## The comparator

`compare_profiles(reference, candidate, volatile)` reuses the differential comparator (`compare.differences`: blocks aligned by id, JSON pointers). It returns:
- `equivalent`: no difference outside the volatile fields;
- `differences`: those that count;
- `volatile`: those ignored, each with its justification.

The comparison is structural: the same blocks, text, LaTeX, MathML, speech, alt text, structure and warnings. It does not claim mathematical equivalence.

## Counting calls

Every call to the fake is tagged with:
- **The phase it was made in:** enrichment, executor, causal stage or canonical build.
- **Whether it was accepted:** a 200 answer.
- **Its family:** `math.*` is `formulas`. `pdf.render` and `vlm` serve several families, so they count as formulas inside the causal stage and as `shared` elsewhere, where the call alone does not say which.

The report gives, per family, capability and phase, the attempts and the accepted calls, and the family's calls **outside the plan**. Those are the calls outside the executor and the causal stage: in practice, the canonical build. The 2.4 profile's canonical build verbalizing formulas, which ADR-0037 measured, appears there.

"Calls do not grow" is judged per family, between the two profiles in the same scenario. A family that grows passes only with an exception whose reason is one of a closed list:
- `strict-rederivation`: the strict evidence mode derives again a result that has no provenance;
- `recovery`: an alternative route after a failure;
- `better-result`.

Any other reason is refused.

## Running it

```bash
uv run python -m scripts.bench.profile_comparison --fast-downward scripts/planning/fast_downward_docker.sh \
    --case formulas --scenario catalogue --out var/bench/profile-comparison.json
```

The causal profile needs Fast Downward. CI runs the `catalogue`, `unavailable` and `failing` scenarios on the `formulas`, `inline-math` and `degraded` cases in the `planning backends (Fast Downward)` job, with the pinned image. It keeps the per-case reports as an artifact (`var/test-results/profile-comparison/`), and a missing or skipped comparison fails the job. The method's own checks run offline (`tests/test_profile_comparison.py`): the volatile rules, the comparator, the counting, the catalogue scenario of the 2.4 profile, and the `offline` control.

## Limits

- **A simulator:** the fake Toolbox's numbers count calls; they are never a production latency or a provider's quality. Planning performance is #1009 (#934 PR 4b).
- **Three cases:** they exercise formulas, inline math and a degraded run. The `math-reference` case, on the staging Toolbox, and the matrix of formula states are #934 PR 4c.
- **Family attribution:** `pdf.render` and `vlm` outside the causal stage are `shared`, not attributed to a family.
