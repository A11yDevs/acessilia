"""The reproducible baseline of #370 phase 0: the corpus record and the analysis.

The corpus is metadata only — identifier, SHA-256, byte size and page count —
so the documents stay in A11yDevs/acessilia-dataset and a baseline names what
it measured instead of shipping it. The analysis reads the ``stage`` and
``cache`` records from the service log and the queue and model-call groups from
``GET /api/v1/metrics`` (ADR-0034), which this suite also keeps from drifting
back into duplicated log instrumentation.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from scripts.performance_baseline import (
    DEFAULT_CORPUS,
    build_report,
    percentile,
    read_records,
    render_markdown,
    sha256_of,
    summarize,
    verify_entries,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS = REPO_ROOT / "docs"
SHA256 = re.compile(r"^[a-f0-9]{64}$")
#: What issue #370 asks the corpus to cover.
REQUIRED_CATEGORIES = {"text-only", "scanned", "image-heavy", "table-heavy", "formula-heavy"}


@pytest.fixture(scope="module")
def corpus() -> dict[str, Any]:
    return json.loads(DEFAULT_CORPUS.read_text(encoding="utf-8"))


def test_the_corpus_has_between_ten_and_twenty_documents(corpus: dict[str, Any]) -> None:
    assert 10 <= len(corpus["entries"]) <= 20


def test_every_entry_is_identified_by_hash_size_and_page_count(corpus: dict[str, Any]) -> None:
    for entry in corpus["entries"]:
        assert SHA256.match(entry["sha256"]), entry["id"]
        assert entry["bytes"] > 0, entry["id"]
        assert entry["pages"] >= 1, entry["id"]
        assert entry["file"].startswith("input/"), entry["id"]
        assert entry["category"] in corpus["categories"], entry["id"]


def test_the_corpus_has_no_repeated_document(corpus: dict[str, Any]) -> None:
    ids = [entry["id"] for entry in corpus["entries"]]
    hashes = [entry["sha256"] for entry in corpus["entries"]]

    assert len(set(ids)) == len(ids)
    assert len(set(hashes)) == len(hashes)


def test_the_corpus_covers_every_category_the_issue_asks_for(corpus: dict[str, Any]) -> None:
    covered = {category for entry in corpus["entries"] for category in entry["covers"]}

    assert REQUIRED_CATEGORIES <= covered, REQUIRED_CATEGORIES - covered


def test_the_corpus_pins_the_dataset_revision_it_names(corpus: dict[str, Any]) -> None:
    dataset = corpus["dataset"]

    assert dataset["repository"] == "A11yDevs/acessilia-dataset"
    assert re.match(r"^[a-f0-9]{40}$", dataset["revision"])
    assert dataset["manifest"] == "input/manifest.csv"


def test_the_corpus_records_both_fusion_configurations(corpus: dict[str, Any]) -> None:
    assert {configuration["fusion_mode"] for configuration in corpus["configurations"]} == {
        "single",
        "dual",
    }


def test_the_repository_copies_hash_to_the_recorded_value(corpus: dict[str, Any]) -> None:
    copies = [entry for entry in corpus["entries"] if entry.get("local_copy")]

    assert copies, "the corpus records no repository copy to verify"
    for entry in copies:
        path = REPO_ROOT / entry["local_copy"]
        assert path.is_file(), entry["local_copy"]
        assert sha256_of(path) == entry["sha256"], entry["local_copy"]
        assert path.stat().st_size == entry["bytes"], entry["local_copy"]


def test_verification_reports_a_mismatch_and_an_absent_document(tmp_path: Path) -> None:
    document = tmp_path / "input" / "001.pdf"
    document.parent.mkdir(parents=True)
    document.write_bytes(b"%PDF-1.4 another revision")
    corpus = {
        "entries": [
            {"id": "001", "file": "input/001.pdf", "sha256": "0" * 64, "bytes": 1},
            {"id": "002", "file": "input/002.pdf", "sha256": "1" * 64, "bytes": 2},
        ]
    }

    rows = verify_entries(corpus, tmp_path)

    assert [row["state"] for row in rows] == ["mismatch", "absent"]
    assert rows[0]["sha256"] == sha256_of(document)


def test_verification_accepts_the_document_it_recorded(tmp_path: Path) -> None:
    document = tmp_path / "input" / "001.pdf"
    document.parent.mkdir(parents=True)
    document.write_bytes(b"%PDF-1.4 content")
    corpus = {
        "entries": [
            {
                "id": "001",
                "file": "input/001.pdf",
                "sha256": sha256_of(document),
                "bytes": document.stat().st_size,
            }
        ]
    }

    assert verify_entries(corpus, tmp_path)[0]["state"] == "verified"


def test_the_nearest_rank_percentile_returns_a_measured_value() -> None:
    values = [1.0, 2.0, 3.0, 4.0]

    assert percentile([], 0.5) is None
    assert percentile(values, 0.5) == 2.0
    assert percentile(values, 0.95) == 4.0
    assert percentile(values, 0.0) == 1.0


def test_summarize_reports_count_medians_and_maximum() -> None:
    assert summarize([10.0, 20.0, 30.0]) == {"count": 3, "p50": 20.0, "p95": 30.0, "max": 30.0}
    assert summarize([]) == {"count": 0, "p50": None, "p95": None, "max": None}


LOG = """\
2026-01-01 10:00:00 | INFO     | acessilia_core.logger:setup_logger:37 - Logger configured
2026-01-01 10:00:02 | DEBUG    | acessilia_core.telemetry:record:75 - {"event":"cache","phase":"lookup","layer":"processing","outcome":"hit","lookup_ms":2.0,"bytes":100,"cache_hit":true}
2026-01-01 10:00:03 | DEBUG    | acessilia_core.telemetry:record:75 - {"event":"cache","phase":"store","layer":"region","outcome":"stored","store_ms":1.0,"bytes":40}
2026-01-01 10:00:05 | DEBUG    | acessilia_core.telemetry:record:75 - {"event":"stage","stage":"pipeline","duration_ms":9000.0,"outcome":"ok","task_id":"t1","provider":"toolbox","bytes":2048,"page_count":3}
2026-01-01 10:00:06 | DEBUG    | acessilia_core.telemetry:record:75 - {"event":"stage","stage":"job","duration_ms":9500.0,"outcome":"ok","task_id":"t1","cache_hit":false,"page_count":3}
2026-01-01 10:00:07 | DEBUG    | acessilia_core.telemetry:record:75 - {"event":"stage","stage":"export","format":"txt","duration_ms":12.0,"outcome":"ok","task_id":"t1"}
2026-01-01 10:00:08 | ERROR    | acessilia_core.telemetry:record:75 - this line is not a record
"""

#: The shape ``GET /api/v1/metrics`` publishes (ADR-0034), reduced to what the
#: baseline reads.
METRICS = {
    "model_calls": {
        "active": 0, "pending": 0, "abandoned": 0, "rejections": 2, "expirations": 1,
        "closed": False, "workers": 2, "max_pending": 4, "submitted": 10, "admitted": 8,
        "completed": 6, "failed": 1, "uptime_seconds": 120.0, "rejected_capacity": 1,
        "rejected_closed": 1, "abandoned_total": 1, "cancelled_total": 1, "closed_total": 1,
    },
    "admission": {
        "uptime_seconds": 120.0, "admission_retries": 2, "admission_retry_recovered": 1,
        "retries_by_kind": {"vision": 2}, "recovered_by_kind": {"vision": 1},
        "deferred_steps": 1, "deferred_targets": 2, "deferred_by_method": {"tables": 1},
        "deferred_by_kind": {"tables": 2}, "degraded_targets": 1,
        "degraded_by_kind": {"tables": 1}, "degraded_by_reason": {"admission_rejected": 1},
    },
    "queue": {
        "queued": 0, "active": 1, "started": 3, "processing": 1, "max_concurrent": 1,
        "completed": 2, "failed": 1, "cancelled": 0, "cancelled_queued": 1,
        "interrupted": 0, "wait_seconds_total": 6.0, "run_seconds_total": 900.0,
    },
    "capacity": {
        "model_call_workers": 2, "model_call_max_pending": 4,
        "queue_max_concurrent": 1, "vision_concurrency": 3,
    },
}


@pytest.fixture
def log(tmp_path: Path) -> Path:
    path = tmp_path / "bot_2026-01-01.log"
    path.write_text(LOG, encoding="utf-8")
    return path


def test_only_the_records_are_read(log: Path) -> None:
    records = read_records([log])

    assert {record["event"] for record in records} == {"stage", "cache"}
    assert len(records) == 5


def test_the_report_slices_stages_and_the_cache(log: Path) -> None:
    report = build_report(read_records([log]), str(log))

    stages = {row["stage"]: row for row in report["stages"]}
    assert stages["pipeline"]["page_count"] == 3
    assert stages["pipeline"]["p50"] == 9000.0
    assert stages["export"]["format"] == "txt"
    assert report["jobs"] == 1
    assert report["job_cache_hit_ratio"] == 0.0
    layers = {(row["layer"], row["phase"]): row for row in report["cache"]}
    assert layers[("processing", "lookup")]["hit_ratio"] == 1.0
    assert layers[("region", "store")]["bytes_total"] == 40
    assert report["metrics"] is None


def test_queue_and_model_calls_come_from_the_accepted_endpoint(log: Path) -> None:
    report = build_report(read_records([log]), str(log), snapshot=METRICS)

    metrics = report["metrics"]
    assert metrics["queue"]["counters"]["completed"] == 2
    assert metrics["queue"]["mean_wait_seconds"] == 3.0
    assert metrics["queue"]["mean_run_seconds"] == 450.0
    assert metrics["providers"]["completed_ratio"] == 0.6
    assert metrics["providers"]["rejection_ratio"] == 0.2
    assert metrics["providers"]["expiration_ratio"] == 0.1
    assert metrics["providers"]["admission"]["admission_retries"] == 2
    assert metrics["capacity"]["queue_max_concurrent"] == 1


def test_a_ratio_without_a_denominator_is_not_reported(log: Path) -> None:
    report = build_report(
        read_records([log]), str(log),
        snapshot={"queue": {"completed": 0}, "model_calls": {"submitted": 0}},
    )

    assert report["metrics"]["queue"]["mean_wait_seconds"] is None
    assert report["metrics"]["providers"]["completed_ratio"] is None


def test_the_markdown_lists_every_table(log: Path) -> None:
    rendered = render_markdown(build_report(read_records([log]), str(log), snapshot=METRICS))

    for heading in (
        "Per-stage duration", "### Cache", "### Queue", "### Model calls", "ADR-0034",
    ):
        assert heading in rendered
    assert "| pipeline | — | ok |" in rendered
    assert "there is no p50 or p95 here" in rendered


def test_the_performance_guide_and_its_mirror_exist() -> None:
    english = DOCS / "performance.md"
    portuguese = DOCS / "performance.pt-br.md"

    assert english.is_file()
    assert portuguese.is_file()
    assert "(performance.pt-br.md)" in english.read_text(encoding="utf-8")
