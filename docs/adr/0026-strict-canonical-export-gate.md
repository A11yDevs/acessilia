# 0026. Validate the canonical schema at the Core export gate

Brazilian Portuguese: [português brasileiro](0026-strict-canonical-export-gate.pt-br.md).

- **Status:** Accepted
- **Date:** 2026-11-18
- **Components:** Core, docstruct
- **Issues:** [#371, E1.2b](https://github.com/A11yDevs/acessilia/issues/371), [#161, D1](https://github.com/A11yDevs/acessilia/issues/161)

## Context

ADR [0023](0023-packaged-canonical-schema.md) packaged the schema and its injected
validation API without changing exports. The [approved review](https://github.com/A11yDevs/acessilia/issues/371#issuecomment-6731172790)
requires a separate compatibility decision before mandatory activation: the
existing audit accepts custom block types and other schema-invalid values.
The neutral stages ended with PR #576; this is a validation behavior change.

The compatibility corpus records 17 cases at `9845d84d`, before this gate:
15 export successfully and two fail the audit, across TXT, HTML, DOCX and
PDF/UA (remote renderers mocked). Of those 15, twelve normalized documents
violate the schema: custom types at the root/in children/in filtered content,
missing block or section IDs, invalid verbosity/audience/document-ID types,
empty document title, short language and invalid child level. Three remain
accepted: a valid nested document, metadata extensions and numeric table cells
that the existing sanitizer already converts to text.

## Decision

- Core 0.2.0 makes schema validation mandatory in `export_accessible_document`,
  shared by public TXT/HTML/DOCX/PDF/UA exports. It uses docstruct's
  `validate_against_schema(document, validator)` with `jsonschema.validate`
  injected by Core, using the packaged, unchanged schema. No dev dependency is
  promoted into docstruct's runtime.
- Order is **existing normalization → existing structural/accessibility audit
  → strict schema validation → profile selection/check → AST/renderer**.
  Existing audit blockers keep precedence. Validate the entire normalized
  document, including sections/children and blocks that a format would filter;
  an export profile cannot hide a malformed canonical block.
- This gate adds no normalization, schema constraint, new flag, fallback or
  bypass. Raw text/Markdown still goes through the builder; dictionaries still
  go through the existing sanitizer. Malformed input can still fail in those
  earlier steps. Existing numeric-table normalization and metadata extensions
  stay accepted. "Strict" means enforcing the schema's actual constraints:
  additional fields and schema-version strings are not restricted further.
- A new schema failure raises localized `ValueError`, naming the JSON Pointer
  and schema keyword. Do not include document values or jsonschema's verbose
  exception in the diagnostic/traceback. A direct call to the Core exporter
  rejects before it builds an AST, creates a destination directory, serializes
  locally or calls a remote renderer. Existing destination files remain untouched.
  The service worker creates the job output directory before calling the exporter;
  a required TXT rejection then records the error, removes that directory and
  registers no download token. The service's directory lifecycle is unchanged.
- This intentionally narrows accepted public inputs, so the pre-1.0 Core moves
  from **0.1.1 to 0.2.0**. Callers must supply canonical mappings matching the
  packaged schema; use the builder for document/section IDs and shape, repair
  invalid fields, and represent extension semantics with a supported block
  type plus metadata. No content is silently discarded to obtain compliance.
- Pure docstruct serializers retain their public fallback behavior and E1.0
  goldens. Internal benchmark Markdown bypasses the Core gate as before
  (retired in Core 0.3.74). Audio
  and ZIP consume the worker's already validated outputs. The schema, SDK
  contracts, profile policy and export suffixes remain unchanged. This ADR
  implements the separate activation anticipated by ADR 0023; its packaging
  and purity decisions remain in force.

## Consequences

Previously accepted invalid canonical mappings now fail exports, including
persisted/cached mappings used by resumed jobs. Existing artifact downloads
are not revalidated. This PR's
review approves that compatibility change; it is not a neutral refactor or a
release publication. The changelog and bilingual compatibility corpus explain
migration. Schema conformance complements the audit: duplicate IDs and empty
sections still fail even when the JSON Schema itself would permit them.

Tests cover the 68 old/new format outcomes, nested and filtered content,
normalization, exact retained TXT output, input immutability, output preservation,
no renderer side effects, localized bounded diagnostics and worker failure.
Existing package isolation, builder/schema and pure-export parity gates remain.
The optional six-document dataset is absent in this checkout; it supplies no
claimed evidence and creates no skipped test.

## Amendment (2026-12-25): content that looks misread does not block

Issues [#1282](https://github.com/A11yDevs/acessilia/issues/1282) and
[#1283](https://github.com/A11yDevs/acessilia/issues/1283). A table with rows of
different widths and a code block without indentation were audit blockers, so one
of them failed the whole job at the TXT, after the plan had accepted it.

- From Docstruct 0.6.5 both are audit **warnings**. The table keeps the grid that
  was read: the Core does not repair it. A table without a body, or with a cell
  that is not text, still blocks. The order of the gate does not change.
- Such content is delivered only because no text of it is lost. A test checks every
  cell in the TXT, the HTML and the AST of DOCX and PDF/UA. The TXT did lose a
  header when no row below it has a cell under every column of it, also in tables the
  audit had always accepted. Each row of such a header is now a line before the rows.
- From Docstruct 0.6.7 the first warning also covers a header that names only some of the
  columns the body fills ([#1307](https://github.com/A11yDevs/acessilia/issues/1307)):
  there the reading padded uneven rows into one grid, so every row has the same width.
  From 0.6.8 the header is the one the exports use, which is the first row when the
  reading marks none. A header cell that spans down into a shorter body row is reported
  too: the sections are placed apart, so that row loses its columns.
- What decides is whether the content can be delivered without losing text:

  | What the audit finds | Result |
  | --- | --- |
  | Every text kept, but its position is uncertain (rows of different widths) | delivered; the warning says that a cell may be under the wrong column |
  | Every text kept, but its layout may be lost (code without indentation) | delivered; the warning says that the indentation may be missing |
  | A part that cannot be read or represented (no body, a row without cells, a cell that is not text) | blocked |

  Another finding becomes a warning only with the same evidence that no format loses
  text. The audit sees what was read: it cannot tell that the reading itself missed text.
- The canonical document names the pages to check in `technical_warnings`. The result
  e-mail and the job's status (`avisos`, shown by the web page and the Telegram bot)
  say the same, from the same function (`reading_warnings`). The exported files do not
  carry these warnings yet
  ([#1294](https://github.com/A11yDevs/acessilia/issues/1294)).
- The Toolbox applies the same audit. The Core that accepts Docstruct 0.6.5 (0.3.78)
  must be running before the Toolbox moves to it. Until the Toolbox moves, it still
  refuses these documents.
