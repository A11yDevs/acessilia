#!/usr/bin/env python3
"""Reproducible performance baseline of the Core 0.3.0 viability slice (#370).

Two subcommands, both stdlib only:

``verify``
    Check a materialized corpus against the metadata committed in
    ``docs/performance/corpus.json``: the SHA-256 and the byte size of every
    document that is present. Nothing is downloaded and no document is stored
    here; a document that is absent is reported as such, and only ``--strict``
    turns that into a failure.

``analyze``
    Read the ``stage`` and ``cache`` records the service writes to its daily log
    (``{"event": "stage" | "cache", ...}``) and print the baseline tables. Queue
    and model-call numbers are not derived from the log: they belong to
    ``GET /api/v1/metrics`` (ADR-0034), so a saved response is read with
    ``--metrics`` and reported as it is. ``--json`` writes every table in
    machine-readable form; ``--markdown`` prints the shape used by
    ``docs/performance.md``.

The method and the recorded baseline are in ``docs/performance.md``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = REPO_ROOT / "docs" / "performance" / "corpus.json"
#: ``<date> | <level> | <name>:<function>:<line> - <message>`` (setup_logger).
_MESSAGE_SEPARATOR = " - "
_MAX_PERCENTILE = 100
#: The record events the service writes for these tables. Queue depth and model
#: calls are published by ``GET /api/v1/metrics`` and are not read from here.
STAGE_EVENT = "stage"
CACHE_EVENT = "cache"


def read_records(paths: Sequence[Path]) -> list[dict[str, Any]]:
    """Every instrumentation record in ``paths``, in file order."""
    records: list[dict[str, Any]] = []
    for path in paths:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                record = _parse_line(line)
                if record is not None:
                    records.append(record)
    return records


def _parse_line(line: str) -> dict[str, Any] | None:
    """The record of one log line, or ``None`` for anything else."""
    _, separator, message = line.partition(_MESSAGE_SEPARATOR)
    if not separator:
        return None
    message = message.strip()
    if not message.startswith('{"event"'):
        return None
    try:
        data = json.loads(message)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def percentile(values: Sequence[float], share: float) -> float | None:
    """The nearest-rank percentile of ``values``, or ``None`` when empty.

    Nearest rank needs no interpolation, so the value it returns is one that
    was measured.
    """
    ordered = sorted(values)
    if not ordered:
        return None
    rank = max(1, min(_MAX_PERCENTILE, int(round(share * len(ordered)))))
    return ordered[rank - 1]


def summarize(values: Sequence[float]) -> dict[str, float | int | None]:
    """Count, median, p95 and maximum of a measured column."""
    return {
        "count": len(values),
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "max": max(values) if values else None,
    }


def _numbers(records: Iterable[dict[str, Any]], field: str) -> list[float]:
    return [float(record[field]) for record in records if isinstance(record.get(field), (int, float))]


def _group(
    records: Iterable[dict[str, Any]], *keys: str
) -> dict[tuple[Any, ...], list[dict[str, Any]]]:
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        groups[tuple(record.get(key) for key in keys)].append(record)
    return groups


def stage_report(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-stage and per-format durations of the ``stage`` records."""
    stages = [record for record in records if record.get("event") == STAGE_EVENT]
    report = []
    for (stage, outcome, export_format), group in sorted(
        _group(stages, "stage", "outcome", "format").items(), key=lambda item: str(item[0])
    ):
        row: dict[str, Any] = {"stage": stage, "outcome": outcome}
        if export_format is not None:
            row["format"] = export_format
        row.update(summarize(_numbers(group, "duration_ms")))
        pages = _numbers(group, "page_count")
        if pages:
            row["page_count"] = int(pages[0])
        report.append(row)
    return report


def cache_report(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lookups and stores per cache layer, hits included."""
    cached = [record for record in records if record.get("event") == CACHE_EVENT]
    report = []
    for (layer, phase), group in sorted(
        _group(cached, "layer", "phase").items(), key=lambda item: str(item[0])
    ):
        outcomes: dict[str, int] = defaultdict(int)
        for record in group:
            outcomes[str(record.get("outcome"))] += 1
        hits = outcomes.get("hit", 0)
        lookups = sum(outcomes.values()) if phase == "lookup" else 0
        report.append({
            "layer": layer,
            "phase": phase,
            "count": len(group),
            "outcomes": dict(sorted(outcomes.items())),
            "hit_ratio": round(hits / lookups, 3) if lookups else None,
            "duration_ms": summarize(
                _numbers(group, "lookup_ms") if phase == "lookup" else _numbers(group, "store_ms")
            ),
            "bytes_total": int(sum(_numbers(group, "bytes"))),
        })
    return report


def _ratio(numerator: Any, denominator: Any) -> float | None:
    """A quotient of two counters, or ``None`` when it has no meaning."""
    if not isinstance(numerator, (int, float)) or not isinstance(denominator, (int, float)):
        return None
    if not denominator:
        return None
    return round(numerator / denominator, 3)


def queue_from_metrics(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The queue group of ``GET /api/v1/metrics`` (ADR-0034), read as it is.

    The endpoint publishes process-local counters, not per-job samples: the two
    averages below are totals divided by the jobs they belong to, and they say
    nothing about a percentile.
    """
    queue = snapshot.get("queue") or {}
    completed = queue.get("completed")
    return {
        "source": "GET /api/v1/metrics (ADR-0034)",
        "counters": dict(queue),
        "mean_wait_seconds": _ratio(queue.get("wait_seconds_total"), completed),
        "mean_run_seconds": _ratio(queue.get("run_seconds_total"), completed),
    }


def providers_from_metrics(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The model-call and admission groups of ``GET /api/v1/metrics`` (ADR-0034)."""
    calls = snapshot.get("model_calls") or {}
    admission = snapshot.get("admission") or {}
    submitted = calls.get("submitted")
    return {
        "source": "GET /api/v1/metrics (ADR-0034)",
        "admission": dict(admission),
        "model_calls": dict(calls),
        "completed_ratio": _ratio(calls.get("completed"), submitted),
        "rejection_ratio": _ratio(
            (calls.get("rejected_capacity") or 0) + (calls.get("rejected_closed") or 0),
            submitted,
        ),
        "expiration_ratio": _ratio(calls.get("expirations"), submitted),
    }


def build_report(
    records: Sequence[dict[str, Any]],
    source: str,
    *,
    snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The whole baseline: the log tables, plus the endpoint's when given."""
    jobs = [
        record for record in records
        if record.get("event") == STAGE_EVENT and record.get("stage") == "job"
    ]
    cache_hits = sum(1 for record in jobs if record.get("cache_hit") is True)
    report: dict[str, Any] = {
        "source": source,
        "records": len(records),
        "jobs": len(jobs),
        "job_cache_hit_ratio": round(cache_hits / len(jobs), 3) if jobs else None,
        "stages": stage_report(records),
        "cache": cache_report(records),
        "metrics": None,
    }
    if snapshot is not None:
        report["metrics"] = {
            "queue": queue_from_metrics(snapshot),
            "providers": providers_from_metrics(snapshot),
            "capacity": dict(snapshot.get("capacity") or {}),
        }
    return report


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.1f}" if value < 1000 else f"{value:.0f}"
    return str(value)


def _counter_line(counters: dict[str, Any]) -> str:
    return ", ".join(f"{name}={value}" for name, value in counters.items())


def _metrics_lines(metrics: dict[str, Any]) -> list[str]:
    """The queue and provider tables of the endpoint's snapshot."""
    queue, providers = metrics["queue"], metrics["providers"]
    calls = providers["model_calls"]
    return [
        "",
        "### Queue (GET /api/v1/metrics, ADR-0034)",
        "",
        "| Measure | Value |",
        "|---|---:|",
        f"| Jobs waiting | {_cell(queue['counters'].get('queued'))} |",
        f"| Jobs active | {_cell(queue['counters'].get('active'))} |",
        f"| Jobs completed | {_cell(queue['counters'].get('completed'))} |",
        f"| Jobs failed | {_cell(queue['counters'].get('failed'))} |",
        f"| Jobs cancelled | {_cell(queue['counters'].get('cancelled'))} |",
        f"| Cancelled before start | {_cell(queue['counters'].get('cancelled_queued'))} |",
        f"| Interrupted (shutdown, kept for resume) | {_cell(queue['counters'].get('interrupted'))} |",
        f"| Total wait (s) | {_cell(queue['counters'].get('wait_seconds_total'))} |",
        f"| Total run (s) | {_cell(queue['counters'].get('run_seconds_total'))} |",
        f"| Mean wait per completed job (s) | {_cell(queue['mean_wait_seconds'])} |",
        f"| Mean run per completed job (s) | {_cell(queue['mean_run_seconds'])} |",
        "",
        "### Model calls (GET /api/v1/metrics, ADR-0034)",
        "",
        "| Measure | Value |",
        "|---|---:|",
        f"| Workers / max pending | {_cell(calls.get('workers'))} / {_cell(calls.get('max_pending'))} |",
        f"| Active / pending now | {_cell(calls.get('active'))} / {_cell(calls.get('pending'))} |",
        f"| Submitted / admitted | {_cell(calls.get('submitted'))} / {_cell(calls.get('admitted'))} |",
        f"| Completed / failed | {_cell(calls.get('completed'))} / {_cell(calls.get('failed'))} |",
        f"| Expirations | {_cell(calls.get('expirations'))} |",
        f"| Rejected (capacity / closed) | {_cell(calls.get('rejected_capacity'))} / "
        f"{_cell(calls.get('rejected_closed'))} |",
        f"| Abandoned / cancelled / closed (cumulative) | {_cell(calls.get('abandoned_total'))} / "
        f"{_cell(calls.get('cancelled_total'))} / {_cell(calls.get('closed_total'))} |",
        f"| Completed ratio | {_cell(providers['completed_ratio'])} |",
        f"| Rejection ratio | {_cell(providers['rejection_ratio'])} |",
        f"| Expiration ratio | {_cell(providers['expiration_ratio'])} |",
        f"| Uptime of this owner (s) | {_cell(calls.get('uptime_seconds'))} |",
        "",
        f"Admission: {_counter_line(providers['admission']) or '—'}",
        f"Capacity: {_counter_line(metrics['capacity']) or '—'}",
        "",
        "The endpoint publishes process-local counters, not per-call samples: "
        "there is no p50 or p95 here, and every ratio is over `submitted`.",
    ]


def render_markdown(report: dict[str, Any]) -> str:
    """The baseline tables of ``docs/performance.md`` for these records."""
    lines = [
        f"Records: {report['records']} · jobs: {report['jobs']} · "
        f"job cache-hit ratio: {_cell(report['job_cache_hit_ratio'])}",
        "",
        "### Per-stage duration (ms)",
        "",
        "| Stage | Format | Outcome | Jobs | p50 | p95 | max |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for row in report["stages"]:
        lines.append(
            f"| {row['stage']} | {_cell(row.get('format'))} | {row['outcome']} | {row['count']} | "
            f"{_cell(row['p50'])} | {_cell(row['p95'])} | {_cell(row['max'])} |"
        )
    lines += [
        "",
        "### Cache",
        "",
        "| Layer | Phase | Count | Hit ratio | Outcomes | p50 (ms) | p95 (ms) | Bytes |",
        "|---|---|---:|---:|---|---:|---:|---:|",
    ]
    for row in report["cache"]:
        lines.append(
            f"| {row['layer']} | {row['phase']} | {row['count']} | {_cell(row['hit_ratio'])} | "
            f"{json.dumps(row['outcomes'], sort_keys=True)} | {_cell(row['duration_ms']['p50'])} | "
            f"{_cell(row['duration_ms']['p95'])} | {row['bytes_total']} |"
        )
    if report.get("metrics"):
        lines += _metrics_lines(report["metrics"])
    return "\n".join(lines)


def sha256_of(path: Path) -> str:
    """The SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _document_path(entry: dict[str, Any], root: Path | None) -> Path | None:
    """Where the entry's bytes are: the repository copy first, then ``root``."""
    local = entry.get("local_copy")
    if local:
        candidate = REPO_ROOT / str(local)
        if candidate.is_file():
            return candidate
    if root is not None:
        candidate = root / str(entry.get("file", ""))
        if candidate.is_file():
            return candidate
    return None


def verify_entries(corpus: dict[str, Any], root: Path | None) -> list[dict[str, Any]]:
    """One verification row per corpus entry: verified, mismatched or absent."""
    rows = []
    for entry in corpus.get("entries", []):
        path = _document_path(entry, root)
        if path is None:
            rows.append({"id": entry["id"], "state": "absent", "path": None})
            continue
        measured = {"sha256": sha256_of(path), "bytes": path.stat().st_size}
        expected = {"sha256": entry.get("sha256"), "bytes": entry.get("bytes")}
        state = "verified" if measured == expected else "mismatch"
        rows.append({"id": entry["id"], "state": state, "path": str(path), **measured})
    return rows


def verify_corpus(corpus_path: Path, root: Path | None, strict: bool) -> int:
    """Print the verification table; ``1`` when a document does not match."""
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    rows = verify_entries(corpus, root)
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        counts[row["state"]] += 1
        if row["state"] != "verified":
            print(f"{row['state']:<9} {row['id']:<4} {row.get('path') or '—'}")
    print(
        f"{counts['verified']}/{len(rows)} documents verified "
        f"({counts['mismatch']} mismatched, {counts['absent']} absent)"
    )
    if counts["mismatch"]:
        return 1
    if strict and counts["absent"]:
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point of ``python scripts/performance_baseline.py``."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    verify = commands.add_parser("verify", help="check a materialized corpus against the committed metadata")
    verify.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    verify.add_argument("--root", type=Path, default=None, help="the dataset clone (tests/dataset)")
    verify.add_argument("--strict", action="store_true", help="fail when an entry is not materialized")

    analyze = commands.add_parser("analyze", help="print the baseline tables of a log")
    analyze.add_argument("logs", type=Path, nargs="+")
    analyze.add_argument("--json", type=Path, default=None, help="also write the numbers here")
    analyze.add_argument("--markdown", action="store_true", help="print Markdown tables instead of text")
    analyze.add_argument(
        "--metrics", type=Path, default=None,
        help="a saved GET /api/v1/metrics response, for the queue and model-call groups",
    )

    arguments = parser.parse_args(argv)
    if arguments.command == "verify":
        return verify_corpus(arguments.corpus, arguments.root, arguments.strict)

    snapshot = None
    if arguments.metrics is not None:
        snapshot = json.loads(arguments.metrics.read_text(encoding="utf-8"))
    records = read_records(arguments.logs)
    report = build_report(
        records, ", ".join(str(log) for log in arguments.logs), snapshot=snapshot
    )
    if arguments.json is not None:
        arguments.json.parent.mkdir(parents=True, exist_ok=True)
        arguments.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(render_markdown(report) if arguments.markdown else json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
