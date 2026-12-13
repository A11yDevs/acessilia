# Self-contained candidate evidence package — Recoverable identified operations (0.3.0)

> **Status: PROPOSED CANDIDATE ONLY (DRAFT PR) — NO MERGE, NO ACCEPTED STATUS.**
>
> - **Parent ADR:** [ADR-0044](../../0044-recoverable-identified-operations.md) ([português brasileiro](../../0044-recoverable-identified-operations.pt-br.md)). This directory is a **non-normative snapshot** pinned to Toolbox commit `8a193403eff062739d30ef1e3f4f752b93e540ef`; Toolbox #255 retains ownership ([ADR-0004](../../0004-single-source-of-truth-for-contracts.md))
> - **Human ratification (single-host pilot scope only):** [HUMAN-RATIFICATION.md](../HUMAN-RATIFICATION.md) ([português brasileiro](../HUMAN-RATIFICATION.pt-br.md)) — **NOT full ADR approval; NOT merge or production deployment authorization.**
> - **Toolbox authority boundary:** All Toolbox artifacts in this directory (`rest-operational-contract.md`, `openapi.candidate.yaml`, `schemas/`, `fixtures/http/`, `u4-verification.md`) are **candidate evidence copies** bundled strictly for self-contained review. Bundling them here **does not transfer normative authority over the Toolbox contract to Core**; `A11yDevs/acessilia-toolbox` (Toolbox #255) retains ownership under [ADR-0004](../../0004-single-source-of-truth-for-contracts.md).
> - **U4 and experimental evidence boundary:** All U4 verification reports/results (`u4-verification.md`, `core/u4-verification-report.md`, `core/u4-verification-results.candidate.json`, `u4-bindings.candidate.json`) and W1/W2 experimental measurements ([experimental-evidence-summary.md](experimental-evidence-summary.md)) are **contract oracles and isolated experimental measurements only — NOT proof of production runtime durability**. Runtime admission atomicity, container SQLite upgrade (`>= 3.51.3` + startup guard), worker fencing, restart and expiry behavior, physical slot accounting, logical commitment, and integrated G07/G08 release acceptance remain separate qualification.
> - **No governance or runtime effect:** This package changes no accepted ADR, authorizes no runtime implementation or enablement, publishes no U1/U2/U4 or experiment branches, and declares no release gates. Existing issues and accepted ADRs retain full authority.

## Contents

- **Consolidation, decision register, and experimental summary:**
  - [Consolidation and dispositions](consolidation-report.md)
  - [Material decisions for Architect and maintainer review](decision-register.md)
  - [Experimental evidence summary (W1 Toolbox SQLite WAL & W2 Core journal)](experimental-evidence-summary.md) (measurements/oracles only — not production durability proof)
  - [Focal ADR candidate snapshot](adr-durable-operations.candidate.md) (preserved byte-for-byte from the focal bundle; see parent [ADR-0044](../../0044-recoverable-identified-operations.md) for the updated Draft PR document and its `.pt-br.md` mirror)
- **Toolbox candidate evidence copies (non-normative copy; Toolbox #255 retains ownership):**
  - [Toolbox operational REST contract](rest-operational-contract.md)
  - [OpenAPI 3.1.0 candidate specification](openapi.candidate.yaml)
  - `schemas/` — 6 Draft 2020-12 candidate JSON Schemas (`operation-submit-response`, `operation-status`, `operation-result`, `operation-cancel-response`, `operation-error`, `operation-fixture-bundle`)
  - `fixtures/http/` — 11 HTTP fixture bundles covering 48 contract-oracle cases plus [fixtures/http/index.json](fixtures/http/index.json)
  - [U4 Toolbox contract-oracle report](u4-verification.md) (frozen evidence)
- **Core candidate copies:**
  - [Core package README](core/README.md)
  - [Core contract inventory](core/contract-inventory.md)
  - [Core interoperability vectors](core/interop-vectors.md)
  - [Core pending decisions](core/pending-decisions.md)
  - `core/fixtures/` — 5 candidate interoperability fixture bundles
  - [U4 Core contract-oracle report](core/u4-verification-report.md) and [machine-readable results](core/u4-verification-results.candidate.json) (frozen evidence)
  - [Shared U4 fixture catalogue](u4-bindings.candidate.json)
- **Verifiable provenance and integrity manifest:**
  - [Git and SHA-256 provenance](provenance.json)
  - [Package SHA-256 manifest](SHA256SUMS.txt)

## Provenance model: original U4 documents vs focal-corrected candidate copies vs experimental inputs

[provenance.json](provenance.json) explicitly separates:

1. **Original immutable U4 source documents** pinned by repository, Git commit, path, Git blob SHA, byte length, and `sha256`:
   - Toolbox (`A11yDevs/acessilia-toolbox`): commit `8a193403eff062739d30ef1e3f4f752b93e540ef` (base `47be63e17b362210f15d1ff90801e816a8723891`), 21 files under `docs/proposals/durable-operations-rest/`.
   - Core (`A11yDevs/acessilia`): commit `d9d35c4ceac5b9d8705e3039adfdecdd3e60a01a` (base `f5fab9d21ed0ebe6b302b711409fcaf6ae605a99`), 11 files under `docs/architecture/u2-interop-map/`.
2. **Focal-corrected candidate copies** (`candidate_status: "focal-overlay"`, `candidate_sha256`, `candidate_bytes`, and `focal_changes`), where focal review corrections were applied only to the candidate copies without mutating the original U4 commits, workspaces, or frozen U4 verification reports.
3. **Experimental qualification inputs (`experimental_evidence_refs`)** pinning the isolated disposable W1 and W2 report digests (`26d1c6572cad2bfd8ef3bcd1b216a4d0c852a994c6b554848b12cb0957d75838` and `977737486a5b4fd15b59767d398a6f112d8e97be266e742a0700d6c9a77d0273`) summarized in [experimental-evidence-summary.md](experimental-evidence-summary.md) without publishing experiment branches or claiming production durability proof.
4. **Draft PR packaging metadata** (`publication_packaging`), linking the source focal bundle manifest (`SHA256SUMS.txt` SHA-256 `cdeee0ea59bdea3cedab8a05e2728452fa00582ecd428fffa77110b9da32b412`) and focal `provenance.json` (`22001bb345f9ae48ed5d3e8bc2c693e88aa143d3bb91b53cb369b2d705511ea1`) to this repository directory. All 36 substantive focal files remain byte-for-byte identical to the focal package.

Verify package integrity locally from this directory:

```sh
shasum -a 256 -c SHA256SUMS.txt
```
