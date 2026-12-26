"""Fixtures shared by the core test suite."""

from urllib.parse import urlsplit

import pytest

# The deployed-core E2E suites share one health-checked client (CORE_BASE_URL).
from tests.core_api_support import core_client  # noqa: F401

# Also puts the core suite's own support modules (its Toolbox stand-ins, which
# live in ``libs/core/tests``) on the path, so the fixture below can import
# them the way ``tests/differential/build_cases.py`` reaches ``pddl_support``.
from tests.differential import (  # noqa: F401
    fusion_candidate_fake,
    fusion_compare_fake,
    inline_math_fake,
    render_v3_math_v2_fake,
    structure_arrange_fake,
    structure_repair_fake,
    table_normalize_fake,
    visual_context_fake,
)

# Pages and regions are rendered by the Toolbox (pdf.render@2); this fixture
# answers those requests with real pixels behind mocked HTTP.
from tests.toolbox_render_fake import fake_toolbox_render  # noqa: F401


@pytest.fixture
def structure_repair(monkeypatch):
    """The ``document.structure.repair@1`` stand-in, recording what the Core sent.

    A handler that applies a structural repair (#1119) calls the Toolbox, so a
    test that runs one asks for this fixture and asserts on the recorded
    requests when the dry-run/apply distinction matters.
    """
    from structure_repair_support import StructureRepairRecorder

    return StructureRepairRecorder().install(monkeypatch)


@pytest.fixture
def fusion_compare(monkeypatch):
    """The ``document.fusion.compare@1`` stand-in, recording what the Core sent.

    A handler that compares the two providers (#1130) calls the Toolbox, so a
    test that runs one asks for this fixture and asserts on the recorded
    requests: the strict projection, the two sides' roles and the page
    geometry.
    """
    from fusion_compare_support import FusionCompareRecorder

    return FusionCompareRecorder().install(monkeypatch)


@pytest.fixture
def fusion_candidate(monkeypatch):
    """The ``document.fusion.candidate@1`` stand-in, recording what the Core sent.

    A dual-provider extraction is fused by the Toolbox (#804), so a test that
    reaches the fusion asks for this fixture.
    """
    from fusion_candidate_support import FusionCandidateRecorder

    return FusionCandidateRecorder().install(monkeypatch)


@pytest.fixture(scope="session", autouse=True)
def _differential_fake_answers_fusion_candidate():
    """The differential Toolbox also serves ``document.fusion.candidate@1``.

    Since #804 (12D) the Core asks the Toolbox for every dual-provider fusion
    (``tests/differential/fusion_candidate_fake.py``); it is installed here
    rather than in ``fake_toolbox.py`` so the recorded references keep their
    ``harness_sha256``.
    """
    fusion_candidate_fake.install()


@pytest.fixture(scope="session", autouse=True)
def _differential_fake_answers_fusion_compare():
    """The differential Toolbox also serves ``document.fusion.compare@1``.

    Since #1130 the Core asks the Toolbox for the dual-source comparisons it
    used to run in process, so the differential fake must answer them
    (``tests/differential/fusion_compare_fake.py``); it is installed here
    rather than in ``fake_toolbox.py`` so the recorded references keep their
    ``harness_sha256``.
    """
    fusion_compare_fake.install()


@pytest.fixture(scope="session", autouse=True)
def _differential_fake_answers_the_newer_contracts():
    """The differential Toolbox serves ``pdf.render@3`` and ``math.recognize@2``.

    Since #1131 the Core asks for the version-3 crop and the version-2
    recognition, so the differential fake must answer them
    (``tests/differential/render_v3_math_v2_fake.py``); they are installed here
    rather than in ``fake_toolbox.py`` so the recorded references keep their
    ``harness_sha256``.
    """
    render_v3_math_v2_fake.install()


@pytest.fixture(scope="session", autouse=True)
def _differential_fake_answers_structure_repair():
    """The differential Toolbox also serves ``document.structure.repair@1``.

    Since #1119 the Core asks the Toolbox for the structural repairs it used
    to run in process, so the differential fake must answer them
    (``tests/differential/structure_repair_fake.py``); it is installed here
    rather than in ``fake_toolbox.py`` so the recorded references keep their
    ``harness_sha256``.
    """
    structure_repair_fake.install()


@pytest.fixture(scope="session", autouse=True)
def _differential_fake_answers_visual_context():
    """The differential Toolbox also serves ``document.visual.context@1``.

    Since #1135 the Core asks the Toolbox for the ownership, the picture context
    and the deduplicated description it used to compute in process, so the
    differential fake must answer them
    (``tests/differential/visual_context_fake.py``); it is installed here rather
    than in ``fake_toolbox.py`` so the recorded references keep their
    ``harness_sha256``.
    """
    visual_context_fake.install()


@pytest.fixture(scope="session", autouse=True)
def _differential_fake_answers_table_normalize():
    """The differential Toolbox also serves ``document.table.normalize@1``.

    Since #1135 the ``pandoc-table`` method validates a table through the
    capability, so the differential fake must answer it
    (``tests/differential/table_normalize_fake.py``); it is installed here rather
    than in ``fake_toolbox.py`` so the recorded references keep their
    ``harness_sha256``.
    """
    table_normalize_fake.install()


@pytest.fixture(scope="session", autouse=True)
def _differential_fake_answers_inline_math():
    """The differential Toolbox also serves ``document.math.mark_inline@1``.

    Since #1132 the Core asks the Toolbox for the inline math it used to detect
    and splice in process, so the differential fake must answer it
    (``tests/differential/inline_math_fake.py``); it is installed here rather
    than in ``fake_toolbox.py`` so the recorded references keep their
    ``harness_sha256``.
    """
    inline_math_fake.install()


@pytest.fixture(scope="session", autouse=True)
def _canonical_export_is_answered():
    """TXT and HTML exports answer with the core suite's docstruct stand-in."""
    from canonical_export_support import CanonicalExportRecorder

    with pytest.MonkeyPatch.context() as patch:
        CanonicalExportRecorder().install(patch)
        yield


@pytest.fixture(scope="session", autouse=True)
def _the_document_assembly_is_answered():
    """``document.canonical.prepare@1`` answers with the core suite's stand-in."""
    from canonical_prepare_support import CanonicalPrepareRecorder

    with pytest.MonkeyPatch.context() as patch:
        CanonicalPrepareRecorder().install(patch)
        yield


@pytest.fixture
def canonical_prepare(monkeypatch):
    """The ``document.canonical.prepare@1`` stand-in, recording what the Core sent."""
    from canonical_prepare_support import CanonicalPrepareRecorder

    return CanonicalPrepareRecorder().install(monkeypatch)


@pytest.fixture(scope="session", autouse=True)
def _differential_run_asks_for_the_assembly():
    """The differential run delivers through the Toolbox's assembly (12B).

    ``runner.py`` keeps the run of the recorded trees, and with it the
    references their ``harness_sha256``.
    """
    from tests.differential import assembled_run

    assembled_run.install()


@pytest.fixture
def canonical_export(monkeypatch):
    """The ``document.export.canonical@1`` stand-in, recording what the Core sent."""
    from canonical_export_support import CanonicalExportRecorder

    return CanonicalExportRecorder().install(monkeypatch)


@pytest.fixture(scope="session", autouse=True)
def _differential_fake_answers_structure_arrange():
    """The differential Toolbox also serves ``document.structure.arrange@1``.

    Since #804 (G02/G03) every manifest is built from the Toolbox's
    arrangement of the extraction
    (``tests/differential/structure_arrange_fake.py``); installed here so the
    recorded references keep their ``harness_sha256``.
    """
    structure_arrange_fake.install()


@pytest.fixture(scope="session", autouse=True)
def _docstruct_capabilities_are_answered():
    """The structure arrangement (#804) and the two C-10 capabilities (#1135)
    answer with their docstruct stand-ins.

    The picture and table methods ask the Toolbox for the visual-text and table
    decisions the Core used to compute in process. A test that runs one with a
    configuration but no Toolbox answers the call here with the same docstruct
    functions, so its assertions keep their meaning; a test that wants a
    failure, or to inspect the wire request, asks for the core's
    ``visual_context``/``table_normalize`` recorder, which replaces this answer.

    Session-scoped on purpose: the differential suite runs the whole pipeline
    from a module-scoped fixture, which pytest sets up before any function-scoped
    one.
    """
    from structure_arrange_support import StructureArrangeRecorder
    from table_normalize_support import TableNormalizeRecorder
    from visual_context_support import VisualContextRecorder

    with pytest.MonkeyPatch.context() as patch:
        VisualContextRecorder().install(patch)
        TableNormalizeRecorder().install(patch)
        StructureArrangeRecorder().install(patch)
        yield


@pytest.fixture
def visual_context(monkeypatch):
    """The recorded ``document.visual.context@1``, for a test that makes it fail or reads its request."""
    from visual_context_support import VisualContextRecorder

    return VisualContextRecorder().install(monkeypatch)


@pytest.fixture(autouse=True)
def model_calls():
    """Each test explicitly owns execution, independently of its event loops."""
    from acessilia_core.agents.model_calls import model_call_scope
    from backend.services.model_calls import ModelCallExecutor, ModelCallLimits

    runner = ModelCallExecutor(ModelCallLimits(workers=4, max_pending=4))
    try:
        with model_call_scope(runner):
            yield runner
    finally:
        runner.close(wait=True)


@pytest.fixture(autouse=True)
def _locales_start_unconfigured(monkeypatch):
    """Each test starts from a process whose locales nobody configured.

    The process setup (``backend/config/process_setup.py``) sets the server
    locale and the offered locales once; the API's startup runs it from the
    developer's environment. Restoring both after each test keeps one test's
    setup, or a shell's ``LANG``, out of the others (ADR-0016, step 5).
    """
    from acessilia_core import i18n

    monkeypatch.setattr(i18n, "_SERVER_LOCALE", None)
    monkeypatch.setattr(i18n, "_ACTIVE_LOCALES", None)


@pytest.fixture(scope="module", autouse=True)
def _journal_assumes_a_qualified_sqlite_build():
    """Operation-journal logic tests are not coupled to this host's SQLite binary.

    #1084 AR-01 makes ``operation_journal`` refuse every write below the
    ratified SQLite floor (``>= 3.51.3``, the upstream WAL-reset corruption
    fix). Qualifying and shipping that container build is separate
    infrastructure work (see the candidate ADR's W1 finding);
    a dev/CI host can legitimately run an older system SQLite in the
    meantime. Assume a qualified build here so tests exercise the journal's
    own logic instead of incidentally depending on this host's SQLite
    version; a test of the guard itself overrides this explicitly with its
    own ``monkeypatch``. Module scope also covers module-scoped API clients
    whose startup runs before function-scoped fixtures.
    """
    import sqlite3

    from backend.services import operation_journal as journal

    with pytest.MonkeyPatch.context() as monkeypatch:
        if sqlite3.sqlite_version_info < journal.MIN_SQLITE_VERSION:
            from dataclasses import replace

            from backend.services.sqlite_runtime import inspect_sqlite_runtime

            qualified = journal.MIN_SQLITE_VERSION
            monkeypatch.setattr(sqlite3, "sqlite_version_info", qualified)
            monkeypatch.setattr(sqlite3, "sqlite_version", ".".join(str(p) for p in qualified))
            # Only unit logic assumes a qualified engine. Real image qualification
            # runs fresh subprocesses and never loads this fixture.
            monkeypatch.setattr(
                journal, "inspect_sqlite_runtime",
                lambda: replace(inspect_sqlite_runtime(), engine_version=qualified),
            )
        yield


@pytest.fixture(autouse=True)
def _vision_cache_stays_out_of_tests(monkeypatch):
    """Keep region-description cache hits out of the test suite.

    The cache is keyed on the image bytes, and several tests script identical
    inputs with different answers; a shared cache directory would leak one
    test's answer into another. A config built from the settings
    (``tests/core_config_support.py``) inherits the switch; tests that
    exercise the cache build their agent with the service's port
    (``region_cache=ContentCache()``) and point
    ``backend.services.cache.CACHE_DIR`` at their own ``tmp_path``.
    """
    from backend.config.settings import settings

    monkeypatch.setattr(settings, "vision_region_cache_enabled", False)


@pytest.fixture(autouse=True)
def _vision_retry_pass_without_wait(monkeypatch):
    """Run the vision retry pass without its wait, so a failing test stays fast."""
    from backend.config.settings import settings

    monkeypatch.setattr(settings, "vision_retry_pass_delay_seconds", 0)


@pytest.fixture(autouse=True)
def _renders_stay_off_a_real_toolbox(request, monkeypatch):
    """Fail a non-e2e test that renders or validates against a real Toolbox.

    Without this, a test that renders and forgets ``fake_toolbox_render``, or
    a worker test whose PDF/UA reaches the veraPDF audit, would call the
    ``TOOLBOX_BASE_URL`` of ``.env``/settings in silence. Mocked endpoints use
    the reserved ``.test`` domain (RFC 2606), as the fake does; ``e2e`` tests
    are the ones meant to reach a real Toolbox.
    """
    if request.node.get_closest_marker("e2e"):
        return
    from acessilia_sdk.toolbox.clients.pdf import ToolboxPdfClient
    from acessilia_sdk.toolbox.clients.pdf_validate import ToolboxPdfValidateClient

    def guard(client_cls, method, capability, hint):
        original = getattr(client_cls, method)

        async def guarded(self, *args, **kwargs):
            real = [
                endpoint.base_url
                for endpoint in self.endpoints
                if not (urlsplit(endpoint.base_url).hostname or "").endswith(".test")
            ]
            if real:
                # pytest.fail raises a BaseException, so the handlers' own
                # ``except Exception`` cannot turn it into a method failure.
                pytest.fail(f"{capability} sent to {real[0]}: {hint}", pytrace=False)
            return await original(self, *args, **kwargs)

        monkeypatch.setattr(client_cls, method, guarded)

    guard(
        ToolboxPdfClient, "render", "pdf.render",
        "request the fake_toolbox_render fixture (or mock a *.test Toolbox)",
    )
    guard(
        ToolboxPdfValidateClient, "validate", "pdf.validate.pdf_ua",
        "patch backend.api.worker.audit_pdf_ua (or mock a *.test Toolbox)",
    )


#: A veraPDF report for a PDF/UA that meets every rule.
COMPLIANT_PDF_UA_REPORT = {
    "compliant": True,
    "profile": "ua1",
    "profile_name": "PDF/UA-1 validation profile",
    "statement": "PDF file is compliant with Validation Profile requirements.",
    "summary": {"passed_rules": 106, "failed_rules": 0, "passed_checks": 37, "failed_checks": 0},
    "failures": [],
}


@pytest.fixture
def fake_pdf_ua_audit(monkeypatch):
    """The worker's veraPDF audit, answered with a compliant report; returns the audited paths."""
    audited = []

    async def audit(pdf_path, **_kwargs):
        audited.append(pdf_path)
        return COMPLIANT_PDF_UA_REPORT

    monkeypatch.setattr("backend.api.worker.audit_pdf_ua", audit)
    return audited


@pytest.fixture(scope="module", autouse=True)
def _differential_http_authority():
    """Supply protocol identity around the frozen canonical-output harness.

    Keep the recorded fake and its content answers byte-for-byte unchanged;
    this HTTP adapter adds the authority surface now required by Core callers.
    """
    import httpx

    from tests.differential.fake_toolbox import FakeToolbox

    original = FakeToolbox.handle

    def handle(fake, request):
        if request.method == "GET" and request.url.path == "/v1/operations/authority":
            response = httpx.Response(200, json={"authority_id": "differential-store"})
        else:
            response = original(fake, request)
        response.headers["X-Acessilia-Authority-Id"] = "differential-store"
        return response

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(FakeToolbox, "handle", handle)
        yield
