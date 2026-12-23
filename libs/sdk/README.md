# acessilia-sdk

Uniform access to Acessilia capabilities.

> Also available in **Brazilian Portuguese**: [Portuguese version](README.pt-br.md)

## Layers

```
core (backend)  →  acessilia-sdk  →  Toolbox HTTP contract
                         │
                         └──────→  acessilia-docstruct (pure algorithms, in-process)
```

- **The core decides what to do and when; the SDK defines how to reach an
  operation; the Toolbox provides where and with which resources it runs.**
- The SDK depends on the Toolbox only through its **published contract**
  (capability ids, manifest versions, output schemas). It never imports
  `acessilia_toolbox`, and the Toolbox does not depend on the SDK.
- The SDK never imports the core (`backend`) and reads no settings or
  environment: configuration is passed in by the caller.
- The SDK has no local executors: operational capabilities run only in the
  Toolbox ([ADR-0003](../../docs/adr/0003-remote-only-operational-capabilities.md)).
  It may call docstruct's pure algorithms in-process.

## Installing

The SDK depends on `httpx`, Babel and `acessilia-docstruct`, the repository's
pure algorithms ([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.md)).
`httpx` and Babel come from a package index. The SDK and docstruct are not
published on one: install both from this repository, or from their release
wheels, **docstruct first**, since pip cannot resolve it on its own. Inside the
repository, uv resolves it from its path.

```bash
pip install ./libs/docstruct ./libs/sdk
```

Publishing the SDK on an index would require publishing docstruct there first.

## Public API

Each module's `__all__` is the SDK's public API ([ADR-0018](../../docs/adr/0018-core-uses-sdk-public-api.md)); a name outside it is internal and may change in any release. This table summarizes it, and `tests/test_public_api.py` checks it against `__all__` and checks that the English and Portuguese tables match.

| Module | Symbols |
|---|---|
| `acessilia_sdk.toolbox.capabilities` | `TOOLBOX_CAPABILITIES`, `ToolboxCapability`, `PROVIDER_DEFAULTS`, `ROUTE_PROVIDER_DEFAULTS`, `provider_default` — the allowlist of Toolbox contracts and the default providers (pure data) |
| `acessilia_sdk.toolbox.transport` | `execute_capability` — the only path to `POST /v1/capabilities/{id}:execute`; `require_capability`, `raise_for_error`, `auth_headers`, `media_type_for` |
| `acessilia_sdk.toolbox.client` | `ToolboxCapabilityClient` — base for per-capability clients (connections, Bearer header, provider, failover, `health`, `close`); `FailoverHook` |
| `acessilia_sdk.toolbox.config` | `ToolboxClientConfig`, `make_client` — every client setting as an explicit value (endpoints, API key, timeouts, retries, providers by `provider_key`, export timeouts by `timeout_key`, failover hook), and the factory that builds a client from it |
| `acessilia_sdk.toolbox.clients` | `ToolboxAdjudicateClient`, `ToolboxArtifactClient`, `ToolboxAudioClient`, `ToolboxDatasetClient`, `ToolboxDocxClient`, `ToolboxDurableClient`, `ToolboxFusionCandidateClient`, `ToolboxLayoutClient`, `ToolboxMathClient`, `ToolboxMediaInspectClient`, `ToolboxOcrClient`, `ToolboxOperationClient`, `ToolboxOrientationClient`, `ToolboxPageOcrClient`, `ToolboxPdfClient`, `ToolboxPdfUaClient`, `ToolboxPdfValidateClient`, `ToolboxStructureClient`, `ToolboxTableClient`, `ToolboxTextNormalizeClient` — one client per capability family; no settings, no logging; `client_timeout_keys` lists the clients' own timeout settings for a caller building a ToolboxClientConfig |
| `acessilia_sdk.toolbox.text_normalization` | `TextTarget`, `TextObservation`, `NormalizationBatch`, `NormalizedBatch`, `NormalizationProvenance`, `normalization_batches`, `read_normalization`, `target_fingerprint`, `canonical_json`, `fingerprint`, `CAPABILITY`, `PROVIDER_VERSION`, `DOCSTRUCT_VERSION`, `SUPPORTED_RUNTIMES`, `MAX_TARGETS`, `MAX_PAYLOAD_BYTES` — immutable DTOs, bounded original request batches, protocol fingerprints and strict observation/provenance validation |
| `acessilia_sdk.toolbox.clients.adjudicate` | `page_judgement_probability` — the `pB` of a `document.adjudicate.page` answer, or `None` when it is missing or outside [0, 1] |
| `acessilia_sdk.toolbox.endpoints` | `ToolboxEndpoint`, `parse_endpoints`, `FAILOVER_ERRORS` — the Toolbox instances a client tries, in order |
| `acessilia_sdk.toolbox.clients.pdf` | `RenderedPage` (the PNG of `ToolboxPdfClient.render` -- absent when the render applied nothing --, the clip applied and the result document: `image@2` for `pdf.render@2`, the applied or no-op branch of `image@3` for `pdf.render@3`), `ClipOrigin`, `RENDER_MEDIA_TYPES` (the inputs `pdf.render` opens: PDF, PNG, JPEG), `RENDER_V2_VERSION`/`RENDER_V3_VERSION`, `check_renderable` (pre-validates a source file against `RENDER_MEDIA_TYPES`), `validate_shrink_to` (whether a number is a usable shrink_to bound: finite, greater than 0 and less than 1), `raster_suffix` (the upload suffix of PNG/JPEG bytes), `downscale_image` (bounds a PNG/JPEG through `pdf.render@3`'s shrink_to, reading no image header and importing no imaging library); `ToolboxPdfClient.render` calls `pdf.render@2` unless it is given shrink_to, raw_clip, clip_min_side or clip_policy, which are `pdf.render@3`'s; `ToolboxPdfClient.text_spans_by_page` reads the `text-spans@1` pages of any number of pages, in calls of at most `TEXT_SPANS_MAX_PAGES` |
| `acessilia_sdk.toolbox.artifacts` | `ArtifactRef`, `download_artifact`, `read_artifact` — content-addressed artifacts, their verified, atomic download to a file, and their verified, size-bounded read into memory; `parse_reference` reads an `artifact/reference@1` document; `artifact_endpoint_urls` and `one_artifact_endpoint` tell whether an artifact id can be shared among clients (one deployment only, ADR-0013) |
| `acessilia_sdk.toolbox.reference` | `ArtifactReference`, `SCHEMA_ID`, `REQUIRED` — the published `artifact/reference@1` (ADR-0015), **generated** from the Toolbox's schema by the core's `scripts/generate_sdk_bindings.py`; never edited by hand |
| `acessilia_sdk.toolbox.catalog` | `fetch_catalog`, `read_catalog`, `CatalogSnapshot`, `Requirement`, `missing_requirements`, `CatalogCache` — the published catalogue, checks against it (it only restricts) and the last-good cache |
| `acessilia_sdk.toolbox.vlm` | `vlm_gateway_base_url`, `vlm_provider_healthy`, `VLM_GATEWAY_PATH` — the Toolbox VLM gateway, an OpenAI-compatible chat route that is not a capability, and its provider health ([ADR-0012](../../docs/adr/0012-agents-reach-the-vlm-through-the-toolbox.md)) |
| `acessilia_sdk.toolbox.errors` | `ToolboxError` and its subclasses, including `ToolboxUnavailable` (every endpoint failed; `causes` lists each one) |
| `acessilia_sdk.operations.formula` | **Deprecated alias** ([see below](#deprecated-formula-chain)). `formula_chain` — crop a formula's box (`pdf.render@3`'s raw_clip with clip_min_side, never the whole page), recognize it (`math.recognize@2` by artifact reference, its candidates ranked by the Toolbox), convert and verbalize the chosen candidate; each step is a function of its own (`crop_formula_region`, `recognize_formula`, `convert_formula`, `verbalize_formula`, and `speak_formula` for both) that reports a `Step` (capability, provider, parameters) and raises the typed errors unchanged; `FormulaCrop`, `FormulaRecognition`, `FormulaText`, `FormulaSpeech`, `FormulaChain`, `raw_clip`, `FORMULA_CROP_DPI`, `FORMULA_CROP_MIN_SIDE` ([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.md)) |
| `acessilia_sdk.operations.page_judge` | **Deprecated alias** ([see below](#deprecated-page-judge)). `page_judgement` — render a whole page for the judge (`pdf.render`, 144 dpi, longest side 1600 px), then ask `document.adjudicate.page` which of two transcriptions it holds and read its answer; each step is a function of its own (`render_judge_page`, `judge_page`) that reports a step (capability, provider, parameters) and raises the typed errors unchanged; an answer without a valid probability is a judgement whose `p_b` is None, not a decision; `JudgePage`, `PageJudgement`, `PageJudgementChain`, `JUDGE_PAGE_DPI`, `JUDGE_PAGE_MAX_SIDE` ([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.md)) |
| `acessilia_sdk.toolbox.clients.fusion_candidate` | `ToolboxFusionCandidateClient` -- the client of `document.fusion.candidate@1`, used by the dual fusion |
| `acessilia_sdk.operations.fusion` | `extract_dual_payloads` — run two `document.structure.extract` clients in parallel (reusing an artifact id with upload fallback when missing) and return both payloads unfused (`DualExtraction`); `extract_dual_fused` is a deprecated alias that sends them to `document.fusion.candidate@1` through a fusion candidate client and returns `DualFusionResult` (`payload`, `fused`, `failures`, `artifact_fallbacks`, `steps`) or raises `DualFusionUnavailable` with both provider errors when neither succeeds. A cancellation from either provider never degrades or combines into `DualFusionUnavailable`: it always propagates unchanged, cancelling or awaiting the sibling call's task first ([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.md), #1003) |
| `acessilia_sdk.runtime` | `run_sync` — run a coroutine from sync code, inside or outside an event loop, preserving contextvars across the worker thread |
| `acessilia_sdk.i18n` | `parse_locales`, `normalize_locale` — locale list parsing and normalization shared across components; the core keeps catalogs and policies (#712) |
| `acessilia_sdk.i18n.context` | `request_locale`, `set_request_locale`, `reset_request_locale` — per-task locale override shared across components; the core composes it with its server locale (#712) |
| `acessilia_sdk.i18n.negotiation` | `expand_locale_candidates`, `shell_locale_candidates`, `negotiate_locale`, `negotiate_server_locale` — generic environment/candidate negotiation; the caller supplies available locales and default (#712) |
| `acessilia_sdk.i18n.translation` | `compile_catalog`, `catalog_for`, `gettext`, `ngettext` — compile a `.po` in memory, fall back to a default locale/English identity and perform gettext/plural lookup; the owner supplies catalog directory and locale policy (#712); `resolve_findings` formats structured `(msgid, kwargs)` findings through a caller-supplied locale lookup (#656) |
| `acessilia_sdk.cli` | `main` — the command line, `python -m acessilia_sdk` (see [Command line](#command-line)); `formula_document`, the JSON its formula command prints; `judge_document`, the JSON its judge command prints |

### Deprecated page judge

`acessilia_sdk.operations.page_judge` is a deprecated alias over two published
capabilities (#1136, decision D-F3-5 Option A). `render_judge_page`,
`judge_page` and `page_judgement` behave as before and emit a
`DeprecationWarning` when awaited. No composite capability replaces them.

| Deprecated | Call instead |
|---|---|
| `render_judge_page` | `ToolboxPdfClient.render` (`pdf.render@2`), with `dpi=144` and `max_side=1600` |
| `judge_page` | `ToolboxAdjudicateClient.judge_page` (`document.adjudicate.page`) with the image in a file, reading `pB` with `page_judgement_probability` |
| `page_judgement` | both calls above, in that order |

- **Known consumers:** `python -m acessilia_sdk judge`, which runs the same
  composition and prints its own deprecation notice, and this repository's
  tests of the alias. The core calls the two clients itself. Consumers outside the repository are not
  known.
- **Exit criterion:** the alias is removed when no first-party caller remains
  and at least one SDK minor release has shipped carrying the deprecation, or at
  the next SDK major, whichever comes first. The removal is announced in the
  [changelog](CHANGELOG.md).

### Deprecated formula chain

`acessilia_sdk.operations.formula` is a deprecated alias over four published
capabilities (#1136, decision D-F3-5 Option A). The six functions behave as
before and emit a `DeprecationWarning` when awaited. No composite capability
replaces them.

| Deprecated | Call instead |
|---|---|
| `crop_formula_region` | `ToolboxPdfClient.render` (`pdf.render@3`), with the box as `raw_clip`, `clip_min_side` and `clip_policy="best_effort"` |
| `recognize_formula` | `ToolboxMathClient.recognize_v2_result` (`math.recognize@2`) |
| `convert_formula` | `ToolboxMathClient.convert` (`math.convert`), read with `conversion_text` |
| `verbalize_formula` | `ToolboxMathClient.verbalize` (`math.verbalize`), read with `verbalization_text` |
| `speak_formula` | `convert_formula` then `verbalize_formula` |
| `formula_chain` | the four calls above, in that order |

- **Known consumers:** `python -m acessilia_sdk formula`, which runs the same
  composition and prints its own deprecation notice, and this repository's
  tests of the alias. The benchmark harness (`scripts/bench/formula_chain.py`) and the core call the
  clients and readers themselves, each with its own result types. Consumers
  outside the repository are not known.
- **Exit criterion:** the alias is removed when no first-party caller remains
  and at least one SDK minor release has shipped carrying the deprecation, or at
  the next SDK major, whichever comes first. `FormulaCrop` and `Step`
  are removed with it. The removal is announced in the [changelog](CHANGELOG.md).

### Deprecated commands

The `formula` and `judge` commands of `python -m acessilia_sdk` are deprecated
(#639, #804). Each keeps its JSON output and exit codes and prints one line on
standard error naming the capabilities to call instead, also when its arguments
are invalid.

| Deprecated | Capabilities | Clients to call |
|---|---|---|
| `formula` | `pdf.render@3`, `math.recognize@2`, `math.convert`, `math.verbalize` | the four calls under [Deprecated formula chain](#deprecated-formula-chain) |
| `judge` | `pdf.render@2`, `document.adjudicate.page` | the two calls under [Deprecated page judge](#deprecated-page-judge) |

Migrate to the Python clients. The `run` command is not a replacement: it takes
a capability id without a version and calls the version in the SDK's registry,
which is `pdf.render@2` and `math.recognize@1`, while `formula` needs
`pdf.render@3` and `math.recognize@2`.

They leave in two steps, which need not happen in the same version:

1. **The local composition.** Both commands still compose the calls inside the
   SDK. No operational composition of `acessilia_sdk.operations`, these two or
   `fusion`, may be left in the distributed SDK when gate G04 of the Core 0.3.0
   release is accepted ([AEP-0001](../../docs/aep/AEP-0001-client-sdk.md)). It
   leaves after at least one SDK minor release has shipped carrying the
   deprecation, and before that Core release. G04 is open until then.
2. **The commands.** Their names are removed in the next major version of the
   SDK. Between the two steps the commands call no Toolbox: they say what to
   call instead and exit with a non-zero status, so that no script takes the
   notice for a result.

The command line prints in English: it has no option for another language, and a
program that calls `acessilia_sdk.cli.main` sets one with
`acessilia_sdk.i18n.context`. The help of the arguments is in English only.

## Configuring a client

A caller builds a `ToolboxClientConfig` from its own configuration source and
passes it to `make_client`. The SDK reads no settings or environment, so a
script needs nothing from the core:

```python
from pathlib import Path

from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import ToolboxClientConfig, make_client
from acessilia_sdk.toolbox.clients import ToolboxMediaInspectClient

config = ToolboxClientConfig(
    endpoints="https://toolbox.example.org",   # or a list of independent deployments
    api_key="...",
    timeout_seconds=600,
    providers={"toolbox_media_inspect_provider": "pure-media-inspect"},
)

async def main():
    client = make_client(ToolboxMediaInspectClient, config)
    try:
        return await client.inspect(Path("input.pdf"))
    finally:
        await client.close()

print(run_sync(main()))
```

`providers` maps a client's `provider_key` to a provider id, and a missing key
keeps the default in `PROVIDER_DEFAULTS`. `timeouts` maps an export client's
`timeout_key` to its own timeout; without one, the shared `timeout_seconds`
applies. Keyword arguments to `make_client` override the configuration;
`None` is ignored, and `base_url` replaces the configured endpoints. The core
builds the same object from its `settings` (`libs/core/src/acessilia_core/toolbox/toolbox_client.py`).

## Availability and failover

The primary way to stay available is **one** `base_url` pointing at a load
balancer in front of stateless Toolbox replicas that share the artifact store
(MinIO) and cache (Valkey): artifact ids stay valid whichever replica answers.
Operations never fall back to running locally. A `base_url` must be an absolute
`http(s)` URL that `httpx` can parse, with a port between 0 and 65535 when one
is given; anything else raises `ValueError` when the endpoint or the client is
built, instead of looking like an outage later.

On top of that, the client offers:

- **`retries`**: re-sends a request to the same endpoint after
  `ToolboxTimeout` or `ToolboxProviderUnavailable` (network error, 502, 503, 504),
  waiting `retry_backoff_seconds * 2**attempt` with jitter. Off by default.
- **Idempotent capabilities only** (ADR-0006, #406): retries and failover to
  another endpoint apply only to capabilities the registry marks
  `idempotent`. After `ToolboxTimeout` or `ToolboxProviderUnavailable`, a call
  to any other capability (`dataset.sample`) is not re-sent, here or
  elsewhere, and that attempt's error is raised as it is: the client cannot
  tell whether the operation already ran. The policy is decided per call, so
  one client instance serves both kinds.
- **`endpoints=`** (secondary mechanism): for *independent* Toolbox
  deployments, tried in order. It takes `ToolboxEndpoint` objects, URLs or a
  comma-separated string. A secondary endpoint is used only when its catalogue
  publishes the capability at the expected contract version for the client's
  provider; `catalog_refresh_seconds` and `catalog_stale_seconds` tune those
  catalogues and do nothing with a single endpoint. Other errors (4xx,
  contract violation) are the same on every instance and are raised at once.
- **Errors**: when only one endpoint was tried, its own error is raised. Once
  two or more failed, `ToolboxUnavailable` carries every cause (a skipped
  secondary appears as `ToolboxIncompatibleEndpoint`).
- **`resend_file_on_missing_artifact`**: off by default, so an `artifact_id`
  an instance does not know is reported, not silently re-uploaded. It only
  applies to calls that pass **both** the `artifact_id` and the file
  (`file_path` or `upload`).
- **`health()`** fails over and calls the hook too, but never retries.

`on_failover(endpoint, error)` lets the caller log each failover; it is not
called when there is a single endpoint. `self._client` and `self.base_url`
address the primary endpoint only: capabilities that return an artifact must
use `_execute_on`, which also returns the HTTP client of the endpoint that
served the call, and fetch the artifact through it: `download_artifact`
writes it to a file, `read_artifact` reads a small one into memory (as
`ToolboxPdfClient.render` does with the page PNG). Both stream the body and
check it against the SHA-256 (and an optional magic prefix). The download is
synced to disk and renamed atomically, and local file system errors propagate
as `OSError`; the read refuses a body above `max_bytes`
(`READ_ARTIFACT_MAX_BYTES`, 64 MiB, by default).

### Artifact references

`ArtifactReference` is the published `artifact/reference@1` (ADR-0015): the
canonical `artifact_id`, its `digest`, `media_type`, `size` and `store`.
`parse_reference` reads one: the generated model checks the schema, ignoring
unknown fields so a later version that only adds fields is still read, and
`parse_reference` adds the rule the schema cannot state, `digest ==
artifact_id`. A document that is not a `reference@1` raises
`ToolboxContractViolation`; missing fields are never invented.
`ArtifactRef.parse` stays the helper for callers that only hold an id, with or
without the `sha256:` prefix.

| SDK | Toolbox | Behaviour |
|---|---|---|
| this version | answers `POST /v1/artifacts` with `reference@1` (acessilia-toolbox#151) | `upload()` returns the id; `upload_reference()` returns the `ArtifactReference` |
| this version | earlier, answers with its stored record | `upload()` returns the id; `upload_reference()` raises `ToolboxContractViolation` saying the Toolbox predates `reference@1` |
| earlier | either | `upload()` reads the id only, so it keeps working |

Ids already stored, by the core or in documents, are plain ids: they keep
going through `ArtifactRef.parse` and the verified download.

## Command line

`python -m acessilia_sdk` reaches the Toolbox with the SDK alone: no core, no
settings, no environment. Every value is an argument (ADR-0002); the API key
is read from a file, or from standard input with `-`, so it never shows in the
process list.

```bash
TB="--endpoint https://toolbox.example --api-key-file key.txt"

# The catalogue of the first endpoint, as JSON (revision, capabilities, providers)
python -m acessilia_sdk $TB catalog

# Call a capability of the registry; prints the response envelope
python -m acessilia_sdk $TB run media.inspect --file doc.pdf
python -m acessilia_sdk $TB run pdf.render --file doc.pdf --parameters '{"page_number": 2, "max_side": 1024}'
python -m acessilia_sdk $TB run math.verbalize --file formula.txt --language pt-BR

# Store a file once, then call capabilities on it by id
ID=$(python -m acessilia_sdk $TB upload doc.pdf)
python -m acessilia_sdk $TB run document.structure.extract --artifact "$ID" --provider mineru

# A stored artifact (an export's, for example), checked against its digest
python -m acessilia_sdk $TB download sha256:<64 hex> out.pdf

# The dataset routes
python -m acessilia_sdk $TB dataset list
python -m acessilia_sdk $TB dataset items dr-docbench dev --all --limit 50
python -m acessilia_sdk $TB dataset artifact dr-docbench dev <item> images/page_1.jpg page_1.jpg

# The formula chain on one box of page 3: crop, recognize, convert, verbalize
python -m acessilia_sdk $TB formula --file doc.pdf --page 3 --box 72,410,310,438 --crop-output crop.png

# The page judge on page 2: render the page and compare two transcriptions
python -m acessilia_sdk $TB judge --file doc.pdf --page 2 --candidate-a-file a.md --candidate-b-file b.md --page-output page2.png
```

**`formula` and `judge` are deprecated**: see
[Deprecated commands](#deprecated-commands).

**`formula` runs the composition of `acessilia_sdk.operations.formula`**
(`formula_chain`, deprecated as a function)
([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.md)) and
prints every step as JSON: the crop (page, clip applied, size, or why there is
none), the ranked candidates, the chosen LaTeX (`--candidate`, 1-based), its
MathML and spoken text, and each step's capability, provider and parameters.
`--box` is `LEFT,TOP,RIGHT,BOTTOM` in page units, with `--origin` or an origin
inferred from the edges. A box that cannot be used is no crop and no request,
never the whole page. `--recognize-provider` and `--transform-provider`
override the registry's providers.

**`judge` runs the composition of `acessilia_sdk.operations.page_judge.page_judgement`**
([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.md)) and
prints the rendered page summary (page number and PNG size), `p_b`
(probability that candidate B is more faithful, or `null` when absent or
outside `[0, 1]`), `p_b_ab`, `p_a_ba`, `model`, the raw `document` object and
each step's capability, provider and parameters. Each candidate comes from inline text (`--candidate-a`,
`--candidate-b`) or a UTF-8 file (`--candidate-a-file`, `--candidate-b-file`).
`--provider` and `--render-provider` override the registry's providers,
`--prompt` picks the prompt variant, `--dpi` and `--max-side` bound the render,
and `--page-output` saves the rendered PNG. The command reports `p_b` without
applying a decision threshold.

**`run` dispatches by transport.** It calls the registry's `execute`
capabilities through `POST /v1/capabilities/{id}:execute`, with the
registry's provider and contract version unless `--provider` says otherwise.
`rest` capabilities have routes and arguments of their own, so each has a
command, and `run` points to it: `artifact.store` and `artifact.retrieve` are
`upload` and `download`; `dataset.list`, `.describe`, `.list_splits`,
`.list_items`, `.get_item`, `.get_artifact`, `.sample` and `.sync` are
`dataset list`, `describe`, `splits`, `items` (`--limit`, `--offset`, or
`--all` to page through the split), `item`, `artifact` (written atomically to a
file), `sample` (`--n`; one attempt, since it is not idempotent) and `sync`
(`--split`). A capability outside the registry is refused: the SDK calls only
the contracts it was written against. `--file` sends the file with
the media type of its extension; `--artifact` sends an id the Toolbox already
stores.

**Endpoints and timeouts.** Repeat `--endpoint` for independent deployments:
`catalog` reads the first; the other commands try them in order, like the
clients, and report each endpoint they leave on standard error as a
`warning:` line, even when a later one succeeds (ADR-0006). `--timeout` sets
the per-request timeout; without it, `catalog` uses 10 s and the other
commands the clients' default, since a capability can run for minutes.

**Exit status:** 0 on success; 1 when the Toolbox or the file system fails,
with the typed error (such as `ToolboxTimeout`) on standard error; 2 for
invalid arguments, checked before any request (an endpoint URL the HTTP client
cannot use, an unknown or `rest` capability for `run`, a malformed id, a
missing input file, `--parameters` that is not a JSON object).

## Generated result bindings

`ArtifactReference` is currently the only generated result model. The
[consumed-schema inventory](../../docs/sdk-result-bindings.md) maps all
selected capability outputs to their SDK/core readers, distinguishes
operational bindings from docstruct's canonical types and binary descriptors,
and records the staged scope of #213, missing Toolbox contracts and the
immutable-snapshot refresh workflow. Review that scope before adding schemas
to `MODELS` and `SDK_MODEL_SCHEMAS`; a published schema alone does not select
a capability or change a client's return type.

## Adding a capability

1. Select it in `_CAPABILITIES` with `_selected(id, version, label,
   transport=..., provider_key=...)`: these are the SDK's own choices. Then run
   `python scripts/generate_sdk_bindings.py` in the core, which writes the
   capability's output schema and `idempotent` from the Toolbox's published
   contract (`tests/fixtures/toolbox-contract.json`, refreshed at a reviewed
   40-character commit SHA with
   `scripts/capture_toolbox_contract.py --ref <immutable-toolbox-sha>`) into the generated block
   of `capabilities.py`. That block is never edited by hand (ADR-0004, #213);
   a test fails while it is stale or when the contract does not publish the
   selected version. A new provider key also needs an entry in
   `PROVIDER_DEFAULTS`.
2. Add a client in `acessilia_sdk/toolbox/clients/`: subclass
   `ToolboxCapabilityClient`, set `provider_key` and call
   `self._execute(capability_id, ...)` (or `_execute_on` when the result is an
   artifact). A capability reached through a dedicated REST route
   (`transport="rest"`) uses `self._request_on(method, path, capability_id=...)`
   instead and leaves `provider_key` unset. Both paths share the failover and
   retry rules. Export the client from `acessilia_sdk.toolbox.clients` and test
   it in `tests/clients/` with an explicit `base_url`.
3. In the core, build it with `acessilia_core.toolbox.toolbox_client.make_toolbox_client`,
   which passes the run's `ToolboxConfig`.

## Tests

```bash
cd libs/sdk && python -m pytest
```

Artifact downloads by ID also try the next compatible endpoint after a 404,
including a typed 404 for `capability_not_found`/`provider_not_found` on the
artifact route. This exception is limited to `ToolboxArtifactClient.download`:
other 4xx errors and capability calls keep their existing behavior, and
capability execution does not fail over on the typed configuration 404s. When
every endpoint returns artifact-not-found, the SDK raises
`ToolboxArtifactNotFound`; mixed answers keep each typed cause. Integrity
failures are not retried.

## Text normalization

Use `normalization_batches([TextTarget(id="p1", text="ﬁrst  text")])` and
await `client.normalize(batch)` for each returned batch, using a
`ToolboxTextNormalizeClient` configured with `make_client`. Its provider key is
`toolbox_text_normalize_provider` (default `docstruct-text`). Retain the original
batches across retries; apply results only after checking the current caller
context. A target exceeding the 1 MiB request boundary is rejected, never split.
See the [consumer report](../../docs/architecture/norm-fix-consumer.md) for recovery
and compatibility limits.

## Unicode repair

`ToolboxUnicodeRepairClient.repair(request, *, use_remote_cache=True)` runs
`document.text.repair_unicode@1` (provider key `toolbox_unicode_repair_provider`,
default `docstruct-text`, not shared with `toolbox_text_normalize_provider`).
Request and response stay raw dicts, like `document.fusion.candidate`: both
schemas are too structurally complex (nested elements/overlays/results) for
the generated typed-model generator (`MODELS`/`SDK_MODEL_SCHEMAS` cover flat
scalar schemas only). The core builds the request from `ManifestElement` and
applies the response in `acessilia_core.manifest.toolbox_unicode_repair` and
`acessilia_core.pipeline.handlers.unicode_repair` (#1118).