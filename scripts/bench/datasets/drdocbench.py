"""Dr.DocBench (DocInsights 2026): one page per item, GT as markdown.

Local tree, as released on HuggingFace (2077AIDataFoundation/DrDocBench):

    <root>/<subject>/<document_id>/images/page_<N>.jpg
    <root>/<subject>/<document_id>/mds/<document_id>_<N>.md   (dev only)

The EvalAI test package has no ``images/`` level; both layouts are read.
Port of ``scripts/drbench/{download_gt,build_submission,page_record}.py``
(tag drbench-2026-snapshot).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from scripts.bench import toolbox
from scripts.bench.datasets.base import BenchPage

DATASET_ID = "dr-docbench"
HF_REPO = "2077AIDataFoundation/DrDocBench"
SUBMISSION_FILE = "submission.zip"


class DrDocBench:
    name = "drdocbench"

    def download(self, split: str, root: Path, limit: int | None = None) -> int:
        """Page images from the Toolbox; GT markdown from the Toolbox, else HuggingFace."""
        written = 0
        for raw in toolbox.list_items(DATASET_ID, split, limit):
            item_id = raw.get("id") or raw.get("item_id") or ""
            meta = raw.get("metadata") or {}
            document_id = meta.get("document_id") or item_id.rsplit("_p", 1)[0]
            page = int(meta.get("page") or item_id.rsplit("_p", 1)[-1])
            subject = meta.get("subject") or "UNKNOWN"
            base = root / subject / document_id
            image = base / "images" / f"page_{page}.jpg"
            md = base / "mds" / f"{document_id}_{page}.md"
            if image.exists() and (split != "dev" or md.exists()):
                continue
            item = toolbox.get_item(DATASET_ID, split, item_id)
            refs = item.get("artifacts", [])
            image_ref = next((r for r in refs if str(r.get("media_type", "")).startswith("image/")), None)
            if image_ref and not image.exists():
                _write(image, toolbox.get_artifact(DATASET_ID, split, item_id, image_ref["path"]))
            if not image.exists():
                print(f"[WARN] {item_id}: no page image", file=sys.stderr)
                continue
            if split == "dev" and not md.exists():
                md_ref = next((r for r in refs if str(r.get("path", "")).endswith(".md")), None)
                data = toolbox.get_artifact(DATASET_ID, split, item_id, md_ref["path"]) if md_ref else None
                if data:
                    _write(md, data)
                else:
                    _hf_download(f"dev/{subject}/{document_id}/mds/{document_id}_{page}.md", md)
            written += 1
        return written

    def pages(self, root: Path) -> list[BenchPage]:
        pages = []
        for image in root.rglob("page_*.jpg"):
            doc_dir = image.parent.parent if image.parent.name == "images" else image.parent
            document_id = doc_dir.name
            page = int(image.stem.split("_")[-1])
            gt = doc_dir / "mds" / f"{document_id}_{page}.md"
            pages.append(BenchPage(
                item_id=f"{document_id}_p{page}",
                document_id=document_id,
                page=page,
                image_path=image,
                gt_path=gt if gt.exists() else None,
                meta={"subject": doc_dir.parent.name},
            ))
        return sorted(pages, key=lambda p: p.item_id)

    def build_submission(self, pages: list[BenchPage], predictions: Path, out: Path) -> Path:
        """``submission.zip`` holding ``predictions.jsonl`` (subject, document_id, page, markdown).

        Every page of the tree must have a prediction: EvalAI rejects missing pages.
        """
        missing = [p.item_id for p in pages if not (predictions / f"{p.item_id}.md").exists()]
        if missing:
            raise SystemExit(f"{len(missing)} pages without prediction, e.g. {missing[:3]}")
        lines = [
            json.dumps({
                "subject": p.meta["subject"],
                "document_id": p.document_id,
                "page": p.page,
                "markdown": (predictions / f"{p.item_id}.md").read_text(encoding="utf-8"),
            }, ensure_ascii=False)
            for p in pages
        ]
        out.mkdir(parents=True, exist_ok=True)
        zip_path = out / SUBMISSION_FILE
        with TemporaryDirectory(prefix=".archive-", dir=out) as staging:
            staged_zip = Path(staging) / SUBMISSION_FILE
            with zipfile.ZipFile(staged_zip, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("predictions.jsonl", "\n".join(lines) + "\n")
            os.replace(staged_zip, zip_path)
        return zip_path


    def build_official_tree(self, pages: list[BenchPage], predictions: Path, out: Path) -> int:
        """Prediction tree of the official evaluator (``tools/multipage_pdf_validation.py``),
        one-page windows: ``<out>/<subject>/<document_id>_page_<N>-<N>.md``."""
        if out.exists():
            shutil.rmtree(out)
        n = 0
        for p in pages:
            src = predictions / f"{p.item_id}.md"
            if src.exists():
                dst = out / p.meta["subject"] / f"{p.document_id}_page_{p.page}-{p.page}.md"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                n += 1
        return n

    def build_official_snapshot(
        self,
        pages: list[BenchPage],
        predictions: Path,
        snapshot_root: Path,
        dataset_root: Path,
        manifest: dict,
        *,
        expected_snapshot: Path | None = None,
    ) -> Path:
        """Build or revalidate a snapshot of the exact official scoring inputs."""
        run_id = manifest.get("run_id")
        identity_sha256 = manifest.get("identity_sha256")
        selection = manifest.get("selection")
        if (
            not isinstance(run_id, str)
            or len(run_id) != 32
            or any(character not in "0123456789abcdef" for character in run_id)
            or not isinstance(identity_sha256, str)
            or not isinstance(selection, dict)
        ):
            raise ValueError("run manifest has no snapshot identity")
        descriptors = {
            item["item_id"]: item
            for item in selection.get("items", [])
            if isinstance(item, dict) and isinstance(item.get("item_id"), str)
        }
        states = manifest.get("items")
        if not isinstance(states, dict) or len(descriptors) != len(pages):
            raise ValueError("run manifest does not describe the selected pages")

        root = dataset_root.resolve()
        expected_files: dict[str, str] = {}
        copy_sources: list[tuple[Path, str, str]] = []
        for page in pages:
            descriptor = descriptors.get(page.item_id)
            state = states.get(page.item_id)
            artifacts = state.get("artifacts") if isinstance(state, dict) else None
            prediction_artifact = artifacts.get("markdown") if isinstance(artifacts, dict) else None
            if page.gt_path is None:
                raise ValueError(f"official evaluation requires a reference for {page.item_id}")
            if not isinstance(descriptor, dict) or not isinstance(prediction_artifact, dict):
                raise ValueError(f"run manifest is incomplete for {page.item_id}")
            try:
                image_relative = page.image_path.resolve().relative_to(root).as_posix()
                reference_relative = page.gt_path.resolve().relative_to(root).as_posix()
            except ValueError as exc:
                raise ValueError(f"dataset file for {page.item_id} is outside {dataset_root}") from exc
            official_prediction = (
                Path("predictions")
                / page.meta["subject"]
                / f"{page.document_id}_page_{page.page}-{page.page}.md"
            ).as_posix()
            sources = (
                (page.image_path, f"ground_truth/{image_relative}", descriptor.get("input_sha256")),
                (page.gt_path, f"ground_truth/{reference_relative}", descriptor.get("reference_sha256")),
                (
                    predictions / f"{page.item_id}.md",
                    official_prediction,
                    prediction_artifact.get("sha256"),
                ),
            )
            for source, relative, expected_hash in sources:
                if not isinstance(expected_hash, str) or len(expected_hash) != 64:
                    raise ValueError(f"run manifest has no valid hash for {page.item_id}")
                if relative in expected_files:
                    raise ValueError(f"duplicate official snapshot path: {relative}")
                expected_files[relative] = expected_hash
                copy_sources.append((source, relative, expected_hash))

        snapshot_metadata = {
            "schema": "acessilia-official-evaluation-snapshot",
            "schema_version": 1,
            "run_id": run_id,
            "identity_sha256": identity_sha256,
            "selection_sha256": selection.get("sha256"),
            "references_sha256": selection.get("references_sha256"),
            "files": expected_files,
        }
        metadata_bytes = (
            json.dumps(snapshot_metadata, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode("utf-8")
        snapshot = snapshot_root / f"{run_id}-{hashlib.sha256(metadata_bytes).hexdigest()}"
        if expected_snapshot is not None and snapshot != expected_snapshot:
            raise ValueError("the current run no longer matches the evaluated snapshot")
        if expected_snapshot is not None or snapshot.exists():
            self._validate_official_snapshot(snapshot, snapshot_metadata)
            return snapshot

        snapshot_root.mkdir(parents=True, exist_ok=True)
        staging = snapshot_root / f".{run_id}.{uuid4().hex}.tmp"
        try:
            for source, relative, expected_hash in copy_sources:
                destination = staging / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
                if _sha256_file(destination) != expected_hash:
                    raise ValueError(f"snapshot source changed while copying: {source}")
            (staging / "snapshot.json").write_bytes(metadata_bytes)
            os.replace(staging, snapshot)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        return snapshot

    @staticmethod
    def _validate_official_snapshot(snapshot: Path, expected_metadata: dict) -> None:
        if snapshot.is_symlink():
            raise ValueError(f"official snapshot is a symlink: {snapshot}")
        try:
            metadata = json.loads((snapshot / "snapshot.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"existing official snapshot is invalid: {snapshot}") from exc
        if metadata != expected_metadata:
            raise ValueError(f"existing official snapshot does not match this run: {snapshot}")
        for path in snapshot.rglob("*"):
            if path.is_symlink():
                raise ValueError(f"existing official snapshot contains a symlink: {path}")
        expected_paths = set(expected_metadata["files"]) | {"snapshot.json"}
        actual_paths = {
            path.relative_to(snapshot).as_posix()
            for path in snapshot.rglob("*")
            if path.is_file()
        }
        if actual_paths != expected_paths:
            raise ValueError(f"existing official snapshot contents do not match this run: {snapshot}")
        for relative, expected_hash in expected_metadata["files"].items():
            path = snapshot / relative
            if not path.is_file() or path.is_symlink() or _sha256_file(path) != expected_hash:
                raise ValueError(f"existing official snapshot artifact is invalid: {relative}")


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _hf_download(repo_path: str, dest: Path) -> None:
    try:
        from huggingface_hub import hf_hub_download
    except ImportError:
        print("[WARN] huggingface_hub not installed; GT not downloaded", file=sys.stderr)
        return
    try:
        _write(dest, Path(hf_hub_download(HF_REPO, repo_path, repo_type="dataset")).read_bytes())
    except Exception as e:  # noqa: BLE001 - report and continue with the next page
        print(f"[WARN] HF download failed for {repo_path}: {e}", file=sys.stderr)
