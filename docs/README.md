# Acessilia Project Documentation

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](README.pt-br.md)

## 📖 Diátaxis Overview

This documentation follows the **Diátaxis** methodology, organized into four categories:

| Category | Purpose | What you'll find |
|----------|---------|------------------|
| **Tutorials** | Step-by-step learning | Hands-on guides, PDDL pipeline diagnostics, use cases, benchmarking |
| **How-to Guides** | Specific tasks | Installation, Docker setup, i18n, contribution workflow, pipeline configuration |
| **Reference** | Technical details | Architecture, ADRs, API endpoints, capability matrices, component dependencies |
| **Concepts** | Explanation & reasoning | Project constitution, architectural decisions, design patterns, traceability |

Use the sidebar or the categories below to navigate. Each category contains both English and Brazilian Portuguese (`*.pt-br.md`) versions where available.

---

## 🧭 Navigation by Category

### �utorials (Tutorials)

| Title | Description | English | Portuguese |
|-------|-------------|---------|------------|
| [PDDL Pipeline Diagnostic](notebooks/diagnose_pipeline_pddl.ipynb) | Walk through each stage of the PDDL pipeline interactively | [[README]](notebooks/diagnose_pipeline_pddl.ipynb) | [[pt-BR]](notebooks/diagnose_pipeline_pddl.pt-br.md) |
| [Use Cases](use_cases.md) | Actors and user-facing operations of the system | [[README]](use_cases.md) | [[pt-BR]](use_cases.pt-br.md) |
| [Benchmark](bench.md) | Run and score the core on Dr.DocBench and other datasets | [[README]](bench.md) | [[pt-BR]](bench.pt-br.md) |
| [Processing Sequence](sequence/document_processing_sequence.puml) | Step-by-step flow of document conversion (PlantUML) | [[README]](sequence/document_processing_sequence.puml) | |

### 📋 How-to Guides (Guides)

| Title | Description | English | Portuguese |
|-------|-------------|---------|------------|
| [Docker Compose](docker-compose.md) | Local execution, GHCR images, staging and production update paths | [[README]](docker-compose.md) | [[pt-BR]](docker-compose.pt-br.md) |
| [Internationalization (i18n)](i18n.md) | What is localized, where locale strings live, step-by-step guides | [[README]](i18n.md) | [[pt-BR]](i18n.pt-br.md) |
| [Contributing](CONTRIBUTING.md) | Git flow, branching model, PR process, coding standards | [[README]](../CONTRIBUTING.md) | [[pt-BR]](../CONTRIBUTING.pt-br.md) |
| [Production systemd](production-systemd.md) | Production setup, promotion and rollback procedure | [[README]](production-systemd.md) | [[pt-BR]](production-systemd.pt-br.md) |
| [Docstruct Integration](toolbox_integration.md) | How to integrate a new Toolbox tool into the core | [[README]](toolbox_integration.md) | [[pt-BR]](toolbox_integration.pt-br.md) |
| [Toolbox Integration Plan](toolbox_integration_plan.md) | HTTP contract, libraries vs. Toolbox capabilities, integration scenarios | [[README]](toolbox_integration_plan.md) | **[[pt-BR yet to be created]]** |
| [Architecture Audit](architecture/audit-2026-10.md) | Findings, operational dependencies, architectural guards, metrics | [[README]](architecture/audit-2026-10.md) | [[pt-BR]](architecture/audit-2026-10.pt-br.md) |
| [Manifest Model Inventory](architecture/manifest-model-inventory.md) | Manifest classes and fields, core vs Toolbox differences | [[README]](architecture/manifest-model-inventory.md) | [[pt-BR]](architecture/manifest-model-inventory.pt-br.md) |
| [Data Migration 0.1.0→0.2.0](data-migration-0.1.0-to-0.2.0.md) | Migrate unexpired download assets, path adaptation, checksum verification | [[README]](data-migration-0.1.0-to-0.2.0.md) | [[pt-BR]](data-migration-0.1.0-to-0.2.0.pt-br.md) |

### 🔧 Reference

| Title | Description | English | Portuguese |
|-------|-------------|---------|------------|
| [Architecture](architecture.md) | Layers, PDDL pipeline engine, processing flow | [[README]](architecture.md) | [[pt-BR]](architecture.pt-br.md) |
| [Architecture Decision Records](adr/README.md) | Cross-component decisions and how to propose new ones | [[README]](adr/README.md) | [[pt-BR]](adr/README.pt-br.md) |
| [Patterns](patterns.md) | Recurring patterns and their rationale | [[README]](patterns.md) | [[pt-BR]](patterns.pt-br.md) |
| [Endpoints & APIs](endpoints.md) | REST API, Web panel, AgentOS runtime | [[README]](endpoints.md) | [[pt-BR]](endpoints.pt-br.md) |
| [Constitution](constitution.md) | Non-negotiable principles and quality rules (P1–P9) | [[README]](constitution.md) | [[pt-BR]](constitution.pt-br.md) |
| [Component Responsibilities](adr/component-responsibilities.md) | Responsibility boundaries across core, SDK, docstruct, Toolbox | [[README]](adr/component-responsibilities.md) | [[pt-BR]](adr/component-responsibilities.pt-br.md) |
| [Remote Operational Capabilities](adr/remote-only-operational-capabilities.md) | Remote-only execution principles | [[README]](adr/remote-only-operational-capabilities.md) | [[pt-BR]](adr/remote-only-operational-capabilities.pt-br.md) |
| [Single Source of Truth](adr/single-source-of-truth-for-contracts.md) | Contracts and artifact references | [[README]](adr/single-source-of-truth-for-contracts.md) | [[pt-BR]](adr/single-source-of-truth-for-contracts.pt-br.md) |
| [Math Capabilities](adr/math-capabilities-on-mathjax-and-mathcat.md) | MathML conversion and verbalization of formulas | [[README]](adr/math-capabilities-on-mathjax-and-mathcat.md) | [[pt-BR]](adr/math-capabilities-on-mathjax-and-mathcat.pt-br.md) |
| [Availability and Failover](adr/availability-and-failover.md) | Cross-component availability patterns | [[README]](adr/availability-and-failover.md) | [[pt-BR]](adr/availability-and-failover.pt-br.md) |
| [Legacy Unicode Repair](adr/legacy-unicode-repair.md) | Unicode repair strategies | [[README]](adr/legacy-unicode-repair.md) | [[pt-BR]](adr/legacy-unicode-repair.pt-br.md) |
| [Inline Math from Font Runs](adr/inline-math-from-font-runs.md) | Inline math handling | [[README]](adr/inline-math-from-font-runs.md) | [[pt-BR]](adr/inline-math-from-font-runs.pt-br.md) |
| [Agent-VLM Toolbox Access](adr/agents-reach-the-vlm-through-the-toolbox.md) | How agents reach VLM through Toolbox | [[README]](adr/agents-reach-the-vlm-through-the-toolbox.md) | [[pt-BR]](adr/agents-reach-the-vlm-through-the-toolbox.pt-br.md) |
| [Artifact Download Failover](adr/artifact-download-not-found-failover.md) | Artifact download fallbacks | [[README]](adr/artifact-download-not-found-failover.md) | [[pt-BR]](adr/artifact-download-not-found-failover.pt-br.md) |
| [Math Internal Spacing](adr/word-internal-spacing-diacritics.md) | Diacritics spacing in word processing | [[README]](adr/word-internal-spacing-diacritics.md) | [[pt-BR]](adr/word-internal-spacing-diacritics.pt-br.md) |
| [Manifest Model](architecture/manifest-model-and-mathml-conversion.md) | Manifest model details and MathML conversion | [[README]](architecture/manifest-model-and-mathml-conversion.md) | [[pt-BR]](architecture/manifest-model-and-mathml-conversion.pt-br.md) |

### 💡 Concepts (Explanations)

| Title | Description | English | Portuguese |
|-------|-------------|---------|------------|
| [UML Diagrams](architecture/architecture.puml) | Visual aids summarizing component content | [[README]](architecture/architecture.puml) | |
| [Component Dependencies](architecture/dependencies.puml) | Dependency restrictions across core, SDK, docstruct, Toolbox | [[README]](architecture/dependencies.puml) | |
| [Task State Machine](state_machine/task_state_machine.puml) | Lifecycle of a processing task | [[README]](state_machine/task_state_machine.puml) | |
| [Use Cases (PlantUML)](use_cases/use_cases.puml) | Actors and user-facing operations in diagram form | [[README]](use_cases/use_cases.puml) | |
| [Remote Failover Sequence](sequence/remote_failover_sequence.puml) | SDK retry and failover between Toolbox deployments | [[README]](sequence/remote_failover_sequence.puml) | |
| [Document Processing Sequence](sequence/document_processing_sequence.puml) | End-to-end document conversion flow | [[README]](sequence/document_processing_sequence.puml) | |

---

## 🗺️ Full Table of Contents

### Root Documentation Files

| File | Description | PT-BR |
|------|-------------|-------|
| [README](README.md) | This file (knowledge base entrance) | [[pt-BR]](README.pt-br.md) |
| [Architecture](architecture.md) | System architecture and layers | [[pt-BR]](architecture.pt-br.md) |
| [Constitution](constitution.md) | Project principles P1–P9 | [[pt-BR]](constitution.pt-br.md) |
| [Patterns](patterns.md) | Design patterns and rationale | [[pt-BR]](patterns.pt-br.md) |
| [Use Cases](use_cases.md) | User-facing operations and actors | [[pt-BR]](use_cases.pt-br.md) |
| [Endpoints](endpoints.md) | REST API reference | [[pt-BR]](endpoints.pt-br.md) |
| [i18n](i18n.md) | Internationalization guide | [[pt-BR]](i18n.pt-br.md) |
| [Benchmark](bench.md) | Pipeline benchmarking | [[pt-BR]](bench.pt-br.md) |
| [Dr.DocBench](drbench.md) | Structure-extraction provider benchmark | [[pt-BR]](drbench.pt-br.md) |

### ADRs (Architecture Decision Records)

| File | Description | PT-BR |
|------|-------------|-------|
| [0001: Record Architecture Decisions](adr/0001-record-architecture-decisions.md) | ADR template and conventions | [[pt-BR]](adr/0001-record-architecture-decisions.pt-br.md) |
| [0002: Component Responsibilities](adr/component-responsibilities.md) | Core/SDK/docstruct/Toolbox responsibilities | [[pt-BR]](adr/component-responsibilities.pt-br.md) |
| [0003: Remote Only Operational Capabilities](adr/remote-only-operational-capabilities.md) | Remote-only execution principles | [[pt-BR]](adr/remote-only-operational-capabilities.uml.md) |
| [0004: Single Source of Truth for Contracts](adr/single-source-of-truth-for-contracts.md) | Contracts as source of truth | [[pt-BR]](adr/single-source-of-truth-for-contracts.pt-br.md) |
| [0005: Artifact References](adr/artifact-references.md) | Artifact referencing mechanisms | [[pt-BR]](adr/artifact-references.pt-br.md) |
| [0006: Availability and Failover](adr/availability-and-failover.md) | Cross-component availability | [[pt-BR]](adr/availability-and-failover.pt-br.md) |
| [0007: Manifest Model and MathML Conversion](adr/manifest-model-and-mathml-conversion.md) | MathML conversion details | [[pt-BR]](adr/manifest-model-and-mathml-conversion.pt-br.md) |
| [0008: Math Capabilities on MathJax and MathCat](adr/math-capabilities-on-mathjax-and-mathcat.md) | Math rendering capabilities | [[pt-BR]](adr/math-capabilities-on-mathjax-and-mathcat.pt-br.md) |
| [0009: Legacy Unicode Repair](adr/legacy-unicode-repair.md) | Unicode repair strategies | [[pt-BR]](adr/legacy-unicode-repair.pt-br.md) |
| [0010: Word Internal Spacing and Diacritics](adr/word-internal-spacing-diacritics.md) | Diacritics spacing | [[pt-BR]](adr/word-internal-spacing-diacritics.pt-br.md) |
| [0011: Inline Math from Font Runs](adr/inline-math-from-font-runs.md) | Inline math from font runs | [[pt-BR]](adr/inline-math-from-font-runs.pt-br.md) |
| [0012: Agents Reach VLM Through Toolbox](adr/agents-reach-the-vlm-through-the-toolbox.md) | Agent-VLM Toolbox integration | [[pt-BR]](adr/agents-reach-the-vlm-through-the-toolbox.pt-br.md) |
| [0013: Source Files for Independent Toolboxes](adr/source-files-for-independent-toolboxes.md) | Independent Toolbox source files | [[pt-BR]](adr/source-files-for-independent-toolboxes.pt-br.md) |
| [0014: Artifact Download Not Found Failover](adr/artifact-download-not-found-failover.md) | Artifact download failover | [[pt-BR]](adr/artifact-download-not-found-failover.pt-br.md) |

### PDDL + Agno Architecture

| File | Description | PT-BR |
|------|-------------|-------|
| [PMV — Agno, manifest, PDDL and nominal execution](pmv_agno_pddl.md) | Minimal cycle document → manifest → PDDL plan → execution report | [[pt-BR]](pmv_agno_pddl.pt-br.md) |
| [PDDL + Agno incorporation plan](plano_incorporacao_pddl_agno.md) | Block-by-block plan for planning layer integration | [[pt-BR]](plano_incorporacao_pddl_agno.pt-br.md) |
| [docstruct Algorithms](docstruct_algorithms.md) | Deterministic algorithms (fusion, canonical audit, region classification) | [[pt-BR]](docstruct_algorithms.pt-br.md) |
| [XY-cut reading order](reading_order_xycut.md) | Multi-column page reading order fix | [[pt-BR]](reading_order_xycut.pt-br.md) |

### UML Diagrams (PlantUML)

| Diagram | Description |
|---------|-------------|
| [architecture/architecture.puml] | Components of PDDL engine, frontends, Toolbox, AI services |
| [sequence/document_processing_sequence.puml] | Document conversion flow |
| [sequence/remote_failover_sequence.puml] | SDK retry and failover |
| [state_machine/task_state_machine.puml] | Processing task lifecycle |
| [use_cases/use_cases.puml] | User-facing operations |

### Notebooks (Interactive)

| Notebook | Description |
|----------|-------------|
| [diagnose_pipeline_pddl.ipynb] | PDDL pipeline diagnostic (fetchs sample images from Toolbox dataset) |

### Frontend Clients

| Client | Description |
|--------|-------------|
| [Web panel] | API web interface |
| [Telegram bot] | Telegram integration |
| [CLI] | Command-line interface |

---

## 🌐 Multilíngual Support

This documentation is available in:

- **English** (default) — all files without `.pt-br.md` suffix
- **Brazilian Portuguese** — indicated by `.pt-br.md` suffix on the filename

To toggle between languages, refer to the Portuguese version files (`*.pt-br.md`) which mirror the English content. The project also i18n-izes user-facing strings in the codebase through Babel catalogs (`backend/locales/<locale>/LC_MESSAGES/messages.po`).

New locales can be added by:
1. Adding the locale to `I18N_LOCALES_ACTIVE` in `.env`
2. Declaring it in `SUPPORTED_LOCALES` in `backend/i18n.py` and `scripts/gen_locale_catalogs.py`
3. Providing translations for all message IDs in `scripts/gen_locale_catalogs.py`

---

## 🔍 Search and Discovery

- Use your editor's find (⌘/Ctrl+F) to search within any document
- The full docs directory contains 50+ markdown files covering architecture, ADRs, APIs, diagrams, tutorials, and guides
- Each document follows the convention of having a Brazilian Portuguese counterpart (`*.pt-br.md`)
- ADRs are numbered sequentially (`0001-`, `0002-`, etc.) for easy reference and tracking

---

## 📦 Documentation as Code

This documentation is maintained using the **Documentation as Code** approach:

- All docs live as markdown files (`*.md` and `*.pt-br.md`) in the repository
- Changes are made via Pull Requests, reviewed and merged like code
- The structure supports automated generation and publication
- Version tracking is inherent to the git history
- Diátaxis organization ensures consistent structure across all documentation

---

*Last updated: {{date}}. For the most recent changes, check the git log or open issues/discussions on the GitHub repository.*