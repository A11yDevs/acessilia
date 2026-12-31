# Integrating Toolbox tools into the core

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](toolbox_integration.pt-br.md)

## Purpose

This guide explains how to integrate into the **core** (the Acessilia backend) a tool
that has just been made available in the **Acessilia Toolbox** — the remote service
that exposes capabilities for structure extraction, layout, OCR, math, and PDF. It
distinguishes the two possible scenarios and defines the implementation policy between
**local tools** (`libs/`) and **Toolbox tools**.

> The Toolbox lives in a separate repository (`A11yDevs/acessilia-toolbox`). This
> document covers **only the core side**: how to consume a new capability, not how to
> implement the capability in the Toolbox.

---

## 1. Toolbox contract as seen by the core

The core talks to the Toolbox over HTTP. All its adapters live in `libs/core/src/acessilia_core/toolbox/` and share
the same pattern:

| Endpoint | Method | Use |
|---|---|---|
| `/v1/health` | `GET` | Availability check |
| `/v1/capabilities` | `GET` | Discover available capabilities and providers |
| `/v1/capabilities/{capability}:execute` | `POST` | Execute a capability (form: `file` or `artifact_id`, `language`, `provider`, `no_cache`) |
| `/v1/artifacts` | `POST` / `GET` | Upload / download artifacts (artifact store) |
| `/v1/datasets` | `GET` / `POST` | List and sync datasets |

A successful extraction response has the following shape:

```json
{
  "status": "succeeded",
  "provider": "docling",
  "provenance": {
    "duration_ms": 1234,
    "provider_version": "1.2.3",
    "cache_key": "abc123"
  },
  "document": {
    "elements": [
      {"type": "text", "text": "...", "bbox": [0, 0, 100, 50], "page": 1, "reading_order": 0, "page_size": [595, 842], "coord_origin": "top-left"}
    ]
  }
}
```

**Key point:** the core **does not register which providers exist**. Its only provider
table is `PROVIDER_DEFAULTS` in `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py`, which holds the
default provider per capability. It does not list existing providers or route anything.
The `provider` is just a string sent in the form; the actual routing happens in the
Toolbox `providers-config.yaml`.
Validation that a provider exists happens on the Toolbox side — when it fails, the core
receives `ToolboxCapabilityError` or `ToolboxContractViolation`.

### Verified operational authority (#632)

With `ToolboxConfig.verify_authority=true`, the SDK confirms the opaque identity
from authenticated `GET /v1/operations/authority`, rather than the endpoint's
configured `base_url` placeholder. Core persists that identity and submission
intent in its existing SQLite operation journal before dispatch. Resume uses
the same operation ID, verification profile and authority; `found`, `absent`
and `unknown` journal lookups remain distinct. An unavailable journal never
authorizes a replacement operation.

Verified identities are stored as disclosed. Comparisons retain compatibility
with pre-upgrade journals that collapsed trailing slashes: `store-a` and
`store-a/` match without rewriting the stored binding. Dispatch uses the live
confirmed form. Different authorities at the same URL are still refused.
Successful responses
must confirm the bound identity in `X-Acessilia-Authority-Id`; any top-level
`authority_id` body echo must also agree. Missing, unknown or contradictory
identity evidence is refused without independent-authority failover.
Error-body echoes do not replace the route's original typed HTTP error; a
positive mismatching authority header still refuses the response. Direct
verified transport calls require a prior authority binding. Legacy
`verify_authority=false` behavior and URL placeholders remain unchanged;
verification stays off by default, ADR-0040 stays in `observe`, and no durable
Toolbox mode is enabled by this change.

### Exception hierarchy

All exceptions inherit from `ToolboxError` (defined in the SDK, `acessilia_sdk.toolbox.errors`, and imported directly from `acessilia_sdk.toolbox` by the core):

- `ToolboxProviderUnavailable` — service/provider unavailable (HTTP 502, 503)
- `ToolboxTimeout` — exceeded `toolbox_timeout_seconds`
- `ToolboxUnsupportedMediaType` — unsupported media type
- `ToolboxResourceNotFound` — base for a missing Toolbox resource (HTTP 404)
  - `ToolboxArtifactNotFound` — artifact does not exist, or a legacy 404 without a typed code
  - `ToolboxDatasetNotFound`, `ToolboxSplitNotFound`, `ToolboxItemNotFound`, `ToolboxOperationNotFound` — non-artifact resources missing (HTTP 404 with their published code)
- `ToolboxUploadTooLarge` — the request exceeds a published Toolbox limit (HTTP 413: `upload_too_large`, the deployment-wide upload cap, or `payload_too_large`, a capability's own tighter input ceiling); both share this type deliberately, and neither is retried or failed over
- `ToolboxContractViolation` — response does not meet the contract (e.g. `status != "succeeded"`)
- `ToolboxCapabilityError` — base for a capability or provider the Toolbox refuses
  - `ToolboxInvalidInput` — the 400 `invalid_input` rejection (the request reached a provider)
  - `ToolboxCapabilityNotFound` — capability not published (404 or legacy 400, `capability_not_found`)
  - `ToolboxProviderNotFound` — provider not configured (404 or legacy 400, `provider_not_found`)
  - `ToolboxProviderNotBound` — provider exists but is not bound to the capability (HTTP 409, `provider_not_bound`)
  - `ToolboxIncompatibleEndpoint` — secondary catalogue does not publish the capability as expected
- `ToolboxOperationCancelled` — a cancellation won the Toolbox's terminal transition (HTTP 409, `operation_cancelled`); an intentional terminal outcome, never a provider failure, so it is not retried, failed over, or used to call a dual-mode secondary provider ([ADR-0035](adr/0035-cancellation-publication-boundary.md), #1003)
- `ToolboxAuthenticationError` — invalid credentials
- `ToolboxProviderUnavailable` — HTTP 502/503 or a transport failure; eligible for retry
- `ToolboxProviderExecutionFailed` — the provider was reached and failed on this input (HTTP 502, `provider_execution_failed`); neither retried nor failed over, and other inputs may still be sent. In formula recognition, only that crop goes to the next reader
- `ToolboxTimeout` — timeout; eligible for retry
- `ToolboxUnavailable` — every endpoint failed; `causes` keeps each typed cause

Only `ToolboxTimeout` and `ToolboxProviderUnavailable` are in `FAILOVER_ERRORS`
and are retried. A typed capability/provider 404 does not fail over on
capability execution; artifact download treats it like other 404s (ADR-0014).
Each published `(status, code)` pair has a deliberate mapping, including the
generic `ToolboxError` decision for configuration errors. `dataset_provider_error` stays
a 502 `ToolboxProviderUnavailable` so retry/failover is preserved until the
Toolbox separates transient from permanent dataset-provider failures. The
fixture also records the status-only classifications (401, 415, 503, 504 and
`invalid_input`). A new pair must be added to the SDK contract fixture and
mapping before the transport test passes. The fixture records the Toolbox
source commit. Artifact download and artifact-id fallback treat any typed
resource 404 as not-found, preserving ADR-0014.

---

## 2. Local tools vs. Toolbox tools

### 2.1 Architectural difference

| Aspect | Library (`libs/docstruct`) | Toolbox capability |
|---|---|---|
| **Where it runs** | In the core process (same machine/container) | Remote HTTP service (`TOOLBOX_BASE_URL`, port 8002) |
| **Examples** | `libs/docstruct/` — `docstruct.fusion`, `docstruct.policy.FusionPolicy`, `docstruct.types.CanonicalBlock` | `document.structure.extract`, `document.layout.analyze`, `document.ocr`, `math.*`, `pdf.split` |
| **Interface** | Direct Python import (pure function/class) | SDK clients (`acessilia_sdk.toolbox.clients`) built with `make_toolbox_client` → `POST /v1/capabilities/{capability}:execute` or the artifact and dataset routes |
| **Failure** | Local Python exception | `ToolboxError` → typed subclasses |
| **State/cache** | In memory / local disk | Artifact store (`/v1/artifacts`) + remote cache (`cache_key` in provenance) |
| **Versioning** | Coupled to the core repo (same commit) | Independent (`provider_version` in provenance) |

### 2.2 Decision policy

The full guide is in [ADR-0002](adr/0002-component-responsibilities.md#decision).
In short:

**Implement in docstruct (`libs/docstruct`) when:**

- It is a pure, deterministic transformation over document structure (block
  fusion, grouping, reading order, validation), with no I/O and no heavy
  dependency.
- It needs a deterministic guarantee and versioned releases shared by the core
  and the Toolbox.

Running offline is not by itself a reason to execute an operational tool in the
core; that is an exception that needs an ADR.

**Expose via the Toolbox when:**

- It requires heavy model/infra (GPU, OCR engines, docling-serve, mineru-serve).
- It makes sense to share among multiple consumers (core, drbench, future clients).
- It evolves on its own cadence (e.g. swapping the MinerU version without touching the core).

### 2.3 No local fallback

Operational capabilities run only in the Toolbox: the production policy is
`remote_only`, and the core does not degrade to a local implementation when the
Toolbox is unavailable ([ADR-0003](adr/0003-remote-only-operational-capabilities.md)).
Availability comes from Toolbox replicas behind a load balancer and from the
SDK's bounded retries ([ADR-0006](adr/0006-availability-and-failover.md)). When
a capability stays unavailable, the core fails the step or degrades it visibly
as a business decision, and records the cause.

The "Toolbox first, local fallback" wrappers still in the code are **deviations
being removed** in [#150](https://github.com/A11yDevs/acessilia/issues/150):
the two Toolbox structurers. DOCX and PDF/UA export and `media.inspect` no
longer have one: they run only on the Toolbox, and `toolbox_pdf_tools.py` is gone. Do not
copy that pattern into new code; a local or offline executor needs its own ADR.

---

## 3. Scenario A — New provider for an existing capability

When the Toolbox exposes a **new provider** for a capability the core already consumes
(e.g. a new `math.recognize` service), **no core code change is needed**, except for
`document.structure.extract`: the extraction runs before the first plan, so the core
accepts only `docling` and `mineru` there, and another provider is an architecture
decision (`EXTRACTION_PROVIDERS` in `acessilia_core/config.py`). Just:

1. **Register the provider in the Toolbox** (external repo): add the service to the
   Toolbox `providers-config.yaml`, mapping the provider name to the service endpoint
   (e.g. `docling-serve`, `mineru-serve`).
2. **Point the core at the new provider** via environment variable:

   ```bash
   # Primary structure-extraction provider
   TOOLBOX_PROVIDER=mineru

   # For dual fusion (FUSION_MODE=dual), secondary provider
   FUSION_SECONDARY_PROVIDER=mineru
   FUSION_MODE=dual
   ```

3. **Validate** that the Toolbox knows the provider:

   ```bash
   curl -s "$TOOLBOX_BASE_URL/v1/capabilities" | jq
   ```

### Verification

- Unit: `libs/sdk/tests/clients/test_structure.py` (respx mock) — verifies the provider is sent in
  the form and that HTTP errors map to typed exceptions.
- E2E: `tests/test_toolbox_e2e.py` (`e2e` marker) — against a real `TOOLBOX_BASE_URL`.

---

## 4. Scenario B — New capability (new endpoint)

When the Toolbox exposes a **new capability** (e.g. `document.layout.analyze`), the core
needs a specialized client in the SDK. Follow the pattern of
`libs/sdk/src/acessilia_sdk/toolbox/clients/layout.py`:

### 4.1 Register the capability and write a thin client

Every Toolbox call goes through `execute_capability`
(SDK, `libs/sdk`: `acessilia_sdk.toolbox.transport`), which refuses any capability that is not in
the registry. Adding a capability takes three steps.

**1. Declare it** in `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py`:

```python
ToolboxCapability(
    "<capability>", 1, "<Label>",                # id, manifest version, error label
    provider_key="toolbox_<x>_provider",     # Settings attribute / TOOLBOX_<X>_PROVIDER
    output_schema="<schema>@1",                  # manifest output.schema
),
```

If the provider setting is new, add its default to `PROVIDER_DEFAULTS` and the
matching attribute to `Settings` (`os.getenv("TOOLBOX_<X>_PROVIDER",
provider_default("toolbox_<x>_provider"))`).

**2. Write the client** in `libs/sdk/src/acessilia_sdk/toolbox/clients/<x>.py`
and export it from `acessilia_sdk.toolbox.clients`. It reads no settings and
logs nothing. It subclasses `ToolboxCapabilityClient`, which
already owns the connections, the Bearer header, `health()`, `close()`, the
timeout/network error mapping, the response envelope check, bounded retries
and failover between independent Toolbox endpoints (see
[the SDK README](../libs/sdk/README.md#availability-and-failover)). A
capability that returns an artifact must call `_execute_on` and download it
with `download_artifact` through the HTTP client it returns, not through
`self._client`:

```python
"""Client for the <capability> Toolbox capability."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "<capability>"


class Toolbox<X>Client(ToolboxCapabilityClient):
    provider_key = "toolbox_<x>_provider"

    async def run(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        return await self._execute(
            CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            parameters={...},                      # optional, sent as JSON
            no_cache=use_remote_cache is False,
        )
```

**3. Build it in the core** with `make_toolbox_client` (`libs/core/src/acessilia_core/toolbox/toolbox_client.py`)
and the run's `ToolboxConfig` (ADR-0016, step 3). It fills the endpoints, the
provider the config names for `provider_key`, the timeout, the API key and a
failover log hook; keyword arguments override them. The core never builds a
client from `settings`: the function that calls the capability takes the
run's `toolbox` and passes it on.

```python
from acessilia_sdk.toolbox.clients import Toolbox<X>Client
from acessilia_core.toolbox.toolbox_client import make_toolbox_client

client = make_toolbox_client(Toolbox<X>Client, toolbox)
try:
    result = await client.run(file_path=path)
finally:
    await client.close()
```

Client tests live in `libs/sdk/tests/clients/` and build the client with an
explicit `base_url`; tests of how the core configures it belong in
`tests/test_toolbox_client_factory.py`.

Text inputs use `upload=(filename, content_bytes, media_type)` instead of
`file_path` (see `acessilia_sdk/toolbox/clients/math.py`). `scripts/check_capability_contract.py`
reads the registry, so the new id is checked against the Toolbox catalogue
without further changes. It also checks that the capability's default provider
(`PROVIDER_DEFAULTS`) serves it at the version the SDK sends.
`tests/test_toolbox_capability_registry.py` fails if a
client hard-codes an `:execute` route or uses an unregistered id.

### 4.2 Agno tool wrapper (optional)

To expose the capability to an agent, create `libs/core/src/acessilia_core/toolbox/toolbox_<x>_tools.py`
that calls the client from 4.1 and turns `ToolboxError` into the tool's failure
result. Do not add a local implementation behind it (see 2.3).

### 4.3 Pipeline integration (if applicable)

- **Dual fusion** (`libs/core/src/acessilia_core/pipeline/fusion.py`): if the capability produces canonical
  blocks, it can participate as a provider in `extract_fused()`.
- **PDDL method** (`libs/core/src/acessilia_core/planning/toolbox_gate.py`): if a planning method's
  handler calls the capability, declare it:
  - in `METHOD_TOOLBOX_REQUIREMENTS` when the method cannot run without it:
    missing, it rules the method out;
  - in `METHOD_OPTIONAL_CAPABILITIES` when missing it only degrades the
    method per element (a picture without its crop, a formula read by the
    vision fallback), so it never rules the method out (#848).

  A method is in one map or the other, never both. A required entry is a
  function of the run's `CoreConfig`; an optional entry is a function of the
  document's manifest and the run's `CoreConfig`, so it can return no call
  when the document will not make it (#859). Both return the calls
  (capability and provider), so the provider checked is the one the run
  calls; an empty provider setting resolves to the registry default, as the
  client does:

  ```python
  # METHOD_TOOLBOX_REQUIREMENTS
  "my-method": lambda config: [
      Requirement("my.capability", config.toolbox.providers["toolbox_my_provider"]),
  ],
  # METHOD_OPTIONAL_CAPABILITIES: no call when this document will not make it
  "my-other-method": lambda manifest, config: [
      Requirement("pdf.render", config.toolbox.providers["toolbox_pdf_provider"]),
  ] if manifest is None or manifest.source.media_type == "application/pdf" else [],
  ```

  Put the predicate next to the step in `pipeline/enrichment/` (as
  `pictures_need_crop`, `tables_for_enrichment`, `formula_recognition_calls`,
  `formula_regions_need_render`, `inline_math_reads_spans` and
  `table_enrichment_reads_spans` do) and call it from both the step and the
  gate, so the two never disagree on what the document will call (#859).

  The availability gate then checks it against the live catalogue before each
  document is planned (see below).

  A method left out of `METHOD_TOOLBOX_REQUIREMENTS` is never ruled out: it
  stays runnable whatever the catalogue says (its optional calls are still
  checked, for the degradation report). So every method, with a cost or a
  handler, is either declared there or classified next to it in
  `planning/toolbox_gate.py`, and a test fails for one that is neither (#789):
  - `LOCAL_METHODS` gives each method without required Toolbox calls a role
    and a reason; it may still have optional calls. The role says where the
    implementation lives, a separate dimension from the calls. `transitional` is document computation still in the core: the
    current state, not a permanent allowance. ADR-0028 moves it to Toolbox
    capabilities (#804), and the set only shrinks. `validation` checks work
    done before planning, which becomes a planned action (ADR-0029).
    `symbolic` is a workflow decision that stays in the core (`human-review`);
  - `NEVER_AVAILABLE_METHODS` lists methods with a cost but no handler.

#### Availability gate

Before planning a document the orchestrator takes one catalogue snapshot
(`GET /v1/capabilities` + `/v1/providers`, cached for
`TOOLBOX_CATALOG_REFRESH_SECONDS`, 10 s per request and no retries) and checks every requested method listed in
`METHOD_TOOLBOX_REQUIREMENTS`: the capability must be in the SDK allowlist, be
published with the exact contract version, and the configured provider must be
registered and implement it. The catalogue only restricts; it never makes a method
available.

It also checks each requested method's calls in `METHOD_OPTIONAL_CAPABILITIES`.
A missing one never removes the method: it is recorded, with the reasons,
under `degraded_methods` (next to `optional`) in
`canonical_metadata.pddl_toolbox_availability`, and logged as a method that
*will* run degraded. The calls are filtered by the document (#859): a DOCX
picture carries its bytes and a DOCX formula is not rendered, so neither is
listed; the text layer's spans are only read in a PDF with
`INLINE_MATH_DETECTION=fonts`; a table is only cropped when it is read from
an image and not parsed from its own text. `optional` is the same per-document
list, so a method that makes no call appears with an empty list, and
`document_filtered: true` says the report was filtered (the key is absent when
it was not). Each step owns the predicate
that answers "will this document make the call" (`pictures_need_crop`,
`tables_for_enrichment`, `formula_recognition_calls`,
`formula_regions_need_render`, `inline_math_reads_spans`,
`table_enrichment_reads_spans`), so the gate and the step share one source of
truth. `evaluate` without a manifest has no document to filter by and reports
every optional call, with `document_filtered` false and the log saying *may*.

The delivered report is cumulative across replans and resumes (#996): a later
manifest adds calls, and an entry from the first plan is never removed. The
decision freezes `optional_evidence` from the plan's snapshot, so refreshing
the report does not read the catalogue or the network. New degraded entries
are logged incrementally. When that evidence is absent (a checkpoint from
before 0.3.48, `TOOLBOX_AVAILABILITY_GATE=off`, or an unavailable catalogue),
the new calls are still listed but receive no availability verdict and
`report_partial_reason` names the missing evidence. `document_filtered`
describes the original decision; a cumulative report can contain both
per-document and per-method entries, so it is an upper bound, not an execution
log.

The snapshot is read from the capability clients' primary endpoint: the first
of `TOOLBOX_BASE_URLS`, else `TOOLBOX_BASE_URL`. Every capability call goes
there first, and the clients do not check it themselves; they check a
secondary's catalogue before failing over to it (ADR-0006). The catalogue read
has no failover: a secondary's snapshot would admit methods that execution
still sends to the primary. When the primary's catalogue cannot be read, the
gate fails closed as described below.

The gate deliberately reads **only** the primary catalogue. Secondary endpoints
are independent deployments, not replicas: the SDK checks a secondary's
catalogue before failing over to it at execution time, but the gate never
unions the catalogues. With `TOOLBOX_BASE_URLS` whose deployments publish
different capability/provider sets, a method the secondary could serve is still
ruled out when the primary does not publish it. This is the conservative
policy already recorded in `toolbox_gate._catalog_endpoint` (#429). The #938
audit kept it. Production pins `TOOLBOX_BASE_URL` and an empty
`TOOLBOX_BASE_URLS`. Staging defaults `TOOLBOX_BASE_URL` to the host-local
Toolbox but does not override the list, so an inherited `.env` can add
independent secondaries; an operator relying on primary-only must keep it
empty. The architecture intends compatible replicas behind a load balancer
(ADR-0006), but these files prove one endpoint by default, not the balancer or
the live server state. If the list is non-empty, the gate still reads the first
endpoint and the documented limitation applies; a test pins that a secondary
capability cannot admit a method the primary does not publish.

| `TOOLBOX_AVAILABILITY_GATE` | Effect |
|---|---|
| `enforce` (default) | The snapshot decides what the problem offers. Methods whose requirements it does not publish are ruled out by the planner, and so is every method with Toolbox requirements when the catalogue cannot be read and the last good snapshot is older than `TOOLBOX_CATALOG_STALE_SECONDS` (fail closed). The gate only logs the decision and records it in `canonical_metadata.pddl_toolbox_availability` |
| `off` | No check; an emergency switch. Every method runs as if the catalogue offered everything |

The former `observe` mode was removed once the snapshot became the problem's
input (#809). A run still configured with `observe` falls back to the default,
`enforce`. Any other value, including a typo, also falls back to `enforce` and
is reported once per process, so a mistyped emergency switch cannot silently
turn the check off.

A plan checkpoint keeps the decision it was built under. A job resumed from a
plan built under the former `observe` mode keeps `offered: null` in its
metadata, so its replans keep offering every requirement; delete the plan
checkpoint to replan under the snapshot. The resume logs the mismatch between
the checkpoint's mode and the run's effective mode.

To reproduce the production evidence required before enabling `enforce`, follow
[toolbox_availability_validation.md](toolbox_availability_validation.md).

### 4.4 Tests

- **Unit** (respx mock): in `libs/sdk/tests/clients/`, like the existing client tests — verifies the mapping of
  HTTP errors to typed exceptions and the provider being sent.
- **E2E** (`e2e` marker): `tests/test_toolbox_e2e.py`-style — against a real
  `TOOLBOX_BASE_URL`; skipped if the variable is not set.

### 4.5 Concrete example: `media.inspect`

The `media.inspect` capability (provider `pure-media-inspect`, PR
`A11yDevs/acessilia-toolbox#33`) is consumed in the core with the Scenario B pattern:

- **Client:** `acessilia_sdk.toolbox.clients.ToolboxMediaInspectClient`
  (`ToolboxMediaInspectClient` → `POST /v1/capabilities/media.inspect:execute`).
- **Core wrapper:** `libs/core/src/acessilia_core/toolbox/media_inspect.py` (`inspect_source_media`) calls
  only the Toolbox; there is no local fallback (ADR-0003, #150 F3). It takes
  the run's `ToolboxConfig`: with `media_inspect_enabled` false
  (`TOOLBOX_MEDIA_INSPECT_ENABLED=false`) it returns `None` without calling the
  Toolbox, and a Toolbox failure raises `ToolboxError`.
- **Integration:** `libs/core/src/acessilia_core/pipeline/preflight.py` (`_inspect_media`, run first by
  `PddlAccessibilityOrchestrator.execute()`) calls `inspect_source_media()` **before** extraction and uses three signals:
  - `document_genre` (`pure-media-inspect` 1.1.0+): a PDF reported as a
    `presentation` is extracted by the configured provider alone (no
    dual-provider fusion) and structured slide by slide
    by `document.structure.arrange@1`
    (`libs/core/src/acessilia_core/manifest/toolbox_structure_arrange.py`): one H1 for the deck, an H2
    "Slide N of T: <title>" (or "Slide N of T") per slide, reading order kept
    within each slide. A slide whose pictures cover at least
    `SLIDE_VISUAL_COVERAGE` (0.5) of it (their union, a full-page background
    left out) and whose text lies on those pictures (text beside them covers at
    most 5% of the slide) becomes one picture of the whole slide, described with
    the page prompt instead of read as text; the replaced text is kept in
    `metadata.replaced_text`. A slide nothing was extracted from becomes one too.
    An element the extractor read across two slides is first split into one
    element per slide at the character offsets of its provenance, before the
    reading order is refined, so each part is ordered by its own box on its
    slide. Only text elements without children are split, and only when the
    offsets cover all of the text; otherwise the element stays whole. A slide
    whose only text, its title and running headers and footers aside, came
    from such a split is read as one picture as well, the split text kept in
    `replaced_text`.
    On a slide read as text, a label whose centre lies on a picture covering
    less than 95% of the slide (a larger one is the background) is folded into
    that picture: it leaves the running text and is kept in the picture's
    `metadata.figure_labels` (ids in `metadata.figure_label_ids`), and the
    picture's description transcribes it in place. A label is a paragraph,
    heading or title of at most three words of three letters or more that does
    not read as a sentence (ending in `.`, `!` or `?`, or with `: `); captions,
    formulas, tables and list items stay. A label extracted as a paragraph
    within 8% of the slide around a picture (on any side, measured from the
    picture's own box) is taken in too, and the picture's box grows to cover
    it, so the crop the vision model describes shows it; a heading is taken in
    only when it lies on the picture. A label or caption spanning several
    pictures side by side (a caption row read through their columns) merges
    them into the first one (`metadata.merged_picture_ids`); a sentence stays.
    A caption is taken in only then, or when it lies on or beside such a
    merged picture and across its width (`SLIDE_FOLD_FIGURE_LABELS`). If the
    picture is left undescribed, its labels go back to the slide as paragraphs
    after it. The text a whole-slide picture replaced goes back the same way,
    whatever that setting. Either way, the slide heading is left out of
    reading-order refinement, so a picture never moves before it.
    A Toolbox without the field, or a failed inspection, means a document.
  - `requires_visual_inspection`, to inject a full-page `picture` element when the
    input is a standalone image with no visual blocks — ensuring the VisionAgent
    audiodescribes it.
  - `page_count` with `page_count_source` (`artifact/media-inspection@1`,
    `pure-media-inspect` 1.0.0+): a PDF whose count came from `pymupdf` and
    exceeds `MAX_PAGES` is rejected before structural extraction. Any other
    source (`content_stream_scan`, `pillow`, `null`), a missing field or a
    failed inspection skips this early check; the limit is still enforced on
    the extracted manifest.

  The signal only feeds this heuristic, so a failure of the step (any
  exception, not only `ToolboxError`) does not fail the job: the run continues
  without it, logs a warning and records the outcome in
  `manifest.extractor.configuration` (`media_inspection`: `toolbox`, `disabled`,
  `source_missing` or `failed`, plus `media_inspection_error` with the cause,
  and the derived `media_facts`: `document_artifact`, `scene_artifact` and the
  `artifact_nature` of a document page). The raw inspection stays in the media
  checkpoint; the manifest records only the derived facts the planned picture
  method reads (#847), not the raw inspection. The status and the type of
  the error, without its message, also reach the document as
  `canonical_metadata.pddl_media_inspection` (`{"status": ..., "error": ...,
  "document_genre": ..., "genre_signals": [...]}`).

  A run degraded by a failure is **not cached** (the payload carries
  `cacheable: false`): otherwise a transient Toolbox outage would replay a
  standalone image without its audio description after the Toolbox recovers.

  The same holds for the pictures and tables a failure left without a
  description or a reading. They are counted by reason in
  `canonical_metadata.pddl_visual_failures`
  (`{"pictures": {"model_failed": 1, "crop_unavailable": 2}, "tables": {"model_failed": 1}}`,
  `null` when nothing failed): `model_failed` when the vision model or the
  data agent gave no answer, `crop_unavailable` when the Toolbox could not
  render the crop. A picture counts whatever its element type, since the
  placeholders of a mostly visual document are described too; the reason sits
  in `metadata.vision_failure_reason`, and a table's in
  `metadata.table_read_failure`. The document says how many images could not
  be described and how many tables could not be read. An empty answer is not
  recorded as such: the output contract rejects it before any fold, so the
  attempt becomes `model_failed` like any other failure without an answer,
  and it counts. A table reading refused as worse than the table is the
  model's answer, so it neither counts nor keeps the run uncached. A cached
  entry that records a failure is not replayed, and a rerun that is still
  degraded drops it.

  Before a picture, a table or the check of a formula region is left that way, its
  stage tries it once more: after `VISION_RETRY_PASS_DELAY_SECONDS` (60), the objects
  left without a usable answer are sent again, one at a time. There is no wait when every
  picture or formula region got an answer that was only invalid or cut off, because the
  model is up; tables always wait. A formula check whose
  answer was cut off is not. The formula regions still unchecked are listed, with their
  pages, in the job's `avisos`, in the result e-mail and in Telegram. A provider
  that keeps failing is not called for every object: after
  `VISION_BREAKER_THRESHOLD` (3) calls in a row without a usable answer, the
  rest of the job's picture, formula and table calls are skipped and recorded
  as `model_failed`, with the element's `metadata.vision_failure_detail` in the
  manifest saying they were skipped (the delivered document carries only
  `vision_failure_reason`). The first call of the second pass gets through anyway, to test
  whether the provider came back.

The PDDL predicates `media_inspected`/`media_profile_classified` belong to the Toolbox
domain; the core consumes the signal only as an enrichment heuristic and it does not
enter the planning problem.

---

## 5. Configuration (environment variables)

Defined in `backend/config/settings.py` and documented in `.env.example`:

An empty provider variable (for example `TOOLBOX_PROVIDER=`) uses the default listed below, for every `TOOLBOX_*_PROVIDER` and for `FUSION_SECONDARY_PROVIDER`.

| Variable | Default | Description |
|---|---|---|
| `TOOLBOX_BASE_URL` | `http://localhost:8002` | Service base URL; in production, the load balancer in front of the replicas (ADR-0006) |
| `TOOLBOX_BASE_URLS` | *(empty)* | Comma-separated URLs of independent Toolbox deployments, tried in order by the capability clients; the availability gate reads the first one's catalogue; empty means `TOOLBOX_BASE_URL` only |
| `TOOLBOX_PROVIDER` | `docling` | Primary extraction provider: `docling` or `mineru`. The service does not start with another one |
| `TOOLBOX_API_KEY` | *(empty)* | Key for `Authorization: Bearer` |
| `TOOLBOX_AVAILABILITY_GATE` | `enforce` | Availability gate: `enforce` or `off`; the removed `observe` falls back to `enforce` (section 4.3) |
| `TOOLBOX_CATALOG_REFRESH_SECONDS` | `60` | How long a catalogue snapshot is reused |
| `TOOLBOX_CATALOG_STALE_SECONDS` | `900` | How long the last good snapshot is served when the catalogue cannot be read |
| `TOOLBOX_TIMEOUT_SECONDS` | `3600` | Request timeout for the capability clients that do not declare their own |
| `TOOLBOX_STRUCTURE_TIMEOUT_SECONDS` | `600` | Per-attempt HTTP timeout of `document.structure.extract`; matches the Toolbox providers' 600 s timeout |
| `TOOLBOX_EXTRACTION_TIMEOUT_SECONDS` | `1500` | Total wall-clock budget for the extraction step: upload, retries, failover and both providers. Retries/failover cannot extend it, and a cancelled job waits at most this long for the extraction thread. In dual mode, once the primary has answered, the secondary gets only the time left, minus a reserve for the fusion (at most 60 s, at most a tenth of the budget): a secondary that does not answer in that time degrades the extraction to the primary instead of failing it (#603). The fusion then has the time left to the end of the budget, less a margin to record its result (at most 5 s and at most a hundredth of the budget); a fusion that exceeds it fails the job with a typed timeout (#804) |
| `TOOLBOX_CANCEL_TIMEOUT_SECONDS` | `5` | Wall-clock budget for the batch of best-effort remote cancellations when a job is cancelled, including closing the HTTP client. A failed or late cancel is recorded as `failed`, not retried indefinitely |
| `JOB_RESUME_ON_RESTART` | `true` | Resume a job interrupted by a restart from its last durable pipeline checkpoint. `false` marks it interrupted for resubmission, as before #407 |
| `LOGICAL_COMMITMENT_PILOT` | `false` | Experimental: a new job records each formula recognition as a logical commitment, without the vision fallback. See [the pilot](logical-commitment-pilot.md) |
| `CORE_PLANNING_MANIFEST_WRITES` | `true` | A new job writes its planning manifest under the Core's own contract. Turn it off before going back to a version that does not read it. See [the Core's planning manifest](core-planning-manifest.md) |
| `TOOLBOX_RETRIES` | `1` | Retries on the same endpoint after a timeout or an unavailable instance (502/503/504), for the capabilities the Toolbox contract marks idempotent (all but `dataset.sample`); a non-idempotent call gets one attempt and no failover (#406). `0` disables them (ADR-0006). A timeout is retried too, so the worst case for a hung call is `TOOLBOX_TIMEOUT_SECONDS × (TOOLBOX_RETRIES + 1)` per endpoint in `TOOLBOX_BASE_URLS` (2 h per endpoint with the defaults) |
| `TOOLBOX_RETRY_BACKOFF_SECONDS` | `0.5` | Base of the exponential backoff between retries, with jitter |
| `TOOLBOX_USE_ARTIFACT_STORE` | `true` | Upload the file to `/v1/artifacts` before extracting, when the clients share one deployment. With independent endpoints in `TOOLBOX_BASE_URLS` the file is sent directly on each call instead (ADR-0013); a transient upload failure (timeout, unavailable) also falls back to direct input |
| `TOOLBOX_USE_REMOTE_CACHE` | `true` | Use the remote cache (`no_cache=false`) |
| `TOOLBOX_MEDIA_INSPECT_PROVIDER` | `pure-media-inspect` | Provider for the `media.inspect` capability |
| `TOOLBOX_TEXT_NORMALIZE_PROVIDER` | `docstruct-text` | Provider for `document.text.normalize@1` / `norm-fix`, without local fallback; bump `PROCESSING_MODEL_REVISION` when changing configuration at the same id/version ([policy](architecture/norm-fix-consumer.md)) |
| `TOOLBOX_UNICODE_REPAIR_PROVIDER` | `docstruct-text` | Provider for `document.text.repair_unicode@1` / `unicode-repair`, without local fallback (#1118); a dedicated key, not shared with `TOOLBOX_TEXT_NORMALIZE_PROVIDER` |
| `TOOLBOX_MEDIA_INSPECT_ENABLED` | `true` | Run `media.inspect` on the Toolbox or skip it. There is no local fallback: when `false`, the step is skipped; a Toolbox failure is logged and recorded in the manifest, the run continues without the standalone-image signal, and the degraded result is not cached |
| `SLIDE_VISUAL_COVERAGE` | `0.5` | Share of a slide its pictures must cover for a presentation slide (`document_genre=presentation`) to be described as one image instead of read as text |
| `SLIDE_FOLD_FIGURE_LABELS` | `true` | On a presentation slide read as text, fold the short text lying on or just around a picture into it (merging pictures a caption row spans), whose description transcribes it in place |
| `TABLE_VISUAL_REVIEW` | `true` | Read again from its image a table that came back in the wrong shape (rows collapsed into one cell per column, or every cell doubled), or that is only an image (no text under it, at most 10 per document), and use the new reading when it is the same table read better |
| `OBJECT_MARKERS_ENABLED` | `false` | Enclose each described picture, table and formula of the delivered formats (HTML, TXT and its audio, DOCX, PDF/UA) in `[label]` … `[/label]` paragraphs, labels in the server locale; a job may override it with the `object_markers` form field of `POST /api/v1/jobs` |
| `TOOLBOX_PDF_UA_PROVIDER` | `pandoc-pdf-ua` | Provider for the `document.export.pdf_ua@2` capability |
| `TOOLBOX_PDF_UA_ENABLED` | `true` | Render PDF/UA on the Toolbox (pinned Pandoc + TeX Live) or skip it. There is no local fallback: when `false`, the worker skips the format without an error; a Toolbox failure is reported as an optional export error |
| `TOOLBOX_PDF_UA_TIMEOUT_SECONDS` | `660` | How long to wait for the Toolbox before the export is reported as an optional error. One request covers every render of the PDF, which share 600 s on the Toolbox: keep it above 600, and so the read timeout of any proxy in between |
| `TOOLBOX_PDF_UA_MATH_BISECT_BUDGET` | `8` | Renders the Toolbox may spend, after the first one, to show as text only the formulas LaTeX refuses (at most 8; a larger value counts as 8). `1` goes straight to every formula as text, and `0` fails the export on a refused formula |
| `TOOLBOX_PDF_VALIDATE_PROVIDER` | `verapdf` | Provider for the `pdf.validate.pdf_ua` capability |
| `TOOLBOX_PDF_VALIDATE_ENABLED` | `true` | Audit the PDF/UA with veraPDF (PDF/UA-1) on the Toolbox. The result e-mail summarizes the failed rules and the full report goes in the ZIP package; when `false`, there is no audit; a Toolbox failure leaves the job delivered and the e-mail says the audit is unavailable |
| `TOOLBOX_PDF_VALIDATE_TIMEOUT_SECONDS` | `330` | How long to wait for the validation, above the capability's `timeout_hint_seconds` (300) |
| `PDF_UA_AUDIT_MAX_RULES` | `10` | Failed rules the result e-mail lists; the others are only in the packaged report |
| `TOOLBOX_DOCX_PROVIDER` | `pandoc-docx` | Provider for the `document.export.docx@2` capability |
| `TOOLBOX_DOCX_ENABLED` | `true` | Render DOCX on the Toolbox (pinned Pandoc) or skip it. There is no local fallback: when `false`, the worker skips the format without an error; a Toolbox failure is reported as an optional export error |
| `TOOLBOX_DOCX_TIMEOUT_SECONDS` | `300` | How long to wait for the Toolbox render before the export is reported as an optional error |
| `TOOLBOX_CANONICAL_PREPARE_PROVIDER` | `docstruct-canonical` | Provider for `document.canonical.prepare@1`, which assembles the pages and the canonical document. Every job calls it and there is no local fallback: a failure fails the job, and `/ready` requires this provider |
| `TOOLBOX_CANONICAL_PREPARE_TIMEOUT_SECONDS` | `60` | Deadline of each assembly call; a document takes one or two |
| `TOOLBOX_CANONICAL_EXPORT_PROVIDER` | `docstruct-export` | Provider for `document.export.canonical@1`, which renders TXT and HTML. Both are always exported and there is no local fallback: a failure fails the job, except an HTML too large to request, which is left out with a warning, and `/ready` requires this provider and the endpoint's artifact storage |
| `TOOLBOX_CANONICAL_EXPORT_TIMEOUT_SECONDS` | `120` | How long to wait for the TXT or HTML export before the job fails. A request may take up to 96 MiB: the HTML one carries the embedded images and the TXT one does not. A document above it is delivered without the HTML |
| `FUSION_MODE` | `single` | `single` (one provider) or `dual` (two providers + fusion) |
| `FUSION_SECONDARY_PROVIDER` | `mineru` | Secondary provider for `FUSION_MODE=dual`: `docling` or `mineru`, checked at startup in either mode |
| `TOOLBOX_PAGE_OCR_PROVIDER` | `qwen3-vl-8b` | Whole-page VLM transcription (`document.ocr.page`) |
| `TOOLBOX_ADJUDICATE_PROVIDER` | `qwen3-vl-8b` | Pairwise judge / region transcription (`document.adjudicate.*`) |
| `TOOLBOX_TABLE_PROVIDER` | `qwen3-vl-8b` | Table re-generation for the table specialist (`table.recognize`) |
| `TOOLBOX_ORIENTATION_PROVIDER` | `rapidocr-orient` | Rotation detection (`image.page.orient`) |
| `FUSION_JUDGE_MAX_PAGES` | `5` | Pages per document the VLM judge may check in `FUSION_MODE=dual`: only the ones the deterministic router cannot settle (both providers found a table or a formula) and that diverge, least similar first. The verdict is recorded, not applied; a disagreement is a technical warning. `0` turns the judge off |
| `FUSION_APPLY_PAGE_ROUTES` | `true` | In `FUSION_MODE=dual`, take the secondary provider's page where the deterministic router prefers it (tables, formulas, a nearly empty primary page); running text stays with `TOOLBOX_PROVIDER`. `false` keeps every page from the primary provider |
| `FUSION_CANDIDATE_TOOLBOX_ENABLED` | `false` | **Deprecated, without effect** (#804); it will be removed in a later version. With `FUSION_MODE=dual` the Toolbox's `document.fusion.candidate@1` always makes the fusion, and the Core has no local one: a Toolbox without the capability, a failure or an answer outside the contract ends the job with a typed error. The contract accepts requests up to 8 MiB, with 20,000 elements and 2,000 pages per provider. Setting it to `false` logs a warning at startup. A dual-provider job that an earlier version fused locally runs its extraction again when resumed; an automatic restart suspends it instead, since it admits no new call |
| `TOOLBOX_FUSION_CANDIDATE_PROVIDER` | `docstruct-fusion` | Provider for the `document.fusion.candidate` capability |

> `TOOLBOX_USE_ARTIFACT_STORE` and `TOOLBOX_USE_REMOTE_CACHE` directly affect the
> extraction flow: with the artifact store on and a single deployment, the core
> uploads the file once and reuses the `artifact_id`; with several independent
> endpoints, or after a transient upload failure, it sends the file with each
> extraction call, so the `artifact_id` is `null` and later stages (fusion, text
> spans) send the file again. With the remote cache on, the Toolbox can answer
> from `cache_key` without reprocessing.
>
> When the Toolbox answers `ToolboxArtifactNotFound` for a stored `artifact_id`
> (expired, or stored by another deployment), the extractor sends the source
> file again for that provider, primary or secondary, instead of failing or
> degrading, as the SDK's dual fusion does. The providers that needed it are
> recorded in the run configuration as `artifact_fallbacks` (#902).
>
> In the verified pilot (`TOOLBOX_VERIFY_AUTHORITY=true`) neither path re-sends
> the source file: a missing artifact makes that provider fail or degrade
> instead of uploading the file, and the fusion refuses to run without an
> `artifact_id` (#1202, #1203).
>
> In `FUSION_MODE=dual`, a provider failure of either provider degrades the
> extraction to the other one: a timeout, an unavailable instance, an unmapped
> HTTP error such as 500, or a contract violation. A contract violation is
> provider-specific in both forms: one raised by the transport (HTTP 422,
> invalid JSON, a non-`succeeded` status) and one raised by the core's envelope
> validation (an answer that is not an object, one whose `status` is not
> `succeeded`, one without a `document` object, or one with a non-object
> `provenance`). This is the same classification the core's
> `extract_dual_payloads` applies. The degraded document carries a technical
> warning (`extraction_degraded`, `extraction_failures`) and is not cached. A
> rejection of the document itself that no provider would solve (for example
> unsupported media, invalid input or authentication) is permanent: from the
> primary it fails the job. From the secondary it degrades when the primary's
> result is in hand; when the primary failed, it is raised with the primary
> failure as its cause. A permanent primary fails before the secondary is
> attempted. If both failures are provider failures, the core raises a
> `ToolboxUnavailable` carrying both causes. When at least one cause is not
> exclusively a timeout or an unavailable instance (a contract violation, an
> unmapped HTTP error such as 500, or a capability/catalog rejection), the
> shared SDK message says that no provider completed the request instead of
> claiming that no endpoint was available (#700). The message does not assert
> that the provider executed the capability; the typed causes keep that
> distinction. The core's context is the extraction, but the exception is
> generic and is used by other operations too.
>
> The `status` case is what an injected or duck-typed client can produce; the
> shipped transport rejects a non-`succeeded` answer before it reaches the
> core's guard, as a contract violation of its own.

---

## 6. Full flow (core → Toolbox)

```
service.py: _build_orchestrator()
  └─ PddlAccessibilityOrchestrator(extractor_backend="toolbox")
       └─ ToolboxManifestExtractor (libs/core/src/acessilia_core/manifest/toolbox_extractor.py)
            ├─ [artifact store, one deployment] upload_artifact() → /v1/artifacts
            │    (transient failure → direct input)
            ├─ extract_structure(artifact_id=... | file_path=..., use_remote_cache=...)
            └─ [dual] secondary extract_structure() → fusion, or degrade to one provider
                 → POST /v1/capabilities/document.structure.extract:execute
                 → ToolboxExtraction (configuration: toolbox_base_url, provider, artifact_id, cache_key)
       └─ InformationalStructuralAgent.process() → manifest
       └─ PlannerAgent → ExecutorAgent (MethodRegistry)
```

---

## 7. Code references

- `libs/sdk/src/acessilia_sdk/toolbox/` — capability registry, transport, client base class, failover, artifacts and exception hierarchy (SDK)
- `libs/sdk/src/acessilia_sdk/toolbox/clients/` — one client per capability family; `layout.py` is the Scenario B template
- `libs/core/src/acessilia_core/toolbox/toolbox_client.py` — `make_toolbox_client` (SDK clients configured from the run's `ToolboxConfig`); errors, clients and transport are imported directly from `acessilia_sdk.toolbox`
- `clients/structure.py`, `clients/artifact.py`, `clients/dataset.py` — structure extraction, the artifact store and the dataset routes
- `libs/core/src/acessilia_core/toolbox/toolbox_math_tools.py` — the core's policy over the math client: a rejected input gives an empty result, an unavailable capability raises `MathCapabilityUnavailable` (ADR-0007); reading the two `math.recognize@1` document shapes is the SDK's `clients.math.recognized_formulas`
- `libs/core/src/acessilia_core/toolbox/media_inspect.py`, `libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py`, `libs/core/src/acessilia_core/export/canonical_export.py` (`export_canonical`) — when to call `media.inspect`, `pdf.validate.pdf_ua` and the exports (enable flags, remote cache), logging and the e-mail summary; each call is one SDK client method
- `clients/page_ocr.py` — `document.ocr.page` (whole-page VLM)
- `clients/adjudicate.py` — `document.adjudicate.page` / `.region`
- `clients/orientation.py` — `image.page.orient`
- `libs/core/src/acessilia_core/manifest/toolbox_extractor.py` — `ToolboxManifestExtractor`
- `libs/core/src/acessilia_core/pipeline/fusion.py` — `extract_fused()` (dual fusion)
- `backend/config/settings.py` — Toolbox configuration
- `docs/drbench.md` — provider benchmark (Docling vs MinerU)

### 7.1 Capabilities added for Dr.DocBench (PR #125)

| Capability | Client | Providers | Purpose |
|---|---|---|---|
| `document.ocr.page` | `ToolboxPageOcrClient` | `qwen3-vl-8b` | Whole-page VLM transcription — the B source of the page hybrid |
| `document.adjudicate.page` | `ToolboxAdjudicateClient` | `qwen3-vl-8b` | Pairwise judge between two candidate transcriptions (both orders, position debiasing); used by the `vlm-pairwise-judge` method |
| `document.adjudicate.region` | `ToolboxAdjudicateClient` | `qwen3-vl-8b` | Exact transcription of a region crop, turned into a differ decision |
| `table.recognize` | `ToolboxTableClient` | `qwen3-vl-8b` | Greedy plus seeded HTML generations of a table crop, for the table specialist |
| `image.page.orient` | `ToolboxOrientationClient` | `rapidocr-orient` | Rotation 0/90/180/270 detection |

The provider registrations live in the Toolbox repository; the Dr.DocBench job
config that mirrors them is `scripts/bench/slurm/providers-config-vlm.yaml`.

`mineru-hyb` (MinerU 3.x, `backend=hybrid-engine`) is registered as a
`document.structure.extract` / `document.layout.analyze` / `document.ocr`
provider. It is the B source of the best submission within the paper's method
(`differ-v15-hyb`, EvalAI 70.37): the real test gain came from reading order
(+16.4) with this source, not from TEDS.

The service no longer accepts it, as primary or as secondary
([#1262](https://github.com/A11yDevs/acessilia/issues/1262)): it transcribes the
page with a vision model, and recognizing content takes a plan. A new benchmark
run through the service with `mineru-hyb` needs an earlier version. The tag
[`drbench-2026-snapshot`](https://github.com/A11yDevs/acessilia/tree/drbench-2026-snapshot)
has the code and the provider configuration of the published result; what was not
pinned at the time, such as the model weights, is listed in
[scripts/drbench/VERSIONS.md](../scripts/drbench/VERSIONS.md).

## Cancelling a job during remote extraction

API cancellation remains cooperative: `run_blocking` waits for a running
thread before removing files it may still use. While the job is `cancelling`,
its upload remains protected and its terminal state waits for the blocking
operation to finish. The queue can start a replacement without waiting for
that thread.
Normal concurrency stays at the configured value N (one by default). While
cancelled work drains, a replacement may run, but total active callbacks
(including cancelling ones) never exceed N+1. The extra active callback may
be a normal replacement, not necessarily a cancelled job. When the N+1 cap
is reached, further work waits for a callback to finish, even if another job
is cancelled. Deployments must budget memory for this bounded overlap.

`GET /api/v1/jobs/{task_id}` reports `cancellation_requested_at` (Unix seconds),
`cancellation_elapsed_seconds` while waiting, `remote_cancellation` with the
best-effort Toolbox outcome, and a localized stage explaining the wait. The web status page displays that stage on its normal refresh.
The API persists `cancelling` and the request timestamp before acknowledging
the cancellation; after a restart, recovery marks that durable request
`cancelled` and preserves the timestamp. The elapsed counter is derived on
reads and cleared for terminal jobs. Direct use of the internal synchronous
cancel helper changes memory only; its caller owns persistence. A crash
before the API acknowledges a cancellation is not covered by this guarantee.
Cancelling now also asks the Toolbox to stop the job's active operations
(ADR-0019). The upload, primary and secondary calls carry `X-Acessilia-Task-Id`,
`X-Acessilia-Operation-Id` and `X-Acessilia-Attempt-Id`; the SDK keeps the
operation id across retries/failover and gives every HTTP attempt a new attempt
id. The SDK asks every configured endpoint to cancel, since a failover may have
left the operation running in another deployment, and the API aggregates their
answers into one best-effort `remote_cancellation` value: `none` (no active
operation), `requested` (at least one cancel accepted), `finished` (only work
that had already ended), `not_found` (every endpoint answered that it did not
know the operation) or `failed` (an answer was inconclusive — timeout, `5xx`,
exhausted budget — or the batch exceeded `TOOLBOX_CANCEL_TIMEOUT_SECONDS`,
including closing the HTTP client). A failure is never hidden by another
endpoint's or operation's success, and a failed cancel never becomes a job
error, retry, failover or input resend.

`requested` is not confirmation that the provider stopped computing. The
Toolbox registry is in memory and per process; a restart, an independent
endpoint or a load balancer that routes the cancel elsewhere can produce
`not_found`. An idempotent retry keeps the operation id, but a Toolbox that
rejected the operation before execution — for example `503` for lack of an
execution slot — releases it, so the retry can be admitted once capacity is
available; a retry only joins an operation that may have run or whose outcome
is unknown. `cancelled` still means the local job finished. Work that a
provider cannot interrupt may continue until it ends. If cancellation wins the
Toolbox registry's terminal transition, no successful operation result is
retained or returned; artifact/cache writes already started may remain and are
not rolled back. Cancellation is not a data-deletion guarantee. See
[ADR-0035](adr/0035-cancellation-publication-boundary.md) and the
[merged publication guide](https://github.com/A11yDevs/acessilia-toolbox/blob/ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc/docs/operation-identity.md#artifact-publication-and-cancellation).
Owner/retry REST outcomes depend on matching request identity, the owning
replica and entry retention. The SDK/Core consumer follow-up is
[#1003](https://github.com/A11yDevs/acessilia/issues/1003): a remote cancellation
response is not yet typed, although the service's local registry already
refuses new operations for a task marked cancelled.

The extraction thread remains bounded by
`TOOLBOX_EXTRACTION_TIMEOUT_SECONDS` (default 1500 s), with
`TOOLBOX_STRUCTURE_TIMEOUT_SECONDS` (default 600 s) as the per-attempt HTTP
timeout. Queue shutdown joins active operations; the execution slot stays held
until the worker ends and a cancelled logical result is not delivered. This
withholding does not undo persisted artifacts/cache. The early `MAX_PAGES`
check is unchanged.

A restart no longer loses a job that reached a pipeline checkpoint. The core
writes versioned, hashed checkpoints of the media inspection, the extracted and
enriched manifest, the plan and every executed plan step under
`DATA_DIR/jobs/<task_id>/checkpoints`. Recovery re-enqueues a `processing` job
that has a usable checkpoint and the orchestrator continues from the latest
phase, restoring the stage and progress the user saw and skipping the
confirmation e-mail; a job without one still fails with the stage it was on.
Operations the core already names keep their `operation_id` in the SQLite
journal, so a phase that is re-run reaches the Toolbox as the same operation
and the Toolbox joins it instead of executing the provider again. A graceful
shutdown keeps the job resumable: the API marks the shutdown before stopping the
queue, so the record, upload, checkpoints and operation ids survive, and a
recovered job waiting in the queue can still be cancelled. Checkpoints and
journal rows are removed when the job ends and swept after seven days
otherwise. ADR-0020 records the decision; `JOB_RESUME_ON_RESTART=false` keeps
the old behaviour.
