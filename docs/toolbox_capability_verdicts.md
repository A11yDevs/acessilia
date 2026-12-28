# Toolbox capability verdicts

This document records whether each Toolbox capability is actionable in the
Acessilia core, based on the live staging contract, production call paths, and
the E2E suite. "Exposed by the Toolbox" alone does not mean a capability is
integrated. For Dr.DocBench capabilities, however, lack of activation must be
investigated along the evidence → obligation → `problem.pddl` → method →
handler → verifiable-effect path, not treated as grounds for dropping the
capability.

## Live contract snapshot

Checked against `https://www.acessilia3.inf.ufg.br/toolbox` on 2026-10-14:

- 26 capabilities and 25 providers are exposed.
- Five known contract drifts remain: three core clients target capabilities
  absent from the live Toolbox, and two provider defaults name providers the
  live Toolbox does not register.
- Six Toolbox capabilities are exposed without a core client.
- The live E2E suite passed all 42 selected tests. This covers the production
  call paths represented by the current E2E suite, not every capability in the
  live Toolbox catalogue.

## Verdicts

| Capability / family | Evidence in Acessilia | Verdict | Follow-up |
|---|---|---|---|
| `document.structure.extract` | Used by `ToolboxManifestExtractor`; exercised by pipeline comparison and fusion E2E tests | Integrated | Keep contract and E2E coverage |
| `document.layout.analyze` | SDK client with direct E2E coverage; its only core caller, `ToolboxLayoutStructurer`, went with the legacy pipeline | Pending PDDL integration | Map evidence, obligation and method, or retire the client |
| `document.ocr` | Agno wrapper and OCR client; remote OCR E2E coverage | Integrated | Keep contract and E2E coverage |
| `math.recognize`, `math.convert`, `math.verbalize` | Math tools/client; recognition, conversion, verbalization, and chained workflow E2E coverage | Integrated | Keep contract and E2E coverage |
| `pdf.split`, `pdf.render` | SDK client with direct and chained workflow E2E coverage. `pdf.render@2` renders every orchestrator page and region (`pymupdf-region`, `vision-page-inspection`, `vlm-pairwise-judge` and the picture/table enrichment, #150 F5); `pdf.split` has no production caller since `toolbox_pdf_tools.py` was removed (#150 F4) | Contract kept | Keep contract and E2E coverage, including the `pdf.render@2` clip, `max_side` and refusals the core relies on |
| `media.inspect` | Production caller in `libs/core/src/acessilia_core/toolbox/media_inspect.py`; opt-in setting | Integrated, opt-in | Keep the explicit feature gate |
| `document.export.pdf_ua` | Production caller in `libs/core/src/acessilia_core/export/canonical_export.py`; `@2`, which takes the canonical document, since AEP-0002 task 12A-3; enabled by default; Toolbox only since #150 F2, with no local fallback. Added after the snapshot above: checked live on 2026-10-17, after acessilia-toolbox#53 merged | Integrated | Every deployment must run `pdf-ua-render`: without it, jobs report PDF/UA as an optional export error |
| `document.export.docx` | Production caller in `libs/core/src/acessilia_core/export/canonical_export.py`; `@2`, which takes the canonical document, since AEP-0002 task 12A-3; enabled by default; Toolbox only since #150 F6, replacing the local Pandoc and the python-docx renderer. Added after the snapshot above, with acessilia-toolbox#59 | Integrated | Same deployment need as PDF/UA: without `pdf-ua-render`, jobs report DOCX as an optional export error |
| `document.canonical.prepare` | Production caller in `libs/core/src/acessilia_core/pipeline/assembly.py`; every job; Toolbox only since AEP-0002 task 12B, replacing the core's assembly. Added after the snapshot above | Integrated | Every deployment must serve `docstruct-canonical`: without it, `/ready` answers 503 and jobs fail after their plan |
| `document.export.canonical` | Production caller in `libs/core/src/acessilia_core/export/canonical_export.py`; TXT and HTML on every job; Toolbox only since AEP-0002 task 12A-2, replacing the core's renderers. Added after the snapshot above | Integrated | Every deployment must serve `docstruct-export`: without it, `/ready` answers 503 and jobs fail at the export |
| `pdf.validate.pdf_ua` | Production caller in `libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py`: the worker audits each PDF/UA export against PDF/UA-1, summarizes it in the result e-mail and packages the veraPDF report; enabled by default. Added after the snapshot above, with acessilia-toolbox#55 | Integrated | Every deployment must run `verapdf-validate`: without it, jobs are still delivered, with a notice on every channel that the PDF/UA was not audited |
| `artifact.store`, `artifact.retrieve` | Shared Toolbox client; used by extraction/upload paths | Integrated infrastructure | Keep covered by client contract tests |
| `dataset.*` | Dataset tools are used by Dr.DocBench scripts, not the document runtime | Integrated for benchmarking; outside document runtime | Preserve script call paths and tests |
| `image.page.orient` | Contract-valid client/provider; no production PDDL trigger | Pending modeling/activation | Derive an obligation from orientation evidence and validate the applied rotation |
| `document.ocr.page` | Client/default exist; live capability/provider and PDDL trigger are missing | Pending; known contract drift | Align contract/provider and route real page-OCR evidence to an obligation |
| `document.adjudicate.page`, `document.adjudicate.region` | Clients/defaults exist; live capabilities/providers and PDDL triggers are missing | Pending; known contract drift | Align contracts/providers and route divergence/region evidence to adjudication |
| `accessibility.mark` | Exposed by the Toolbox; core client and obligation/method/handler path are missing | Pending PDDL integration | Map evidence, obligation, call, and a verifiable accessibility effect |
| `chem.convert`, `chem.recognize` | Exposed by the Toolbox; core client and obligation/method/handler path are missing | Pending PDDL integration | Route observed chemistry regions to conversion and validate output |
| `code.normalize` | Exposed by the Toolbox; no core client | Not planned (#993) | The payload builder normalizes every code block with Docstruct `code_reflow` (#735 debt in the export); `code.normalize@1` runs a different algorithm. The Docstruct normalization is conservative since #998: it only re-flows code flattened by OCR and records empty code regions as possibly lost content |
| `text.postprocess` | Exposed by the Toolbox; core client and obligation/method/handler path are missing | Pending PDDL integration | Route text-noise signals to post-processing and validate the result |
| `music.omr` | Exposed by the Toolbox; core client and obligation/method/handler path are missing | Pending PDDL integration | Route detected scores to OMR transcription and validate the musical artifact |
| `cache.get`, `cache.put` | Toolbox-internal implementation detail | Not a core capability | Keep internal; no core client is required |

## Release decision

The existing Acessilia-to-Toolbox workflows are verified against the live
staging image. The integration is **not fully contract-clean** while the five
known drifts remain. Dr.DocBench capabilities without activation remain in
scope: close their PDDL path and missing contracts/providers rather than
removing them because they lack a conventional product workflow. The service-
specific REST specification for page OCR and adjudication is still required
before implementing their Toolbox adapters.
