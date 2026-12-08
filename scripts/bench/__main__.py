"""Benchmark harness CLI.

    python -m scripts.bench download --dataset drdocbench --split dev --limit 50
    python -m scripts.bench run      --dataset drdocbench --split dev --sample 10
    python -m scripts.bench score    --dataset drdocbench --split dev
    python -m scripts.bench compare  var/bench/drdocbench/dev/<base> var/bench/drdocbench/dev/<candidate>
    python -m scripts.bench submit   --dataset drdocbench --split test

Data lives in ``$BENCH_VAR/<dataset>/<split>/data`` (``--root`` to override);
each run in ``$BENCH_VAR/<dataset>/<split>/<run>`` (``--run``, default ``latest``).
``BENCH_VAR`` defaults to ``var/bench`` in the repository.
Scores are local approximations for tracking deltas; use the benchmark's
official evaluator for reported numbers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from docstruct.export.markdown import document_to_markdown
from scripts.bench import core, toolbox
from scripts.bench.datasets import DATASETS
from scripts.bench.datasets.drdocbench import SUBMISSION_FILE
from scripts.bench.report import (
    SELECTION_IDS_FILE,
    compare_run_report,
    invalidate_score_artifacts,
    json_safe,
    score_run,
)
from scripts.bench.run_manifest import (
    RunInUseError,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    build_run_manifest,
    completed_artifacts_are_valid,
    completed_toolbox_identity,
    is_pinned_revision,
    load_run_manifest,
    lock_run_directory,
    merge_toolbox_identity,
    sha256_file,
    toolbox_provenance_identity,
    utc_now,
    validate_completed_run,
    write_run_manifest,
)

VAR = Path(os.environ.get("BENCH_VAR") or Path(__file__).resolve().parents[2] / "var" / "bench")


class ToolboxProvenanceMismatch(ValueError):
    """The reported producer differs from the one that produced completed pages."""


class ToolboxProvenanceInsufficient(ValueError):
    """The Toolbox response lacks enough identity to verify its producer."""


MANIFEST_CHECKPOINT_PAGES = 16


@contextmanager
def _verified_submission_predictions(run_dir: Path, pages, manifest: dict):
    """Snapshot each validated Markdown artifact and verify the copied bytes."""
    with tempfile.TemporaryDirectory(prefix=".submission-", dir=run_dir) as temp_dir:
        snapshot = Path(temp_dir)
        states = manifest["items"]
        for page in pages:
            artifact = states[page.item_id]["artifacts"]["markdown"]
            source = run_dir / "predictions" / artifact["path"]
            destination = snapshot / f"{page.item_id}.md"
            shutil.copyfile(source, destination)
            if sha256_file(destination) != artifact["sha256"]:
                raise ValueError(f"prediction changed while snapshotting: {page.item_id}")
        yield snapshot


def _non_negative_int(value: str) -> int:
    """argparse type for counts where a negative value would slice or fail mid-run.

    Mirrors ``scripts/compare_pipelines._non_negative_int`` (#695/#702); keep
    the two copies in sync.
    """
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected an integer") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("must be 0 or greater")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.bench", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def dataset_command(name: str, help_: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_)
        p.add_argument("--dataset", required=True, choices=sorted(DATASETS))
        p.add_argument("--split", default="dev")
        p.add_argument("--root", type=Path, help="local dataset tree")
        p.add_argument("--run", default="latest", help="run name (predictions and scores)")
        return p

    p = dataset_command("download", "materialize a split as a local tree")
    p.add_argument(
        "--limit",
        type=_non_negative_int,
        help="first N items only (0 = none)",
    )
    p = dataset_command("run", "run Toolbox structure extraction on pages and write predictions")
    p.add_argument(
        "--sample",
        type=_non_negative_int,
        help="first N pages only (0 = all)",
    )
    p.add_argument("--item", help="a single item id")
    p.add_argument("--provider", help="Toolbox structure provider override")
    p.add_argument(
        "--dataset-revision",
        help="full source commit SHA for a materialized tree without Git metadata",
    )
    p.add_argument("--save-raw", action="store_true", help="also keep the Toolbox payload")
    p.add_argument("--resume", action="store_true", help="resume a compatible run with verified artifacts")
    dataset_command("score", "score a run against the ground truth")
    dataset_command("submit", "package a run in the benchmark's submission format")
    p = sub.add_parser("compare", help="tune/holdout acceptance of a candidate run")
    p.add_argument("base", type=Path)
    p.add_argument("candidate", type=Path)

    args = parser.parse_args(argv)
    if args.command == "run" and args.dataset_revision is not None:
        args.dataset_revision = args.dataset_revision.strip()
        if not is_pinned_revision(args.dataset_revision):
            parser.error("--dataset-revision must be a full commit SHA")
    if args.command == "compare":
        return _compare(args.base, args.candidate)

    if not _is_path_segment(args.split):
        parser.error("--split must be a single directory name")
    if hasattr(args, "run") and not _is_path_segment(args.run):
        parser.error("--run must be a single directory name")

    dataset = DATASETS[args.dataset]
    root = args.root or VAR / args.dataset / args.split / "data"
    run_dir = VAR / args.dataset / args.split / args.run

    if args.command == "download":
        print(f"{dataset.download(args.split, root, args.limit)} pages written to {root}")
        return 0

    if args.command == "run":
        dataset_root = root.resolve()
        if dataset_root == run_dir.resolve() or dataset_root.is_relative_to(
            (run_dir / "predictions").resolve()
        ):
            parser.error("dataset root overlaps the run directory or its predictions")

    pages = dataset.pages(root)
    if not pages:
        print(f"No pages under {root}; run `download` first or pass --root", file=sys.stderr)
        return 1

    if args.command == "run":
        if args.item:
            pages = [p for p in pages if p.item_id == args.item]
        if args.sample is not None and args.sample > 0:
            pages = pages[: args.sample]
    try:
        with lock_run_directory(run_dir):
            if args.command == "submit":
                try:
                    manifest = validate_completed_run(
                        run_dir,
                        pages,
                        dataset=args.dataset,
                        split=args.split,
                        root=root,
                    )
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    print(f"Cannot submit unverified run ({exc})", file=sys.stderr)
                    return 1
                try:
                    with _verified_submission_predictions(run_dir, pages, manifest) as snapshot:
                        zip_path = dataset.build_submission(
                            pages, snapshot, run_dir / "submission"
                        )
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    print(f"Cannot package unverified predictions ({exc})", file=sys.stderr)
                    return 1
                print(f"Submission ready: {zip_path}")
                return 0
            if args.command == "score":
                return _score(pages, run_dir, root)
            return _run(
                pages,
                run_dir,
                args.provider,
                args.save_raw,
                dataset=args.dataset,
                split=args.split,
                root=root,
                resume=args.resume,
                dataset_revision=args.dataset_revision,
            )
    except RunInUseError as exc:
        print(exc, file=sys.stderr)
        return 1


def _compare(base: Path, candidate: Path) -> int:
    try:
        with ExitStack() as locks:
            for run_dir in sorted({base.resolve(), candidate.resolve()}):
                locks.enter_context(lock_run_directory(run_dir))
            report = compare_run_report(base, candidate)
            atomic_write_json(candidate / "comparison.json", report)
    except RunInUseError as exc:
        print(exc, file=sys.stderr)
        return 1
    verdict = report["verdict"]
    print(json.dumps(verdict, indent=2, allow_nan=False))
    return 0 if verdict["accepted"] else 1


def _score(pages, run_dir: Path, root: Path) -> int:
    try:
        run_manifest = load_run_manifest(run_dir)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Invalid run manifest ({type(exc).__name__}) in {run_dir}", file=sys.stderr)
        return 1
    if run_manifest is not None:
        selection = run_manifest.get("selection", {}).get("items", [])
        selected = {item.get("item_id") for item in selection if isinstance(item, dict)}
        pages = [p for p in pages if p.item_id in selected]
    else:
        manifest = run_dir / SELECTION_IDS_FILE
        if manifest.exists():
            selected = set(manifest.read_text(encoding="utf-8").split())
            pages = [p for p in pages if p.item_id in selected]
    report = score_run(pages, run_dir / "predictions", run_dir)
    print(json.dumps(json_safe(report), indent=2, allow_nan=False))
    if not report["pages"]:
        print(f"No page of the run has ground truth under {root}", file=sys.stderr)
        return 1
    return 0


def _run(
    selected,
    run_dir: Path,
    provider: str | None,
    save_raw: bool,
    *,
    dataset: str,
    split: str,
    root: Path,
    resume: bool = False,
    dataset_revision: str | None = None,
) -> int:
    predictions = run_dir / "predictions"
    if not selected:
        print("No pages selected", file=sys.stderr)
        return 1

    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        expected = build_run_manifest(
            dataset=dataset,
            split=split,
            run_name=run_dir.name,
            pages=selected,
            provider=provider,
            save_raw=save_raw,
            root=root,
            dataset_revision=dataset_revision,
        )
    except (OSError, ValueError) as exc:
        print(f"Cannot prepare benchmark run ({exc})", file=sys.stderr)
        return 1
    legacy_ids: set[str] = set()
    observed_toolbox: dict[str, str | int] = {}
    if resume:
        try:
            manifest = load_run_manifest(run_dir)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"Cannot resume invalid run manifest ({type(exc).__name__})", file=sys.stderr)
            return 1
        if manifest is not None:
            if manifest.get("identity_sha256") != expected["identity_sha256"]:
                print(
                    "Cannot resume: dataset, selection, source, software, hardware or "
                    "effective configuration differs from the saved run",
                    file=sys.stderr,
                )
                return 1
            expected_ids = set(expected["items"])
            if set(manifest.get("items", {})) != expected_ids:
                print("Cannot resume: saved item states do not match the selection", file=sys.stderr)
                return 1
            completed_identity = completed_toolbox_identity(manifest["items"])
            if completed_identity.status != "consistent":
                print(
                    "Cannot resume: completed pages have "
                    f"{completed_identity.status} Toolbox provenance",
                    file=sys.stderr,
                )
                return 1
            observed_toolbox = completed_identity.identity or {}
            invalid_items = []
            for page in selected:
                item = manifest["items"][page.item_id]
                if item.get("status") == "completed" and not completed_artifacts_are_valid(
                    predictions,
                    item,
                    page.item_id,
                    require_raw_payload=bool(expected["configuration"]["raw_payload_saved"]),
                ):
                    invalid_items.append((page.item_id, item))
                elif item.get("status") == "legacy_unverified":
                    legacy_ids.add(page.item_id)
            if invalid_items:
                _invalidate_run_artifacts(run_dir)
                for item_id, item in invalid_items:
                    _remove_item_artifacts(predictions, item_id)
                    item.update(status="not_executed", artifacts={})
        else:
            previous_ids = _manifest_ids(run_dir)
            selected_ids = {page.item_id for page in selected}
            if previous_ids and set(previous_ids) != selected_ids:
                print("Cannot resume legacy predictions with a different selection", file=sys.stderr)
                return 1
            manifest = expected
            for page in selected:
                if (predictions / f"{page.item_id}.md").is_file():
                    manifest["items"][page.item_id]["status"] = "legacy_unverified"
                    legacy_ids.add(page.item_id)
    else:
        # A fresh run replaces predictions and invalidates score/comparison files.
        _invalidate_run_artifacts(run_dir)
        shutil.rmtree(predictions, ignore_errors=True)
        manifest = expected

    predictions.mkdir(parents=True, exist_ok=True)
    selected_ids = [page.item_id for page in selected]
    atomic_write_text(
        run_dir / SELECTION_IDS_FILE,
        "".join(f"{item_id}\n" for item_id in selected_ids),
    )
    pages = [
        page for page in selected
        if page.item_id not in legacy_ids
        and manifest["items"][page.item_id].get("status") != "completed"
    ]
    if resume and (
        pages
        or any(item.get("status") != "completed" for item in manifest["items"].values())
    ):
        _invalidate_run_artifacts(run_dir)
    if not pages:
        manifest["status"] = "completed" if all(
            item.get("status") == "completed" for item in manifest["items"].values()
        ) else "partial"
        write_run_manifest(run_dir, manifest)
        if legacy_ids:
            print(
                "Nothing to do; legacy predictions were kept as legacy_unverified and "
                "cannot support an accepted comparison"
            )
        else:
            print(f"Nothing to do: every page has verified artifacts in {predictions}")
        return 0 if manifest["status"] == "completed" else 1

    manifest["status"] = "running"
    manifest.pop("finished_at", None)
    write_run_manifest(run_dir, manifest)
    interrupted = False
    pages_since_manifest_checkpoint = 0
    for page in pages:
        item = manifest["items"][page.item_id]
        _remove_item_artifacts(predictions, page.item_id)
        call_number = item.get("observed_call_count", 0) + 1
        call = {"call_number": call_number, "status": "running", "started_at": utc_now()}
        item.setdefault("observed_calls", []).append(call)
        item["observed_call_count"] = call_number
        item["status"] = "running"
        item["artifacts"] = {}
        checkpoint_now = False
        page_start = time.perf_counter()
        toolbox_call_start = time.perf_counter()
        toolbox_call_seconds = None
        input_integrity_check_seconds = 0.0
        try:
            result = toolbox.extract_structure(page.image_path, provider)
            toolbox_call_seconds = time.perf_counter() - toolbox_call_start
            call["toolbox_provenance"] = toolbox.execution_provenance(result)
            incoming_identity = toolbox_provenance_identity(call["toolbox_provenance"])
            if incoming_identity is None:
                raise ToolboxProvenanceInsufficient
            page_identity = merge_toolbox_identity(observed_toolbox, incoming_identity)
            if page_identity is None:
                raise ToolboxProvenanceMismatch
            input_check_start = time.perf_counter()
            input_matches_manifest = sha256_file(page.image_path) == item["input_sha256"]
            input_integrity_check_seconds = time.perf_counter() - input_check_start
            if not input_matches_manifest:
                raise RuntimeError("benchmark input changed during extraction")
            canonical = core.payload_to_canonical(result, enrich_math=False)
            outputs = {
                "markdown": (
                    f"{page.item_id}.md",
                    document_to_markdown(canonical).encode("utf-8"),
                    "text/markdown",
                ),
                "blocks": (
                    f"{page.item_id}.blocks.json",
                    json.dumps(core.provider_blocks(result), ensure_ascii=False,
                               allow_nan=False).encode("utf-8"),
                    "application/json",
                ),
            }
            if save_raw:
                outputs["raw_payload"] = (
                    f"{page.item_id}.provider.json",
                    json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                    "application/json",
                )
            artifacts = {}
            for key, (filename, payload, media_type) in outputs.items():
                atomic_write_bytes(predictions / filename, payload)
                artifacts[key] = {
                    "path": filename,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "size_bytes": len(payload),
                    "media_type": media_type,
                }
            call.update(
                status="completed",
                ended_at=utc_now(),
                toolbox_call_seconds=round(toolbox_call_seconds, 6),
                input_integrity_check_seconds=round(input_integrity_check_seconds, 6),
                page_seconds=round(time.perf_counter() - page_start, 6),
            )
            item["status"] = "completed"
            item["artifacts"] = artifacts
            item["last_error_type"] = None
            observed_toolbox = page_identity
            print(f"[OK] {page.item_id} ({call['page_seconds']:.1f}s)")
        except KeyboardInterrupt:
            if toolbox_call_seconds is None:
                toolbox_call_seconds = time.perf_counter() - toolbox_call_start
            call.update(
                status="cancelled",
                ended_at=utc_now(),
                toolbox_call_seconds=round(toolbox_call_seconds, 6),
                input_integrity_check_seconds=round(input_integrity_check_seconds, 6),
                page_seconds=round(time.perf_counter() - page_start, 6),
            )
            item["status"] = "cancelled"
            interrupted = True
            checkpoint_now = True
        except Exception as exc:
            if toolbox_call_seconds is None:
                toolbox_call_seconds = time.perf_counter() - toolbox_call_start
            call.update(
                status="failed",
                ended_at=utc_now(),
                toolbox_call_seconds=round(toolbox_call_seconds, 6),
                input_integrity_check_seconds=round(input_integrity_check_seconds, 6),
                page_seconds=round(time.perf_counter() - page_start, 6),
                error_type=type(exc).__name__,
            )
            item["status"] = "failed"
            item["last_error_type"] = type(exc).__name__
            print(f"[FAIL] {page.item_id} ({type(exc).__name__})", file=sys.stderr)
            if isinstance(exc, ToolboxProvenanceMismatch):
                print(
                    "Toolbox producer changed; use the original deployment or start a new run",
                    file=sys.stderr,
                )
                checkpoint_now = True
                break
            if isinstance(exc, ToolboxProvenanceInsufficient):
                print(
                    "Toolbox producer provenance is insufficient; results cannot be accepted",
                    file=sys.stderr,
                )
                checkpoint_now = True
                break
        finally:
            pages_since_manifest_checkpoint += 1
            if checkpoint_now or pages_since_manifest_checkpoint >= MANIFEST_CHECKPOINT_PAGES:
                write_run_manifest(run_dir, manifest)
                pages_since_manifest_checkpoint = 0
        if interrupted:
            break

    statuses = [item.get("status") for item in manifest["items"].values()]
    if interrupted:
        manifest["status"] = "cancelled"
    elif all(status == "completed" for status in statuses):
        manifest["status"] = "completed"
    elif not any(status == "completed" for status in statuses) and any(
        status == "failed" for status in statuses
    ):
        manifest["status"] = "failed"
    else:
        manifest["status"] = "partial"
    manifest["finished_at"] = utc_now()
    write_run_manifest(run_dir, manifest)
    completed_total = sum(status == "completed" for status in statuses)
    failed_total = sum(status == "failed" for status in statuses)
    legacy_total = sum(status == "legacy_unverified" for status in statuses)
    print(
        f"Done: {completed_total}/{len(selected)} completed, {failed_total} failed, "
        f"{legacy_total} legacy_unverified, status={manifest['status']} -> {predictions}"
    )
    return 130 if interrupted else (0 if manifest["status"] == "completed" else 1)


def _invalidate_run_artifacts(run_dir: Path) -> None:
    (run_dir / "submission" / SUBMISSION_FILE).unlink(missing_ok=True)
    invalidate_score_artifacts(run_dir)


def _remove_item_artifacts(predictions: Path, item_id: str) -> None:
    for name in (
        f"{item_id}.md",
        f"{item_id}.blocks.json",
        f"{item_id}.provider.json",
    ):
        (predictions / name).unlink(missing_ok=True)


def _manifest_ids(run_dir: Path) -> list[str]:
    manifest = run_dir / SELECTION_IDS_FILE
    return manifest.read_text(encoding="utf-8").split() if manifest.exists() else []


def _is_path_segment(value: str) -> bool:
    return bool(value) and value not in {".", ".."} and "/" not in value and "\\" not in value


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
