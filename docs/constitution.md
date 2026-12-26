# Architectural Constitution

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](constitution.pt-br.md)

- **Version:** 5.0.1 (2026-12-26). See the [changelog](#9-changelog) for how
  versions are numbered.

## 1. Purpose
Deliver document and image conversion to accessible formats through:
- **Deterministic extraction and planning** (PDDL-based task ordering and validation)
- **Multiagent AI processing** (Agno-coordinated specialized agents for vision, data, descriptions)
- High-quality descriptions in US English or Brazilian Portuguese (determined by the user's locale)
- A simple user experience with progressive degradation on AI failures, through interchangeable channels: Telegram, the web panel and the command line

## 2. Non-negotiable principles
1. Source-code alignment: every rule in this constitution must be traceable to real modules.
2. Accessibility first: all outputs must support screen readers and semantic structure.
3. Fault tolerance: the system must degrade gracefully with textual fallback when AI fails. Degradation is a visible, documented business decision. An operational capability never falls back silently to a different implementation (principles P4 and P6).
4. Configurable operation: behavior must be driven by environment variables and local folders. Configuration selects where capabilities run (for example the Toolbox endpoint); it does not imply local execution (P4).
5. Deterministic-first extraction: text-based PDFs should prefer deterministic extraction before invoking AI. Deterministic extraction runs as a Toolbox capability, not as a local operational executor in the core (P4). Amended by [ADR-0028](adr/0028-operational-execution-in-the-toolbox.md).
6. Hybrid determinism and intelligence: the system combines deterministic planning (PDDL processing, manifesto generation) with AI-driven execution to ensure reliability and flexibility. Deterministic functions are the source of truth; LLMs provide interpretation and description.
7. Reproducible CI validation: before merge, the automated CI gate must pass the applicable test suites on Python 3.12 with dependencies installed from the committed lockfiles (section 3.7). Before publication, the production image must build, start and pass the API health smoke test. The production image does not need to include test dependencies or the full test suite.
8. **English-first documentation with Brazilian Portuguese as official secondary language**: all source code (identifiers, comments, docstrings, log messages), Markdown documentation, issues, pull requests, and commit messages must be written in English — the mandatory, authoritative language. Brazilian Portuguese is the official secondary language: desirable for all documentation, and every `*.pt-br.md` mirror must be updated in the same PR whenever its English source changes. The English version is authoritative in case of divergence. Translation and support for other languages is an important secondary goal (internationalization/i18n) aimed at a broad, inclusive audience; localized content for other languages is welcome but never blocks a merge. User-facing content (Telegram messages, rendered output, prompts for the AI models) must be localized according to the user's locale — including English and Brazilian Portuguese, and extended to other languages as the i18n effort grows. Educational materials are a priority domain for internationalization: they should be produced in the audience's language whenever possible, with English and Brazilian Portuguese as the primary supported languages.

## 3. Architectural quality rules
1. Layer separation (updated for PDDL + Agno multiagent architecture):
   
   a. **Interface Layer:**
      - Telegram handlers and middlewares
      - CLI endpoints (manifest, plan, run, benchmark commands)
      - Web FastAPI routes
   
   b. **Orchestration Layer:**
      - `core/execution/` – Executor agent; applies PDDL plans with Agno Workflow
      - `core/planning/` – PlannerAgent; generates PDDL problems and validates plans
      - `core/manifest/` – InformationalStructuralAgent; extracts processing manifesto
   
   c. **Agent Layer (Agno Multiagent):**
      - VisionAgent (Agno) – image descriptions
      - DataAgent (Agno) – tabular/formula text representation
   
   d. **Canonical Pipeline:**
      - `pipeline/` – canonical document construction and validation
      - Pandoc AST filters for accessibility: pure transforms in `docstruct.export.filters`, applied by `export/pandoc_exporter.py` (Pandoc itself runs in the Toolbox)
      - `export` – export gate and Toolbox calls that render the outputs
      - `schemas/` – JSON/PDDL schemas for manifesto, plan, execution report
   
   e. **Persistence & Support:**
      - `services/` – cache, queue, history, cleanup
      - `ai/` – Agno model registry and prompt templates
2. Centralized configuration in [backend/config/settings.py](../backend/config/settings.py).
3. Any potentially long-running operation must be asynchronous in bot runtime.
4. File validations must happen before the AI pipeline.
5. History persistence must register conversion start and finish.
6. The canonical document is the source of truth for every exported format.
7. Testing strategy:
   - **Local development:** run the relevant tests during implementation
     (`make test-file` and `make test-failed`), then `make test-all` before
     opening a pull request. See the [testing workflow](testing.md).
   - **CI gate:** before merge, the applicable unit, regression, contract and
     integration tests must pass in [.github/workflows/ci.yml](../.github/workflows/ci.yml).
     CI uses Python 3.12, checks the root `uv.lock` with `uv lock --check` and
     installs the environment from it with `uv sync --locked --extra dev`.
     It runs the non-E2E main and core library, docstruct and SDK suites in that root environment
     and rejects unexpected skipped tests. Additional isolation jobs install
     docstruct, the SDK and the core from their own checked lockfiles with
     `--no-editable` and run their suites.
   - **E2E:** tests marked `e2e` require a running Toolbox or Core API, as
     applicable, and run separately from the regular merge gate. The conditional
     E2E job in [.github/workflows/scheduled-tests.yml](../.github/workflows/scheduled-tests.yml)
     runs when `TOOLBOX_BASE_URL` or `CORE_BASE_URL` is configured; developers
     can also run them explicitly against a configured environment.
   - **Production image:** [infra/Dockerfile](../infra/Dockerfile) installs the
     runtime dependencies from the same root `uv.lock`, without development
     dependencies or the test suite. Before publication,
     [.github/workflows/delivery.yml](../.github/workflows/delivery.yml) and
     [.github/workflows/release.yml](../.github/workflows/release.yml) build the
     image, start its API and check `/api/v1/health`. These operational smoke
     checks complement the CI test gate.
   - Preserve regression tests for existing agents. Coverage measurement and
     reporting are tracked in [#366](https://github.com/A11yDevs/acessilia/issues/366);
     CI does not currently enforce a coverage threshold.

## 4. Domain contracts
1. Document processing lifecycle (extended for planning phase):
   - **Extraction Phase:** Document → InformationalStructuralAgent (structure extracted on the Toolbox) → processing-manifest.json
   - **Planning Phase:** manifesto + domain constraints → PlannerAgent → nominal-plan.json
   - **Execution Phase:** plan + manifesto → Executor (Agno Workflow) → execution-report.json
   - **Canonical Generation:** execution results → canonical document (accessible)
   - **Export Phase:** canonical document → renderers and export adapters → output artifacts (txt/docx/pdf/pdf_ua/html/mp3), packaged as a zip
2. Processing manifest and plan contracts:
   - Processing manifest (1.1+) defines regions, types, and processing obligations
   - PDDL domain (v2.2+) encodes task dependencies and ordering constraints
   - Plan is deterministic output from planner (internal or fast-downward backend)
   - Execution report validates plan adherence and records task outcomes
3. Processing mode changes prompt and verbosity behavior. The accepted values are `detalhado`, `medio` (with `normal` as an alias), `baixo` and `ocr`; an unknown value falls back to `medio`. They map to prompts in `libs/core/src/acessilia_core/agents/prompts` and to verbosity profiles in `docstruct.profiles`.
4. Extraction is hybrid: deterministic text extraction first, then AI vision for scanned/no-text pages and image inputs (see principle 2.5).
5. Page and file cache are optimizations, not source of truth.
6. Renderers must only consume validated canonical data.
7. Planner invariants:
   - PDDL problem generation is deterministic (no LLM involvement)
   - No valid plan, no execution: work within planning scope runs only under a plan that passed validation. A planning failure fails the job (section 5.5)
   - Bootstrap (acquiring the facts that formulate the problem) precedes planning and is outside this rule. Exceptions recorded in an accepted ADR, such as [ADR-0036](adr/0036-formula-conversion-invalidation.md), keep their own scope (DN-01, [#1068](https://github.com/A11yDevs/acessilia/issues/1068))

## 5. Resilience and operational safety
1. Network retry for external channels (Telegram/OpenRouter/Ollama).
2. Process lock in [frontend/run.py](../frontend/run.py) to prevent multiple instances on the same host.
3. Periodic temporary file cleanup to avoid uncontrolled disk growth.
4. Consistent shutdown with task status and history updates.
5. PDDL planning resilience:
   - Without a valid plan there is no execution. Each failure below fails the job explicitly, with the cause recorded in the job
   - Planner timeout: a call to the external planner (fast-downward) has a time limit; exceeding it fails the job
   - Invalid problem: if manifesto → PDDL generation or validation fails, the job fails
   - Planner crash: if the configured planner backend fails, the job fails; there is no automatic switch to another backend
   - Bounded recovery may produce a new valid plan within the replanning budgets; it never authorizes execution without one
6. Toolbox unavailability: availability comes from Toolbox replicas behind a load balancer, with bounded SDK retries for idempotent calls ([ADR-0006](adr/0006-availability-and-failover.md)). When a capability stays unavailable, the step fails or degrades visibly, and the cause is recorded in the job; there is no local fallback.

## 6. Architectural evolution
1. Pipeline changes must update diagrams in docs/sequence and docs/state_machine, plus the architecture overview docs.
2. Adding a new Agno agent or planning backend requires:
   - Agent class in `core/agents/` or `core/execution/`/`core/planning/`
   - Configuration in `config/settings.py` (model selector, timeouts)
   - Agent implementation consuming base `agno.Agent` class
   - Tool definitions (for deterministic functions like manifest extraction)
   - Dedicated test file validating agent inputs, outputs, and fallback behavior
   - Updates to [architecture.md](architecture.md) and [patterns.md](patterns.md), and relevant sequence diagrams
   - If adding PDDL artifacts (new domain, new planner): update `schemas/` and `core/planning/domains/` plus `docs/pddl_pipeline.md`
3. PDDL/Planning changes (schemas, domain, planner backend):
   - Domain updates: modify `core/planning/domains/domain_vX.Y.pddl`, increment version
   - Schema changes: update `schemas/processing_manifest.schema.json`, `schemas/nominal_plan.schema.json`, `schemas/execution_report.schema.json`
   - Planner backend: register in `core/planning/models.py` (PlannerBackend enum)
   - Validation: run `pytest tests/test_pddl_planning.py` (plan generation) and `pytest tests/test_agno_executor.py` (execution)
   - Documentation: update `docs/pddl_pipeline.md` with new examples
4. Changing the canonical schema or renderers requires updates in [README.md](../README.md), [architecture.md](architecture.md), [tests/README.md](../tests/README.md), and the PlantUML diagrams.
5. Accessibility regression is treated as a critical defect.
6. Adding a Toolbox capability or provider follows [toolbox_integration.md](toolbox_integration.md) §4, and decides where each piece of code goes with the guide in [ADR-0002](adr/0002-component-responsibilities.md#decision).
7. A decision that changes responsibilities or dependencies between the core, the SDK, docstruct and the Toolbox, changes a public contract, or makes an exception to section 7, is recorded as an ADR in [docs/adr/](adr/README.md) before or with the change.

## 7. Ecosystem architecture principles

These principles govern how the four components of the ecosystem divide the
work: the core (`libs/core`), the SDK (`libs/sdk`), docstruct (`libs/docstruct`)
and the [Acessilia Toolbox](https://github.com/A11yDevs/acessilia-toolbox). Each
one links to the ADR that details it and says how compliance is checked. An
exception requires an ADR that states its justification, scope, owner and exit
criterion ([ADR process](adr/README.md#process)); it is reviewed by the owners
of the affected components.

**In one sentence:** the core decides and orchestrates; the SDK provides
interfaces and access; docstruct implements reusable structural algorithms; the
Toolbox executes operational capabilities.

1. **P1 — One owner per functionality.**
   - **Rule:** each functionality has one architectural owner and one
     reference implementation. Python, REST and MCP interfaces may expose the
     same implementation; components reuse shared libraries instead of copying
     code.
   - **Detail:** [ADR-0002](adr/0002-component-responsibilities.md).
   - **Checked by:** review, with the conformance checklist of the pull
     request template, and the duplication inventory of the
     [October 2026 audit](architecture/audit-2026-10.md).
2. **P2 — Separation of responsibilities.**
   - **Rule:** the core holds agents, planning, strategies, policies and
     flows. The SDK holds contracts, clients, adapters, artifact references and
     access to the Toolbox's published contract, without mandatory heavy
     dependencies. docstruct holds deterministic, infrastructure-free
     structural algorithms. The Toolbox holds the operational runtime,
     providers, conversion, rendering, OCR, validation, artifacts, jobs,
     sidecars and REST/MCP interfaces.
   - **Detail:** [ADR-0002](adr/0002-component-responsibilities.md).
   - **Amended by:** [ADR-0028](adr/0028-operational-execution-in-the-toolbox.md).
   - **Checked by:** review, using the "where does new code go?" guide.
3. **P3 — Directional dependencies.**
   - **Rule:** core → SDK, docstruct contract modules; SDK → the Toolbox's
     published contract; Toolbox runtime → docstruct; docstruct → nothing in
     the ecosystem. No circular dependencies, and no dependency on another
     component's internals.
   - **Detail:** [ADR-0002](adr/0002-component-responsibilities.md).
   - **Amended by:** [ADR-0028](adr/0028-operational-execution-in-the-toolbox.md).
   - **Checked by:** `tests/test_architecture_layers.py`,
     `libs/docstruct/tests/test_purity.py` and `libs/sdk/tests/test_purity.py`.
4. **P4 — Lightweight core, remote execution.**
   - **Rule:** operations that need heavy dependencies or specialized
     infrastructure run in the Toolbox. The production policy is `remote_only`.
     The core adds no local fallbacks and installs no heavy dependency only to
     offer one.
   - **Detail:** [ADR-0003](adr/0003-remote-only-operational-capabilities.md).
   - **Checked by:** review, and
     `tests/test_architecture_layers.py`, which fails if the core or
     `backend/` imports the Toolbox package, or if the core, `backend/` or
     `frontend/` imports an operational library. It has no allowlist: an exception needs an ADR,
     and an allowlist, once added, can only shrink.
5. **P5 — Reference-oriented processing.**
   - **Rule:** persisted artifacts are processed where they are stored and
     passed as typed, opaque `ArtifactRef` references. Materialization is
     explicit and verified; references are immutable and scoped.
   - **Detail:** [ADR-0015](adr/0015-artifact-reference-v1.md), which
     supersedes ADR-0005. Per-reference scope is a recorded deviation until
     `artifact/reference@2`
     ([acessilia-toolbox#146](https://github.com/A11yDevs/acessilia-toolbox/issues/146)).
   - **Checked by:** SDK tests (`libs/sdk/tests/test_failover.py`,
     `libs/sdk/tests/test_reference.py`), and the generated
     `artifact/reference@1` model, checked against the published schema by
     `tests/test_sdk_bindings.py`.
6. **P6 — Reliability without operational duplication.**
   - **Rule:** availability comes from redundant infrastructure (replicas
     behind a load balancer sharing storage), timeouts, bounded retries and
     explicit failure handling, not from duplicate executors in the core. There
     are no silent fallbacks.
   - **Detail:** [ADR-0006](adr/0006-availability-and-failover.md).
   - **Checked by:** SDK failover tests, and a planned end-to-end test with
     replicas.
7. **P7 — One source of truth per contract.**
   - **Rule:** docstruct owns the canonical document models and schemas. The
     Toolbox owns the operational API contracts (`ArtifactRef`, jobs,
     capabilities). The SDK consumes the Toolbox's contracts, preferably
     generated. The core uses the public contracts without redefining them.
   - **Detail:** [ADR-0004](adr/0004-single-source-of-truth-for-contracts.md).
   - **Checked by:** `scripts/check_capability_contract.py` for the
     operational contracts the SDK consumes (capability ids, exact versions,
     providers). Ownership of the canonical models is checked in review and by
     the duplication inventory of #152.
8. **P8 — Incremental evolution.**
   - **Rule:** refactorings are small and verifiable. Extract and reuse code
     before replacing it. Do not mix architectural and behavioral changes in
     one pull request. New capabilities keep algorithms, policies and execution
     apart.
   - **Checked by:** review, and the regression, contract and integration tests
     required by section 3.7.
9. **P9 — Traceability and contract compatibility.**
   - **Rule:** public contracts are versioned and tested. Document
     transformations preserve provenance. Results identify the relevant
     algorithm, provider and parameter versions. Structural changes stay
     compatible or declare their migration.
   - **Detail:** Toolbox constitution, principles 9 and 12.
   - **Checked by:** the SDK's exact contract versions
     (`TOOLBOX_CAPABILITIES`), and `scripts/check_capability_contract.py`.

## 8. Related documents

- [Architecture Decision Records](adr/README.md)
- [Libraries (`libs/`)](../libs/README.md)
- [Toolbox integration](toolbox_integration.md)
- [Acessilia Toolbox constitution](https://github.com/A11yDevs/acessilia-toolbox/blob/main/docs/constitution.md)

## 9. Changelog

Versions follow `MAJOR.MINOR.PATCH`:

- **MAJOR:** a principle or rule is added, removed, or changes meaning, so code
  or documents that complied before may no longer comply.
- **MINOR:** a compatible addition, such as a new section, example or
  verification.
- **PATCH:** wording, links and translations, with no change in meaning.

The unversioned text before 2026-10-18 counts as **1.0.0**.

- **5.0.1 (2026-12-26):** the purpose names Telegram, the web panel and the command
  line as channels, instead of presenting Telegram as the purpose (finding A10 of the
  [G01 ledger](architecture/g01-disposition-ledger.md); maintainer decision recorded in
  [#PRNUM](https://github.com/A11yDevs/acessilia/pull/PRNUM)).
  No principle changes.
- **5.0.0 (2026-12-23):** contract 4.7 and resilience 5.5 forbid execution
  without a valid plan ([#1212](https://github.com/A11yDevs/acessilia/issues/1212),
  DN-01 in [#1068](https://github.com/A11yDevs/acessilia/issues/1068); maintainer
  decision of 2026-12-23, recorded in
  [#1237](https://github.com/A11yDevs/acessilia/pull/1237)).
  A planner timeout, an invalid problem or a planner crash now fails the job,
  with the cause recorded. This removes the three previous ways out: execution
  without a plan, deterministic execution and the automatic switch to the
  internal planner. The rule changes meaning and therefore requires a major
  version. The code already behaved this way; no code changes.
- **4.0.0 (2026-12-14):** P2, P3 and principle 2.5 are amended by
  [ADR-0028](adr/0028-operational-execution-in-the-toolbox.md) (#1219, #1068):
  the Toolbox owns the operational runtime, the SDK keeps contracts and access,
  the core depends only on docstruct's contract modules, and deterministic
  extraction runs only as a Toolbox capability. The amendment covers P2, P3
  and item 5 of section 2; the P5 of section 7 (reference-oriented processing)
  is unchanged, because ADR-0028 does not cite it. This changes the meaning of
  principles and therefore requires a major version.
- **3.0.0 (2026-11-15):** principle 2.7 and section 3.7 replace the requirement
  to run the full suite in a Docker container with the reproducible CI gate
  and production-image build, startup and API health smoke checks (#190).
  This changes a non-negotiable principle and therefore requires a major
  version. The strategy distinguishes local development, CI and external E2E,
  preserves P8's regression, contract and integration tests, records the
  lockfile installation delivered by #405 / PR #539, and leaves coverage
  reporting to #366.
- **2.0.7 (2026-11-14):** section 4.3 names `libs/core/src/acessilia_core/agents/prompts`
  for the mode prompts, which ADR-0016's step 2 moved there from
  `backend/ai/prompts`. No principle changes.
- **2.0.6 (2026-11-09):** P5's "Checked by" names the tests that now exist
  for `artifact/reference@1` (#185). No principle changes.
- **2.0.5 (2026-11-09):** section 4.3 names `docstruct.profiles` for the
  verbosity profiles, since the core's `verbosity_manager` re-export is
  removed (#191). No principle changes.
- **2.0.4 (2026-11-09):** section 3.1 names `docstruct.export.filters` for
  the Pandoc AST filters, since the core's `export/filters` re-export package
  is removed (#191). No principle changes.
- **2.0.3 (2026-11-09):** P5 points at ADR-0015, which supersedes ADR-0005,
  names the contract `artifact/reference@1`, and records per-reference scope
  as a deviation until `@2`. No principle changes.
- **2.0.2 (2026-10-20):** P1 and P4 point at the checks that now exist: the
  pull request template's conformance checklist, the October 2026 audit, and
  the operational-import test. No principle changes.
- **2.0.1 (2026-10-19):** removed the ReaderAgent and EditorAgent from the
  agent layer in 3.1 and from the extraction phase in 4.1, together with the
  disabled legacy engine they belonged to. No principle changes.
- **2.0.0 (2026-10-18):** a major version, because principles 2.4 and 2.5 and
  contract 4.4 change meaning. added the ecosystem architecture principles P1–P9
  (section 7) and the ADRs that detail them
  ([#152](https://github.com/A11yDevs/acessilia/issues/152)). Aligned
  principles 2.3–2.5, the ReaderAgent and filter descriptions in 3.1, contract
  4.4, resilience 5.6 and evolution 6.6–6.7 with remote-only execution.
  Version numbers and this changelog start here. The Brazilian Portuguese
  mirror now covers the whole document.
- **1.0.0:** the earlier, unversioned revisions; see the git history of this
  file.
