# Formula candidate classification

[Brazilian Portuguese](formula-classification.pt-br.md)

## Problem and symptoms

An extractor's `formula` label is not proof that a region contains mathematics.
A molecular drawing sent to `math.recognize` can produce plausible but incorrect
LaTeX. Successful mathematical OCR alone cannot detect the wrong input type.

## Processing policy

Before picture enrichment and mathematical recognition, the Core inspects
renderable formula regions that do not already contain LaTeX markup. It uses
the existing vision provider, a dedicated candidate prompt, and the shared
chemistry instructions. The mathematical transcription prompt shared with the
data agent remains unchanged.

- **Mathematics:** keep the formula and use `math.recognize` as before. The
  classifier's LaTeX does not replace the mathematical recognizer's result.
- **Non-mathematical content:** change the element to `picture`, retain its
  location, original type, label and text, and reuse the accessible description.
  The crop the model read becomes the picture (`metadata.src`), so the export
  shows the drawing it describes. Reconcile its processing obligations with
  `reconcile_reclassified_element_processing_needs`, which also drops any
  legacy formula-only observations (`normalize-formula-detected`) from older
  manifests. The picture-enrichment pass skips
  this completed description, avoiding another visual request.
- **Unresolved** (the model sets `classification_uncertain`): retain the source
  content and region, record classification metadata, skip mathematical
  recognition and restrict `verbalize-formula` to `human-review`. This is an explicit escalation and may prevent automatic
  job completion; it does not certify the region as mathematics.
- **Unclassified** (no answer: an open provider breaker, no crop, a failed
  visual request): this is no evidence against mathematics, so the region keeps
  the formula path it took before this check (`math.recognize`, then the vision
  fallback). An outage of the vision provider therefore does not send every
  formula of a document to human review.

`metadata.formula_classification` records `status` (`math`, `picture`,
`unresolved` or `unclassified`), `reason`, the model's `confidence` and its
`warnings`. Model-reported confidence remains metadata, not a calibrated
acceptance gate. A usable description returned by the mathematical vision
fallback likewise reclassifies the region as a picture, recorded with
`reason: "recognition_fallback"` (`"candidate_inspection"` for this check).

- **Cut-off answer:** a model stuck repeating itself fills the output budget and
  its JSON ends in the middle. A cut formula is never used: when both tries are
  cut, the region stays `unclassified` with `reason: "answer_truncated"`, follows
  the formula path like any region without an answer, and the run is reported as
  degraded, so its result is not cached. A cut description of a drawing is kept
  up to its last whole sentence, with confidence 0 and a warning, only when the
  answer stated `classification_uncertain` before the cut: `false` makes it a
  picture and `true` leaves the region `unresolved`. Without the field, the
  region stays a formula with `reason: "answer_truncated"`.

## Operational cost and limits

`FORMULA_CHECK_MAX_TOKENS` (1000) caps the output of each try, and of each try at
reading a formula that `math.recognize` did not (#1274). What one region
can cost:

| Bound | Value |
|---|---|
| Answer tries | 2 (the second only after an unusable answer) |
| Extra calls | 1 after a timeout, 2 after a rate limit, 1 after a local admission rejection, 1 after a context overflow |
| Output tokens of a repeating model | 2 × `FORMULA_CHECK_MAX_TOKENS` |
| Wait of each call | `MODEL_CALL_TIMEOUT_SECONDS` + 30 s, slot wait included |
| Regions in a row without a usable answer | `VISION_BREAKER_THRESHOLD` (3), then the rest are skipped |

At 3 tokens/s, the slowest rate documented for the CPU model server, a capped try
takes about 6 minutes with the image, under the 600 s after which the VLM gateway
gives up. The former 4096-token budget could not fit in it. A limit reached by
legitimate answers shows as `answer_truncated`: raise the variable then.

Every candidate adds a visual inspection before mathematical OCR. Concurrency,
provider failure handling and prompt-sensitive caching use existing vision
infrastructure. The classification and subsequent recognition may request the
same crop separately. No chemical recognition model or chemistry capability is
installed, and no molecular identity is inferred from a drawing.

Formula regions already carrying LaTeX (including a label such as `\tag{1}`,
recorded as `metadata.latex_markup`) and non-renderable source types keep
their existing paths. This protection does not correct an extractor that has
already converted a molecule to LaTeX before the Core receives it.

Regression tests exercise controlled classifications and the real Core
reconciliation and export-block transformations. A forced `formula` label on a
chemical crop is a controlled test, not evidence that a particular extraction
provider emitted that label. Real-document validation must record the source
page and region, extraction and recognition providers, their outputs and the
exported result (see [issue #290](https://github.com/A11yDevs/acessilia/issues/290)).
