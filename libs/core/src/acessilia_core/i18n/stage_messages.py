"""Pipeline processing-stage labels surfaced to end users as live progress.

Each msgid is the canonical English stage label the bot displays while a job
moves through the queue, per-format exports, audio generation and completion.
Callers resolve them at display time through :func:`acessilia_core.i18n.t` so a
portuguese-speaking Telegram user sees the stage text in their own locale,
while the server's own locale is used for local logging.
"""

#: Live stage shown while a newly queued job waits ahead of earlier jobs; {position} substituted at call time.
STAGE_QUEUE_WAITING_POSITION: str = "Waiting in the queue (Position: {position})"
#: Live stage set on a queued job that is cancelled before execution starts.
STAGE_CANCELLED_IN_QUEUE: str = "Cancelled before it reached the processing queue"
#: Live stage reported right after the job is dequeued and processing has begun.
STAGE_ENQUEUED_WAITING: str = "Queued and waiting..."
#: Live stage for the initial upload validation and setup of the source file.
STAGE_PREPARING_FILE: str = "Preparing your file..."
#: Live stage emitted while the document is being analyzed and split into pages/regions.
STAGE_ANALYZING_FILE: str = "📄 Analyzing your document..."
#: Live stage while the accessibility AI pass is running inside the pipeline.
STAGE_PROCESSING_WITH_AI: str = "Processing your file with the AI..."
#: Final stage confirmation emitted when the whole pipeline finished successfully.
STAGE_PROCESSING_FINISHED: str = "✅ Processing finished successfully!"
#: Live stage emitted when pipeline processing could not complete for the source file.
STAGE_PROCESSING_FAILED_LABEL: str = "❌ Could not process the file."
#: Live stage while the exported result files are being rendered as plain text (TXT).
STAGE_EXPORTING_TXT: str = "Exporting the plain text version (TXT)..."
#: Live stage while the exported result files are being rendered as an accessible Word document (DOCX).
STAGE_EXPORTING_DOCX: str = "Exporting the accessible Word document (DOCX)..."
#: Live stage while the exported result files are being rendered as a tagged accessible PDF/UA.
STAGE_EXPORTING_PDF_UA: str = "Exporting the tagged accessible PDF/UA..."
#: Live stage while veraPDF audits the exported PDF/UA on the Toolbox.
STAGE_AUDITING_PDF_UA: str = "Auditing the PDF/UA with veraPDF..."
#: Live stage while the exported result files are being rendered as semantic HTML.
STAGE_EXPORTING_HTML: str = "Exporting the semantic HTML version..."
#: Live stage while the spoken-audio (MP3) rendition of the extracted text is being generated; {percent} substituted at call time.
STAGE_GENERATING_AUDIO: str = "Generating the spoken audio version... {percent}%"
#: Live stage marking the successful end of the whole processing job, including exports.
STAGE_PROCESSING_COMPLETED: str = "Processing completed"
#: Live stage marking that the processing job ended in a failure.
STAGE_PROCESSING_FAILURE: str = "Processing failed"
#: Live stage set the moment the user's cancellation request is honored mid-execution.
STAGE_CANCELLED_BY_USER: str = "Cancelled by the user"
#: Legacy-pipeline stage while a PDF is split into individual page images for per-page analysis.
STAGE_SPLITTING_PDF_PAGES: str = "📄 Splitting the PDF into pages..."
#: Legacy-pipeline stage while a standalone image file is prepared for analysis.
STAGE_PREPARING_IMAGE: str = "🖼️ Preparing the image..."
#: Legacy-pipeline per-page progress line while a page is being processed; {page_num} and {total_pages} substituted at call time.
STAGE_PROCESSING_PAGE: str = "📷 Processing page {page_num} of {total_pages}..."
#: PDDL-pipeline stage while the document is analyzed by the informational-structural agent.
STAGE_ANALYZING_STRUCTURAL: str = "Analyzing the document with the structural agent..."
#: PDDL-pipeline job error when the Toolbox could not extract the document structure after its retries; {capability} and {error} substituted at call time.
STAGE_STRUCTURAL_EXTRACTION_FAILED: str = (
    "Structural extraction failed on the Toolbox ({capability}): {error}"
)
#: PDDL-pipeline job error when the document has more pages than MAX_PAGES; {page_count} and {max_pages} substituted at call time.
STAGE_DOCUMENT_TOO_MANY_PAGES: str = (
    "The document has {page_count} pages, more than the limit of {max_pages}."
)
#: PDDL-pipeline stage while formulas the extractor left without LaTeX are being recognized.
STAGE_ENRICHING_FORMULAS: str = "Enriching the formulas..."
#: Progress message while the formula regions are classified (#640, M4a).
STAGE_CLASSIFYING_FORMULA_REGIONS: str = "Checking which formula regions hold mathematics..."
#: Progress message while the math inside the text is marked (#640, M4).
STAGE_MARKING_INLINE_MATH: str = "Marking the math in the text..."
#: PDDL-pipeline stage while image descriptions are being enriched with the vision model.
STAGE_ENRICHING_IMAGE_DESCRIPTIONS: str = "Enriching the image descriptions..."
#: PDDL-pipeline stage while tables are being enriched with OCR as a fallback.
STAGE_ENRICHING_TABLES_OCR: str = "Enriching the tables with OCR (fallback)..."
#: PDDL-pipeline stage while the nominal PDDL plan is being generated from the manifest.
STAGE_GENERATING_PDDL_PLAN: str = "Generating the nominal PDDL plan..."
#: PDDL-pipeline stage while the generated plan is validated in dry-run mode before execution.
STAGE_VALIDATING_PLAN_DRY_RUN: str = "Validating the plan in dry-run mode..."

#: Waiting stage for a cancelled job joining a blocking operation; {seconds} is elapsed time.
STAGE_CANCELLATION_WAITING: str = (
    "Cancellation requested {seconds}s ago; waiting for the current operation to finish safely"
)

STAGE_CANCELLATION_REQUESTED: str = "Cancellation requested; finishing the current operation safely"

STAGE_RESTART_CANCELLED = 'Cancelled during restart'

STAGE_RESTART_INTERRUPTED = 'Processing interrupted by restart'

STAGE_RESTART_RESUBMIT = 'Processing interrupted by restart; submit again'

#: Job error when it stopped and cannot tell what the Toolbox already ran, so it
#: does not go on by itself: after a restart, a lost answer or a restored database.
STAGE_JOB_SUSPENDED: str = (
    "Processing was interrupted and cannot continue by itself. Submit the file again."
)

STAGE_PENDING_UPLOAD_MISSING = 'Pending upload no longer exists'
#: PDDL-pipeline stage while the generated plan is executed for real (PDDL_EXECUTE_DRY_RUN=false).
STAGE_EXECUTING_PLAN: str = "Executing the plan..."
#: Live stage while one image is described by the vision model; {current}/{total} count the images, {pages} is a STAGE_PAGE* label spelled out as location so the image count cannot be read as a page count.
STAGE_DESCRIBING_IMAGE: str = "Describing image {current} of {total} (this image is on {pages})..."
#: Live stage while one formula is recognized from its region image; {current}/{total} count the formulas, {pages} is a STAGE_PAGE* label spelled out as location so the formula count cannot be read as a page count.
STAGE_RECOGNIZING_FORMULA: str = "Recognizing formula {current} of {total} (this formula is on {pages})..."
#: Live stage while one table is rebuilt from its region image; {current}/{total} count the tables, {pages} is a STAGE_PAGE* label spelled out as location so the table count cannot be read as a page count.
STAGE_RECOGNIZING_TABLE: str = "Recognizing table {current} of {total} (this table is on {pages})..."
#: Live stage while one plan step runs; {current}/{total} count the plan steps and {pages} is a STAGE_PAGE* label.
STAGE_EXECUTING_PLAN_STEP: str = "Executing the plan: step {current} of {total} ({pages})..."
#: Location label for work on a single page; {page} is the 1-based page number.
STAGE_PAGE: str = "page {page}"
#: Location label for a single page of a multi-page document, naming the total; {page} is the 1-based page number and {total_pages} the document page count. Used instead of STAGE_PAGE so users can tell image counts apart from page counts.
STAGE_PAGE_OF: str = "page {page} of {total_pages}"
#: Location label for work spanning several pages; {pages} is a comma-separated list of page numbers.
STAGE_PAGES: str = "pages {pages}"
#: Location label for work spread over many pages, such as a step over every
#: table of the document (#640, M2): the range and the count, not the list.
STAGE_PAGES_SPAN: str = "{count} pages, from {first} to {last}"
#: Location label for work whose page the extraction did not identify.
STAGE_PAGE_UNKNOWN: str = "page not identified"
#: Job error that names the stage the job was in when it failed; {error} is the failure and {stage} the last live stage.
STAGE_FAILED_DURING: str = "{error} (failed during: {stage})"
#: Job error after a server restart interrupted a job; {stage} is the last live stage recorded before the restart.
STAGE_RESTART_INTERRUPTED_DURING: str = (
    "Processing was interrupted by a server restart during: {stage}. Submit the file again."
)
