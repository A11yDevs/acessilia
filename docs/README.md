# Acessilia Project Documentation

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](README.pt-br.md)

## Purpose
This documentation details the architecture of **Acessilia**, a document accessibility system that combines **deterministic planning** (PDDL-based task ordering and validation) with **Agno-coordinated multi-agent AI** for vision, data, and description tasks. Deterministic functions are the source of truth; LLMs provide interpretation and description.

The system runs the `pddl` pipeline engine (the manifest → plan → execution flow), selected by the `PIPELINE_ENGINE` setting, whose default is `pddl`. The former `legacy` engine is disabled: `backend/service.py` accepts only `pddl` (the old `pmv` alias is normalized to it, and is deprecated: it logs a warning at startup and will be removed) and refuses any other value; its code has been removed. See [architecture.md](architecture.md).

---

## Navigation

1. [Architectural Constitution](constitution.md) — non-negotiable principles and quality rules, including the ecosystem principles P1–P9 (section 7) that divide the work between the core, the SDK, docstruct and the Toolbox.
2. [Architecture Specification](architecture.md) — layers, the PDDL pipeline engine, and processing flow.
3. [Design & Integration Patterns](patterns.md) — recurring patterns and their rationale.
4. [Use Cases](use_cases.md) — actors and user-facing operations.
5. [Endpoints & APIs](endpoints.md) — the REST API, the Web panel, and the AgentOS runtime.
6. [Automated Test Suite](../tests/README.md) — test strategy and coverage.
7. [Docker Compose](docker-compose.md) — local execution, GHCR images, staging and production update paths.
8. [Production systemd timer](production-systemd.md) — production setup, promotion and rollback procedure.
9. [Internationalization (i18n)](i18n.md) — what is localized, where the locale strings files live, and step-by-step guides for adding strings, internationalizing a file, and adding a new locale.
10. [Benchmark harness](bench.md) — run and score the core on Dr.DocBench (and other datasets) with `python -m scripts.bench`.
11. [Dr.DocBench benchmark](drbench.md) — structure-extraction provider benchmark (Docling vs MinerU), metrics and results.
12. [Toolbox tool integration](toolbox_integration.md) — how to integrate a new Toolbox tool into the core: HTTP contract, libraries vs. Toolbox capabilities, and the two integration scenarios. (Brazilian Portuguese: [versão em pt-BR](toolbox_integration.pt-br.md))
13. [Architecture Decision Records](adr/README.md) — cross-component decisions (responsibilities, remote-only execution, contracts, artifact references, availability, the manifest model and MathML conversion and verbalization of formulas) and how to propose a new one. (Brazilian Portuguese: [versão em pt-BR](adr/README.pt-br.md))
14. [Architecture audit, October 2026](architecture/audit-2026-10.md) — what is still implemented twice across the components, the remaining operational dependencies, the architectural guards and the initial metrics, with an owner and a destination for each finding. (Brazilian Portuguese: [versão em pt-BR](architecture/audit-2026-10.pt-br.md))
15. [Processing manifest model inventory](architecture/manifest-model-inventory.md) — every class and field of the manifest sorted into document, origin, process and envelope, with the invariants and the differences between the core's and the Toolbox's copies (#203, stage 5). (Brazilian Portuguese: [pt-BR version](architecture/manifest-model-inventory.pt-br.md))
16. [Core data migration, 0.1.0 to 0.2.0](data-migration-0.1.0-to-0.2.0.md) — completed before the 0.2.0 promotion; kept as a record of how unexpired downloads and their records were migrated. (Brazilian Portuguese: [pt-BR version](data-migration-0.1.0-to-0.2.0.pt-br.md))
17. [Telegram interface](telegram.md) — create and configure the bot, test it in a private chat and get it to answer in groups and topics, including privacy mode. (Brazilian Portuguese: [pt-BR version](telegram.pt-br.md))
18. [Local test workflow](testing.md) — the supported `make` commands, baseline timings, timeouts and CI artifacts for the edit–test–fix loop. (Brazilian Portuguese: [pt-BR version](testing.pt-br.md))
19. [Architectural quality baseline, November 2026](architecture/quality-baseline.md) — the reproducible instrumentation and first measurements of #656: size, complexity, component dependencies, structural duplicates and hotspots for the core, SDK, docstruct, backend and frontend, with the machine-readable snapshot. (Brazilian Portuguese: [pt-BR version](architecture/quality-baseline.pt-br.md))
20. [Duplication classification and consolidations, November 2026](architecture/duplication-consolidation.md) — PR 2 of #656: the triage of the baseline groups, the consolidations implemented since, and the remaining candidates with their risks. (Brazilian Portuguese: [pt-BR version](architecture/duplication-consolidation.pt-br.md))
21. [Test suite optimization](testing/optimization.md) — PR 1 of #644: the reproducible baseline of the application, docstruct, SDK and core suites, the parallelism comparison, the slowest tests and the limits of the measurement. (Brazilian Portuguese: [pt-BR version](testing/optimization.pt-br.md))
22. [Coverage overlap and redundancy candidates](testing/overlap.md) — PR 2 of #644: the per-test coverage contexts, the Jaccard matrix, the signature-based coverage subsumption and why no test is removed on coverage evidence alone. (Brazilian Portuguese: [pt-BR version](testing/overlap.pt-br.md))
23. [Mutation testing and test subsumption](testing/mutation.md) — PR 3 of #644: the bounded mutation experiment on `flood` and `equations`, the three surviving boundary mutants, the subsumption matrix and its cost/benefit. (Brazilian Portuguese: [pt-BR version](testing/mutation.pt-br.md))
24. [Test optimization results](testing/optimizations.md) — PR 4 of #644: the cached field specifications that cut the docstruct suite time, the three boundary tests that raised the `flood_guard` mutation score to 100%, and the measured before/after comparison. (Brazilian Portuguese: [pt-BR version](testing/optimizations.pt-br.md))
25. [Architecture-aware test selection (shadow mode)](testing/impact-selection.md) — the #644 dependency matrix, the path rules and the observation-only CI job that records which suites a change should trigger. (Brazilian Portuguese: [pt-BR version](testing/impact-selection.pt-br.md))
26. [Baseline variability and exhaustive overlap](testing/variability.md) — the three-run medians and ranges, and the difference between the exhaustive signature subsumption analysis and the capped similarity pair search. (Brazilian Portuguese: [pt-BR version](testing/variability.pt-br.md))
27. [CI experiment: baseline, parallel and shadow selection](testing/ci-experiment.md) — the first wall-clock and job-minute comparison before and after #762, with the decision to keep the full suite as the gate. (Brazilian Portuguese: [pt-BR version](testing/ci-experiment.pt-br.md))
28. [Performance baseline, 0.3.0 viability slice](performance.md) — the phase-0 instrumentation of #370 (per-stage and cache records in the log, queue and model calls from `GET /api/v1/metrics`), the corpus of fifteen documents recorded by hash and page count, the commands that repeat the measurement and the limits of the record. (Brazilian Portuguese: [pt-BR version](performance.pt-br.md))
28. [Toolbox runtime placement and first migration slices](architecture/toolbox-runtime-placement.md) — the source inventory, library/deployment boundaries and operational migration gates for ADR-0032 (#913). (Brazilian Portuguese: [pt-BR version](architecture/toolbox-runtime-placement.pt-br.md))
29. [Remote normalization consumer](architecture/norm-fix-consumer.md) — batch invariants, acceptance, recovery, upgrade and measurements for #929. (Brazilian Portuguese: [pt-BR version](architecture/norm-fix-consumer.pt-br.md))
30. [Causal planning inventory and baseline](architecture/causal-planning-inventory.md) — which Python rules decide the workflow composition today, classified, with the measured baseline that #934 starts from (ADR-0037). (Brazilian Portuguese: [pt-BR version](architecture/causal-planning-inventory.pt-br.md))
31. [Causal planning pilot: formulas](architecture/causal-planning-formulas.md) — the formula family under the causal profile: production fragments, the facts and their evidence, the catalogue snapshot, planning with Fast Downward, the plan contract and its independent validator, the closed loop, its checkpoints and resume, and what is not wired yet (#934 PRs 2, 3a, 3b and 3c-1). (Brazilian Portuguese: [pt-BR version](architecture/causal-planning-formulas.pt-br.md))
32. [Comparing the 2.4 and causal profiles](architecture/causal-planning-comparison.md) — the method that compares the two profiles on the differential cases: scenarios with a versioned catalogue, unavailability and failures, the semantic comparator and the volatile fields it may never use to hide an accessibility difference, and calls counted by family, phase, attempt and accepted result (#934 PR 4a, #1010). (Brazilian Portuguese: [pt-BR version](architecture/causal-planning-comparison.pt-br.md))
33. [Logical consumption semantic specification](architecture/core640-semantic-spec.md) — the S1–S5 decisions ratified on 2026-12-14 for #640 (uniqueness, bounded retention, profile/rollback, restore and artifacts) and what is still to be qualified.

---

## PDDL + Agno Architecture

The planning-based pipeline and its incorporation are documented separately:

1. [The PDDL pipeline — Agno, manifest, PDDL and nominal execution](pddl_pipeline.md) — the minimal cycle `document → manifest → PDDL plan → execution report → canonical document`, and how Agno coordinates the deterministic tools. (Brazilian Portuguese: [versão em pt-BR](pddl_pipeline.pt-br.md))
2. [PDDL + Agno incorporation plan](plano_incorporacao_pddl_agno.md) — the block-by-block plan used to bring the planning layer into the codebase. (Brazilian Portuguese: [plano em pt-BR](plano_incorporacao_pddl_agno.pt-br.md))
3. [docstruct Algorithms](docstruct_algorithms.md) — how the deterministic algorithms work (multi-provider fusion / Tree Differ, canonical audit, region classification, re-inference) and how the agents invoke them. (Brazilian Portuguese: [algoritmos em pt-BR](docstruct_algorithms.pt-br.md))
4. [XY-cut reading order for multi-column pages](reading_order_xycut.md) — optional fusion step that fixes the reading order on multi-column pages: the problem, the gates, how to enable it, the small-batch Dr.DocBench experiment and its limitations. (Brazilian Portuguese: [XY-cut em pt-BR](reading_order_xycut.pt-br.md))

---

## UML Diagrams (PlantUML)

Each diagram is a visual aid; the linked description summarizes its content in text.

1. **Architecture:** [architecture/architecture.puml](architecture/architecture.puml) — components of the PDDL engine, the frontends, and the Toolbox and AI services they call.
2. **Processing Sequence:** [sequence/document_processing_sequence.puml](sequence/document_processing_sequence.puml) — step-by-step flow of a document conversion: manifest extraction on the Toolbox, planning, plan execution and export.
3. **Task State Machine:** [state_machine/task_state_machine.puml](state_machine/task_state_machine.puml) — lifecycle of a processing task (processing, done, error, cancelled).
4. **Use Cases:** [use_cases/use_cases.puml](use_cases/use_cases.puml) — actors and the main user-facing operations.
5. **Component Dependencies:** [architecture/dependencies.puml](architecture/dependencies.puml) — which of the core, the SDK, docstruct and the Toolbox may depend on which, and the tests that forbid the other directions. Text: [architecture/dependencies.md](architecture/dependencies.md).
6. **Remote Call with Failover:** [sequence/remote_failover_sequence.puml](sequence/remote_failover_sequence.puml) — how the SDK retries, fails over between independent Toolbox deployments and reports a failure, with no local fallback. Text: [sequence/remote_failover_sequence.md](sequence/remote_failover_sequence.md).

---

## Covered Scope

- **`backend/`** — Interface-agnostic business logic.
  - `core/` — the planning layer: `manifest/` (Informational-Structural extraction through the Toolbox → `processing-manifest.json`), `planning/` (PlannerAgent → PDDL problem and `nominal-plan.json`), `execution/` (Executor via Agno Workflow → `execution-report.json`).
  - `agents/` — the PDDL orchestrator and the agents it uses (`VisionAgent`, `DataAgent`).
  - `api/` — the standalone REST API (jobs, download, history, health).
  - `pipeline/` + `export/` — canonical document construction, validation, and export through the Toolbox.
  - `ai/`, `services/`, `tools/` — Agno model registry and prompts, infrastructure services (cache, queue, history, cleanup, email, tokens), and shared utilities.
- **`frontend/`** — Clients of the API: Telegram bot (`frontend/telegram/`), Web panel (`frontend/web/`), CLI (`frontend/cli/`), the shared `frontend/clients/api_client.py`, and the AgentOS runtime (`frontend/agent_os.py`).
- **`infra/`** — Dockerfile and Docker Compose configurations.
- **`tests/`** — Unit and integration test suite (`pytest`).

---

## Traceability Matrix

- **Use Cases to Implementation:** [use_cases.md](use_cases.md)
- **Design & Evolution Patterns:** [patterns.md](patterns.md)
- **Test Strategy & Coverage:** [../tests/README.md](../tests/README.md)
