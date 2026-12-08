"""Evaluate and publish a verified Dr.DocBench snapshot."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from scripts.bench.datasets.drdocbench import DrDocBench
from scripts.bench.run_manifest import (
    OFFICIAL_RESULT_FILE,
    atomic_write_json,
    digest,
    lock_run_directory,
    sha256_file,
    validate_completed_run,
)


def _verified_snapshot(
    root: Path, run_dir: Path, split: str, *, expected_snapshot: Path | None = None
) -> Path:
    dataset = DrDocBench()
    pages = dataset.pages(root)
    manifest = validate_completed_run(run_dir, pages, dataset=dataset.name, split=split, root=root)
    return dataset.build_official_snapshot(
        pages,
        run_dir / "predictions",
        run_dir / "official-snapshots",
        root,
        manifest,
        expected_snapshot=expected_snapshot,
    )


def evaluate_official(
    root: Path, run_dir: Path, split: str, python: Path, evaluator: Path, config: Path
) -> Path:
    with lock_run_directory(run_dir):
        snapshot = _verified_snapshot(root, run_dir, split)
        snapshot_metadata = snapshot / "snapshot.json"
        snapshot_hash = sha256_file(snapshot_metadata)
        metadata = json.loads(snapshot_metadata.read_text(encoding="utf-8"))

    print(f"verified snapshot: {snapshot}", flush=True)
    output = run_dir / "official"
    output.mkdir(exist_ok=True)
    attempt = Path(mkdtemp(prefix="evaluation-", dir=output))
    subprocess.run(
        [
            str(python),
            str(evaluator),
            "--config", str(config),
            "--gt_root", str(snapshot / "ground_truth"),
            "--pred_path", str(snapshot / "predictions"),
            "--save_name", attempt.name,
        ],
        cwd=attempt,
        check=True,
    )
    result_path = attempt / "result" / f"{attempt.name}_metric_result.json"
    # Represent undefined metrics as null in the published JSON.
    metrics = json.loads(result_path.read_text(encoding="utf-8"), parse_constant=lambda _: None)
    if not isinstance(metrics, dict):
        raise ValueError("the official evaluator result is not a JSON object")

    with lock_run_directory(run_dir):
        _verified_snapshot(root, run_dir, split, expected_snapshot=snapshot)
        if sha256_file(snapshot_metadata) != snapshot_hash:
            raise ValueError("the evaluated snapshot metadata changed")
        metrics["acessilia_snapshot"] = {
            "run_id": metadata["run_id"],
            "identity_sha256": metadata["identity_sha256"],
            "selection_sha256": metadata["selection_sha256"],
            "references_sha256": metadata["references_sha256"],
            "snapshot_sha256": snapshot_hash,
            "files_sha256": digest(metadata["files"]),
        }
        published = run_dir / OFFICIAL_RESULT_FILE
        atomic_write_json(published, metrics)
    return published


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("split")
    parser.add_argument("python", type=Path)
    parser.add_argument("evaluator", type=Path)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    result = evaluate_official(
        args.root.resolve(),
        args.run_dir.resolve(),
        args.split,
        args.python.absolute(),
        args.evaluator.resolve(),
        args.config.resolve(),
    )
    print(f"saved {result}")


if __name__ == "__main__":
    main()
