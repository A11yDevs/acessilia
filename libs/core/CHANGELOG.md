# Core changelog

Brazilian Portuguese: [português brasileiro](CHANGELOG.pt-br.md).

## Unreleased

### The bot delivers a failure text with `<` or `&` (#1298)

- The bot sends its replies as HTML, and Telegram refuses the whole message for one stray
  `<`. The error of a failed job was sent as it came, so the user could lose the reason of
  the failure. It is escaped now and cut to fit in one message, and so are the other texts
  that come from the API or the user: file name, stage, e-mail and the errors of the commands.
- The live status message was sent as Markdown, where a file name with an odd number of `_`
  or `*` is refused: the message lost the name and stopped following the job. It is HTML now.

### A deck without a title takes the name of the uploaded file (#333)

- When its first slide has no title, a deck took as its title the random name the service
  gives to an upload, such as "3c89a45f0ff7…", in every export. It takes the uploaded name
  now, as the other documents already did.
- The same content sent again under another name is processed again, instead of taking the
  title of the first upload from the cache. The documents cached before are not reused.

### A table read only up to its header is asked for again (#370)

- For a table that is only a picture, a reading with nothing but the header is recognized and
  asked for again. On slide 4 of case 006 the units kept the text of the recognizer, "m m"
  for m² and m³, when the next reading had them right.
- Such a table gets up to three readings in one pass, not two. The others are asked for only
  when the one before lost rows or cells.

### A looped description or an invented formula is not delivered for a picture (#370)

- A description recovered from a cut-off answer is cut where its last sentences start to
  repeat, when they are said five or more times in a row up to the end. On slide 37 of case
  006 the same sentence was delivered 80 times: it has 14 words, and the Toolbox collapses
  runs of up to 12.
- A picture that the model calls a formula is a description when its LaTeX has no
  mathematics: blank, prose or drawing code. On slide 7, a bar chart, the blank one failed
  the job and the others turned the chart into a formula.
- A slide shown as one picture is never only a formula. Without a description of at least 40
  characters it is asked again, and if that fails too it is reported as not described. In one
  run, slide 7 was delivered as an invented formula, without its 20 values or a warning. A
  slide that shows nothing but a formula is held to the same rule.
- A rate limit that ends the run with an error is waited out and asked again, up to twice.
  "Provider returned error", all that OpenRouter's message says, counts as one.
- Descriptions of pictures are asked again once, because the version of the region cache
  changed.

### A formula that lost its words is not delivered as math (#1274)

- A reading of a formula is refused when a word of three letters or more of the text layer
  is missing from it, even when the agreement of symbols is above the threshold. On slide 36
  of case 006, "massa molar" was read as `\max\max\max` with an agreement of 0.82, and the
  screen reader announced "max de max de max". The vision model is asked instead, and if its
  reading fails too, the formula keeps the text of the document.
- Accents, upper case and the language of a function's name (`sen`, `sin`) do not count as a
  difference. On 78 readings of the staging recognizer the rule refused seven, all of them
  wrong, and no correct one.
- A word is found by its letters, without the spaces of the reading. In a formula with
  exponents or indices they may be in any order. Words of one or two letters, a text layer
  with spaced letters and a scanned page are not checked, and only the Portuguese and the
  English names of functions are taken as the same.
- A bare `%` in what the vision model writes is escaped, and words side by side are marked as
  text. LaTeX took the first as a comment, so the formula of slide 36 came out empty, and the
  words were spoken as one.
- `formula_recognition.lost_words` records the words, beside `rejected`, and so does the log.
- The refused formulas take a call to the vision model that they did not take before. That
  call now has the budget of the formula check (`FORMULA_CHECK_MAX_TOKENS`, 1000) instead of
  the general one (4096): on slide 36 the model repeated the formula until it was stopped.

### The comparison of the two extractions keeps the answer it received

- `document.fusion.compare@1` closed its HTTP client on a second event loop. With a
  connection the Toolbox keeps alive, the close raised `Event loop is closed` and the
  answer already received was thrown away, so the reading order, the choice of tables, the
  rescue of omitted text and the filter before the judge were refused. A refused choice of
  tables could fail the whole document.
- The client is now closed on the event loop that opened it, and a test makes the call over
  a real kept-alive connection.

### A runaway answer of the vision model holds it for less time (#370)

- A slide shown as one picture gets the output budget of a picture
  (`VISION_REGION_MAX_TOKENS`, 2000) instead of the general one (4096). On page 23 of case
  006, a periodic table, the model repeated itself: one answer reached the 10-minute limit
  and another took 8 minutes before it was asked again. The descriptions that were accepted
  had at most 1,600 characters.
- `mentioned_elements` holds at most 40 entries of 80 characters, and `warnings` 10 of 300.
  The bounds go in the schema, so a server that decodes by it stops there. A provider that
  ignores them gets its lists shortened, and the answer is kept.
- The descriptions of slides shown as one picture are asked again once, because the region
  cache is keyed by the budget.

### Pictures of a document are sent to the vision model at up to 1280 pixels (#370)

- The longest side of a picture crop is 1280 pixels instead of 2000 when the source is a
  document. On the staging CPU server, one call took 83 s instead of 132 s for a slide with
  a chart, whose 20 values were read the same.
- A source that is itself an image, such as a photo sent through the interface, keeps 2000:
  in one photo, the description made at 1280 left out a crane.
- The crops of tables and formulas are unchanged. Descriptions of pictures whose crop
  gets smaller are asked again once, because the region cache is keyed by the image.

### Tables that are only an image are read again by the vision model (#1364)

- Text recognition does not keep superscripts: on slide 6 of case 006, 10⁸ m was delivered as
  "108m" and 10¹⁷ m as "1011 m", with no notice. A structured table with no text under it in
  the PDF, or in a source that is itself an image, is now read again from its image, once,
  at up to 1280 pixels.
  The new reading replaces the recognized text when it shares enough words with it and has
  at least as many rows with text. One that lost rows is asked for once more, which may
  take some four minutes. Only the number of rows is compared, not what each one says.
  A row that comes back without its empty cell gets it back from the recognized table, so
  that its values stay under their columns; when that is not possible, the reading is
  refused.
- At most 10 tables of a document are read again for this reason. A table over that limit, or
  whose new reading failed or was refused, keeps the recognized text, and the reader is told
  which pages to check (`canonical_metadata.pddl_unread_image_tables`).
- When the Toolbox fails to read the text layer, no table is read again and the result is not
  cached, so the next request tries again. `document.text.spans` is reported as an optional
  capability of `table-enrichment`.
- It follows `TABLE_VISUAL_REVIEW`, like the review of misread tables. Each table takes from
  one and a half to four minutes on the staging CPU server.

### The check of the formula regions is tried again, and the reader is told what was not checked (#1341)

- `_classify_formula_regions` has the second pass pictures and tables already had: after
  `VISION_RETRY_PASS_DELAY_SECONDS`, the regions whose call failed, or that the open breaker
  skipped, are asked once more. A model still down costs one extra call. An answer cut off
  (`answer_truncated`) is not asked again.
- The regions still unchecked are in `canonical_metadata.pddl_unchecked_formulas` (count and
  pages), and `reading_warnings` tells the reader, so they reach the job's `avisos`, the
  result e-mail and Telegram.

### One text for what a delivered job lacks, on every channel (#1331, #1276)

- `i18n/delivery_messages.py` has a fixed sentence for a missing DOCX, PDF/UA or MP3 and for
  a PDF/UA delivered without the audit. The job's `erros`, the web page, the e-mail and
  Telegram say the same. The cause, which named internal addresses, stays in the log.
- `EMAIL_AUDIT_UNAVAILABLE` is gone: the e-mail's audit line is the same sentence, without
  the name of the exception.
- Telegram lists every missing format and the missing audit, in the reader's language
  whatever the server's is. A missing DOCX, MP3 or audit was not mentioned before.
- `export_docx`, `export_pdf_ua`, `export_accessible_document` and `export_canonical` accept
  `on_warning`, which receives what the reader must know about the file. The PDF/UA reports
  how many formulas it shows as LaTeX source, and whether the renderer refused them or the
  search for the refused ones ended early. The job adds it to `avisos`.
- A resumed job no longer restores `erros`: it delivers every file again, so a notice of the
  interrupted delivery could be false.

### A job that stops and cannot go on says so in the reader's language

- After a restart, a job that cannot prove what the Toolbox already ran is suspended. Its
  error was an English sentence about reconciliation; it now says that the processing was
  interrupted and that the file must be sent again. When a job is suspended does not change.
- The answer to an empty upload is translated too, and a test fails if a phrase is written
  straight in `t("...")` without being in the catalog.

### No wait before asking again for an invalid answer (#370)

- The second pass over pictures and formula regions waits `VISION_RETRY_PASS_DELAY_SECONDS`
  (60) only when a call may have failed because the model was down. When the model answered
  every one of them and the answers were invalid or cut off, it asks again at once. An open
  breaker, a refused call and any table still wait.

### The check of a formula region has its own output budget

- `ModelConfig.formula_check_max_tokens` (service: `FORMULA_CHECK_MAX_TOKENS`, 1000) caps
  each try at checking whether a region holds mathematics. It used the general budget
  (4096): in a staging run of `006`, one formula made the model repeat itself until that
  limit, twice, and held the job for 16.7 minutes.
- An answer cut off before its end is recorded as `answer_truncated` instead of
  `model_failed`, is never used as a formula, and still marks the run as degraded. The
  formula goes on to `math.recognize`, as before.
- A salvaged description keeps the `classification_uncertain` its answer had: the region
  goes to human review instead of becoming a confirmed drawing. When the cut came before
  that field, the formula check does not salvage the description: the region stays a formula.
- A caller that builds `ModelConfig` must give the new field. It takes part in the
  processing identity, so results and enrichment checkpoints stored before are redone.
  Capabilities, schemas and the Toolbox are unchanged.

### Work left open is named in the reader's words

- The job's `avisos`, the result e-mail and the error of a failed job named what a run left
  open by its identifier in the planning domain, as in `adjudicate-page (page 1)`. They now
  say "differences between two readings of the page (page 1)", in the server's locale.
- `i18n/obligation_messages.py` has the name of every kind that can be left open. The
  identifiers stay in `canonical_metadata.pddl_unsatisfied_obligations`.
- `canonical_metadata.pddl_unsatisfied_summary` keeps its place and meaning; only its text
  changes. A caller that looked for a kind in it must read `pddl_unsatisfied_obligations`.

### Rescue-omitted rejects unreadable replaced-primary evidence (#1231)

- `rescue-omitted` now distinguishes a readable page with no omitted content
  from unreadable rows in `replaced_primary`. Non-dictionary rows and
  dictionaries rejected as `ManifestElement` are reported as unreadable
  evidence instead of being silently treated as no content to restore.
- All routed pages are checked before calling the Toolbox. If any page has an
  invalid row, the method makes no Toolbox call and changes no page, preserving
  the rescue's atomicity.
- Diagnostics retain each invalid row's index in the original page sequence
  and include its ID only when it is a bounded, safe string. The failure
  message is localized in English and Brazilian Portuguese.
- The existing filtered `replaced_primary` view remains compatible with other
  consumers: it continues to remove non-dictionary rows and sort dictionaries
  by reading order. Rescue alone uses the raw rows to diagnose invalid
  dictionaries and their original indices.
- An unreadable-evidence failure leaves the critical obligation unsatisfied,
  allowing the existing execution flow to replan to `human-review`; escalation
  does not count as content recovery or satisfy the obligation.
- Public contracts and schemas are unchanged.

### Text only the OCR read in a photo is given as unconfirmed

- Text the OCR read in a photo, and the description does not mention, was added as "Text
  visible in the image". In a staging run, a photo with no letters got "Aaun". The sentence now
  says that automatic recognition read it and that it is not confirmed. What is added does
  not change, so a real sign is not lost.

### Rescue-omitted restores selected hierarchy links (#1230)

- Rescued elements now rebuild parent links in a second pass, limited to
  donors selected in the same rescue batch and page. Ambiguous donor IDs are
  detected per page across all donors, including donors not selected for
  rescue. Rescued elements are preserved, but relationships that depend on an
  ambiguous donor or parent ID are not rebuilt.
- Original `parent_ref` evidence is checked against primary source identities
  from replaced pages and primary content retained on pages the router did not
  replace. If the reference identifies a different page-local identity, the
  local hierarchy link is not reconstructed. Conflicting references are also
  refused when they are shared by multiple identities.
- Self references and edges that would create a cycle are rejected. A parent
  that was not selected in the batch remains unresolved, so its `parent_id`
  and `parent_ref` stay null. Reconnecting parents rescued by an earlier or
  separate batch remains outside this change (#1229).
- The rescued child's `parent_ref` follows the donor value. When the rescued
  parent has a different `source_ref`, the reference is aligned and the prior
  value is retained as `metadata["original_parent_ref"]`.
- The `document.fusion.compare@1` contract is unchanged.

### The table prompt says what is a header and what is data (#1330)

- `regiao_tabela.md` and the `DataCell` schema say when each `scope` applies, that numeric
  values under a header row are data, and that a table with data never has every cell marked
  as a header. The model marked all of them on slide 15 of `006`.
- When it still does, the Toolbox corrects the reading (`docstruct-tables` 1.0.1). With an
  older Toolbox the reading is delivered as before.

## 0.3.93 — only the Toolbox marks the implicit products (#1305)

- During the plan, `mathml` and `latex-verbalizer` convert each formula as it is. The
  assembly (`document.canonical.prepare@1`) already finds the document's variables, marks the
  products and says which conversions they change; the Core makes those again (ADR-0036).
- The delivered MathML and speech use the same marked LaTeX as before. A formula with an
  implicit product costs one more call for each. If that call fails, the formula keeps its
  LaTeX and the document gets the warning it already had. The document is also asked for
  twice, as already happened with inline formulas.
- The pages the cache keeps now carry the conversions the assembly made again, so a delivery
  from the cache does not repeat them.
- No Toolbox update is needed. A checkpoint with conversions made under other variables is
  still read.
- This was the last of the eight computations with Docstruct accepted as an exception for
  0.3.0: none is left in the Core, and the guard refuses a new one.

## 0.3.92 — the Toolbox checks the formulas the vision model reads (#1305)

- `document.visual.context@1` (`check_formula_reading`) separates the equation number of a
  formula the vision model read and compares it with the text layer. The Core did both with
  Docstruct. The threshold and the choice of the reading stay in the Core.
- The number leaves the LaTeX as soon as the model answers, also for a picture or a region
  read as a formula. The formula step no longer has targets only to separate a number: the
  extraction already separates its own (`document.structure.arrange@1`).
- Each check is journaled and its decision recorded for its element, and it follows
  `TOOLBOX_VERIFY_AUTHORITY`. A failed check leaves the usual retryable marker.
- If the Toolbox does not answer, a formula with a text layer keeps it and records
  `recognizer_unavailable`, not a refusal: a resumed job reads it again, even when
  `math.recognize` had been refused before. Without a text layer, the reading is kept as it
  came. A formula over 100,000 characters, or one the Toolbox refuses, is not tried again.
- An authority, cancellation, timeout, recovery or contract error of a call inside the region
  inspection or the causal pilot now reaches the caller. The inspection turned most of them
  into a failed method, and the pilot into a defect that fell back to the 2.4 delivery.
- **A synchronous wait that ends before its operation suspends the job for recovery, in every
  method.** The executor counted it as a failed method and could plan another one.
- A job in progress may keep a number inside the LaTeX; the exports still recognize it.
- **Update the Toolbox first**: an older one does not know the operation.

## 0.3.91 — the Toolbox adds the object markers (#1305)

- With `OBJECT_MARKERS_ENABLED` or the job's `object_markers`, the four exports ask the
  Toolbox to enclose each picture, table and formula in markers. The Core did it before the
  call. The delivered files do not change, except that an object the format leaves out no
  longer leaves its markers behind.
- An answer to another export of the same document, such as the one without markers, is
  refused before its file is downloaded. The Core requires `acessilia-sdk>=0.9.1,<0.10`.
- **Update the Toolbox first**: an older one refuses an export with markers. Exports without
  them send the same request as before.

## 0.3.90 — the Toolbox cuts the repetition of a salvaged description (#1305)

- When every try of the vision model leaves a description cut off, the Core keeps the part
  that arrived. `document.visual.context@1` now cuts its repetition; the Core did it with
  Docstruct. `document.text.guard_repetition@1` stays deprecated.
- This replaces the local exception kept as OQ-4 of #1135.
- The whole text goes in one request. A text over 6,000 characters needs a Toolbox with
  acessilia-toolbox#385; an older one refuses it, and that description is not salvaged.
- The call is journaled for its element, its decision is recorded, and it follows
  `TOOLBOX_VERIFY_AUTHORITY`, like the other calls to this capability.
- If the Toolbox does not answer, that description is not salvaged: the picture is recorded
  as not described, its failure names both causes, and the result is not cached.
- In the formula stages, a cancellation, an authority refusal, a wait timeout, a pending
  recovery or an invalid answer now reaches the executor with its own type, as it already
  did for pictures.

## 0.3.89 — the Toolbox divides the box of a split verse block (#1305)

- When a verse or record block is split, each part takes the box that
  `document.structure.repair@1` already returned for it. The Core no longer computes it with
  Docstruct.
- When the page's size is unknown, no box is sent to the Toolbox, and each part keeps the
  whole box of the source. The Core used to divide it.
- An answer without the box of a part whose block was sent with one is refused.

## 0.3.88 — new jobs write the Core's own planning manifest (#908)

- `CORE_PLANNING_MANIFEST_WRITES` and `DocumentConfig.core_planning_manifest` are on by
  default. A new job's checkpoints hold `core-planning-manifest:1.0.0`, an identity only
  the Core publishes, so the exception of ADR-0031 no longer covers it.
- A job already started keeps its contract until it ends. The delivered files do not change.
- Before going back to a version older than 0.3.68, turn the option off and let the new
  jobs end: see `docs/core-planning-manifest.md`.

## 0.3.87 — the doubtful columns of a table with no marked header are reported (#1307, #1312)

- The warning of 0.3.86 examined only a header marked by the reading. When the reading marks
  none, the exports take the first row as the header, and now the warning does too.
- A header cell that spans down into the body has the same warning: the row below it is
  delivered under the wrong columns.
- The Core accepts Docstruct 0.6.8. With it, a caption whose label has no space after the
  colon ("Tabela:Chuva") gets no second label in the TXT and the MP3.
- It must be running before the Toolbox moves to Docstruct 0.6.8. The warning does not
  depend on the Toolbox; the text of the TXT and the MP3 does.

## 0.3.86 — a table read into doubtful columns is reported (#1307, #1310, #869)

- A table whose text falls under a column with no header, after the first named one, is
  delivered with the warning that tables with uneven rows already had. Its sentence now
  says that rows and columns do not line up, which covers both cases.
- The Core accepts Docstruct 0.6.7. With it, the TXT and the MP3 of a Portuguese document
  label a table in Portuguese ("Tabela:", "Linha 1:"), not in English, and a caption that
  starts with its own label ("Tabela 1. ...") gets no other.
- It must be running before the Toolbox moves to Docstruct 0.6.7. The warning does not
  depend on the Toolbox; the text of the TXT and the MP3 does.

## 0.3.85 — a caption read as its own element belongs to its table (#1308)

- The Core accepts composition `canonical-prepare/1.1.0` of the Toolbox beside 1.0.0. It
  puts the caption that the extraction ties to a table into `table_ast.caption`; it was a
  paragraph beside the table, which no screen reader announces with it.
- It must be running before the Toolbox moves to that composition. Until then nothing
  changes in the delivered files.

## 0.3.84 — the MP3 is spoken by Piper (ADR-0045)

- The default provider of `audio.synthesize` is `piper-tts`, which runs on the server.
  It was `edge-tts`, which sends the text to Microsoft and is now off in the Toolbox.
- `ExportConfig.tts_voice` may be empty: the Toolbox then uses the provider's default
  voice. `TTS_VOICE` is empty by default; it was a voice only `edge-tts` has.
- A deployment whose `.env` sets `TOOLBOX_AUDIO_PROVIDER=edge-tts` or
  `TTS_VOICE=pt-BR-FranciscaNeural` must remove both lines.
- Needs a Toolbox whose `piper-tts` answers MP3 (acessilia-toolbox#367). With an older
  one the job reports the MP3 as unavailable.

## 0.3.83 — a table's caption reaches DOCX and PDF/UA (#1302)

- docstruct 0.6.6: the caption in `table_ast.caption` goes to the Pandoc caption's
  blocks, which the DOCX and LaTeX writers print. It was only in the short caption, so
  those two files lost it. TXT and HTML do not change.
- The Core accepts the Toolbox with Docstruct 0.6.6 beside 0.6.5 and the earlier ones.
  It must be running before the Toolbox moves to 0.6.6.

## 0.3.82 — Docstruct uses without a function leave the Core (AEP-0002, task 12E)

- **Removed:** `formula_tools.wrap_latex` and its deprecated names, and
  `ToolboxMathEnricher.normalize`, which nothing called; `bare_latex` and
  `ensure_math_delimiters` are in `docstruct.text.latex`.
- `ToolboxMathEnricher` is no longer a Docstruct `MathEnricher`.
- The page judge's threshold (0.5, unchanged) and the prompt of each region class are
  the Core's own.
- Every Docstruct use left has its reason in `docs/architecture/docstruct-import-inventory.md`.

## 0.3.81 — the Core has no document builder left (AEP-0002, task 12B-3)

- New: `pipeline.delivery.deliver_text` and `pipeline.assembly.assemble_text` give the
  document of plain text or Markdown. The Toolbox assembles it
  (`document.canonical.prepare@1`, `representation: text`), joining the lines of a
  broken paragraph.
- New: `acessilia_core.verbosity.verbosity_for_mode`, the Core's own decision (ADR-0028).
- **Breaking:** `export_accessible_document`, `export_txt`, `export_docx` and
  `export_pdf_ua` take a canonical document only; for text, call `deliver_text` first.
  Their `title`, which only text used, now has no effect.
- **Removed:** `pipeline.canonical_builder.build_canonical_document`, the
  `pipeline.table_ast` module and the deprecated names of `pipeline.validators`; import
  those from `docstruct.validation`.
- The second answer of an assembly is refused when its title or a block's text differs from
  the first; plain text and cached pages had only their formulas compared.

## 0.3.80 — a resumed job repeats its exports under the same operation (#1288)

- The document's `id`, drawn at each delivery, no longer goes in the export request:
  the Toolbox gets a fixed one, in the four formats. With the drawn one, a resumed
  job asked for the same files under other operations, against ADR-0020, and the
  Toolbox could render them again. The delivered files do not change.
- The operations and the Toolbox cache entries of exports made by an earlier Core are
  not reused.

## 0.3.79 — a refused Toolbox identity is recorded as what it is (#1280)

With `TOOLBOX_VERIFY_AUTHORITY` on, a call can end because the Toolbox's
identity was refused. The attempt's capability record said `degraded` and
retryable, even when the instance might hold a result.

- A refusal before the request is sent is recorded as `failed` and not
  retryable. One that comes with the answer records no state: the journal keeps
  the operation unresolved.
- The record of a failed call names its operation, and the reason of a failed
  inline math call.
- The failure and the decisions of a fusion comparison say the same state.

## 0.3.78 — a misread table or code block no longer fails the job (#1282, #1283)

- A table with rows of different widths, or a code block without indentation, is
  delivered as it was read. The document says which pages to check in
  `technical_warnings`, and so does the result e-mail
  (`pipeline.validators.reading_warnings`). Both were audit blockers that failed
  the job at the TXT export. See the amendment to ADR-0026.
- docstruct 0.6.5: those two findings of `audit_canonical_document` move from
  `BLOCKER` to `WARNING`, and `validate_canonical_document` no longer returns them.
  In TXT, a table header has its own lines when no row below it has a cell under
  every column of it; text of it was lost before.
- The Core accepts Docstruct 0.6.5 beside 0.6.4 from the Toolbox, in the canonical
  document, the exports, the fusion candidate and the text normalization. Deploy
  this Core before the Toolbox that carries 0.6.5. With an older Toolbox these
  documents are still refused at the export.

## 0.3.77 — the Toolbox renders DOCX and PDF/UA from the canonical document (AEP-0002, task 12A-3)

The Core no longer builds the Pandoc AST. It sends the canonical document to
`document.export.docx@2` and `document.export.pdf_ua@2`, as it already did for
TXT and HTML, and records the receipt of each file. The search for the formulas
LaTeX refuses also runs in the Toolbox, in a single request.

- **Breaking** the Toolbox must serve both capabilities at version 2. `/ready`
  does not require them: an older Toolbox delivers the job without DOCX and
  PDF/UA, each reported as an optional export error.
- **Breaking** `TOOLBOX_PDF_UA_TIMEOUT_SECONDS` defaults to 660, not 300,
  because one request now covers every render of the PDF. A deployment that sets
  300 in `.env` has to change it, and any proxy in between has to wait as long.
- **Breaking** `TOOLBOX_PDF_UA_MATH_BISECT_BUDGET` counts at most 8; a larger
  value is treated as 8, and each PDF/UA export says so in the log
  (`LOG_PDF_UA_MATH_BUDGET_CAPPED`).
- **Breaking** `acessilia_core.export.pandoc_exporter` loses
  `toolbox_export_docx`, `toolbox_export_pdf_ua` and the search for refused
  formulas. `export_canonical` renders the four formats.
- **Breaking** `LOG_DOCX_TOOLBOX_EXPORTED` and `LOG_PDF_UA_TOOLBOX_EXPORTED` are
  removed. The three `LOG_PDF_UA_MATH_*` messages stay.
- **Breaking** `export_docx` names its third parameter `title`, as `export_pdf_ua`
  does, not `filename`.
- The Core refuses a file that another composition or Docstruct rendered:
  `SUPPORTED_RENDER_VERSIONS` lists the accepted ones.
- A cancelled job also stops a DOCX or PDF/UA export before its file is
  published.

## 0.3.76 — the Toolbox assembles the canonical document (AEP-0002, task 12B)

The core no longer turns the accepted elements into pages, blocks and sections.
`pipeline.assembly` asks `document.canonical.prepare@1` for them, in at most two
calls, and accepts the answer only when every element sent is accounted for, the
versions are known and no other metadata comes back. There is no local fallback
(ADR-0003). The delivered document is the same, except where noted below.

- **Breaking** `PddlAccessibilityOrchestrator.execute` returns an `ExecutedRun`
  (the final manifest and what the run says of itself) and takes no
  `structured_output`. `pipeline.delivery.deliver_run` turns it into the document
  and the payload the cache keeps; `deliver_cached` serves a cached payload, and
  entries written by earlier versions stay valid.
- **Breaking** `build_pddl_structured_payload` becomes `build_run_payload`,
  without the pages and the text. The functions that built pages and blocks, and
  `invalidate_affected_conversions`, are removed: the Toolbox answers which
  recorded conversions the document's final variables change.
- A job restarted after its plan now delivers its document. Before, it suspended
  whenever a formula still lacked its MathML or its speech. The assembly and the
  conversions made for it are operations of the job's journal.
- The document no longer carries metadata nobody listed, a `source_ref` that is
  not a reference into the extraction, or table properties outside the contract.
  They stay in the manifest, and the log names the keys, never their values. A
  picture's failure reason that is not a code is delivered as `unknown_failure`.
- The text of a table cell that came as a number is delivered as text.

## 0.3.75 — a formula nobody read is delivered as text, not as a formula (#1068)

A PDF's text layer keeps a formula's characters and loses its structure: ½at²
arrives as `1 2 a t 2`. Until now that text was converted as if it were LaTeX
when no reading was accepted, giving valid MathML and speech with another
meaning.

- A formula is converted only when its LaTeX has a known origin: an accepted
  reading (`math.recognize` or the vision model), LaTeX from the
  extractor (by its markup, or because the extractor recognized the formula, as
  MinerU does), or a source without a text layer (DOCX, HTML). The causal profile
  accepts only a recorded reading or the markup, so it reads MinerU's `x = 2` again.
- Any other formula is delivered as a paragraph with the original text, after a
  notice in the document's language that it was not recognized and may have lost
  fractions, exponents and subscripts. This covers a refused reading, a failed
  provider, a region without a crop and a recognition that did not run.
- Its `verbalize-formula` goes to `human-review`, the job still delivers, and
  `technical_warnings` counts these formulas. The result is not cached. With the
  causal profile, a formula its own stage reads afterwards is delivered as such.
- A conversion of such text in an older checkpoint is not delivered. The
  service's processing cache changes version, so older results are not reused.
- A reading that agrees with the text layer but is wrong is still accepted.

## 0.3.74 — a job no longer writes the benchmark Markdown (AEP-0002, task 12A-4)

Each conversion wrote an internal `*.drbench.md` file that no user received and
no other component read. The step is gone from the worker's plan; the delivered
files, their order and the ZIP do not change, and the progress goes from 0.85
(TXT) to 0.90 (HTML).

- **Breaking** `acessilia_core.export.catalog` loses `DRBENCH_MD`, and `CATALOG`
  its `drbench_md` entry. `acessilia_core.export.exporters.drbench_md_exporter`
  and `STAGE_EXPORTING_DRBENCH_MD` are removed.
- The files of earlier jobs leave with the regular cleanup, and a job started
  on the version before finishes when it is resumed.
- `docstruct.export.markdown.document_to_markdown` stays in Docstruct, where
  `scripts/bench` and `scripts/drbench` use it.

## 0.3.73 — the first extraction accepts only docling and mineru (#1262)

- **Breaking** `config.EXTRACTION_PROVIDERS` lists the providers a run may
  extract with before its first plan: `docling` and `mineru`. The closed list of
  `planning.preparation` refuses `document.structure.extract` with any other
  provider, or with none.
- **Breaking** the Core refuses another provider with `ValueError`, before it
  uploads the source or asks for an extraction. It checks the primary, and the
  secondary when the run is dual, in `ToolboxManifestExtractor.extract` and in
  `pipeline.fusion.extract_fused`. A caller that builds its own `CoreConfig` gets
  the same rule as the service.
- MinerU stays accepted although it recognizes formulas inside its own run: the
  Toolbox drops the LaTeX of block-level formulas, and the one inside a sentence
  stays. `docs/architecture/bootstrap-facts-f1a.md` records this exception.
- **Breaking** the service does not start with another provider in
  `TOOLBOX_PROVIDER` or `FUSION_SECONDARY_PROVIDER`, whatever `FUSION_MODE` is. A
  deployment that uses `nougat`, `teleocr` or `mineru-hyb` has to change it. An
  empty value still means the default.
- The service option `FUSION_HYBRID_PROVIDER`, which chose nothing, was removed;
  a variable left in `.env` is ignored. It was part of the processing cache's
  key, so the results cached before the update, valid for one hour, are not
  reused. The checkpoints of running jobs stay valid.

## 0.3.72 — the dual-provider extraction belongs to the core (#639, #804)

`extract_dual_payloads`, `DualExtraction` and `DualFusionUnavailable` move from
`acessilia_sdk.operations.fusion` to `acessilia_core.pipeline.dual_extraction`:
asking two providers and deciding what to do when one fails is coordination. The
parallel calls, the upload of a missing artifact, cancellation and failure
classification do not change. `DualExtraction.steps`, which the core never read,
is gone. The core imports nothing from the SDK's operations, which are removed.

## 0.3.71 — TXT and HTML are rendered by the Toolbox (AEP-0002, task 12A-2)

`export_accessible_document` no longer renders TXT and HTML in process: after
its own audit, schema and profile gate it calls `document.export.canonical@1`
through `ToolboxCanonicalExportClient`. There is no local fallback (ADR-0003).
The delivered files are the same, byte for byte.

- **Breaking** `acessilia_core.export.renderers` (`render_txt`, `render_html`)
  is removed. `export_txt` requires `toolbox`, and `export_accessible_document`
  requires it for `txt` and `html` as it did for the other formats.
- **Breaking** `txt` and `html` accept only the profile of the same name.
- The Core sends the normalized document unfiltered and without its top-level
  `metadata`, which holds a copy of every page and the run's workflow data.
- Only the versions in `SUPPORTED_EXPORT_VERSIONS` are accepted: provider
  1.0.0, composition `canonical-export/1.1.0`, Docstruct 0.6.4. Any other, or a
  missing one, is refused.
- A refused, failed or cancelled export leaves no file and keeps the one that
  was there. `check_cancelled` is honoured before the call and before the file
  is put in place, and `on_receipt` receives the receipt's artifact id.
- The TXT and HTML catalogue entries are remote bindings.
- The TXT request goes without the embedded pictures (`metadata.src`), which
  the TXT does not show. The files are the same; the document sent, and its
  digest, now depend on the format.
- A document whose HTML request is above the Toolbox's limit (96 MiB) is
  delivered without the HTML, with a translated warning on the job page, in the
  result e-mail and in Telegram (`LOG_HTML_TOO_MANY_IMAGES`). Any other HTML failure, and every TXT failure, still does.
- The delivery calls (the exports, the PDF/UA audit and the audio) have an
  identity in the job's journal, derived from what is asked
  (`export.delivery_operations`). A resumed job that repeats one names the
  operation it had, at the recorded authority only, and a cancel reaches it.
  After its first attempt the call no longer moves to another endpoint. Outside
  the scope the service opens, nothing changes.
- The Core requires `acessilia-sdk>=0.9.0,<0.10`.

## 0.3.70 — the delivered document no longer tells about the machine that made it (#804)

- **Breaking** `source.path`, the absolute path of the service's working copy,
  is no longer in the canonical document. `source.name` and `source.type` do not
  change, and `source_path` is still accepted to tell the type.
- **Breaking** a block's metadata no longer carries `region_crop` (absolute
  path), `region_crop_ref` (path relative to the data directory) or
  `vision_failure_detail` (the provider's error as it was raised, which may name
  a host). The manifest keeps the three, and the document keeps
  `vision_failure_reason`.
- **Breaking** `pddl_media_inspection.error` in the document's metadata holds only
  the type of the exception. Its message stays in the manifest and the log.
- **Breaking** neither does any other error message reach the document's
  metadata or its technical warnings. `pddl_toolbox_availability.catalog_error`
  holds the type only, and the message stays in the plan checkpoint and in the
  log, which now records it.
  `pddl_unsatisfied_obligations` no longer has `last_message`, which stays in the
  manifest. `pddl_causal_formulas.reason`, also quoted by the fallback warning,
  is the type of the exception or how the loop ended, and the stage's `message`
  is gone; the log has both. A block no longer carries
  `formula_reading_refused`.

## 0.3.69 — the initial structure is arranged by the Toolbox (#804)

The Core no longer routes pages, repairs ids, orders the elements or structures
the slides. One `document.structure.arrange@1` call, between the extraction and
the obligations, returns the final document with its reading order and heading
gaps, and the Core verifies it before building the manifest.

- `manifest/slides.py`, `manifest/toolbox_bootstrap_facts.py`,
  `pipeline.fusion.apply_page_routes` and the builder's local ordering and id
  repair were removed. `build_processing_manifest` takes an arranged extraction.
- `planning.preparation` holds the closed list of what a run may execute before
  its first plan; a test checks it over whole runs.
- There is no local fallback. A failed or invalid call ends the job with an
  error that names `document.structure.arrange`. A Toolbox that does not serve
  the capability cannot process a document.
- The call is journaled. An automatic recovery that finds no row for it suspends
  before the manifest, where it used to rebuild the manifest locally.
- `TOOLBOX_STRUCTURE_ARRANGE_PROVIDER` selects the provider
  (`docstruct-arrange`). The default does not change the run identities, so
  existing checkpoints and cached results stay valid.
- Integer element ids are refused, where they used to become strings.
- A presentation whose file name is only an extension (`.pdf`) and whose first
  slide has no title gets that name as its title, instead of an empty one.

## 0.3.68 — every dual-provider fusion is made by the Toolbox (#804)

With `FUSION_MODE=dual` the Core no longer fuses the two extractions in
process: `document.fusion.candidate@1` is the only producer, for the bootstrap
and for the `dual-provider-fusion` step. `FUSION_MODE=single`, the default, does
not change.

- There is no local fallback. A Toolbox without the capability, a failure, a
  cancellation or an answer outside the contract is a typed error. The existing
  degradation when one of the two extractions is missing does not change.
- `FUSION_CANDIDATE_TOOLBOX_ENABLED` is deprecated and has no effect; setting it
  to `false` logs a warning at startup.
- A dual-provider job that an earlier version fused locally does not reuse that
  fusion: resumed, it runs the extraction again; restarted automatically, it
  suspends, since recovery admits no new call. Jobs in single mode, and dual
  jobs the Toolbox had fused, keep every checkpoint.
- A verified candidate, its reuse record or its adoption that cannot be written
  raises `FusionEvidenceNotStored`, before the manifest changes (#1254). The job
  suspends with its journal, checkpoints and input kept, instead of fusing
  locally, extracting again or adopting a candidate without a record.
- The contract's limits now apply to every dual-provider document: 8 MiB per
  request, 20,000 elements and 2,000 pages per provider.
- The fusion may use all the time left before
  `TOOLBOX_EXTRACTION_TIMEOUT_SECONDS`, less a small margin to record it, so a
  secondary that answers at the end of its own budget is still fused.
- `pipeline.fusion.fuse_extraction_payloads`, `fusion_policy_dict` and the
  extractor's `fusion_policy` were removed: the contract runs only its default
  strategy. The candidate's exchange types moved to
  `manifest.toolbox_fusion_candidate_exchange`.

## 0.3.67 — the MP3 export is spoken by the Toolbox (#643)

`audio_exporter.export_mp3` no longer synthesizes speech in process with
`edge-tts`: it calls `audio.synthesize@1` through `ToolboxAudioClient` and
downloads the verified MP3 artifact from the endpoint that served the call.
The MP3 catalogue entry is a remote binding, `TOOLBOX_AUDIO_PROVIDER` and
`TOOLBOX_AUDIO_TIMEOUT_SECONDS` configure the provider and the export
timeout, and `edge-tts` left the core's dependencies. A Toolbox failure
propagates as an optional export error, with no local fallback (ADR-0003,
ADR-0006).

## 0.3.66 — code blocks keep their significant whitespace (#998)

The payload builder is the only place code is normalized since #993, with
Docstruct `normalize_code_text`. That normalization rewrote more than OCR
artifacts: runs of whitespace inside a line collapsed (`print("a  b")` became
`print("a b")`, comments lost their alignment), every TAB run became one space
(Python, YAML and Makefiles lost their indentation), blank lines collapsed, a
whitespace-only block became empty, and the re-flow heuristic fired on a single
long line of structured source and dropped its indentation.

- `normalize_code_text` is now conservative. Line endings are always
  canonicalized; nothing else changes unless the text is flattened beyond
  doubt: one line (or a wall averaging over 120 characters), a Java-like
  declaration, and braces plus a semicolon outside literals and comments.
- The re-flow expands TAB separators only in code context and keeps string
  literals, line comments and block comments verbatim; a mark inside them no
  longer splits a line.
- Code in note/warning callouts keeps the callout type, title, ID and source
  metadata. Its `metadata.content_type=code` protects the body from prose
  sanitation and inline-math interpretation through canonicalization and
  export; HTML and Pandoc use preformatted code within the callout.
- A block that already carries line structure is delivered as it came:
  indentation, TABs, alignment, blank lines and a whitespace-only block
  survive. The block itself was already kept by #993.
- A `code` element whose region has a positive area but no recovered text now
  also raises the `code-content-missing` observation (severity warning, with
  the page and bbox as evidence). It records that the content may be lost
  rather than empty on purpose, so a later OCR or vision recovery can act on
  it under the quality policy; it never fails the job.
- `tests/test_code_block_delivery.py` pins literal expected code text through
  payload, canonicalization and pure HTML, Markdown, TXT and Pandoc exporters.
- docstruct 0.6.4.

## 0.3.65 — the causal stage's routing keeps the manifest valid for the 2.4 profile (#1065 review)

Running the causal profile against Fast Downward (#934 PR 4a) showed that
`route_causal_report` recorded attempts with the method `causal@1` on the
formulas' existing `verbalize-formula` obligations. That method was not
admissible on them, so `validate_delivered_manifest` refused the delivered
manifest.

- An obligation's admissible methods and attempts are now always the 2.4
  formula template's (`mathml`, `latex-verbalizer`, `human-review`). Only
  an escalation records an attempt (`human-review`). The 2.4 profile turns
  every admissible method into a method it may plan, so `causal@1` there
  would be planned with no handler.
- How the causal profile delivered each formula (profile, status, the
  loop's outcome, a message) is recorded on the element under
  `formula_causal_delivery` (`manifest.derived.FORMULA_CAUSAL_DELIVERY`).
  It is internal: never exported, and cleared when the content changes.
- The obligation graph is reconciled after the outcomes, whatever their
  order. Any satisfied obligation with an unsatisfied predecessor is
  reopened (`pending`) until none is left. A delivered formula that waits
  is listed as `blocked`; another obligation reopened that way is listed
  in `reopened`.
- An obligation the stage creates has the 2.4 template's methods.

## 0.3.64 — the Fast Downward wrapper's cleanup probes take what Docker takes (#1061)

`scripts/planning/fast_downward_docker.sh` bounds each Docker command of its
cleanup with a watcher, `(sleep N; kill …) &`. The watcher inherited the
caller's pipes, so in `ids=$(docker_limited 2 docker container ls …)` its
orphaned `sleep` kept the command substitution open. Every probe therefore
cost its whole 2-second limit even when Docker answered at once, and a
cleanup budget allowed a third of the probes it was meant to. A container
that appeared late could outlive the budget. The watcher now runs with its
standard streams on `/dev/null`, and stops its own `sleep` when it is
cancelled (a trapped `TERM` interrupts the builtin `wait`), so frequent probes
do not leave sleeps behind.

The wrapper's tests start their Docker stand-in with `python -I -S`: it uses
the standard library only, and the site hooks (editable installs, the
coverage subprocess hook) made one call outlast the 2-second limit under
coverage and parallel load. A focused test runs the wrapper's
`wait_limited`/`docker_limited` in bash: `$(docker_limited N cmd)` returns
when the command ends, not at the limit, and no watcher `sleep` survives. It
fails with both earlier versions. The late-creation test also checks that the
budget is not exhausted, without counting probes.

## 0.3.63 — the causal formula stage in the runtime, opt-in (#934 PR 3c-3c-2, #1012)

A job runs the causal formula stage when the service opts in:
`PDDL_PLANNING_PROFILE=causal@1`. The default, `obligations@2.4`, is unchanged.

- **Opt-in.** `PddlAccessibilityOrchestrator(planning_profile=...)` refuses
  an unknown profile, or `causal@1` without Fast Downward, when it is built,
  so the service does not start.
- **Stage.** `pipeline.causal_runtime` runs the stage after the 2.4
  execution and before the unsatisfied obligations are checked. It runs off
  the event loop on a copy of the manifest, with these inputs: the run's
  catalogue snapshot, source and data directory; the vision model and the
  run's breaker; the job's checkpoint store; and the causal engine's own
  optimal search. Only a stage that ends is adopted.
- **Fallback.** A stage that cannot run or fails leaves the 2.4 manifest as
  it was. That covers no catalogue (with the gate `off` nothing is queried),
  another source, a handler defect, an untrusted checkpoint, an I/O error,
  and a loop that ends without completing; a partial stage is not adopted.
  Any other exception is a defect and propagates. A dry run does not run
  the stage. A sound checkpoint of an older manifest restarts it; one that
  fails its integrity checks is kept and falls back (`decide_resume`'s new
  `corrupted` policy, which follows `incompatible` unless stated). Integrity
  is checked before the profile and the document a checkpoint states. An untrusted
  checkpoint is now a `CausalCheckpointStoreError`, with the service's error
  as its cause. The payload records the fallback in
  `canonical_metadata.pddl_causal_formulas`, adds a technical warning
  (`MSG_CAUSAL_FORMULAS_FELL_BACK`), and is not cached. A checkpoint conflict
  (another run of the job) fails the job instead.
- **Rollback.** A 2.4 run removes a `causal` phase a causal run left; one
  that cannot be trusted is kept for an operator.
- **Identity.** `planning_profile` enters the checkpoint options only when it
  is not the default. The processing cache adds the profile and
  `causal_formulas.pilot_domain_sha256()`.
- **Delivery boundary.** `formula_unvalidated`
  (`manifest.derived.FORMULA_UNVALIDATED`) is internal metadata, left out of
  the delivered blocks.

## 0.3.62 — the causal formula stage (#934 PR 3c-3c-1, #1012, #1053)

`pipeline.causal_stage.run_causal_formula_stage` runs the causal pilot on the
manifest the 2.4 execution left, and writes the outcome back on the
formulas' obligations. Nothing calls it yet; the orchestrator wiring is
#934 PR 3c-3c-2.

- **Catalogue.** `planning.causal_catalogue` evaluates the pilot's own calls
  (`toolbox_gate.causal_pilot_requirements`) on the run's catalogue snapshot,
  with the providers the run calls. `vision.formula@1` is offered only with a
  vision reader. Without a snapshot the stage raises
  `CausalCatalogueUnavailable` (fail-closed).
- **Source.** `FormulaSource.bound` checks the source file against
  `manifest.source.sha256` before any call (`FormulaSourceMismatch`).
- **Strict evidence.** `run_causal_loop(strict_evidence=True)` records the
  mode on the manifest (`extractor.configuration["causal_evidence"]`).
  Conversions without provenance or revision, legacy readings and the
  `latex_markup` flag are then no evidence, so they are derived again. The
  mode is part of the job's identity, so the checkpoint schema is
  `causal-checkpoint:1.2.0`. A 1.1.0 checkpoint is validated as 1.1.0 (its
  identity schema, no later fields, the identity digest its writer recorded),
  then upgraded with the new fields at their `False` defaults, and resumes or
  migrates; an inconsistent one follows the `incompatible` policy. The strict mode also requires a well-formed variable context.
  `conversion_is_current(strict=...)` and `formula_has_latex(flag=...)`
  expose it.
- **Review route.** The core fragment's revision 3 adds
  `route-formula-to-review` under the `review-allowed` policy fact, at a cost
  above every other route. With `review_allowed=True`, a formula with no
  route left ends `needs-review`, and the others are still delivered. The
  default is off, as before. The cost is a preference, not a proof: only an
  optimal search guarantees the route is a last resort.
- **Routing.** The causal profile is authoritative for the formulas of a job
  that opts in. Routing is idempotent: an attempt equal to the last one is
  not added again.
  - A `needs-review` formula's `verbalize-formula` obligation is escalated to
    human review: it stays open, with a `human-review` attempt, and any
    deferral is cleared.
  - A delivered formula's obligation is satisfied by a `causal@1` attempt.
  - A degraded delivery stays open, as a warning.
  - A formula left `ready` or `pending` reopens its obligation, even one the
    2.4 run had satisfied.
- **Unvalidated results.** A conversion the strict mode does not accept and
  the loop did not derive again is moved under `formula_unvalidated` (kept
  as history). The readability gate counts MathML only when it is
  structurally MathML, in both profiles.
- **Errors.** A loop that ends in `error` raises `CausalStageFailed`, and
  nothing is written back. A missing or unreadable source file is a
  `FormulaSourceMismatch`, with its cause.
- **Artifact identity.** A crop is evidence only under its source's and
  formula's scope (`formula_evidence.crop_scope`). The data-directory threat
  model is documented.

## 0.3.61 — the execution work manifest carries the job policy (#1054)

`ExecutorAgent.execute` validates the plan against the manifest it receives and
runs the steps on its own deep copy, recording the job's
`inline_math_detection_policy` on that copy through the new
`inline_math_policy` option. The binding the plan's `manifest_sha256` validates
is never mutated, so a legacy plan checkpoint without the field can carry the
effective policy without changing the hash or discarding saved progress. A
resumed execution applies the same policy to its restored manifest, and the
policy recorder lives in `manifest/inline_math_policy.py` so the executor does
not import the enrichment stage. The plan binding checks moved to
`execution/binding.py`. The optional-call gate and the prose/table handlers
already read the job's `DocumentConfig` directly. No tool, SDK or domain
contract changes.

## 0.3.60 — stop the Fast Downward container when a planning call times out (#1027)

`run_fast_downward` now sends `SIGTERM` to the planner's process group and gives
the adapter up to `CLEANUP_TIMEOUT_SECONDS` (15 s) before escalating to
`SIGKILL`; the leader exiting or its pipes closing is not treated as proof that
the group is gone. The Docker wrapper creates the container under a unique name,
a per-run ownership label and a container-ID file, starts it separately, and on
a timeout has its own 10 s cleanup budget to stop, remove and confirm the
absence of that container. All cleanup work shares that deadline, and each
Docker request is bounded by the smaller of its own limit and the remaining
budget, so a slow daemon cannot consume the whole window. Cleanup only touches a
container whose ownership label matches this run; a name collision is refused.
An ambiguous non-zero `docker start -a` status with a surviving container is
reported as infrastructure failure (125), while a legitimate planner exit with
no surviving resource keeps its code. A pending creation that cannot be
confirmed is reported as an uncertain cleanup result. Cleanup failures are
reported on stderr and reach `FastDownwardRun.detail`; a normal planning run
makes no extra Docker calls.
The cleanup resolves a name to the full container ID and pins that ID before any destructive operation, so a container that replaces the name is never touched. The `planning-backends` CI job verifies the real daemon leaves no container
after a forced timeout. The direct executable keeps the process-group
termination from #1023.

## 0.3.59 — the causal checkpoint in the job's checkpoints (#1040, #934)

`execution.causal_checkpoint_store.JobCausalCheckpointStore` keeps the causal
loop's checkpoint in the job's checkpoints (`JobCheckpoints`), in a new
`causal` phase (`ports.PHASE_CAUSAL`). That phase is stored by the service
(`ports.STORED_PHASES`, which the service's file checkpoints now accept) but
is not one of the 2.4 run's ordered phases (`CHECKPOINT_PHASES`). Neither the
2.4 run nor its recovery reads it: `job_checkpoint.resumable` checks the 2.4
phases by default, so an untrusted causal phase never blocks a 2.4 resumption.

- Writes replace the phase atomically, using the service's replace. That is
  not durability across a power loss: the directory is not `fsync`ed.
- A checkpoint that cannot be trusted, or a phase the adapter did not write,
  raises; so does a failed save. None of these reads as "no checkpoint", nor
  as an `incompatible` decision: the loop propagates the error under either
  policy.
- An envelope carries a generation and a revision drawn for every write. A
  save or remove over an envelope the store did not last see raises
  `CausalCheckpointConflict`, even when the checkpoint was removed and
  written again (ABA), and a store does either only after it loaded. The
  check is optimistic: it detects another run's write between two
  operations, but two writers inside its read-then-write window are not
  detected. Exclusive execution of a job, through its run and rollback, is
  an activation gate of #1012.
- `remove`, now part of the `CausalCheckpointStore` port, is the rollback to
  the 2.4 profile: under the same check, and an error when the phase stays.
  `remove(force=True)`, on the adapter only, is an authorized operator's
  administrative way out of an untrusted checkpoint, never an automatic
  fallback.
- With `measure`, the store counts saves and estimates the bytes written and
  read (the envelopes serialized, not physical I/O). The
  write cost measured (about 5 saves per formula, each reading and writing
  the manifest) is #1055.

Remote idempotency (the pilot's calls hold no remote state) and trust (no
MAC inside the job's data directory) are documented decisions. Nothing is
wired into the runtime.

## 0.3.58 — enrichment decisions come from the manifest and validated answers (#873, #896)

- The orchestrator records the effective `inline_math_detection_policy` in
  every work manifest it composes — a new run, an enriched, plan or execution
  checkpoint, and a migration seed — and the selector reads it instead of the
  ambient config. With `off` the step has no target: it cannot mark a run, and
  the formula conversions are invalidated only by the payload projection
  against the delivered context (ADR-0036). With `fonts` it keeps the
  typographic prose and the prose or tables whose marks went stale. A manifest
  from before this field keeps the previous `fonts` selection; an invalid
  recorded value warns and falls back to `fonts`, and a divergent job policy
  replaces it. Execution paths that receive the job's document config use it
  directly (the optional-call gate, the prose/table handlers and the status),
  so a divergent recorded value cannot enable or disable their work. A legacy
  obligation is preserved but not extended, and an attempt under `off` may
  clear its stale flag without changing the content. The handler never drops
  a conversion as it marks.
- Formula classification no longer records an unreachable
  `empty_description` reason: the output contract rejects an empty
  description before the fold, and the legacy value stays tolerated by the
  cache contract.

## 0.3.57 — validity of the causal pilot's evidence (#1048, #934)

The causal formula pilot reads a crop, a refusal or a conversion as a fact
only while it is still about the formula
(`pipeline.enrichment.formula_evidence`, no I/O):

- `pdf.render@2` records `region_crop_ref`: the crop's path relative to the
  run's data directory, its SHA-256, and the source digest, content revision
  and region it was cut from. A crop of another source, content or region,
  or with a path outside the data directory, is no crop; the legacy
  `region_crop` path alone is no evidence, and the region is cropped again.
  The readers resolve the path inside their data directory (a symbolic link
  out of it included) and check the bytes' digest; a crop that fails is
  forgotten and declined.
- `formula_reading_refused` records, per reader, the content revision and
  the crop (or, for the renderer, the region) it refused; a refusal of older
  content or of another crop is ignored.
- `record_conversion` records the content revision the conversion read, and
  `conversion_is_current` reads a result of replaced content as stale even
  when the #840 invalidation did not run (#1012). Records from before are
  read as before.

The crop actions (`pdf.render@2`, `math.recognize@1`, `vision.formula@1`)
are registered only with a `FormulaSource`. Nothing is wired into the runtime.

Every identity field is required (a missing or null one is no evidence). A
crop reference records the artifact id, and its path must be the
content-addressed artifact of its digest (`artifacts/regions/<scope>/<sha256>.png`,
no NUL, `.` or `..`); a crop path the readers cannot resolve (a NUL byte, a
link loop) is a crop that cannot be read, declined, not a handler error.
Refusals also record the source, so a region the renderer refused in one
source can be rendered in another. An accepted reading records the content
revision it left instead of `latex_markup`, and stops being LaTeX once the
content is edited; legacy records without one are read as before. The
pilot's final refusal is the vision reader's current refusal: a legacy
`text-layer` record alone is history, and the formula is read again.
**Migration:** refusals recorded before 0.3.57 (`{reader: rejected}`) carry no
identity and are asked again. Strict evidence and source binding before
activation: #1053.

## 0.3.56 — degraded objects are counted once (#975)

`pddl_visual_failures` now counts each element at most once, in the category of
its current type. A reclassified element that still carries stale failure
metadata (a formula later described as a picture) no longer appears in two
categories, so `degraded_targets` is a unique-object cardinality of each live
payload. A failure key left over from a previous type is obsolete and is
ignored, so it can neither hide nor duplicate the current failure; a type
without a visual category falls back to its first recorded failure. The reason
counts of elements with a single failure are unchanged. ADR-0034 documents the
semantics, and the model-call metrics also expose cumulative abandonment,
cancellation and shutdown counters (#974).


## 0.3.55 — recognition as an action of the causal loop (#934)

The causal formula pilot reads a formula without LaTeX through actions the
planner composes, with no fixed sequence:

- `pdf.render@2` (new fragment `pdf-render-2.json`, action
  `crop-formula-region`) crops the formula's region and saves the crop
  (`region_crop`): `has-region` becomes `has-crop`;
- `math.recognize@1` (fragment revision 2) reads the saved crop. It needs
  `has-crop` and `awaits-math-reading`: a reading the text layer refuses is
  recorded under `formula_reading_refused`, and math.recognize is not asked
  again for that formula;
- `vision.formula@1` (new fragment `vision-formula-1.json`, action
  `read-formula-by-vision`, cost 20) is the vision model reading the same
  crop, a capability the core serves (`causal_formulas.CORE_CAPABILITIES`).
  It is planned when math.recognize is not offered, was withdrawn, or
  refused the formula. Its refusal is final: the formula keeps its text
  layer, recorded as a `text-layer` recognition, and leaves the goals as
  `needs-review`, so the other formulas are still delivered.

The core base fragment (revision 2) declares `has-crop` and
`awaits-math-reading`, which the projection observes;
`enrichment.common.formula_crop_evidence` becomes `formula_region_evidence`
(a saved crop is `has-crop`, not a region). `formula_action_registry(config,
source=..., vision=...)` registers `math.recognize@1` always, `pdf.render@2`
with a `FormulaSource`, and `vision.formula@1` with a vision reader port;
`pipeline.enrichment.formula_readers` holds the readers, folded into the
formula as the legacy step records them, and `vision_formula_reader`, the
adapter of the vision model and its breaker. Three new Fast Downward
scenarios run in CI. Nothing is wired into the runtime (#934 PR 3c-3, #1012).

Handlers say how each target went: `succeeded`, `failed`, `unavailable`, and
`declined`, a result local to the target and recorded so the action's
preconditions no longer hold there (a reader's refusal, a drawing, a box the
renderer refused, a lost crop). The executor keeps a decline only when the
observation shows it; the loop spends no budget on it and does not count the
round it ends toward `max_replans`, once per capability and target, so local
refusals never withdraw a healthy reader from the other formulas. A reading
the gate accepts records `latex_markup`, so `x = 1` is LaTeX for the
conversions, and drops the old content's results even when its text did not
change. A shutdown of the model runner interrupts the job
(`CausalCallInterrupted`) instead of ending it in `error`; admission pressure
is no answer. A repeated decline keeps its status and is charged to the budget
(`StepRecord.charged`). A reading the legacy step recorded as accepted
(`math.recognize`, `vision`) is LaTeX whatever its markup. Step records
gained `declined` and `charged`, so the checkpoint schema is
`causal-checkpoint:1.1.0`. `causal_formulas.core_capability_refs()` gives the
vision reader's ref, which `capability_ref` cannot.

## 0.3.54 — move the shared deprecation shim out of `pipeline/` (#928)

`_deprecated_attribute` now lives in `acessilia_core._deprecations`, the neutral
module its top-level and `pipeline/` consumers share. Warning text, category,
caller `stacklevel` and the unknown-attribute error are unchanged. A subprocess
test imports `formula_tools` and every `pipeline/` consumer in both orders,
catching eager import cycles that the static graph cannot see (it does not model
a package's implicit `pkg.sub -> pkg` edge); it also checks that importing
`formula_tools` does not load `pipeline` at all. Lazy cycles remain covered by
the static test.

## 0.3.53 — checkpoints and resume of the causal loop (#934)

`execution.causal_checkpoint` gives the causal closed loop a checkpoint
(`CausalCheckpoint`, `schemas/causal_checkpoint.schema.json`). It belongs to
one document (manifest id, source document id and digest) and carries the
job's identity (ADR-0037: the profile, the checkpoint schema, the domain the
job plans in and its fragments, the catalogue and bindings digests, the
delivery policy and the bounds). It also holds a content digest, the last
observed manifest, the failure counts, withdrawals and calls, the confirmed
deliveries with their content revisions, the history of every round, the
pending and interrupted calls, the migrations, and the terminal outcome.
`run_causal_loop(…, checkpoint=…)` saves it before each handler call, after
each step, accounted step by step, and round, and when the job ends.
`decide_resume` decides how to reuse a checkpoint:

- the same document and identity resume, and a finished job returns its
  outcome without planning again;
- a changed domain or policy migrates, the migration being recorded: a
  domain migration drops catalogue-dependent withdrawals and deliveries,
  and a policy migration keeps them;
- another document, a newer manifest, another profile or schema, a
  corrupted payload or an invalid manifest follow the explicit
  `incompatible` policy: `reject` by default, or `restart`.

Confirmed deliveries enter the problem as `formula-delivered` facts, and a
call interrupted before its step was journaled is counted and planned
again. Nothing is wired into the runtime (#1012, #1040).

## 0.3.52 — pin provider failures to the agent boundary contract (#1032)

Generic `RuntimeError` is no longer on the agent degradation allowlist. A
provider wrapper must expose its typed Agno, OpenAI, Ollama or HTTP/transport
failure; a plain `RuntimeError` now propagates as an unclassified local error
instead of being converted to `None`. `OSError` is narrowed to
`ConnectionError` for socket-level transport failures, so local file errors
such as `FileNotFoundError` also propagate. Contract tests construct the pinned
adapter exception shapes for authentication, rate limit, timeout, connection
failure, context overflow and malformed structured output, and exercise the
OpenAI adapter's malformed-response wrapper and the Ollama response schema, so
the allowlist cannot silently widen or lose a real provider failure without a
test.

## 0.3.50 — agent defects surface instead of decaying into region degradation (#1025)

`VisionAgent.describe_region` and `DataAgent.process_region` keep degrading
when the provider fails, a call misses its deadline, admission is full, or the
structured answer is invalid. A defect in the agent's own code — `TypeError`,
`NameError`, `AssertionError`, `AttributeError`, `ImportError`, lookup and
arithmetic errors, or another local invariant failure — or a fatal local error
such as `MemoryError`/`SystemError` now reaches the caller instead of being
logged as a region failure and returned as `None`. The new `agents.failures`
module recognizes degradation through a positive allowlist of core wrappers,
validation, transport and provider-package failures; a raw `AttributeError`,
`KeyError` or `TypeError` from an adapter surfaces as a defect. Generic
`RuntimeError` remains on the compatibility path for provider wrappers, so a
local invariant must raise `AgentInvariantError`; narrowing that compatibility
exception is tracked in #1032. The module also holds the traceback formatter
both agents use, so `DataAgent` no longer imports `traceback` inline.

## 0.3.49 — the causal profile's closed loop (#934)

`execution.causal_loop.run_causal_loop` runs the formula pilot in rounds: it
plans from the manifest as it is, executes the plan
(`execution.causal_executor.execute_causal_plan`) and plans again within
`max_replans`. The executor checks the plan with `validate_causal_plan`, runs
nothing for a plan made for an older manifest, and checks each step against
the observed manifest before the call (its preconditions; nothing is called
otherwise) and after it (the representation atoms its action adds and
deletes). Each capability is called through the handler of its binding
(`execution.causal_actions.CausalActionRegistry`) inside the derived-write
log (#840); a handler's exception is recorded as a defect, not a capability
failure. `has-mathml` now needs structurally valid MathML
(`formula_conversions.is_mathml`), in the compiler and in the observation. A
capability that could not serve leaves the snapshot for the rest of the job,
and one that fails spends a per-capability failure budget; degraded delivery
then follows from the policy and the composition. The report gives each
formula `delivered`, `delivered-degraded`, `ready`, `pending` or
`needs-review` (`unresolved` formulas), a delivery counting only for the
content revision it delivered. The production registry has `math.convert@1`
and `math.verbalize@1`, through the per-formula `convert_formula` and
`verbalize_formula` the 2.4 methods now share. Nothing is wired into the
runtime (#1012).
## 0.3.48 — refresh the optional-call report from frozen job evidence (#996)

The availability decision of the first plan still supplies the catalogue facts
for every replan, but its optional-call report now follows the document without
re-reading the Toolbox catalogue. The decision captures, at job start, a
compact projection of the optional capability/provider reasons, including
methods the first manifest did not request. A replan or resume that adds an
element the first report did not see — for example a picture read as a formula
that now calls `math.recognize` — adds the new calls and reasons to
`degraded_methods` from that evidence, and entries from the first plan are
never dropped. When the original evidence is unavailable (a checkpoint from
before this version, an unavailable catalogue, or `off`), the report is marked
partial with the reason instead of inventing availability. The plan's
`requirements`, `offered`, `blocked`, `mode` and catalogue revision stay
unchanged.
## 0.3.47 — causal profile planning: Fast Downward, plan contract and validator (#934)

`planning.causal_engine.CausalPlanningEngine` plans the formula pilot with
Fast Downward under explicit time and memory limits, and refuses the internal
planner (or `both`) for the causal profile, with no fallback;
`planning.profiles` names the profiles (`obligations@2.4`, `causal@1`) and
their backends. Its result follows Fast Downward's documented exit codes:
`solved`, `solved-at-limit` (a portfolio's plan, not claimed optimal),
`unsolvable` (proved, or an exhausted complete search), `search-incomplete`
(no plan and no proof), `resource-limit`, `invalid-plan` and `error`; a plan
is returned only after the validator. `planning.causal_plan.CausalPlan`
(`schemas/causal_plan.schema.json`) is the profile's plan contract: each step
names its action, the element ids it transforms and its explicit
`capability@version` binding from the composition, and the plan carries the
manifest identity recorded by `CausalProblem`, the composed domain and its
fragments, the snapshot, the problem and a digest of the concrete plan.
`validate_causal_plan` checks the contract, the identity and the text digests
again, then replays the plan from the domain and problem text
(`planning.causal_pddl`), which re-checks the invariants of the
`planning/domain-fragment@1` subset and of the compiled problem.
`planning.fast_downward.run_fast_downward` is the Fast Downward call both
profiles share; it kills the planner's process group at its timeout, and the
2.4 backend keeps its behaviour. Nothing is wired into the runtime (#1012).

## 0.3.46 — the causal formula pilot: production fragments and problem (#934)

The core ships curated `planning/domain-fragment@1` fragments for the formula
family: a core base with symbolic delivery actions, and the `math.recognize`,
`math.convert` and `math.verbalize` v1 fragments, whose costs are the legacy
method costs. `planning.causal_formulas.compile_formula_problem` projects the
observed formulas into representation facts (LaTeX, region, current MathML
and speech, policy-allowed degradation) and one delivery goal per formula,
with no intermediate obligation and no imposed order. A required catalogue
snapshot decides which capability fragments are composed.
`formula_conversions.conversion_is_current` is the read-only form of the
#871 invalidation policy the projection uses. Nothing is wired into the
runtime: domain 2.4 stays the default (#1012). Recognition drops the
representations of the content it replaces, as its handler does; a region is
a fact only with crop evidence (`enrichment.common.formula_crop_evidence`);
degraded delivery is a policy the caller states (`allow_degraded_delivery`).
`planning.pddl_symbols` holds the PDDL symbol helpers both compilers share.

## 0.3.45 — decline any positive integer downscale scale (#864)

`plan_downscale` returns `None` for any positive integer before converting it
to a float: an integer is always at least 1, so it can never shrink the longest
side. This removes the `OverflowError` from `math.isfinite` and from
`int(longest * scale)` for values such as `10**400` and `1e306`, while
non-positive and non-finite scales keep raising the documented `ValueError`.
The core's `vision_payload.downscale_image` therefore declines the render
instead of letting the error escape.

## 0.3.44 — curated domain fragments and their composition (#640)

The core reads `planning/domain-fragment@1` documents (ADR-0038): a curated,
versioned PDDL fragment of one capability at its exact contract version, or
the core's own workflow fragment. `planning.fragments.compose` checks names
and types (requirements, type hierarchy, predicate signatures, unique and
correctly bound actions, the catalogue snapshot's `capability@version` refs,
which every caller must state) and renders one deterministic domain with a
reference per fragment and a read-only map from action to binding. A
fragment is built from its canonical JSON alone and is immutable, so its
digest always matches its content; `hashing.canonical_json` is the one
canonical-JSON policy, shared with `json_sha256`. Nothing is translated from
tool schemas. The composition is not wired into the runtime:
domain 2.4 stays the default and unchanged. The pinned Fast Downward job
solves composed fixtures; the internal planner interprets domain 2.4 only.

## 0.3.43 — selective invalidation and provenance for formula conversions (#871)

A new inline-math mark no longer drops `mathml` and `verbalization` from every
formula: the payload projection compares the implicit products under the
variables each conversion used with the document's delivered context and
invalidates only the ones whose marked LaTeX changes. A conversion of unknown origin (the extractor
or a legacy checkpoint), or one a later step corrected, is preserved even when
the variables change; this core records the variables and a digest of each
result it writes in `metadata.formula_conversion`. The step also weighs a block by the inline math
spans `docstruct.text.math_spans` recognizes instead of the `$` character, so
currency (`R$ 10,00`) is not variable evidence. The payload builder repeats
the selective invalidation against the projected pages, using the canonical
math context, so evidence a later planned step adds is weighed and content the
payload excludes is not. The `verbalize-formula`
obligation stays satisfied and the canonical build regenerates only what was
dropped, as a projection of the final manifest (ADR-0036).

## 0.3.42 — retire `pandoc-code`: an empty code block no longer fails the job (#993)

Every `code` element got a `preserve-code-semantics` obligation served only by
the local `pandoc-code`. The method normalized the code text in the manifest,
which the payload builder normalized again with the same `normalize_code_text`.
On an empty or whitespace-only block it failed, escalated to human review and,
the kind being critical, failed the whole job.
- One pass of `normalize_code_text` was not idempotent: a leading or trailing
  line break hid a flattened block from the first pass, so
  `"public class A { int x; }\n"` stayed on one line and the second pass
  re-flowed it. The delivered text was therefore the double pass. Docstruct
  0.6.1 repeats the pass until the text is stable. It is idempotent and equal
  to the old double pass on the tested corpus and on 20,000 random inputs.
- The payload normalizes code in `_element_to_block`, before the callout
  branch, so code inside a callout is normalized too. It used to get only the
  retired method's pass.
- `tests/test_code_block_delivery.py` compares the delivered text with the old
  double pass for a plain block, a callout's content and a legacy checkpoint
  already normalized once.
- Code elements receive none of the derived-content keys (#840), so no stale
  derived metadata follows the normalized text.
- The fidelity of the normalization itself (whitespace in literals, TABs,
  empty blocks that may be lost content) is #998.
- `preserve-code-semantics` is now observation-only: the
  `code-requires-processing` observation stays, its message describes the
  export's normalization, and no obligation is planned.
- Element-type kinds may now be observation-only. `_derive_processing_needs`
  plans no obligation for an empty method list. When an element is
  reclassified into such a type, no obligation replaces the removed one, and
  edges on the removed obligation are dropped; no production reclassification
  targets such a type yet. A test keeps the observation-only kinds equal to
  `RETIRED_OBLIGATION_KINDS`, so a method list emptied by mistake fails.
- `pandoc-code`, its handler, cost, messages and translations are removed.
  `LOCAL_METHODS` loses one transitional entry, and its transitional subset and
  the transitional baseline go down to 16 methods.
- Older manifests and checkpoints drop their `preserve-code-semantics`
  obligations, in any status, through the 0.3.37 migration.
- The payload builder still calls Docstruct `code_reflow`. That is #735 debt in
  the export, not a planned method.
- The pinned PDDL domain and description, SDK and Toolbox are unchanged.

## 0.3.41 — the #809 follow-ups: enforce-path tests and the frozen descriptions (#936, #937, #939)

- The core suite now plans a new document under `enforce` through `decide()`
  and the real `CatalogueFacts` projection, with a missing secondary provider
  and a missing required capability that change the selected method (#937).
- A legacy `observe` plan checkpoint is resumed, replanned and then replaced:
  the replan keeps the assumed method and the decision, the divergence warning
  is observed once, and a checkpoint stamped under `observe` is invalidated by
  the planning identity, so the next plan uses the current `enforce` snapshot
  (#939).
- `planning/domains/README.md` records the freeze policy for the versioned
  domain/description pairs: the shipped 2.4 description keeps the historical
  `observe` text, while the living docs describe current modes; a change ships
  a new domain version and a plan migration (#936). The domain-identity guard
  still pins every domain/description pair.

## 0.3.40 — the degradation report names only the calls the document makes (#859)

The optional-call report (`degraded_methods`, next to `optional`) is now
filtered by the document when the gate has its manifest. A method is listed
only when the document will make the missing call:
- `picture-description` crops a page only when a picture has one; a DOCX or
  HTML picture carries its own bytes (`_extract_picture_bytes` returns before
  rendering), and an already described picture is left out, so a DOCX reports
  nothing;
- `formula-recognizer` and `formula-region-classifier` skip a source that
  cannot be rendered. They also reuse a readable saved `region_crop`, and a
  pageless formula with no saved crop makes neither call; an unreadable saved
  crop falls through to a render;
- `table-enrichment` crops a table only when it is read from an image and not
  parsed from its own text, and reads `document.text.spans` for the tables it
  will mark — including the ones it reads first, whose new AST makes them
  markable — only in a PDF with `INLINE_MATH_DETECTION=fonts`;
- `inline-math-marker` reads the spans only in a PDF with the detection on and
  prose or a stale table to mark.
- `optional` is the same per-document list, so a method that makes no call
  appears with an empty list; `document_filtered: true` records that the report
  was filtered (the key is absent otherwise). `evaluate` without a manifest
  keeps the per-method report, omits the key and logs "may run degraded";
  `decide` always passes the manifest and logs "will run degraded".
- Each step owns the predicate behind its optional calls
  (`pictures_need_crop`, `tables_for_enrichment`, `formula_recognition_calls`,
  `formula_regions_need_render`, `inline_math_reads_spans`,
  `table_enrichment_reads_spans`), so the gate and the step cannot drift.
- The pinning test `test_the_report_is_per_method_not_per_document` is
  replaced by the DOCX, PDF and text-layer tests, with cases for the table
  read-then-mark order, the text backfill, the formula page/saved crop and the
  manifest-less wording.
## 0.3.39 — retire `rep-guard`: dual fusion no longer fails on a guarded page (#986)

In dual fusion mode, the fusion guards its merged blocks against repetition
loops with the two providers' page texts as references and records the tokens
it cut. That merge is an intermediate representation: a structured document
keeps the primary (or page-routed) extraction, and only a text-only manifest
adopts the guarded merge through `dual-provider-fusion`. The count produced a
`guard-repetition` obligation whose only method, `rep-guard`, guarded the
delivered text again **without references**. Since the references are the
providers' own texts, the fusion only cuts a loop the merge itself creates,
which is not in the delivered text. So `rep-guard` found nothing, failed,
escalated to human review and, the kind being critical, failed the job; or it
found a repetition the fusion had kept because a reference shows it, and cut
it to one copy.
- `guard-repetition` is now observation-only. `guard-repetition-detected` keeps
  the fusion's `tokens_cut`, worded as evidence about the intermediate merge,
  not about the delivered text, and no obligation is planned.
- `rep-guard`, its handler, cost, messages and translations are removed.
  `LOCAL_METHODS` loses one transitional entry, and its transitional subset and
  the transitional baseline go down to 17 methods.
- Older manifests and checkpoints drop their `guard-repetition` obligations, in
  any status, through the 0.3.37 migration (`manifest/retired.py`,
  `pipeline/retired_checkpoints.py`). A saved plan with one is migrated, with
  its recovery budgets kept.
- Not restored: a document or checkpoint where `rep-guard` already cut a
  legitimate repetition keeps that text (`metadata.repetition_guard` records
  only the count). Cached documents are not reprocessed automatically; bump
  `PROCESSING_MODEL_REVISION`, or re-submit the affected document, to extract it
  again. The general policy for Core behaviour changes and caches is #955.
- Loops present in a provider's own text are never cut in dual mode, because
  that text is their reference (#992). This is unchanged here, and `rep-guard` only
  reached it by coincidence.
- The Toolbox `document.text.guard_repetition@1` (A11yDevs/acessilia-toolbox#186)
  reproduces `rep-guard`, missing references included, and gets no consumer
  (A11yDevs/acessilia-toolbox#194). #981 is superseded.
- `tests/test_dual_repetition_guard.py` runs the real dual extraction, page
  routing on and off, with only the output of `merge_blocks` simulated. A
  merge-only loop is recorded and the job delivers; a repetition a reference
  justifies is delivered whole.
- The pinned PDDL domain and description, SDK and Toolbox are unchanged.

## 0.3.38 — content changes invalidate derived element results (#840)

An element's inline-math mark, MathML and speech now follow the content they
were computed from; a legacy `latex_normalized` from an older checkpoint is
dropped the same way. A handler that rewrites the text or table AST drops those
keys when the revision changed and keeps them when it did not; an unchanged
element therefore makes no new Toolbox or model call. The shared notification
lives in `acessilia_core.manifest.derived`, and the executor also applies it at
each step boundary, so a handler that forgets it cannot leave a stale result.
Formula conversions keep their document-variable invalidation. A prose element
or table whose inline-math mark any handler invalidates is flagged
`inline_math_stale`; reconciliation then creates a new `mark-inline-math`
obligation when a satisfied one covered its previous revision.

## 0.3.37 — retire the local `latex-normalizer` (#804)

The `latex-normalizer` method and its handler are removed instead of migrated
to the Toolbox: it only stored the formula LaTeX without delimiters in
`metadata.latex_normalized`, which no renderer, SDK or Toolbox code read, and
`mathml` and `latex-verbalizer` already strip the delimiters from their own
input. The detector still records `normalize-formula-detected`, but
`normalize-formula` plans no obligation.
- Output change: a delimited formula's canonical block no longer carries
  `metadata.latex_normalized`, which only passed through to it. Text, MathML,
  verbalization and the Toolbox calls are unchanged, with the conversions
  available or not (`tests/test_retired_checkpoint_upgrade.py`).
- Older manifest and enrichment checkpoints drop their `normalize-formula`
  obligations before planning. A plan checkpoint that still holds one is
  migrated, not reused: the job plans again from that checkpoint's manifest
  over the saved plan's selection, keeping and saving `replans`,
  `discoveries` and the admission deferrals. Its execution resumes only if the
  new plan is the same plan; otherwise the work of the saved plan runs again
  from its start (`pipeline/retired_checkpoints.py`).
- An execution checkpoint that resumes loses its retired obligations too.
- `LOCAL_METHODS` and the transitional baseline shrink by one method.
- `_log_availability` moved to `toolbox_gate.log_decision`. The pinned PDDL domain and description, SDK and Toolbox are unchanged;
the v2.4 description still lists the retired method until the next domain
version.

## 0.3.36 — admission signals for sizing the runner and the queue (#829)

The service can now size `QUEUE_MAX_CONCURRENT`, `MODEL_CALL_WORKERS` and
`MODEL_CALL_MAX_PENDING` from production counters instead of log inspection.
- `RunPorts.admission` carries an optional `AdmissionObserver`; the picture,
  table, formula-classification, formula-recognition and inspection methods
  report one deferred step with the number of targets when local admission
  rejects them. A run outside the service keeps the no-op observer.
- `_VisionRetryRunner` and `DataAgent` report an admission retry and its
  recovery through an optional method on the model-call runner. A runner that
  does not implement it is unaffected.
- The signals are reporting only: admission sizing, retries, caching, the
  PDDL domain and the Core–Toolbox contracts do not change. The service owns
  the process counters and the authenticated `GET /api/v1/metrics` surface
  ([ADR-0034](../../docs/adr/0034-model-call-admission-metrics.md)).
- The new `RunPorts` field has a default, so existing callers and tests keep
  working without changes.

## 0.3.35 — planned page normalization without local prediction (#948)

The detector emits one `normalize-text` assessment goal per supplied page cohort,
including clean prose, and no longer runs the local algorithm. Existing remote
multi-target acceptance supplies bounded batches and atomic page-level failure.
Selected pages, new discoveries, retargeting, old per-element checkpoints and
one-pass results have regressions. Core's detector import pin shrinks; SDK,
Toolbox and PDDL hashes stay unchanged. [ADR-0033](../../docs/adr/0033-page-normalization-goals.md)
records the semantic-unit decision; [qualification](../../docs/architecture/normalization-granularity.md)
reports real-plan gains and the explicit cost for clean/mixed pages.

Review corrections (#970–#972): synchronize paired observations during pruning,
keep logical goal ids stable, and deduplicate overlapping discoveries by assessed
text revision. Clean assessments are covered without `norm_fixed`; changed
input can create a fresh cohort. Messages distinguish assessed/changed counts.
Permanent whole-cohort failures preserve all targets and deliver non-cacheable
degradation warnings.

## 0.3.34 — explicit document-step predecessors (#865)

Document steps declare their shared-target causal predecessors. Registration
order validates those declarations without creating dependencies of its own.
Formula recognition declares classification; inline math declares picture
and table enrichment. Invalid registries fail before manifest mutation.
Ordinary obligation scopes, document-scope information waits,
closed-step history, DAG validation and the second edge pass are preserved.
The domain bundle and saved-plan hashes are unchanged. This prepares #948/#934;
it does not yet move workflow composition out of Python.

Review corrections: the individual API checks the supplied registered
declaration and reconciles incoming as well as outgoing managed edges (#966).
Critical failed producers block late consumers in both dependency scopes;
non-critical exhaustion still permits degradation and satisfied producers need
no new edges (#967). Regressions check graph validity and actual replan membership.

## 0.3.33 — validate resumed step order before provenance (#960)

Execution checkpoint acceptance also reuses the executor's existing consecutive
index and plan-length checks before recording reuse. Structurally valid step
models can still violate those rules; rejected resumes are not provenance.
The executor retains its own guards for direct callers. Regression cases cover
both out-of-order results and excess results without changing recovery policy.

## 0.3.32 — evidence of accepted checkpoint reuse (#944, #951)

`RunOutcome` exposes the run's observed canonical origin and accepted checkpoint
phases to its host, without persistence or service dependencies. Loading a
matching execution checkpoint is not reuse: the orchestrator marks it only after
validating its manifest/results and building `ExecutionResume`. Invalid media
configuration is also refused before provenance is marked. Accepted legacy
checkpoints retain the existing compatibility policy and are recorded once.
The SDK, Toolbox contracts and PDDL domain are unchanged.

## 0.3.31 — remote one-pass normalization (#929)

Review follow-up: normalization journal slots also bind endpoints and the
existing deployment revision (`PROCESSING_MODEL_REVISION` through execution
checkpoint options). Bump it when provider configuration changes at unchanged
id/version. Public batch construction, cancellation/publication and legacy
cache/checkpoint invalidation have dedicated regressions; the consumer report
documents upgrade/rollback and the frozen domain description as historical (#950).

`norm-fix` now uses `document.text.normalize@1` through SDK 0.7.1, after
Toolbox #174/#177. The Core preserves target selection, metadata and acceptance;
requests are bounded by target count and serialized UTF-8 bytes. Strict response
binding and a current-context check precede one atomic obligation update.
Existing job journals retain original batch identities across retry/restart;
there is no local algorithm fallback. The availability gate and processing
identity include the new provider. Historical differential references, real HTTP
qualification and limits are documented in the
[consumer report](../../docs/architecture/norm-fix-consumer.md). Cross-obligation
batching remains a separate planning decision (#948); other local methods remain
migration debt under #804. Shipped PDDL domain hashes are unchanged.

## 0.3.30 — local admission rejection reaches the planner as a retryable deferral (#828)

The document enrichment stages already recorded `admission_rejected` per
element, but the PDDL coordinator only saw generic failures or a successful
collective step. A full local model-call runner is operational capacity, not
provider health or a semantic result, and the planner can now tell it apart.
- `MethodResult.failure_kind` and `ExecutionStepResult.failure_kind` carry
  `admission_rejected` as a typed value. The execution-report schema is now
  `1.1.0`, with the optional field; reports without it still validate.
- The picture, table, formula-classification and formula-recognition methods
  return a failed result with that kind when any target was admission-rejected,
  instead of claiming the collective step completed.
- The executor records the step as `failed` with the typed kind, leaves the
  obligation `pending`, records no method attempt and asks for a replan. The
  same method stays available, so the replan retries it for the objects still
  pending within `max_replans`. A deferred action spends the failure recovery
  budget, not the discovery one; when it is spent, the open obligation follows
  the delivery policy (a critical one fails the job). The plan checkpoint
  records the deferred ids (`admission_deferred_ids`), so a plan replacement or
  resume keeps the budget; checkpoints before the field restore none. A closed
  runner stays an execution failure; provider unavailability, timeouts and
  insufficient answers keep their own policy of recording the method as tried
  and using the alternatives.
- A method that adds obligations before an admission rejection still has them
  selected, so the replan does not lose the work it discovered (#594).
- The rejection keeps the method eligible; it does not force the planner to
  choose it again, since changed availability, costs or goals can select another
  admissible method.
- Execution reports 1.0.0 remain readable as historical records; new reports
  use 1.1.0. A 0.3.29 core cannot read a 0.3.30 execution checkpoint with
  `failure_kind`, so rolling back discards the plan/execution checkpoints and
  starts fresh.
- Region and page inspection return the typed kind instead of a generic
  failure when the local runner rejects the call.
- The PDDL domain and the Core–Toolbox contracts do not change.

## 0.3.29 — the Toolbox catalogue is always the plan's input (#809)

The availability gate no longer has an `observe` mode. Since domain 2.4 the
catalogue snapshot reaches the planner as problem facts, so there is nothing
left for `observe` to withhold: the snapshot now decides what is offered in
every run. `TOOLBOX_AVAILABILITY_GATE` accepts `enforce` (the default) or
`off`; an unknown value, including a deployment still set to `observe`, uses
`enforce`.
- `enforce` keeps the previous fail-closed behaviour: without a readable
  catalogue, and past `TOOLBOX_CATALOG_STALE_SECONDS`, no method with Toolbox
  requirements is offered and the planner falls back to local methods or
  `human-review`.
- The gate itself only reports: it logs the methods the catalogue rules out
  and records the decision in `canonical_metadata.pddl_toolbox_availability`.
  The old `would remove` log line is gone.
- `off` remains as the emergency switch; it sends no catalogue facts, so every
  method runs as if the catalogue offered everything.
- A plan checkpoint keeps the decision it was built under. A job resumed from
  a plan built under `observe` keeps `offered: null` and its assumed facts, so
  its replans do not change; delete the plan checkpoint to replan under the
  snapshot.
- Tests cover the removed-mode fallback, the legacy checkpoint, the gate
  report and the options without an `observe` path. Docs, `.env.example`, the
  projection page and ADR-0029 follow. The shipped domain 2.4 description
  stays frozen because its hash binds saved plans; the living projection page
  states the current mode set.
- An unknown or obsolete gate value warns once per process and uses
  `enforce`; values are normalised, so `Off` still means `off`.
- The processing cache key is bumped to `v15`, so results cached by 0.3.28
  under `observe` are not replayed for the TTL.

## 0.3.27 — job goals survive plans that serve only part of them (#883)

An obligation's `selected` flag now keeps its meaning as a job goal throughout
execution. `NominalPlan.selected_obligations` defines the current plan's scope;
`complete-job` waits for that scope and goals discovered during execution.
The delivery check still judges every open job goal. The orchestrator no
longer restores goals after a run.
- An optional `deferred_reason` records `outside-plan` or
  `failure-budget-exhausted` on goals left out. Unsatisfied-obligation payloads
  include it when present; a later plan clears it when taking up the work.
- Old checkpoints without this field remain readable; cleared goals can be
  recovered only when the planning manifest still records them. Goals lost
  from both manifests cannot be inferred. Absent deferrals stay absent on
  the wire, preserving historical hashes and plan bindings; a real 0.3.26
  fixture verifies this boundary.
- Deferrals are recomputed at each replan decision, including an empty root
  set. Only otherwise replannable work excluded by the failure budget gets
  `failure-budget-exhausted`; `outside-plan` also covers exhausted/blocked
  work. Indirect satisfaction and selection clear obsolete reasons.
- The executor revalidates each plan's own scope even after an unchecked
  copy or mutation, and keeps the execution scope immutable.
- Tests cover partial plans, deferred delivery warnings and caching, later
  execution, removed goals, and resumption of current and old checkpoints.
- Contract decision: [ADR-0031](../../docs/adr/0031-job-goals-and-plan-selection.md).

## 0.3.28 — the combined dual-extraction failure contract is explicit (#700)

When both providers failed with provider failures, the core already raised
`ToolboxUnavailable` with both causes, but the message came from the SDK and
always said `No Toolbox endpoint available` — wrong when a cause was not
exclusively a timeout or unavailability (a contract violation, an unmapped HTTP
error such as 500, or a capability/catalog rejection). The SDK release that
carries #700 selects the generic `No Toolbox provider completed the request`
for those causes; this core release documents and tests the combined-failure
contract that uses that wording. The message does not assert that the provider
executed the capability; the typed causes keep that distinction.
- The core extractor documents the permanent-failure contract: a permanent
  primary (unsupported media, invalid input, authentication) fails before the
  secondary is attempted; a permanent secondary with a failed primary is raised
  as its own typed error, with the primary's failure as its cause; otherwise
  `ToolboxUnavailable` carries both.
- Tests pin the two mixed orders (contract violation and timeout in either
  direction, plus an unmapped HTTP 500 against a timeout) to the same error
  type/message, the both-contract case, the unchanged wording for connectivity-
  only failures, and the three permanent secondary types.

## 0.3.26 — a contract violation is a provider failure in dual mode (#699)

The core extractor and the SDK fusion classified a client-raised
`ToolboxContractViolation` differently: the transport's rejection (HTTP 422,
invalid JSON, a non-`succeeded` status) was job-fatal in dual mode, while the
SDK's `extract_dual_fused` degraded to the other provider. The exception is
about the provider's answer to this document, not about the document itself,
so another provider may answer it correctly.
- `_provider_failure` now includes `ToolboxContractViolation`, whether the
  transport or the core's envelope validation raised it. In dual mode an
  invalid primary hands over to the secondary, an invalid secondary keeps the
  complete primary, and two provider failures raise `ToolboxUnavailable` with
  both causes instead of the secondary's error with the primary as its cause.
- The non-provider failures that remain permanent include unsupported media,
  invalid input, authentication, `ToolboxArtifactNotFound` and capability
  errors. From the primary they still fail the job; from the secondary they
  degrade when the primary's result is in hand.
- Tests: a client-raised contract violation in single mode (raises), dual
  mode (degrades, or raises `ToolboxUnavailable` when both providers reject),
  and in presentation mode and with identical providers (still raises); the
  envelope-validation cases now pin the shared classification too.
- The docs (`docs/toolbox_integration.md` and `.pt-br.md`) and the extractor
  and SDK fusion docstrings state the shared classification.

## 0.3.25 — a failed re-description does not un-describe a picture (#681)

`_fold_picture_description` kept a branch for an answer with no text that no
production path can produce: `VisionOutput` rejects an empty description or
formula LaTeX, the salvage path keeps 40 characters, truncation appends its
notice, and the region cache validates on read. The branch, its
`empty_description` reason, its entry in the retry set and its log message are
gone. A failed re-description of a picture that already holds a fold's answer
now leaves that answer certified and records no failure, so the element is
never reported as described and failed at once; a picture the extractor gave
text to keeps it and records the reason.
- The `empty_description` retry entry is removed; an empty answer becomes
  `model_failed` through the output contract, as any failure without an
  answer.
- Tests: an answered picture re-asked without its completion flag and with a
  failed attempt stays described with its text and vision fields; a failed
  call keeps the extractor's text; the empty-answer fixtures are gone.
- Docs: `toolbox_integration` (EN/PT), `.env.example`, the settings field and
  the log-message comment no longer describe the removed retry entry.

## 0.3.24 — a page routed to the secondary provider gets its primary-only text back (#887)

`rescue-omitted-block` (#236) was emitted only for a page whose fusion
stats counted a dropped primary block (`dropped-docling-*`). The rescue
exists for the pages the router takes from the secondary provider, which
lose every primary block the secondary did not extract; but the differ runs
with `min_len=0`, so a legitimate primary-only block is counted
`unilateral-docling`, never dropped. Such a page lost that text, silently,
in every release.
- The detector now also asks for the rescue on a page routed to the
  secondary (`route: mineru`, the differ's name for the secondary side) with
  `unilateral-docling` blocks (`_primary_blocks_lost`). The handler's own
  filter (`_omitted`) still decides which block comes back: legitimate text
  the page does not carry.
- A rescued block is added during the plan, so it gets the inline math on
  the replan (M4b) and invalidates the formula conversions made before it.
- The rescue's filter (`_omitted`) matched a text the page already carries
  only from 8 characters on (`is_duplicate`): a shorter primary block the
  secondary had merged into a longer one (`Fig. 2`, `Note 1`) came back
  twice. A short text is now matched as whole words, case and spacing
  folded (#891 review).
- Tests: the detector on a routed page with and without primary-only blocks
  and on a page that kept the primary; the differential case
  `dual-provider` now rescues `See the cart at $v_0$.` on its routed page,
  with its inline math, and the references declare it.

## 0.3.23 — a same-type retarget under the same id is a change (#843)

M0 (#832) skipped a plan step whose obligation changed under its id, but
compared only the kind, the types of the targets and the admissible methods:
the target ids were left out so that a split or a join, which remaps every
obligation's targets during the execution (`handlers/structure.py`), would
not ask for a replan on every split. So a retarget that kept the types (one
table swapped for another) ran the step the plan was not made for.
- `remap_references` now records each split's and join's mapping on the
  working manifest (a private attribute, not part of the schema), in order.
  The executor composes them over the planned target ids and compares the
  result with the current targets (`_retargeted`): a split or a join alone
  is not a change and spends no discovery replan; anything else is,
  whatever it looks like (an element swapped in or added, new or
  pre-existing, one dropped without a join, a retarget made along with a
  join). A split then a join composes, and an id freed and reused within
  the execution is not taken for a pre-existing element.
- The execution checkpoint saves the record (`remaps`), so a resume tells a
  split from a retarget too; a checkpoint from before 0.3.23 has none, and
  a split before it costs one replan.
- `_Applicability` is a named tuple (kind, types, targets).
- The id policy is unchanged.
- Tests: a split and a join through the real `replace_elements` and
  `remap_references`, a split then a join, a freed id reused, and a resume
  after a split run the step; a same-type swap, a pre-existing or new
  element added, a drop then a retarget, a join with an addition, and a
  resume after a retarget make it stale; the orchestrator replans a
  retarget and runs it on its new target, and a split costs no replan.

## 0.3.22 — a discovery is served after the failure budget is spent (#842)

A run with a failed step and a discovery was a failure replan, so with
`max_replans` spent the loop stopped, and a critical obligation the run
found failed the job because of an independent, non-critical failure.
- With `max_replans` spent, such a run is now a discovery replan, within
  `max_discovery_replans` and the signature guard, for the work no failure
  touches only (`_discovered_roots`: never tried, with no open, tried
  obligation among its dependencies). The failed obligations and their
  dependents are left out of that round and of every later one, so their
  alternatives never run; the discovery budget is no way around the failure
  one. `_replan_allowed` became `_replan_kind` (`failure`, `discovery` or
  stop); the counters and the signature are saved with the plan as before.
- **Left out is not cancelled** (#882 review). The executor selects only the
  plan's obligations, so a discovery plan unselected the failed work it left
  out, and the delivery check no longer saw it: a critical failure was
  delivered in silence, a refinement with no warning and cached. After every
  run, `_run_plan` now selects again the goals the plan left out
  (`_restore_goals`: the planning manifest's selected, unsatisfied
  obligations, which the plan checkpoint saves, so a resume keeps them). A
  goal the run removed or satisfied is not brought back.
- `_discovered_roots` visits each obligation once; `_replan_kind` returns a
  `Literal`.
- Tests (`test_discovery_after_failure_budget.py`): a refinement left out is
  reported with a warning and no cache; a critical failure, or a critical
  dependent never tried, fails the job after the discovery is served; a
  budget spent in an earlier round; the roots at any depth with real
  attempts; a resume inside the discovery plan keeps the goals and the
  counters; a discovery that depends on the failed work still fails the job;
  the kinds on their own.

## 0.3.21 — the delivered manifest is validated (#844)

The replan loop revalidated the obligation graph (references and DAG) only
before a replan (#832, M0). A run that completed without one delivered what
a handler left: a satisfied obligation pointing at an obligation it removed
reached the payload, and an exhausted dependent (no method left, so no
replan) failed with the unsatisfied summary instead of the cause.
- `_check_unsatisfied` first runs `validate_delivered_manifest`, whatever the
  run's status, dry runs included: the round trip a resume makes
  (`ProcessingManifest.model_validate`), so a run never delivers what its own
  resume would reject. Besides the references and the DAG, it checks the
  satisfied obligations' predecessors and the summary counts. It fails with
  the manifest's message; a valid manifest is delivered as before.
- A test fixture that added a page without its count
  (`test_unstructured_pages.py`) is fixed.
- Tests: a satisfied and an exhausted dependent of a removed obligation, a
  cycle, a satisfied obligation waiting for an exhausted one, a removal that
  rewires its dependent (with what is delivered), and a dry run.

## 0.3.20 — the prose's inline math is a planned action (#640, M4b)

Until 0.3.19 the orchestrator marked the prose's inline math before
planning, and again in a pass after execution over the blocks the plan added
(#599). Now a PDF with prose to mark gets one `mark-inline-math` obligation,
satisfied by the `inline-math-marker` method, which finds each run of math
from the text layer's fonts and writes it as `$…$`, with the run's text-span
reader. Every enrichment step but the pictures' preparation now runs inside
the plan.
- **The pass after execution is gone.** A block the plan adds (a
  `rescue-omitted` paragraph) gets the step through the reconciliation. A run
  that completed and left work for the document steps replans for it, as a
  discovery, its completed job reopened for that replan. This trigger serves
  every document step, not only the inline math. A table adopted from the
  secondary provider is flagged `inline_math_stale` where its cells change,
  and the step marks it again.
- **The formula conversions wait for it.** `verbalize-formula` and
  `normalize-formula` read the variables the prose's marks give, so they
  depend on `mark-inline-math` although they share no element: a
  `DocumentStep` can declare `waiting_kinds`, a minimal declared dependency
  (declaring predecessors in general is #865). When the step marks a block
  after a conversion already ran (a replan), it drops that conversion, so
  the canonical build redoes it with the final variables. Before any
  conversion ran, nothing is dropped, so a conversion the extractor gave
  stays.
- It comes last in `DOCUMENT_STEPS`: it shares a paragraph with the
  descriptions (a mostly visual document) and a stale table with the table
  enrichment, and runs after both.
- The step is non-critical: a block left without its marks keeps the
  extractor's text, as with the detection off. It is `transitional` (the
  detection runs in the core, `docstruct`), with `document.text.spans` as
  an optional call (#848). With the detection off, or another medium, it
  changes nothing; its message names the detection (`fonts`, `off`,
  `unavailable`).
- Before planning the run only prepares the pictures, with no progress
  message of its own; each method announces its step inside the plan.
- Tests: the obligation and its targets, the conversions waiting for it
  (also under Fast Downward), the method and its message, the invalidation
  only after a conversion, a stale table, a completed run with an added
  block (replanned) or with nothing new, the restored block
  through `execute`, and the optional `document.text.spans`.
- **From the #867 review:**
  - A job is reopened only once its replan is allowed. With the discovery
    budget spent, the work a completed run left is judged as for any run: a
    critical obligation fails the job instead of shipping silently, and a
    refinement leaves a warning while the job stays completed.
  - A table flagged stale again after the step marked it joins a new
    obligation (`DocumentStep.renewed`); an exhausted one still covers it.
  - A prose block without boxes that already carries `$…$` (a rescued
    paragraph) joins the step, which weighs it for the invalidation, as the
    pass of #599 did; with the detection off, the step is planned for that
    too.
  - An exhausted `mark-inline-math` no longer holds back the conversions
    that waited for it (`DocumentStep.critical=False`).
  - The detection status of both steps comes from one helper
    (`inline_math_detection_status`), and the docs (ADR-0011,
    `workflow-actions`, the inventory) describe the planned step.

## 0.3.19 — the formula region classification is a planned action (#640, M4a)

Until 0.3.18 the orchestrator checked the extractor's formula labels before
planning. Now a document with formula regions to check gets one
`classify-formula-regions` obligation, satisfied by the
`formula-region-classifier` method, which runs the same step inside the
plan: the vision model asks whether each formula crop without LaTeX holds
mathematics, a drawing, or nothing it can tell, with its concurrency, the
run's breaker and region cache.
- **Document-level,** like M1–M3, not one per region as first proposed. It
  targets, in a source that can be rendered, the formulas without LaTeX
  markup that no classification has decided. The selection and the
  execution share `formulas_needing_classification`. An element the
  descriptions turned into a formula (a picture, or a placeholder visual of
  a mostly visual document) is not classified: the descriptions ran after it
  before planning, so it never was, and a second answer could read it as a
  drawing and drop the formula they gave. A classification that got no
  answer (`unclassified`) is tried again when the step runs again, like the
  other composite steps; `math` and `unresolved` are decisions.
- **It shares the formulas with the formula LaTeX (M3),** which must come
  after it. `DOCUMENT_STEPS` lists the classification first, so
  `recognize-formulas` depends on `classify-formula-regions` for the formulas
  they share, as do the formulas' own obligations. The policy between the
  document steps is now: two steps share elements only when the first must
  run before the second, in `DOCUMENT_STEPS` order.
- **Fix:** `reconcile_document_steps` reconciles the edges once more after
  every step's obligations exist. A step's pass links only the obligations
  that exist then, so the recognition's edge to the classification, created
  in a later pass, waited for the next reconciliation, and the first plan
  could run them in either order.
- **It changes obligations.** A drawing becomes a described picture (its
  formula obligations replaced by `describe-image`); an uncertain region
  goes to human review (`verbalize-formula` keeps only `human-review`,
  `normalize-formula` is dropped). The executor skips the changed steps and
  replans (M0).
- The method's message counts the regions found to be mathematics, the
  drawings, the ones sent to human review, the ones decided before this
  attempt (a resumed step), and the reason of each one left unclassified.
  The step announces itself with its own message,
  `STAGE_CLASSIFYING_FORMULA_REGIONS`. Each classified region is saved into the execution
  checkpoint (#836). It is `transitional` (its model call is the core's
  `VisionAgent`), with `pdf.render` as an optional call (#848).
- Before planning the run now only prepares the pictures and marks the
  prose's inline math, announced as `STAGE_MARKING_INLINE_MATH` (new).
- M4 is split in two pull requests: the prose's inline math (M4b) follows.
- Tests: the obligation and its targets, the order with the recognition
  (also under Fast Downward), the method's message, a drawing and an
  uncertain region in the executor and end to end, a placeholder read as a
  formula end to end (not classified again), a crash mid-step and a crash
  after the classification changed obligations, the optional `pdf.render`,
  and a differential test of the elements before and after.

## 0.3.18 — the downscale plan comes from the SDK (#636)

The vision payload's context recovery no longer repeats the SDK's rule for
when downscaling is worth it. `toolbox/vision_payload` now asks
`acessilia_sdk.toolbox.clients.pdf.plan_downscale` — the same pure decision the
SDK's `downscale_image` executes — so the core skips exactly the images the
render would not shrink, before it builds a client. Behaviour is unchanged: an
invalid `scale`, unknown bytes and an unshrinkable image still return `None`
without touching the Toolbox, and a Toolbox failure still returns `None` after
closing the client. The core no longer imports `docstruct.imaging`, and it now
requires SDK 0.7.

## 0.3.17 — checkpoints inside a composite action (#836)

The picture descriptions (M1), the formula LaTeX (M3) and the table
enrichment (M2) are each one planned action over many elements. To the
planner each is atomic; its persistence no longer is. Until now a crash in
the middle of one resumed the whole step, paying again the model calls of
the objects it had finished. Now:
- **After each finished object** the method saves the manifest it is
  enriching into the run's execution checkpoint, as `step_progress` next to
  the last finished step: the stage's `on_progress`, coalesced as before
  planning (one write at a time, the latest manifest), serialized on the
  stage's event loop. It goes through `RunServices.step_checkpoint`, which
  the orchestrator sets to its execution checkpoint; no new checkpoint phase.
- **A resumed execution of the same plan** starts that step again from it
  (`resumed_manifest`), and the step's per-object gates skip what was done:
  a described picture, a read table, a recognized formula. The progress of a
  step the plan does not run next is never used, and the next finished step
  drops it.
- **What the interrupted step found is kept.** The obligations its finished
  objects added (a picture read as a formula gets `verbalize-formula`) are
  selected on the restore, as the executor does once a handler returns, so
  the replan plans them; otherwise a resumed job could finish without them.
  This also covers a crash after the handler returned, before its step's
  checkpoint was written.
- **A second crash keeps the resumed progress.** A resumed run's execution
  checkpoint starts from the snapshot it resumed, so its first step's
  progress is saved too.
- The collective recovery (one breaker, one retry pass) and the progress
  messages (`RunServices.progress`) are unchanged.
- Tests: crashes mid-step on pictures, many tables and formulas resume
  with only what the saved progress left (which object the crash hits
  depends on timing, so the tests check that contract, not a fixed list); a
  second crash in the same step; a crash after a picture was read as a
  formula, mid-step and between the handler and its step's checkpoint.

## 0.3.16 — optional Toolbox capabilities (#848)

A method's Toolbox calls are now of three kinds:
- **required** (`METHOD_TOOLBOX_REQUIREMENTS`): missing one rules the method
  out, as before;
- **optional** (`METHOD_OPTIONAL_CAPABILITIES`, new): missing one degrades
  the method per element, so it never rules the method out;
- none: the method runs in the core alone.

`picture-description` (`pdf.render`), `formula-recognizer`
(`math.recognize`, `pdf.render`) and `table-enrichment` (`pdf.render`,
`document.text.spans`) declare their optional calls; until now the gate did
not record them at all. A snapshot that lacks one reports the method under
`degraded_methods`, next to `optional`, in the availability metadata the
output carries and in a log warning, in `observe` and in `enforce` alike. The
catalogue facts and the plan do not change, and the methods degrade as
before. Without a snapshot nothing is reported degraded (`catalog_error`
says why). A document whose only Toolbox calls are optional now has its
catalogue read. A plan checkpoint from before restores no optional calls.
Where a method lives (`LOCAL_METHODS`' role) stays a separate dimension.
- The report is per method, not per document: a method is listed when the
  catalogue lacks an optional call it *may* make, even if this document
  never makes it (a DOCX picture carries its bytes). The log says "may run
  degraded"; reporting only the real degradations is #859.
- **Fix:** required and optional calls resolve an empty provider setting to
  the registry default, as the client does. Under `enforce`, an empty
  `TOOLBOX_PDF_PROVIDER` used to rule out a method the client runs.
- `evaluate` reads its `methods` once, so a generator no longer loses the
  required checks.
- `docs/toolbox_integration.md` (EN/PT) explains where to declare a call.

## 0.3.15 — the formula LaTeX is a planned action (#640, M3, #846)

Until 0.3.14 the orchestrator read the formulas' LaTeX before planning. Now a
document with formulas to recognize, or equation labels to separate, gets
one `recognize-formulas` obligation, satisfied by the `formula-recognizer`
method, which runs the same step inside the plan: it separates the equation
labels, then reads the LaTeX of the formulas without it, `math.recognize`
first and the vision model as the fallback, with its concurrency, the run's
breaker and region cache.
- **One obligation for the document,** like the pictures (M1) and the
  tables (M2), and not one per formula as first proposed: the step shares
  one breaker, one `math.recognize` probe per obligation (a second one,
  for formulas found during the plan, probes again) and its concurrency
  across the document. It targets the formulas with a label to separate and, in a
  source that can be rendered, the ones without LaTeX that no recognition
  has recorded. `verbalize-formula` and `normalize-formula` depend on it, as
  do the page obligations of a page with a formula. It is the third
  `DocumentStep`, and shares no element with the other two.
- **The gap of M1 is closed (#846).** A picture the descriptions read as a
  formula gets the step on the replan, through the reconciliation, so its
  `verbalize-formula` sees the equation label separated, as before planning
  until 0.3.13. The test that pinned the gap is inverted:
  `test_a_picture_read_as_a_formula_gets_the_formula_steps`. The scope is
  what the step did: a formula whose model text has no LaTeX markup is read
  by `math.recognize` before its verbalization; LaTeX the model already
  gave is not read again (an independent second reading is #852).
- **One policy for selection and execution.** The obligation's targets and
  the step's work share `formulas_needing_number_separation` and
  `formulas_needing_recognition`, so a formula selected only to separate
  its label is not read again, nor its recognition record overwritten.
- **It can change obligations.** A formula the vision fallback reads as a
  picture becomes one, so its formula obligations are replaced by a
  `describe-image`; the executor skips them and replans (M0).
- The method succeeds when the step ran for every formula of the
  obligation; one left without LaTeX keeps its text and its reason
  (`formula_recognition_failure`). Its message counts the formulas
  recognized per method, the labels separated, the ones read as pictures,
  and the reason of each one left. The step announces itself once (the
  method; the stage no longer repeats `STAGE_ENRICHING_FORMULAS`). A formula
  whose crop could not be made now records why (`crop_unavailable`, which
  the delivered warnings count like a picture's and keeps the run out of
  the cache, or `no_page`), instead of being left unchanged in silence.
- The three document steps share no element, so their order is the
  planner's tie-break; under a partial provider outage, the one that runs
  first spends the shared breaker's budget first (#853).
- `formula-recognizer` is `transitional` in `LOCAL_METHODS` (its fallback is
  the core's `VisionAgent`) and declares no Toolbox requirement:
  `math.recognize` degrades to the fallback and `pdf.render` per formula
  (#848).
- Before planning the run now classifies formula regions, prepares the
  pictures and marks prose inline math. An enrichment checkpoint from 0.3.14
  read its formulas already and gets no obligation.
- Tests: the obligation and its targets, the plan order (also under Fast
  Downward), the method's message and scope, a formula read as a picture,
  the end-to-end picture → formula → label → verbalization, and a
  differential test of the elements before and after the migration.

## 0.3.14 — the picture descriptions are a planned action (#640, M1)

Until 0.3.13 the orchestrator described the pictures before planning. Now a
document with pictures to describe gets one `describe-images` obligation,
satisfied by the `picture-description` method, which runs the same step
inside the plan: the vision model, with its concurrency, the run's breaker
and region cache, one retry pass, and the ownership annotation again after
the descriptions.
- **One obligation for the document.** It targets the pictures not described
  yet; without pictures, in a mostly visual document, its placeholder
  visuals, or the first element of a one-page one, as the step chose them,
  but never a formula or a table: the candidates and the elements the step
  keeps share one test (`is_describable`), so it never takes one it would
  then drop, and never retypes a formula or a table as a picture. The two
  document steps share no element, so neither depends on the other; as a
  guard, the edges between them follow `DOCUMENT_STEPS` (a step's may depend
  on an earlier step's, never on a later one's), so they make no cycle.
  The method describes its obligation's targets still describable and not
  described, whatever the candidates are when it runs, so it never succeeds
  without trying them; a target another step now reads is reported as
  `not_describable`.
  Each picture's `describe-image` keeps `vision-description`, which checks
  the result, and depends on it, as do the page obligations of a page with a
  picture. The only alternative is `human-review`. The method succeeds when
  the step ran for every picture; a picture left undescribed keeps its
  reason (`vision_failure_reason`), and its `describe-image` validates it.
  Its message counts the pictures described, read as formulas, already
  described, and the reason of each one left.
- **It changes obligations while the plan runs.** A picture the model reads
  as a formula becomes a formula, so its `describe-image` is replaced by
  `verbalize-formula`; a placeholder visual it describes becomes a picture
  with a `describe-image`. The executor skips the replaced step and replans
  for the new ones, within `max_discovery_replans` (M0).
- **What stays before planning.** What derives from the media inspection: the
  injected full-page picture and the first ownership annotation
  (`_prepare_pictures`), so the plan's obligations include the injected
  picture's. The method annotates again with the inspection the orchestrator
  gives the run's services (`RunServices.media_inspection`; recording the
  facts it needs in the manifest is #847), and does not inject the
  full-page picture again. The progress
  message before planning is now the formulas' (`STAGE_ENRICHING_FORMULAS`);
  the method announces the descriptions inside the plan.
- **One rule for both document steps.** The rules of 0.3.13 for the table
  enrichment (cover, drop the lost targets, reconcile the edges, select a new
  obligation before a replan) move to `pipeline/document_obligations.py` and
  hold for both steps (`DocumentStep`, `reconcile_document_steps`).
  `add_table_enrichment_obligation` and the table constants keep their names.
- **Known gap until M3.** The formula LaTeX step runs before planning, so it
  no longer sees a picture the model reads as a formula: that formula keeps
  the model's LaTeX, without the recognizer's second reading or the
  separation of its equation number. M3 (#846) makes the recognition the
  formula's own obligation; closing the gap is a condition of the 0.3.0
  release, and a test pins it, failing once M3 closes it.
- A manifest whose pictures are all described, such as an enrichment
  checkpoint from 0.3.13, gets no `describe-images`, so a resume describes
  nothing again before the first plan; a replan's reconciliation gives its
  pictures left undescribed one obligation, tried in the replan the run
  makes anyway. The candidates are chosen before the described ones are
  left out, so a document whose pictures are all described no longer moves
  on to its placeholder visuals, as the step did on a resume.
- `picture-description` is `transitional` in `LOCAL_METHODS` (its model call
  is the core's `VisionAgent`) and declares no Toolbox requirement: its
  `pdf.render` crop is per picture and degrades to `crop_unavailable`.
- Tests: the obligation, the plan order (also under Fast Downward), the
  method's scope and message, a picture read as a formula replanned end to
  end, the resume of a 0.3.13 checkpoint, and a differential test of the
  elements before and after the migration.

## 0.3.13 — the executor handles obligations an execution changes (#832, M0 of #640)

A reclassification during the plan, such as a picture the vision model reads
as a formula, removes the element's old obligations and adds new ones. The
executor already selected the added ones (#594). Now it also handles the
rest, so M1 (the picture descriptions as a planned action) can follow:
- **Skipped, not failed.** The step of an obligation this execution removed
  or replaced is `skipped`, with the reason (`EXE_OBLIGATION_REMOVED`). So is
  the step of an obligation that now depends on an open obligation this plan
  does not run before it: one found during the execution, or one planned and
  not run yet (`EXE_OBLIGATION_WAITS_FOR_OPEN`). The replan orders the two.
  `complete-job` is `skipped`, no longer `failed`, while every open
  obligation was found or deferred by this execution
  (`EXE_DISCOVERED_OBLIGATIONS_OPEN`, which names them by kind). One the plan
  ran and left open is still a failure.
- **Stale under the same id.** A step whose obligation changed under its id
  (another kind, targets of other types, or the step's method no longer
  admissible) is `skipped` too (`EXE_OBLIGATION_CHANGED`), and the replan
  decides again. A retarget that keeps the types (a split or a join) is not
  a change.
- **A removal rewires.** A handler that removes an obligation must rewire
  its dependents to the replacement, as the reconciliation does; the
  manifest refuses a dangling dependency. The executor reports one left
  dangling by name (`EXE_DEPENDENCY_REMOVED`) instead of a `KeyError`. Before
  the discovery guard reads the state, the orchestrator rechecks the
  obligation references and the DAG of the manifest the run changed, so a
  dangling reference a handler left anywhere in the graph fails the job with
  the manifest's message instead of a `KeyError` from the guard. The
  messages of the graph checks (unknown targets, dependencies and artifacts,
  a self-dependency, a cycle) follow the locale, like the executor's.
- `skipped` was already a step status of the execution report, so the
  contract does not change. A run where only obligations changed has no
  `failed` step.
- **Its own bound.** After a run without a failed step, the orchestrator
  replans with its own bound, `max_discovery_replans`, apart from
  `max_replans`, which keeps counting failures. It is a constructor option
  (negative values count as 0), set by the service from
  `PDDL_MAX_DISCOVERY_REPLANS` (default 3). A value other than the default
  enters the checkpoint and cache identities, so the default keeps those of
  0.3.12. It stops when a replan would start from the planning state the
  previous one started from (`planning_signature`, taken after the
  reconciliation: targets, dependencies, statuses and tried methods, not
  only ids). The count and the signature are saved with the plan checkpoint
  (`discoveries`, `previous_signature`) and restored on resume; a
  checkpoint without them resumes as before.
- **A failure takes precedence.** A run with a failed step and a discovery
  is a failure replan, so the discovery budget never bypasses
  `max_replans`. With it spent, a critical obligation left open fails the
  job. Serving the discovery without retrying the failed work is #842.
- **Document-level obligations reconciled.** `add_table_enrichment_obligation`
  also runs before each replan:
  - a new table joins the open enrichment, or gets a new one
    (`obligation-enrich-tables-2`) when the existing ones are closed:
    satisfied, or exhausted (`failed`), which is not planned again. Before a
    replan the new one is selected, so the replan schedules it;
  - an enrichment drops the tables the document lost, and one left without
    tables is removed with the dependencies on it (`target_ids` cannot be
    empty);
  - every open obligation whose targets include a table depends on that
    table's open enrichment, and an edge to an enrichment, open or closed,
    that no longer shares a table with it is dropped. That is a rule on
    targets instead of the list of 0.3.12: besides `linearize-table` and
    `select-table-source`, it orders the page obligations of a page with a
    table after the reading, as in 0.3.11, at the cost of serializing them
    behind it. An edge to a closed one stays while the target that justified
    it does, so an exhausted enrichment does not block a dependency that was
    retargeted to another table.
- **The table enrichment keeps to its targets.** `_tables_to_read`,
  `_enrich_table_structures` and `_mark_table_inline_math` take `targets`,
  so a second enrichment reads and marks only its own tables, and its
  message counts only them.
- `_plan_progress` and `_thread_status` move to `pipeline/progress.py`.

## 0.3.12 — the table enrichment is a planned action (#640, M2)

The two table steps that ran before planning move into the plan
(`docs/architecture/workflow-actions.md`):
- reading the tables without a usable structure, or garbled ones, with the
  `DataAgent`;
- marking their cells' inline math from the text layer.

A document with tables gets one `enrich-tables` obligation, which targets all
its tables, satisfied by the `table-enrichment` method. That method runs both
steps as before: one breaker, one retry pass and one text-span reader for the
whole document. The tables' `linearize-table` and, in dual mode,
`select-table-source` obligations depend on it, so the plan reads before it
linearizes or chooses a source, as before. A per-table method was ruled out:
it would wait the retry pass once per failing table and lose the recovery of
the tables read after the breaker opened.

- `RunPorts.services` (`RunServices`) holds the infrastructure a run's stages
  and methods share, one run of one document: `run_breaker`, `run_text_spans`
  and `progress`. The text-span reader keeps no manifest; a step that cannot
  read the text layer records `inline_math_detection = unavailable` on the
  manifest it enriches, the executor's copy included.
- **What the method's result means:** the collective attempt ran. Each table
  keeps its own outcome (`table_read_failure`: `model_failed`,
  `admission_rejected`, `crop_unavailable`), and its `linearize-table`
  validates it. The message reports how many tables needed a reading, how
  many got a structure, what was left and why, and the inline math status
  (`fonts`, `unavailable` or `off`). An admission rejection (#590) is kept and
  still spares the breaker inside the plan.
- `table-enrichment` is `transitional` in `LOCAL_METHODS`: the same
  computation, moved. Its Toolbox calls are conditional, so they are not
  requirements.
- A location label over more than five pages gives the count and the span
  ("12 pages, from 1 to 12"), so the step over every table does not list
  them all.
- A Fast Downward fixture case checks the new order under both planners.

What changes, observably:
- The progress stays: inside the plan the method reports "Enriching the
  tables with OCR" and "Recognizing table N of M" through the run's
  `RunServices.progress`, after the executor's own step message.
- For a document with tables, the plan has one more step, and its
  `problem_sha256` and `plan_id` change.
- The manifest checkpoint is saved after the four enrichment steps before
  planning, not six. Inside the plan the execution checkpoint covers the step
  as a whole, so a crash in the middle of it reads again the tables it had
  already read in that attempt (follow-up: #836).
- A step that raises no longer fails the job at once. Like any method, it
  records a failed attempt, the planner replans with `human-review`, and the
  job then fails on that critical obligation (with `PDDL_MAX_REPLANS`, one
  more execution).
- A job resumed from a 0.3.11 enrichment checkpoint already has its tables
  enriched and gets no obligation; one resumed from an earlier phase gets it.

The picture descriptions (M1) wait for an executor preparation (M0): a
description can retype a picture as a formula, which removes an obligation
while the plan runs.

## 0.3.11 — catalogue facts bound to the exact capability version

The requirement facts name each capability at the exact contract version the
SDK client calls, `capability_id@version` (for example `math.convert@1`, PDDL
symbol `math-convert-1`). That is also the version the catalogue check requires
(#640, PR 2). `toolbox_gate.capability_ref` builds the reference from the SDK
registry; a capability outside the allowlist keeps its bare id.

The plan steps do not change, in `observe` or `enforce`. The problem of a
document with Toolbox methods names the versions, so its `problem_sha256` and
`plan_id` change. A resumed job keeps the plan checkpoint it has, and that
checkpoint's unversioned requirements stay as they are for its replans.

`observe` stays the default; removing it is a later step, once production logs
show no false "would remove" (#809).

## 0.3.10 — the formula methods declare their Toolbox requirements

`mathml` and `latex-verbalizer` call the Toolbox (`math.convert` and
`math.verbalize`, through the math transform provider), but they were missing
from `METHOD_TOOLBOX_REQUIREMENTS`, so the availability gate never checked them
(#789). They are declared now:
- in `observe` the plan steps do not change. The problem of a document with
  formula obligations gains their `requires` facts, so its `problem_sha256` and
  `plan_id` change; a resumed job keeps the plan checkpoint it has;
- in `enforce`, a catalogue without them rules both methods out: a
  `verbalize-formula` obligation falls back to `human-review`, and a
  `normalize-formula` one to `latex-normalizer`.

Every other method without Toolbox requirements is classified in
`planning/toolbox_gate.py`:
- `LOCAL_METHODS` maps each one to a role and a reason. The roles are
  `transitional` (document computation still in the core, which ADR-0028 moves
  to the Toolbox, #804), `validation` (checks work done before planning) and
  `symbolic` (`human-review`);
- `NEVER_AVAILABLE_METHODS` holds `table-specialist`, which has a cost but no
  handler.

Tests fail for a method, with a cost or a handler, that is neither declared nor
classified, and the transitional set only shrinks.

## 0.3.9 — the Toolbox catalogue as planning facts (domain 2.4)

ADR-0029 makes capability and provider availability predicates of the
planning problem (#640, PR 1). The PDDL domain goes to **2.4**:
- `capability` and `provider` types;
- `(requires m c p)` and `(offered c p)` facts;
- a derived `(runnable m)`: the method is `available` (the core has a
  handler) and the catalogue offers every requirement.

`execute-obligation` now needs `runnable` instead of `available`. Domain 2.3
stays shipped.

`PddlProblemCompiler.compile`, `PlannerAgent` and `PlanningProblem` take a
`catalogue` (`CatalogueFacts`). The availability gate builds it from the
catalogue snapshot (`AvailabilityDecision.catalogue_facts()`):
- in `observe`, every requirement is offered, so the catalogue is visible in
  the problem and the plans do not change. These facts are assumed, not
  observed: the gate metadata says `offered_source: assumed` and lists the
  methods the snapshot rules out (`assumed_runnable_methods`); `off` adds no
  catalogue facts;
- in `enforce`, the snapshot decides what is offered, and without a snapshot
  nothing is (fail closed). The gate no longer excludes methods by name
  (`unavailable_methods` is empty), and the same methods are excluded through
  the facts.

The decision's requirements and offered pairs are saved with the plan
checkpoint (`AvailabilityDecision.from_metadata`, which replaces the
orchestrator's `_availability_from`), so a replan after a restart sees the
same catalogue. A checkpoint from before 2.4 keeps its own list of excluded
methods.

The planning checkpoint's identity now includes the domain's hashes. The
executor refuses a plan built under another domain, so after this deploy a
resumed job plans again instead of failing. A resumed job reuses the plan
checkpoint's catalogue decision and does not read the catalogue again
(revalidation on resume: #640, PR 3).

PDDL symbols are unique across the whole problem: values of different types
that normalize alike (a method and a provider both called `docling`) get
distinct symbols, and the validator refuses an object declared twice.

The internal planner is tested with domain 2.4. Fast Downward 26.6 was checked
locally and agrees with it; CI does not run it yet (#790).
`tests/test_fast_downward_domain.py` compares both backends. It carries the
`fast_downward` marker, deselected by default because CI rejects skipped tests:
run it with `-m fast_downward` and `ACESSILIA_FAST_DOWNWARD` set.

## 0.3.8 — the PDDL compiler refuses cyclic and unknown dependencies

The manifest model refuses cyclic and unknown obligation dependencies, but a
replan changes the manifest in place. Before, the compiler let both through:
- a cycle compiled, and only the internal planner refused it, when ordering;
  Fast Downward just found no plan;
- an unknown dependency raised a bare `KeyError`.

`PddlProblemCompiler` now refuses both before any planner runs, with a
`ValueError` that names the cycle or the missing obligation (#783).
The check covers the selected closure: a cycle reached below a root names only
the cycle, and an unknown dependency names the obligation that has it. The
model and the compiler share one walk (`acessilia_core.manifest.dependencies`),
so they report the same cycle; the model's message now names it too.

## 0.3.7 — a planning engine seam

The default plans are unchanged. `acessilia_core.planning.engine` adds the seam between
planning and workflow coordination (#632, PR 3; ADR-0029):
- `PlanningProblem` (manifest, selected roots, unavailable methods);
- `PlanningResult` (plan, compiled problem, optional comparison);
- the `PlanningEngine` protocol;
- `PddlPlanningEngine`, the adapter over `PlannerAgent`.

The adapter now owns the choice of backend (`internal`, `fast-downward`,
`both`) that used to live in the orchestrator. `PddlAccessibilityOrchestrator`
plans through `planning_engine`: an engine passed to its constructor, or by
default a `PddlPlanningEngine` built from its backend options at each planning
call. A test can therefore replace the planner with a fake.

The engine contract:
- `plan` is synchronous and the engine is stateless between calls; the
  property is settable and rejects an object without the protocol.
- An engine has an `identity`. The report's `mode` is `pddl-<identity>`, which
  is `pddl-<backend>` for the default engine, as before. An injected engine's
  identity also enters the planning checkpoint identity, so a job resumed with
  another engine plans again. The default engine's checkpoints keep their
  identity.
- The coordinator rejects a result whose plan does not match its compiled
  problem's hash.
- `PlanningProblem` and `PlanningResult` are only shallowly immutable: they
  share the manifest and the plan (#751).

Two smaller changes:
- `PlannerAgent` is built on first use, so an orchestrator with an injected
  engine does not load the PDDL domain for it.
- The both-mode preferred-plan rule is now `PlannerAgent.preferred`, shared
  with the CLI path; the CLI error message is now the catalogued one.

The defaults `DEFAULT_PLANNER_BACKEND` and `DEFAULT_FAST_DOWNWARD_SEARCH` live
in `planning.models`.

## 0.3.6 — canonical descriptions for the PDDL schemas

The PDDL schema descriptions now use the canonical English message constants
instead of the active-locale lookup, so generating the schemas is deterministic
regardless of the server locale. The execution-report, nominal-plan and
planning-comparison schemas were regenerated with those descriptions; their
versions and structure are unchanged. The three schema-description msgids were
removed from the translation catalogs because they are canonical schema text,
not localized strings. A root test now checks the four committed schemas against
their generators, under both supported locales (#737).

## 0.3.5 — one writer for the JSON Schema files

No behaviour change. The four `write_*_schema` functions now delegate to
`acessilia_core.schema_files.write_schema`, which owns the parent creation and
the UTF-8 JSON formatting (#656).

## 0.3.4 — structured findings rendered through the SDK

No behaviour change. `acessilia_core.pipeline.validators` renders its
`(msgid, kwargs)` findings through
`acessilia_sdk.i18n.translation.resolve_findings` instead of keeping the
formatting loop in the Core. The core now requires `acessilia-sdk>=0.6,<0.7`
(#656).

## 0.3.3 — Toolbox timeout metadata through the SDK

No behaviour change. The Core reads the clients' own timeout keys through
`acessilia_sdk.toolbox.clients.client_timeout_keys()` instead of introspecting
the SDK clients module's internals; `TIMEOUT_KEYS` remains the public Core name
used by the service configuration. The core now requires
`acessilia-sdk>=0.5,<0.6` (#656).

## 0.3.2 — formula_tools docstruct re-exports deprecated

No behaviour change for migrated callers; the old names now emit a
`DeprecationWarning`. `acessilia_core.formula_tools` keeps `wrap_latex` and
`label_spoken_formula`. Import the replacements directly from
`docstruct.text.latex`: `bare_latex` for `normalize_latex` and
`ensure_math_delimiters` for the name of the same name. In-repository consumers
were migrated, and the compatibility names stay until a later breaking version
removes them (#656).

## 0.3.1 — docstruct re-exports deprecated in the pipeline bridges

No behaviour change. `acessilia_core.pipeline.table_ast` and
`acessilia_core.pipeline.validators` keep their localized functions, but the
pure docstruct functions and msgids they used to re-export now emit a
`DeprecationWarning`; import them from `docstruct.tables.ast` and
`docstruct.validation` instead. In-repository consumers were migrated, and the
compatibility names stay until a later breaking version removes them (#656).

## 0.3.0 — the Toolbox adapter no longer re-exports the SDK

**Breaking change** for callers that imported SDK names from
`acessilia_core.toolbox.toolbox_client`. Import `PROVIDER_DEFAULTS`, the
`Toolbox*` errors, `ToolboxCapabilityClient`, `auth_headers`,
`execute_capability` and `require_capability` from `acessilia_sdk.toolbox`
instead.

Runtime behaviour is unchanged. The Core adapter now only maps the run's
`ToolboxConfig` to the SDK client configuration and builds clients, so the
Core no longer acts as an SDK facade (#656).

## 0.2.6 — i18n infrastructure through the SDK

No behaviour change. The generic i18n infrastructure now lives in
`acessilia_sdk.i18n` (#712): locale parsing and normalization, negotiation,
per-task request context, catalog compilation and gettext/plural lookup. The
core keeps its catalogs, message ids, locale policies and the public `t()`/`n()`
translation API. The temporary `acessilia_core.i18n.parse_locales` facade is
removed; the existing `set_request_locale`/`reset_request_locale` names remain
as compatibility re-exports, and new code should import them from the SDK. The
core now requires `acessilia-sdk>=0.4,<0.5`. The new floor also covers the SDK
APIs Core 0.2.5 already consumed -- dual-provider fusion, downscale/renderable
check and `run_sync` -- which the SDK publishes in 0.4.0; the 0.2.5 metadata
still pointed at 0.3.x.

## 0.2.5 — dual-provider fusion, downscale, render check and sync bridge via SDK and docstruct

No behaviour change, except two minor edge cases noted below. The core now
delegates its dual-provider extraction, pure payload fusion/page routing, image
downscaling, renderable-media pre-check, and sync/async bridges to
`acessilia-sdk` and `acessilia-docstruct` (#612):

- `pipeline/fusion.py`: `extract_fused` delegates to
  `acessilia_sdk.operations.fusion.extract_dual_fused` (preserving per-provider
  failure and artifact-fallback logging via `DualFusionUnavailable`), while
  `fuse_extraction_payloads` and `apply_page_routes` delegate to
  `docstruct.fusion.payload.fuse_extraction_payloads` and `route_pages`
  (preserving routed and missing-page logs).
- `toolbox/vision_payload.py`: `downscale_image` delegates rendering to
  `acessilia_sdk.toolbox.clients.pdf.downscale_image`, keeping `ToolboxConfig`
  client lifecycle, localized warning log, and `None` recovery in the core.
- `pipeline/toolbox.py` and `pipeline/judge.py`: replace `_check_renderable`
  with `acessilia_sdk.toolbox.clients.pdf.check_renderable`.
- `pipeline/handlers/inspection.py` and `pipeline/handlers/fusion.py`: replace
  duplicated thread-pool sync/async bridges with `acessilia_sdk.runtime.run_sync`.

Minor edge-case changes:

- The media-type mismatch `ValueError` raised by `check_renderable` now says
  `Source is <declared> but would be sent as <extension>` (dropping
  `"in the manifest"`).
- `vision_payload.downscale_image` with a non-positive or non-finite `scale`
  now returns `None` without constructing a Toolbox client instead of rendering
  a 1 px image.

The core now requires `acessilia-docstruct>=0.5.8,<0.6` (#612).

## 0.2.4 — structural primitives from docstruct 0.5.7

No behaviour change, except one stricter edge case. The core's duplicated
implementations now call `acessilia-docstruct` directly (#612): the table
checks and `DataOutput.table_ast` (`docstruct.tables.structured`), the
heading-hierarchy gap detection and repair (`docstruct.sections`), the
skeleton-order ranking (`docstruct.fusion.skeleton`, same 0.5 threshold), the
slide box helpers (`docstruct.geometry.boxes`), the PNG/JPEG header inspection
(`docstruct.imaging`) and `is_legitimate_text` (`docstruct.fusion.noise`).

The stricter edge case: a `table_ast` whose `rowspan`/`colspan` carries a JSON
boolean used to survive `isinstance(span, int)`; the strict normalizer drops
it. Characterized in `libs/core/tests/test_docstruct_057_adoption.py`.

The core now requires docstruct 0.5.7 or later (#612).

## 0.2.3 — the page judge through the SDK's operation

The `vlm-pairwise-judge` method renders the page and asks the judge through
the SDK's page judge operation (`acessilia_sdk.operations.page_judge`, #470).
The core keeps its decisions: the source check, which pages, the truncation
warning, the threshold and what each failure means. Requests, choices and
failure messages are unchanged, except for one case. An answer whose document
is not an object (null, a list, a string, a number, a boolean) used to raise
`AttributeError` out of the method; it now fails the method as an answer
without a valid `pB`.

## 0.2.2 — table AST from rows by docstruct

The payload builder and the table backfill build a table AST from rows with
`docstruct.tables.ast.table_ast_from_rows` instead of the core's copy (#470).
On the core's inputs, lists of cells, the two differ only on rows whose cells
are all blank, which docstruct leaves out, returning `None` when none is left. The one input that reaches it is a
table whose text is all whitespace and that has no usable table AST: its
payload block now has `table_ast: None` instead of an AST of one empty cell.
The canonical document's table and the exports are unchanged.

## 0.2.1 — slide box geometry from docstruct

No behaviour change. The slide layout (`manifest/slides.py`) uses docstruct's
box geometry instead of its own copies: `boxes_overlap` and `union_area`, new
in `docstruct.geometry.boxes`, and `docstruct.fusion.similarity.area`. The
core now requires docstruct 0.5.6 or later (#470).

## 0.2.0 — strict canonical export validation

**Breaking validation change:** TXT, HTML, DOCX and PDF/UA now require the full
normalized canonical document to match docstruct's packaged schema after the
existing audit and before profile selection. Previously accepted custom block
types, missing block/section IDs and invalid field values now raise localized
`ValueError` before rendering. Existing audit failures retain precedence.

Before adopting 0.2.0, build document trees with `docstruct.canonical` or supply
all required IDs/fields. Repair invalid values; represent custom semantics with
one of the eleven supported block types and metadata. Passing a custom block
in a level filtered by TXT does not bypass the gate. Numeric table cells still
receive the existing sanitizer's text conversion; metadata extensions remain
valid. Raw text/Markdown still goes through the builder.

Persisted/cached canonical mappings, including resumed jobs, are checked again
when exported. Existing artifacts and download tokens are not revalidated.

Pure docstruct serializers and their fallback behavior, the schema, SDK
contracts, profiles, filenames and legacy downloads remain unchanged. No
strictness flag or fallback is added. See [ADR 0026](../../docs/adr/0026-strict-canonical-export-gate.md)
and the [compatibility corpus](../../tests/fixtures/export_schema_gate/README.md).
