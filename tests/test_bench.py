import json
import os
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from docstruct.evaluation.holdout import partition
from scripts.bench import __main__ as cli, core, run_manifest
from scripts.bench.datasets import BenchPage
from scripts.bench.datasets.drdocbench import DrDocBench
from scripts.bench.report import (
    _coverage_pair_issues,
    _identity_pair_issues,
    _read_windows,
    compare_run_report,
    score_run,
)
from scripts.bench.run_manifest import (
    OFFICIAL_RESULT_FILE,
    STRUCTURE_PROTOCOL,
    RunInUseError,
    _dataset_revision,
    completed_artifacts_are_valid,
    completed_toolbox_identity,
    digest,
    load_run_manifest,
    lock_run_directory,
    selection_snapshot,
    sha256_file,
    toolbox_provenance_identity,
    validate_completed_run,
)
from scripts.bench.slurm import deployment_identity, official_evaluation

DOC = "0a1b2c3d-0000-4000-8000-000000000001"


def _provenance(provider="docling", provider_version="1", model_versions=None):
    return {
        "capability": "document.structure.extract",
        "capability_version": 1,
        "provider": provider,
        "provider_version": provider_version,
        "parameters_hash": "sha256:" + "a" * 64,
        "model_versions": (
            {"layout": "model-v1"} if model_versions is None else model_versions
        ),
    }


def _tree(root, pages=(1, 2), gt=True):
    for n in pages:
        base = root / "MATH" / DOC
        (base / "images").mkdir(parents=True, exist_ok=True)
        (base / "images" / f"page_{n}.jpg").write_bytes(b"jpg")
        if gt:
            (base / "mds").mkdir(exist_ok=True)
            (base / "mds" / f"{DOC}_{n}.md").write_text(f"# Page {n}\n\nBody {n}\n", encoding="utf-8")


def test_manifest_elements_map_to_canonical_blocks():
    elements = [
        {"type": "paragraph", "text": "$x^2$", "reading_order": 3},
        {"type": "title", "text": "Title", "reading_order": 1},
        {"type": "picture", "text": "ignored", "reading_order": 2},
        {"type": "formula", "text": "$$ a  +  b $$", "reading_order": 4},
        {"type": "table", "text": "", "reading_order": 5,
         "metadata": {"table_ast": {"body": [{"cells": [{"text": "1"}]}]}}},
    ]
    assert core.elements_to_canonical_blocks(elements) == [
        {"type": "heading", "level": 1, "text": "Title"},
        {"type": "math", "text": "x^2"},
        {"type": "math", "text": "a + b"},
        {"type": "table", "html": "<table><tr><td>1</td></tr></table>"},
    ]


def test_payload_without_heading_has_no_synthetic_title():
    result = {"document": {"elements": [{"type": "paragraph", "text": "Only text"}]}}
    assert core.payload_to_canonical(result)["title"] == ""


def test_provider_blocks_carry_bbox_and_page_size():
    result = {"document": {
        "pages": [{"page_number": 1, "size": {"width": 100, "height": 200}}],
        "elements": [{"id": "e1", "type": "Text", "text": "t", "reading_order": 0,
                      "provenance": [{"page_number": 1, "bbox": {
                          "left": 1, "top": 2, "right": 3, "bottom": 4, "coord_origin": "TOPLEFT"}}]}],
    }}
    [block] = core.provider_blocks(result)
    assert block["bbox"] == [1, 2, 3, 4]
    assert block["page_size"] == [100, 200]
    assert block["type"] == "text"


def test_drdocbench_reads_both_layouts(tmp_path):
    _tree(tmp_path)
    flat = tmp_path / "SCI" / "doc9"
    flat.mkdir(parents=True)
    (flat / "page_3.jpg").write_bytes(b"jpg")

    pages = DrDocBench().pages(tmp_path)

    assert [p.item_id for p in pages] == [f"{DOC}_p1", f"{DOC}_p2", "doc9_p3"]
    assert pages[0].meta == {"subject": "MATH"} and pages[0].gt_path.name == f"{DOC}_1.md"
    assert pages[2].gt_path is None and pages[2].meta == {"subject": "SCI"}


def test_submission_requires_every_page(tmp_path):
    _tree(tmp_path / "data")
    pages = DrDocBench().pages(tmp_path / "data")
    preds = tmp_path / "preds"
    preds.mkdir()
    (preds / f"{DOC}_p1.md").write_text("one", encoding="utf-8")
    with pytest.raises(SystemExit):
        DrDocBench().build_submission(pages, preds, tmp_path / "out")

    (preds / f"{DOC}_p2.md").write_text("two", encoding="utf-8")
    zip_path = DrDocBench().build_submission(pages, preds, tmp_path / "out")

    rows = [json.loads(line) for line in
            zipfile.ZipFile(zip_path).read("predictions.jsonl").decode().splitlines()]
    assert rows[0] == {"subject": "MATH", "document_id": DOC, "page": 1, "markdown": "one"}


def test_submit_rejects_changed_predictions_and_dataset(tmp_path, monkeypatch, capsys):
    root = tmp_path / "data"
    _tree(root)
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["--dataset", "drdocbench", "--root", str(root)]

    assert cli.main(["run", *args]) == 0
    prediction = run / "predictions" / f"{DOC}_p1.md"
    original_prediction = prediction.read_bytes()
    prediction.write_bytes(b"modified prediction")
    assert cli.main(["submit", *args]) == 1
    assert "artifacts are incomplete or invalid" in capsys.readouterr().err
    prediction.write_bytes(original_prediction)

    (root / "MATH" / DOC / "images" / "page_1.jpg").write_bytes(b"changed dataset")
    assert cli.main(["submit", *args]) == 1
    assert "selection or references differ" in capsys.readouterr().err
    assert not (run / "submission" / "submission.zip").exists()


def test_run_and_submission_reject_a_changed_drdocbench_subject(tmp_path, monkeypatch, capsys):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(["run", *args]) == 0
    assert cli.main(["submit", *args]) == 0
    submission = run / "submission" / "submission.zip"
    original_archive = submission.read_bytes()
    (root / "MATH").rename(root / "SCIENCE")

    assert cli.main(["run", *args, "--resume"]) == 1
    assert "differs from the saved run" in capsys.readouterr().err
    assert cli.main(["submit", *args]) == 1
    assert "selection or references differ" in capsys.readouterr().err
    assert submission.read_bytes() == original_archive


def test_submit_blocks_run_until_zip_is_written(tmp_path, monkeypatch, capsys):
    root = tmp_path / "data"
    _tree(root)
    run_dir = _stub_toolbox(tmp_path, monkeypatch)
    args = ["--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(["run", *args]) == 0
    zip_path = run_dir / "submission" / "submission.zip"

    with lock_run_directory(run_dir):
        assert cli.main(["submit", *args]) == 1
    assert "Run is already in use" in capsys.readouterr().err
    assert not zip_path.exists()

    read_text = Path.read_text
    write_entry = zipfile.ZipFile.writestr

    def read_prediction(path, *read_args, **read_kwargs):
        result = read_text(path, *read_args, **read_kwargs)
        if path.name == f"{DOC}_p1.md" and path != run_dir / "predictions" / f"{DOC}_p1.md":
            assert cli.main(["run", *args]) == 1
            assert "Run is already in use" in capsys.readouterr().err
        return result

    def write_prediction_entry(archive, *write_args, **write_kwargs):
        assert cli.main(["run", *args]) == 1
        assert "Run is already in use" in capsys.readouterr().err
        assert not zip_path.exists()
        return write_entry(archive, *write_args, **write_kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", read_prediction)
        patch.setattr(zipfile.ZipFile, "writestr", write_prediction_entry)
        assert cli.main(["submit", *args]) == 0

    with zipfile.ZipFile(zip_path) as submission:
        rows = [json.loads(line) for line in submission.read("predictions.jsonl").splitlines()]
    assert [row["page"] for row in rows] == [1, 2]
    assert [row["markdown"] for row in rows] == [
        read_text(run_dir / "predictions" / f"{DOC}_p{page}.md", encoding="utf-8")
        for page in (1, 2)
    ]
    assert cli.main(["run", *args]) == 0
    assert not zip_path.exists()


def test_failed_submission_write_preserves_previous_archive(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(["run", *args]) == 0
    assert cli.main(["submit", *args]) == 0
    archive = run / "submission" / "submission.zip"
    original = archive.read_bytes()
    write_entry = zipfile.ZipFile.writestr

    def fail_after_writing(zf, *args, **kwargs):
        write_entry(zf, *args, **kwargs)
        raise OSError("simulated failure")

    monkeypatch.setattr(zipfile.ZipFile, "writestr", fail_after_writing)
    assert cli.main(["submit", *args]) == 1
    assert archive.read_bytes() == original
    assert list(archive.parent.iterdir()) == [archive]


def test_submit_rejects_prediction_changed_after_validation(tmp_path, monkeypatch, capsys):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["submit", "--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(["run", *args[1:]]) == 0
    prediction = run / "predictions" / f"{DOC}_p1.md"
    validate = cli.validate_completed_run

    def validate_then_mutate(*validate_args, **validate_kwargs):
        manifest = validate(*validate_args, **validate_kwargs)
        prediction.write_text("raced mutation", encoding="utf-8")
        return manifest

    monkeypatch.setattr(cli, "validate_completed_run", validate_then_mutate)

    assert cli.main(args) == 1
    assert "changed while snapshotting" in capsys.readouterr().err
    assert not (run / "submission" / "submission.zip").exists()


def test_submit_packages_the_hash_verified_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(["run", *args]) == 0
    prediction = run / "predictions" / f"{DOC}_p1.md"
    original = prediction.read_text(encoding="utf-8")
    build_submission = DrDocBench.build_submission

    def mutate_after_snapshot(self, pages, snapshot, out):
        prediction.write_text("late mutation", encoding="utf-8")
        return build_submission(self, pages, snapshot, out)

    monkeypatch.setattr(DrDocBench, "build_submission", mutate_after_snapshot)

    assert cli.main(["submit", *args]) == 0
    zip_path = run / "submission" / "submission.zip"
    with zipfile.ZipFile(zip_path) as submission:
        [row] = [json.loads(line) for line in submission.read("predictions.jsonl").splitlines()]
    assert row["markdown"] == original


def test_score_counts_missing_prediction_as_miss_and_compare_runs(tmp_path):
    _tree(tmp_path / "data")
    pages = DrDocBench().pages(tmp_path / "data")
    preds = tmp_path / "preds"
    preds.mkdir()
    (preds / f"{DOC}_p1.md").write_text("# Page 1\n\nBody 1\n", encoding="utf-8")

    base_run = tmp_path / "base"
    base_run.mkdir()
    (base_run / "comparison.json").write_text("stale", encoding="utf-8")
    report = score_run(pages, preds, base_run)

    assert report["pages"] == 2
    assert not (base_run / "comparison.json").exists()
    rows = [json.loads(line) for line in (tmp_path / "base" / "pages.jsonl").read_text().splitlines()]
    assert rows[0]["text"] == pytest.approx(100.0)
    assert rows[1]["text"] == pytest.approx(0.0)
    assert all("teds" not in row and row["table_specificity"] == 100.0 for row in rows)
    assert report["table_specificity"] == 100.0
    assert report["coverage"]["scorable_by_metric"]["teds"]["scorable"] == 0
    assert (tmp_path / "base" / "drilldown.csv").read_text().splitlines()[1].startswith(f"{DOC}_p2,")

    (preds / f"{DOC}_p2.md").write_text("# Page 2\n\nBody 2\n", encoding="utf-8")
    score_run(pages, preds, tmp_path / "candidate")
    comparison = compare_run_report(tmp_path / "base", tmp_path / "candidate")
    assert not comparison["verdict"]["accepted"]
    assert not comparison["measurement"]["gate_applied"]
    subset = partition(f"{DOC}_page_1")
    assert comparison["diagnostic_metric_deltas"]["text"][subset] == pytest.approx(50.0)


def test_cli_run_writes_markdown_and_blocks(tmp_path, monkeypatch):
    _tree(tmp_path / "data", pages=(1,))
    monkeypatch.setattr(cli, "VAR", tmp_path / "var")
    monkeypatch.setattr(cli.toolbox, "extract_structure", lambda image, provider: {
        "document": {"elements": [{"type": "title", "text": "Page 1", "reading_order": 0},
                                  {"type": "text", "text": "Body 1", "reading_order": 1}]},
        "provenance": {**_provenance(), "duration_ms": 21,
                       "cache_hit": True, "model_versions": {"layout": "model-v1"},
                       "cache_key": "do-not-persist"}})

    assert cli.main(["run", "--dataset", "drdocbench", "--root", str(tmp_path / "data")]) == 0
    assert cli.main(["score", "--dataset", "drdocbench", "--root", str(tmp_path / "data")]) == 0

    run = tmp_path / "var" / "drdocbench" / "dev" / "latest"
    assert (run / "predictions" / f"{DOC}_p1.md").read_text() == "# Page 1\n\nBody 1\n"
    assert (run / "predictions" / f"{DOC}_p1.blocks.json").exists()
    assert json.loads((run / "report.json").read_text())["overall"] == pytest.approx(100.0)
    manifest = json.loads((run / "run-manifest.json").read_text())
    call = manifest["items"][f"{DOC}_p1"]["observed_calls"][0]
    assert call["toolbox_provenance"]["cache_hit"] is True
    assert call["toolbox_provenance"]["duration_ms"] == 21
    assert call["toolbox_provenance"]["model_versions"] == {"layout": "model-v1"}
    assert "cache_key" not in call["toolbox_provenance"]
    assert manifest["evaluation"]["gate"]["kind"] == "improvement"


def test_official_tree_uses_one_page_windows(tmp_path):
    _tree(tmp_path / "data")
    pages = DrDocBench().pages(tmp_path / "data")
    preds = tmp_path / "preds"
    preds.mkdir()
    (preds / f"{DOC}_p2.md").write_text("two", encoding="utf-8")

    assert DrDocBench().build_official_tree(pages, preds, tmp_path / "official") == 1
    assert (tmp_path / "official" / "MATH" / f"{DOC}_page_2-2.md").read_text() == "two"


def test_official_snapshot_preserves_verified_sources(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["run", "--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(args) == 0
    pages = DrDocBench().pages(root)
    manifest = validate_completed_run(
        run, pages, dataset="drdocbench", split="dev", root=root
    )

    snapshot = DrDocBench().build_official_snapshot(
        pages, run / "predictions", run / "official-snapshots", root, manifest
    )
    image = snapshot / "ground_truth" / "MATH" / DOC / "images" / "page_1.jpg"
    reference = snapshot / "ground_truth" / "MATH" / DOC / "mds" / f"{DOC}_1.md"
    prediction = snapshot / "predictions" / "MATH" / f"{DOC}_page_1-1.md"
    assert image.read_bytes() == b"jpg"
    assert reference.read_text(encoding="utf-8").startswith("# Page 1")
    assert "Body" in prediction.read_text(encoding="utf-8")

    (root / "MATH" / DOC / "images" / "page_1.jpg").write_bytes(b"changed")
    (run / "predictions" / f"{DOC}_p1.md").write_text("changed")
    assert image.read_bytes() == b"jpg"
    assert "Body" in prediction.read_text(encoding="utf-8")

    (snapshot / "predictions" / "MATH" / "unexpected.md").write_text("unexpected")
    with pytest.raises(ValueError, match="snapshot contents do not match"):
        DrDocBench().build_official_snapshot(
            pages, run / "predictions", run / "official-snapshots", root, manifest
        )


def test_official_snapshot_rejects_run_id_path_traversal(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    assert cli.main(["run", "--dataset", "drdocbench", "--root", str(root)]) == 0
    pages = DrDocBench().pages(root)
    manifest = validate_completed_run(
        run, pages, dataset="drdocbench", split="dev", root=root
    )
    manifest["run_id"] = "../escape"

    with pytest.raises(ValueError, match="snapshot identity"):
        DrDocBench().build_official_snapshot(
            pages, run / "predictions", run / "official-snapshots", root, manifest
        )
    assert not (run / "escape").exists()


@pytest.mark.parametrize("change", [None, "replacement", "repair", "snapshot"])
def test_official_result_is_bound_to_the_current_snapshot(tmp_path, monkeypatch, change):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(["run", *args]) == 0
    manifest = load_run_manifest(run)
    published = run / OFFICIAL_RESULT_FILE
    if change in {"replacement", "repair"}:
        published.write_text('{"TEDS": 20}')
    evaluator = tmp_path / "evaluator.py"
    evaluator.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "output = Path('result')\n"
        "output.mkdir()\n"
        "(output / f'{sys.argv[-1]}_metric_result.json')"
        ".write_text('{\"TEDS\": 91, \"CDM\": NaN}')\n"
    )
    run_subprocess = subprocess.run

    def run_and_change_snapshot(command, *run_args, **kwargs):
        finished = run_subprocess(command, *run_args, **kwargs)
        if len(command) < 2 or command[1] != str(evaluator):
            return finished
        if change == "replacement":
            assert cli.main(["run", *args]) == 0
        elif change == "repair":
            (run / "predictions" / f"{DOC}_p1.md").write_text("corrupted")
            monkeypatch.setattr(cli.toolbox, "extract_structure", lambda *args: {
                "document": {"elements": []}, "provenance": _provenance(),
            })
            assert cli.main(["run", *args, "--resume"]) == 0
            assert load_run_manifest(run)["run_id"] == manifest["run_id"]
        elif change == "snapshot":
            predictions = Path(command[command.index("--pred_path") + 1])
            next(predictions.rglob("*.md")).write_text("corrupted snapshot")
        return finished

    monkeypatch.setattr(official_evaluation.subprocess, "run", run_and_change_snapshot)
    write_json = official_evaluation.atomic_write_json

    def publish_under_lock(path, metrics):
        with pytest.raises(RunInUseError), lock_run_directory(run):
            pytest.fail("publishing without the run lock")
        write_json(path, metrics)

    monkeypatch.setattr(official_evaluation, "atomic_write_json", publish_under_lock)
    evaluation_args = (root, run, "dev", Path(sys.executable), evaluator, tmp_path / "config.yaml")
    if change:
        with pytest.raises(ValueError, match="snapshot"):
            official_evaluation.evaluate_official(*evaluation_args)
        assert not published.exists()
        if change == "repair":
            change = None
            assert official_evaluation.evaluate_official(*evaluation_args) == published
            assert len(list((run / "official-snapshots").glob("*/snapshot.json"))) == 2
        return

    assert official_evaluation.evaluate_official(*evaluation_args) == published
    result = json.loads(published.read_text())
    snapshot_metadata = next((run / "official-snapshots").glob("*/snapshot.json"))
    assert result["TEDS"] == 91
    assert result["CDM"] is None
    assert result["acessilia_snapshot"] == {
        "run_id": manifest["run_id"],
        "identity_sha256": manifest["identity_sha256"],
        "selection_sha256": manifest["selection"]["sha256"],
        "references_sha256": manifest["selection"]["references_sha256"],
        "snapshot_sha256": sha256_file(snapshot_metadata),
        "files_sha256": digest(json.loads(snapshot_metadata.read_text())["files"]),
    }
    assert cli.main(["score", *args]) == 0
    assert published.exists()
    assert cli.main(["run", *args]) == 0
    assert not published.exists()


def test_cli_resume_skips_existing_predictions(tmp_path, monkeypatch):
    _tree(tmp_path / "data")
    monkeypatch.setenv("BENCH_VAR", str(tmp_path / "var"))
    monkeypatch.setattr(cli, "VAR", tmp_path / "var")
    preds = tmp_path / "var" / "drdocbench" / "dev" / "latest" / "predictions"
    preds.mkdir(parents=True)
    (preds / f"{DOC}_p1.md").write_text("kept", encoding="utf-8")
    for name in ("report.json", "pages.jsonl", "drilldown.csv", "comparison.json"):
        (preds.parent / name).write_text("stale", encoding="utf-8")
    seen = []
    monkeypatch.setattr(
        cli.toolbox,
        "extract_structure",
        lambda image, provider: seen.append(image.name)
        or {"document": {"elements": []}, "provenance": _provenance()},
    )

    assert cli.main(["run", "--dataset", "drdocbench", "--root", str(tmp_path / "data"), "--resume"]) == 1
    assert seen == ["page_2.jpg"]
    assert (preds / f"{DOC}_p1.md").read_text() == "kept"
    # Resuming keeps the run covering both pages, not only the resumed ones.
    manifest = (preds.parent / "pages.txt").read_text().split()
    assert manifest == [f"{DOC}_p1", f"{DOC}_p2"]
    run_manifest = json.loads((preds.parent / "run-manifest.json").read_text())
    assert run_manifest["status"] == "partial"
    assert run_manifest["items"][f"{DOC}_p1"]["status"] == "legacy_unverified"
    assert all(not (preds.parent / name).exists() for name in (
        "report.json", "pages.jsonl", "drilldown.csv", "comparison.json"
    ))

    # A legacy-only no-op remains partial and must not return success.
    assert cli.main(["run", "--dataset", "drdocbench", "--root", str(tmp_path / "data"), "--resume"]) == 1
    assert seen == ["page_2.jpg"]


def test_cli_rejects_concurrent_run_and_score_before_touching_artifacts(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    data = ["--dataset", "drdocbench", "--root", str(root)]
    write_bytes = cli.atomic_write_bytes
    child_cli = """
from scripts.bench import __main__ as cli
cli.toolbox.extract_structure = lambda *args: {
    "document": {"elements": [{"type": "text", "text": "Other process"}]}
}
raise SystemExit(cli.main())
"""

    def try_competing_processes(path, payload):
        write_bytes(path, payload)
        if path.suffix != ".md":
            return
        for command in (["run", "--resume"], ["run"], ["score"]):
            result = subprocess.run(
                [sys.executable, "-c", child_cli, *command, *data],
                env={**os.environ, "BENCH_VAR": str(cli.VAR)},
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert result.returncode == 1, result.stdout + result.stderr
            assert "Run is already in use" in result.stderr
        assert not (run / "report.json").exists()

    monkeypatch.setattr(cli, "atomic_write_bytes", try_competing_processes)
    assert cli.main(["run", "--resume", *data]) == 0

    manifest = load_run_manifest(run)
    assert manifest["status"] == "completed"
    item_id = f"{DOC}_p1"
    assert completed_artifacts_are_valid(
        run / "predictions", manifest["items"][item_id], item_id, require_raw_payload=False
    )
    assert cli.main(["run", "--resume", *data]) == 0
    assert cli.main(["score", *data]) == 0


def test_cli_resume_completed_verified_run_returns_success(tmp_path, monkeypatch):
    _tree(tmp_path / "data", pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    data = [
        "--dataset", "drdocbench", "--root", str(tmp_path / "data"),
        "--dataset-revision", "a" * 40,
    ]
    seen = []
    monkeypatch.setattr(
        cli.toolbox,
        "extract_structure",
        lambda image, provider: seen.append(image.name)
        or {"document": {"elements": []}, "provenance": _provenance()},
    )

    assert cli.main(["run", *data]) == 0
    assert cli.main(["run", *data, "--resume"]) == 0
    assert seen == ["page_1.jpg"]
    saved = json.loads((run / "run-manifest.json").read_text())
    assert saved["status"] == "completed"
    assert saved["dataset"]["revision"] == "a" * 40
    assert saved["dataset"]["revision_source"] == "explicit"


@pytest.mark.parametrize("git_command", ["rev-parse", "status", "diff", "ls-files"])
@pytest.mark.parametrize("failure", ["exit", "timeout"])
def test_resume_rejects_unverified_source(tmp_path, monkeypatch, capsys, git_command, failure):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["run", "--dataset", "drdocbench", "--root", str(root)]
    source_root = Path(run_manifest.__file__).resolve().parents[2]
    real_run = subprocess.run
    fail_git = False

    def run_git(command, **kwargs):
        if command[0] != "git" or kwargs.get("cwd") != source_root:
            return real_run(command, **kwargs)
        if command[1:] == ["rev-parse", "--show-prefix"]:
            return subprocess.CompletedProcess(command, 0, stdout=b"\n", stderr=b"")
        if fail_git and command[1] == git_command:
            if failure == "timeout":
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return subprocess.CompletedProcess(command, 128, stdout=b"", stderr=b"git failed")
        stdout = b"a" * 40 + b"\n" if command[1] == "rev-parse" else b""
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr=b"")

    monkeypatch.setattr(run_manifest.subprocess, "run", run_git)
    assert cli.main(args) == 0
    assert cli.main([*args, "--resume"]) == 0
    manifest = run / "run-manifest.json"
    saved = manifest.read_bytes()
    capsys.readouterr()

    fail_git = True
    assert cli.main([*args, "--resume"]) == 1
    assert f"cannot verify Core source identity: git {git_command}" in capsys.readouterr().err
    assert manifest.read_bytes() == saved


@pytest.fixture
def source_checkout(tmp_path):
    checkout = tmp_path / "core"
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
         "commit", "--no-verify", "--allow-empty", "-qm", "fixture"],
        cwd=checkout, check=True,
    )
    return checkout


def test_core_source_identity_tracks_an_untracked_file_beginning_with_whitespace(
    source_checkout, monkeypatch
):
    checkout = source_checkout
    monkeypatch.setattr(run_manifest, "__file__", str(checkout / "scripts/bench/run_manifest.py"))
    untracked = checkout / " local.py"
    untracked.write_text("value = 1\n")
    before = run_manifest.source_identity()
    untracked.write_text("value = 2\n")

    assert run_manifest.source_identity() != before


@pytest.mark.parametrize("component", ["core", "toolbox"])
def test_source_identity_rejects_an_unreadable_untracked_file(source_checkout, monkeypatch, component):
    checkout = source_checkout
    untracked = checkout / "local.py"
    untracked.write_text("value = 1\n")
    open_file = Path.open

    def open_unless_untracked(path, *args, **kwargs):
        if path == untracked:
            raise PermissionError(path)
        return open_file(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_unless_untracked)
    if component == "core":
        monkeypatch.setattr(run_manifest, "__file__", str(checkout / "scripts/bench/run_manifest.py"))
        with pytest.raises(ValueError, match="could not inspect local.py"):
            run_manifest.source_identity()
    else:
        with pytest.raises(RuntimeError, match="could not inspect local.py"):
            deployment_identity._source_fingerprint(checkout)


@pytest.mark.parametrize("component", ["core", "toolbox"])
def test_source_fingerprints_reject_an_ancestor_checkout(source_checkout, monkeypatch, component):
    nested = source_checkout / "unpacked-source"
    nested.mkdir()
    if component == "core":
        monkeypatch.setattr(run_manifest, "__file__", str(nested / "scripts/bench/run_manifest.py"))
        with pytest.raises(ValueError, match="expected the repository root"):
            run_manifest.source_identity()
    else:
        with pytest.raises(RuntimeError, match="expected the repository root"):
            deployment_identity._source_fingerprint(nested)


def test_run_rejects_an_explicit_pin_that_disagrees_with_the_checkout(tmp_path, monkeypatch, capsys):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    monkeypatch.setattr("scripts.bench.run_manifest._dataset_revision", lambda _: "b" * 40)
    args = ["run", "--dataset", "drdocbench", "--root", str(root), "--dataset-revision"]
    assert cli.main([*args, "a" * 40]) == 1
    assert "--dataset-revision differs from the dataset checkout" in capsys.readouterr().err
    assert not (run / "run-manifest.json").exists()
    assert cli.main([*args, "b" * 40]) == 0


@pytest.mark.parametrize("overlap", ["run", "predictions"])
def test_run_rejects_a_dataset_inside_the_output_it_would_replace(
    tmp_path, monkeypatch, capsys, overlap
):
    run = _stub_toolbox(tmp_path, monkeypatch)
    if overlap == "run":
        data = run.with_name("data")
        args = ["--run", "data"]
    else:
        data = run / "predictions"
        args = ["--root", str(data)]
    _tree(data, pages=(1,))
    with pytest.raises(SystemExit) as error:
        cli.main(["run", "--dataset", "drdocbench", *args])
    assert error.value.code == 2
    assert "dataset root overlaps the run directory or its predictions" in capsys.readouterr().err
    assert (data / "MATH" / DOC / "images" / "page_1.jpg").read_bytes() == b"jpg"


@pytest.mark.parametrize("artifact_damage", ["malformed", "sibling_path"])
def test_resume_repairs_only_the_damaged_page(tmp_path, monkeypatch, artifact_damage):
    root = tmp_path / "data"
    _tree(root)
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(["run", *args]) == 0
    assert cli.main(["submit", *args]) == 0
    manifest = load_run_manifest(run)
    item_id, sibling_id = f"{DOC}_p1", f"{DOC}_p2"
    markdown = manifest["items"][item_id]["artifacts"]["markdown"]
    if artifact_damage == "malformed":
        manifest["items"][item_id]["artifacts"] = []
    else:
        markdown["path"] = manifest["items"][sibling_id]["artifacts"]["markdown"]["path"]
    (run / "run-manifest.json").write_text(json.dumps(manifest))
    sibling = run / "predictions" / f"{sibling_id}.md"
    original_sibling = sibling.read_bytes()
    calls = []
    extract = cli.toolbox.extract_structure

    def track_extraction(image, provider):
        calls.append(image.name)
        return extract(image, provider)

    monkeypatch.setattr(cli.toolbox, "extract_structure", track_extraction)
    assert cli.main(["run", *args, "--resume"]) == 0
    assert calls == ["page_1.jpg"]
    assert sibling.read_bytes() == original_sibling
    assert not (run / "submission" / "submission.zip").exists()
    assert cli.main(["submit", *args]) == 0


@pytest.mark.parametrize(("field", "value"), [
    ("observed_call_count", "1"),
    ("observed_calls", None),
])
def test_resume_rejects_corrupted_call_history_before_repair(
    tmp_path, monkeypatch, capsys, field, value
):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["--dataset", "drdocbench", "--root", str(root)]
    assert cli.main(["run", *args]) == 0
    assert cli.main(["submit", *args]) == 0
    manifest_path = run / "run-manifest.json"
    manifest = load_run_manifest(run)
    item_id = f"{DOC}_p1"
    manifest["items"][item_id][field] = value
    if field == "observed_calls":
        manifest["items"][item_id]["status"] = "failed"
    manifest_path.write_text(json.dumps(manifest))
    prediction = run / "predictions" / f"{item_id}.md"
    prediction.write_text("damaged output")
    submission = run / "submission" / "submission.zip"
    saved = manifest_path.read_bytes()

    assert cli.main(["run", *args, "--resume"]) == 1
    assert "invalid call history" in capsys.readouterr().err
    assert manifest_path.read_bytes() == saved
    assert prediction.read_text() == "damaged output"
    assert submission.is_file()


@pytest.mark.parametrize("change", ["route", "provider", "provider_version", "model_versions"])
def test_cli_resume_rejects_toolbox_changes_and_can_retry(tmp_path, monkeypatch, change):
    root = tmp_path / "data"
    _tree(root)
    run = _stub_toolbox(tmp_path, monkeypatch)
    data = ["--dataset", "drdocbench", "--root", str(root)]
    run_args = ["run", *data, "--dataset-revision", "a" * 40]
    monkeypatch.delenv("TOOLBOX_BASE_URLS", raising=False)
    monkeypatch.setenv("TOOLBOX_BASE_URL", "https://toolbox.example/blue-private-route")
    provenance = _provenance(
        provider_version="v1", model_versions={"layout": "v1"}
    )
    calls = []
    second_page_fails = True

    def extract(image, provider):
        calls.append(image.name)
        if second_page_fails and image.name == "page_2.jpg":
            raise TimeoutError
        return {"document": {"elements": []}, "provenance": dict(provenance)}

    monkeypatch.setattr(cli.toolbox, "extract_structure", extract)
    assert cli.main(run_args) == 1
    manifest_path = run / "run-manifest.json"
    initial_manifest = manifest_path.read_text()
    assert "blue-private-route" not in initial_manifest
    assert json.loads(initial_manifest)["configuration"]["endpoints"] == ["https://toolbox.example"]
    second_page_fails = False
    original_provenance = dict(provenance)
    if change == "route":
        monkeypatch.setenv("TOOLBOX_BASE_URL", "https://toolbox.example/green-private-route")
    else:
        provenance.update(
            _provenance(
                provider="other",
                provider_version="v2",
                model_versions={"layout": "v2"},
            )
        )

    calls.clear()
    assert cli.main([*run_args, "--resume"]) == 1
    assert not (run / "predictions" / f"{DOC}_p2.md").exists()
    if change == "route":
        assert calls == []
        assert manifest_path.read_text() == initial_manifest
    else:
        assert calls == ["page_2.jpg"]
        saved = json.loads(manifest_path.read_text())
        assert saved["status"] == "partial"
        assert saved["items"][f"{DOC}_p2"]["last_error_type"] == "ToolboxProvenanceMismatch"
    assert cli.main(["score", *data]) == 0
    assert not compare_run_report(run, run)["measurement"]["gate_applied"]

    monkeypatch.setenv("TOOLBOX_BASE_URL", "https://toolbox.example/blue-private-route/")
    provenance.update(original_provenance, cache_hit=True, duration_ms=123)
    calls.clear()
    assert cli.main([*run_args, "--resume"]) == 0
    assert calls == ["page_2.jpg"]


def test_slurm_resume_reuses_pages_across_ports_for_same_deployment(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _tree(root)
    run = _stub_toolbox(tmp_path, monkeypatch)
    args = ["run", "--dataset", "drdocbench", "--root", str(root), "--resume",
            "--dataset-revision", "a" * 40]
    monkeypatch.delenv("TOOLBOX_BASE_URLS", raising=False)
    monkeypatch.setenv("TOOLBOX_BASE_URL", "http://localhost:8012")
    monkeypatch.setenv("BENCH_SLURM_TOOLBOX_SHA256", "b" * 64)
    calls = []

    def extract(image, provider):
        calls.append(image.name)
        if image.name == "page_2.jpg" and len(calls) == 2:
            raise TimeoutError
        return {"document": {"elements": []}, "provenance": _provenance()}

    monkeypatch.setattr(cli.toolbox, "extract_structure", extract)
    assert cli.main(args) == 1
    assert calls == ["page_1.jpg", "page_2.jpg"]
    monkeypatch.setenv("TOOLBOX_BASE_URL", "http://localhost:8022")
    monkeypatch.setenv("BENCH_SLURM_TOOLBOX_SHA256", "c" * 64)
    assert cli.main(args) == 1
    assert calls == ["page_1.jpg", "page_2.jpg"]

    monkeypatch.setenv("BENCH_SLURM_TOOLBOX_SHA256", "b" * 64)
    assert cli.main(args) == 0
    assert calls == ["page_1.jpg", "page_2.jpg", "page_2.jpg"]
    assert json.loads((run / "run-manifest.json").read_text())["status"] == "completed"


def test_cli_run_rejects_input_changed_during_extraction(tmp_path, monkeypatch):
    _tree(tmp_path / "data", pages=(1,))
    monkeypatch.setattr(cli, "VAR", tmp_path / "var")
    def mutate_input(image, provider):
        image.write_bytes(b"changed")
        return {"document": {"elements": []}, "provenance": _provenance()}

    monkeypatch.setattr(cli.toolbox, "extract_structure", mutate_input)

    assert cli.main([
        "run", "--dataset", "drdocbench", "--root", str(tmp_path / "data"),
        "--dataset-revision", "a" * 40,
    ]) == 1
    run = tmp_path / "var" / "drdocbench" / "dev" / "latest"
    manifest = json.loads((run / "run-manifest.json").read_text())
    assert manifest["status"] == "failed"
    assert manifest["items"][f"{DOC}_p1"]["last_error_type"] == "RuntimeError"
    assert not (run / "predictions" / f"{DOC}_p1.md").exists()


def test_selection_records_input_representation_and_transform_boundary(tmp_path):
    _tree(tmp_path / "data", pages=(1,))
    [page] = DrDocBench().pages(tmp_path / "data")

    selection = selection_snapshot([page])

    assert selection["items"][0]["input_representation"] == {
        "media_type": "image/jpeg",
        "media_type_source": "filename_extension",
        "size_bytes": 3,
    }
    assert selection["items"][0]["reference_representation"]["media_type"] == "text/markdown"
    assert STRUCTURE_PROTOCOL["input_representation"] == {
        "unit": "one dataset page image",
        "core_transform": "none",
        "crop": "not_applicable",
        "toolbox_internal_transform": "not_observed",
    }


def test_comparison_rejects_unknown_dataset_revision():
    run = {"dataset": {"name": "drdocbench", "split": "dev", "revision": None}}

    issues = _identity_pair_issues(run, run)

    assert "base dataset revision is unavailable" in issues
    assert "candidate dataset revision is unavailable" in issues


def test_comparison_rejects_mutable_dataset_revision_names():
    run = {
        "dataset": {
            "name": "drdocbench",
            "split": "dev",
            "revision": "main",
            "revision_source": "explicit",
        }
    }

    issues = _identity_pair_issues(run, run)

    assert "base dataset revision is unavailable" in issues
    assert "candidate dataset revision is unavailable" in issues


def test_diagnostic_cdm_coverage_does_not_block_the_gate():
    gate_metrics = ("text", "reading_order", "teds")
    base_ids = {metric: ["page-1"] for metric in (*gate_metrics, "cdm")}
    base_ids["table_specificity"] = []
    candidate_ids = {**base_ids, "cdm": []}

    def report(metric_ids):
        return {
            "coverage": {
                "expected_pages": 1,
                "executed_pages": 1,
                "failed_pages": 0,
                "not_completed_pages": 0,
                "scorable_reference_pages": 1,
                "expected_item_ids": ["page-1"],
                "expected_reference_item_ids": ["page-1"],
                "scored_reference_item_ids": ["page-1"],
                "scorable_by_metric": {
                    metric: {
                        "expected": 1,
                        "scorable": len(ids),
                        "item_ids": ids,
                    }
                    for metric, ids in metric_ids.items()
                },
            },
            "measurement": {"protocol": {"version": 3}, "gate": {"version": 1}},
        }

    base_rows = [{
        "item_id": "page-1", "text": 90.0, "reading_order": 90.0,
        "teds": 90.0, "cdm": 100.0,
    }]
    candidate_rows = [{
        "item_id": "page-1", "text": 91.0, "reading_order": 91.0,
        "teds": 91.0, "cdm": None,
    }]

    assert _coverage_pair_issues(
        report(base_ids), report(candidate_ids), base_rows, candidate_rows
    ) == []


def test_toolbox_identity_distinguishes_insufficient_and_conflicting_provenance():
    def completed(provenance):
        return {
            "status": "completed",
            "observed_calls": [{"status": "completed", "toolbox_provenance": provenance}],
        }

    insufficient = completed_toolbox_identity({"page-1": completed({"provider": "docling"})})
    conflicting = completed_toolbox_identity({
        "page-1": completed(_provenance()),
        "page-2": completed(_provenance(provider_version="2")),
    })
    conflicting_models = completed_toolbox_identity({
        "page-1": completed(_provenance(model_versions={})),
        "page-2": completed(_provenance(model_versions={"layout": "model-v1"})),
    })

    assert insufficient.status == "insufficient"
    assert insufficient.item_ids == ("page-1",)
    assert conflicting.status == "conflicting"
    assert conflicting_models.status == "conflicting"


@pytest.mark.parametrize(
    "parameters_hash",
    [
        "a" * 64,
        "sha256:" + "a" * 40,
        "sha256:" + "a" * 63,
        "sha256:" + "g" * 64,
        "sha256:" + "A" * 64,
    ],
)
def test_toolbox_parameters_hash_must_be_sha256(parameters_hash):
    provenance = {**_provenance(), "parameters_hash": parameters_hash}

    assert toolbox_provenance_identity(provenance) is None


def test_toolbox_provenance_accepts_provider_version_without_model_versions():
    provenance = _provenance(provider="mineru", model_versions={})

    identity = toolbox_provenance_identity(provenance)

    assert identity is not None
    assert identity["provider"] == "mineru"
    assert identity["provider_version"] == "1"


def test_cpu_model_reads_proc_cpuinfo_when_platform_processor_is_empty(tmp_path, monkeypatch):
    cpuinfo = tmp_path / "cpuinfo"
    cpuinfo.write_text("processor: 0\nmodel name: Example CPU 9000\n", encoding="utf-8")
    monkeypatch.setattr(deployment_identity.platform, "processor", lambda: "")

    assert deployment_identity._cpu_model(cpuinfo) == "Example CPU 9000"


@pytest.mark.parametrize("provider", ["docling", "mineru"])
def test_deployment_fingerprint_tracks_only_configured_models(tmp_path, monkeypatch, provider):
    cache = tmp_path / "hf"
    model_dir = (
        cache / "models--used--mineru" / "snapshots" / "pinned"
        if provider == "mineru"
        else tmp_path / "docling-models"
    )
    model_dir.mkdir(parents=True)
    weights = model_dir / "weights.safetensors"
    weights.write_bytes(b"weights-v1")
    unrelated_ref = cache / "models--unrelated--ocr" / "refs" / "main"
    unrelated_ref.parent.mkdir(parents=True)
    unrelated_ref.write_text("unrelated-v1", encoding="utf-8")
    config = tmp_path / "mineru.json"
    config.write_text(
        json.dumps({"models-dir": {"pipeline": str(model_dir)}}), encoding="utf-8"
    )
    providers_config = tmp_path / "providers.yaml"
    providers_config.write_text("providers: {}")
    for venv in (".venv", f".venv-{provider}"):
        python = tmp_path / venv / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
    monkeypatch.setenv("TOOLBOX_PROVIDERS_CONFIG", str(providers_config))
    monkeypatch.setenv("MINERU_TOOLS_CONFIG_JSON", str(config))
    monkeypatch.setenv("DOCLING_ARTIFACTS_PATH", str(model_dir))
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    monkeypatch.setattr(deployment_identity, "_source_fingerprint", lambda root: "toolbox-snapshot")
    monkeypatch.setattr(deployment_identity, "_gpu_identity", lambda: [])
    before = deployment_identity.collect(tmp_path, provider)

    unrelated_ref.write_text("unrelated-v2", encoding="utf-8")
    assert deployment_identity.collect(tmp_path, provider) == before

    weights.write_bytes(b"weights-v2")
    os.utime(weights, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    after = deployment_identity.collect(tmp_path, provider)

    inventory = before["model_inventory"]
    if provider == "mineru":
        assert before["provider_configurations"]["mineru_tools"]["sha256"] == sha256_file(config)
        assert inventory["mineru_model_dirs"]["pipeline"]["file_count"] == 1
    else:
        assert inventory["docling_artifacts"]["file_count"] == 1
    assert before["model_inventory_sha256"] != after["model_inventory_sha256"]


def test_slurm_fingerprint_excludes_job_ports_and_gpu_indices(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,1")
    monkeypatch.setenv("MINERU_SERVE_URL", "http://localhost:5012")
    monkeypatch.setenv("TOOLBOX_BASE_URL", "http://localhost:8012")
    monkeypatch.setenv("MINERU_MODEL_SOURCE", "local")
    fingerprint = deployment_identity._effective_configuration()

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2,3")
    monkeypatch.setenv("MINERU_SERVE_URL", "http://localhost:5022")
    monkeypatch.setenv("TOOLBOX_BASE_URL", "http://localhost:8022")
    assert deployment_identity._effective_configuration() == fingerprint

    monkeypatch.setenv("MINERU_MODEL_SOURCE", "huggingface")
    assert deployment_identity._effective_configuration() != fingerprint


@pytest.mark.skipif(os.name == "nt", reason="Slurm batch jobs require Bash")
def test_slurm_collects_identity_after_configuring_the_service_environment(tmp_path, monkeypatch):
    repos = tmp_path / "repos"
    repos.mkdir()
    source = Path(__file__).resolve().parents[1]
    (repos / "acessilia").symlink_to(source, target_is_directory=True)
    toolbox = repos / "acessilia-toolbox"
    collector = toolbox / ".venv" / "bin" / "python"
    collector.parent.mkdir(parents=True)
    (toolbox / "providers-config.yaml").write_text("providers: {}")
    subprocess.run(["git", "init", "-q", str(toolbox)], check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit",
         "--no-verify", "--allow-empty", "-qm", "fixture"],
        cwd=toolbox, check=True,
    )
    collector.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "keys = ('DOCLING_DEVICE', 'MINERU_DEVICE_MODE', 'MINERU_MODEL_SOURCE', "
        "'OMP_NUM_THREADS', 'DOCLING_NUM_THREADS', 'DOCLING_SERVE_ENG_LOC_NUM_WORKERS', "
        "'DOCLING_SERVE_ENABLE_UI', 'TOOLBOX_PROVIDER', 'TOOLBOX_TIMEOUT_SECONDS')\n"
        "observed = {key: os.environ.get(key) for key in keys}\n"
        "observed['cwd'] = os.getcwd()\n"
        "print(json.dumps(observed), file=sys.stderr)\n"
        "sys.exit(23)\n"
    )
    collector.chmod(0o755)
    monkeypatch.setenv("WS", str(tmp_path))
    monkeypatch.setenv("CACHE_ROOT", str(tmp_path / "cache"))
    monkeypatch.setenv("BENCH_VAR", str(tmp_path / "bench"))
    monkeypatch.setenv("ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("DATASET", "drdocbench")
    monkeypatch.setenv("RUN", "mineru-test")
    monkeypatch.setenv("PROVIDER", "mineru")
    monkeypatch.setenv("SLURM_JOB_ID", "123")
    monkeypatch.setenv("SLURM_CPUS_PER_TASK", "12")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    monkeypatch.setenv("MINERU_MODEL_SOURCE", "huggingface")
    monkeypatch.setenv("TOOLBOX_PROVIDERS_CONFIG", "providers-config.yaml")
    for name in ("HF_HOME", "UV_CACHE_DIR", "PIP_CACHE_DIR", "TORCH_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)

    result = subprocess.run(
        ["bash", str(source / "scripts/bench/slurm/bench.sbatch")],
        cwd=tmp_path,
        capture_output=True, text=True, check=False,
    )

    # The collector exits before either service is launched.
    assert result.returncode == 1, result.stderr
    observed = json.loads(result.stderr.strip())
    assert observed == {
        "cwd": str(toolbox),
        "DOCLING_DEVICE": "cpu",
        "MINERU_DEVICE_MODE": "cpu",
        "MINERU_MODEL_SOURCE": "local",
        "OMP_NUM_THREADS": "12",
        "DOCLING_NUM_THREADS": "12",
        "DOCLING_SERVE_ENG_LOC_NUM_WORKERS": "1",
        "DOCLING_SERVE_ENABLE_UI": "0",
        "TOOLBOX_PROVIDER": "mineru",
        "TOOLBOX_TIMEOUT_SECONDS": "3600",
    }


@pytest.mark.skipif(os.name == "nt", reason="Slurm batch jobs require Bash")
@pytest.mark.parametrize(("mode", "expected_exit"), [
    ("failed_run", 1), ("failed_score", 3), ("cancelled", 130),
    ("cancelled_twice", 130), ("cancelled_score", 130), ("port_busy", 1),
])
def test_slurm_job_propagates_failures_and_waits_for_the_cancel_checkpoint(
    tmp_path, mode, expected_exit
):
    source = Path(__file__).resolve().parents[1]
    core_checkout = tmp_path / "repos" / "acessilia"
    toolbox = tmp_path / "repos" / "acessilia-toolbox"
    core_checkout.mkdir(parents=True)
    (core_checkout / "scripts").symlink_to(source / "scripts", target_is_directory=True)
    stubs = {
        toolbox / ".venv/bin/python": "#!/bin/sh\nprintf '{}\\n'\n",
        toolbox / ".venv/bin/uvicorn": "#!/bin/sh\nexec sleep 30\n",
        toolbox / ".venv-mineru/bin/mineru-api": "#!/bin/sh\nexec sleep 30\n",
        core_checkout / ".venv/bin/python": f"""#!{sys.executable}
import os
import runpy
import signal
import sys
import time
from pathlib import Path

mode = os.environ["BENCH_TEST_MODE"]
sys.argv = sys.argv[2:]
trace = Path(os.environ["BENCH_TEST_TRACE"])
if sys.argv[1] == "score":
    if mode == "cancelled_score":
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        trace.write_text("scoring")
        try:
            time.sleep(1.2)
        except KeyboardInterrupt:
            trace.write_text("score cancelled")
            sys.exit(130)
        sys.exit(0)
    trace.write_text("scored")
    sys.exit(3)
if mode == "failed_run":
    sys.exit(1)
if mode in {"failed_score", "cancelled_score"}:
    sys.exit(0)

sys.path.insert(0, str(Path.cwd()))
from scripts.bench import toolbox

def slow_extract(*args):
    trace.write_text("extracting")
    try:
        time.sleep(30)
    except KeyboardInterrupt:
        if mode == "cancelled_twice":
            trace.write_text("checkpointing")
            time.sleep(0.6)
        raise
    raise AssertionError("expected a signal before extraction completed")

toolbox.extract_structure = slow_extract
runpy.run_module("scripts.bench", run_name="__main__")
""",
    }
    for path, program in stubs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(program)
        path.chmod(0o755)

    bash_env = tmp_path / "bash-env"
    bash_env.write_text(
        'uv() { [[ "$*" == "sync --frozen --inexact" ]]; }\n'
        'curl() { return 0; }\n'
        'git() { printf "fixture\\n"; }\n'
        'sleep() { [[ "$1" == 3 ]] || command sleep "$@"; }\n'
    )
    provider_config = toolbox / "providers-config.yaml"
    provider_config.write_text("providers: {}")
    data = tmp_path / "data"
    _tree(data, pages=(1,))
    trace = tmp_path / "trace"
    env = {
        **os.environ,
        "BASH_ENV": str(bash_env),
        "WS": str(tmp_path),
        "CACHE_ROOT": str(tmp_path / "cache"),
        "BENCH_VAR": str(tmp_path / "bench"),
        "ROOT": str(data),
        "RUN": "test",
        "DATASET": "drdocbench",
        "SPLIT": "dev",
        "SCORE": "1",
        "PROVIDER": "mineru",
        "SLURM_JOB_ID": "123",
        "SLURM_JOB_NAME": "bench-fixture",
        "SLURMD_NODENAME": "bench-node",
        "UV_PROJECT_ENVIRONMENT": ".venv",
        "TOOLBOX_PROVIDERS_CONFIG": str(provider_config),
        "BENCH_TEST_MODE": mode,
        "BENCH_TEST_TRACE": str(trace),
    }
    logs = tmp_path / "logs/slurm"
    logs.mkdir(parents=True)
    lease = (logs / ".ports_bench-node_8232.lock").open("a+b")
    if mode == "port_busy":
        import fcntl

        fcntl.flock(lease.fileno(), fcntl.LOCK_EX)
    with lease, subprocess.Popen(
        ["bash", str(source / "scripts/bench/slurm/bench.sbatch")],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as job:
        try:
            if mode in {"cancelled", "cancelled_twice", "cancelled_score"}:
                deadline = time.monotonic() + 10
                while not trace.exists() and job.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert trace.exists()
                job.send_signal(signal.SIGUSR1)
            if mode == "cancelled_twice":
                deadline = time.monotonic() + 10
                while trace.read_text() != "checkpointing" and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert trace.read_text() == "checkpointing"
                job.send_signal(signal.SIGTERM)
            stdout, stderr = job.communicate(timeout=15)
        finally:
            if job.poll() is None:
                job.terminate()
                job.communicate(timeout=10)
    assert job.returncode == expected_exit, stdout + stderr

    if mode == "failed_run":
        assert not trace.exists()
    elif mode == "failed_score":
        assert trace.read_text() == "scored"
    elif mode == "cancelled_score":
        assert trace.read_text() == "score cancelled"
    elif mode == "port_busy":
        assert not trace.exists()
        assert "Port slot 8232 is reserved by another benchmark" in stderr
    else:
        assert trace.read_text() == ("checkpointing" if mode == "cancelled_twice" else "extracting")
        manifest = load_run_manifest(tmp_path / "bench/drdocbench/dev/test")
        assert manifest["status"] == "cancelled"
        assert manifest["items"][f"{DOC}_p1"]["status"] == "cancelled"


def test_toolbox_source_fingerprint_does_not_hash_model_weight_contents(tmp_path):
    toolbox_root = tmp_path / "toolbox"
    toolbox_root.mkdir()
    subprocess.run(["git", "init", "-q", str(toolbox_root)], check=True)
    (toolbox_root / "tracked.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(toolbox_root), "add", "tracked.py"], check=True)
    subprocess.run(
        [
            "git", "-C", str(toolbox_root), "-c", "user.name=Test",
            "-c", "user.email=test@example.invalid", "commit", "-qm", "initial",
        ],
        check=True,
    )
    model = toolbox_root / "models" / "weights.safetensors"
    model.parent.mkdir()
    model.write_bytes(b"weights v1")
    initial = deployment_identity._source_fingerprint(toolbox_root)
    model.write_bytes(b"weights v2")

    assert deployment_identity._source_fingerprint(toolbox_root) == initial

    provider = toolbox_root / "provider.py"
    provider.write_text("provider = 1\n", encoding="utf-8")
    source_added = deployment_identity._source_fingerprint(toolbox_root)
    provider.write_text("provider = 2\n", encoding="utf-8")
    assert deployment_identity._source_fingerprint(toolbox_root) != source_added


def test_toolbox_source_fingerprint_rejects_a_failed_git_command(source_checkout, monkeypatch):
    real_run = subprocess.run

    def fail_status(command, **kwargs):
        if command[:2] == ["git", "status"]:
            command = ["git", "invalid-command"]
        return real_run(command, **kwargs)

    monkeypatch.setattr(deployment_identity.subprocess, "run", fail_status)
    with pytest.raises(RuntimeError, match="could not verify Toolbox source identity: git status"):
        deployment_identity._source_fingerprint(source_checkout)


def test_dataset_revision_does_not_use_an_ancestor_repository_commit():
    nested_data = Path(__file__).resolve().parents[1] / "tests"

    assert _dataset_revision(nested_data) is None


def test_comparison_rejects_malformed_coverage_without_crashing():
    malformed = {
        "coverage": {
            "expected_item_ids": [{}],
            "expected_reference_item_ids": [],
            "scored_reference_item_ids": [],
            "scorable_by_metric": {
                "text": {"item_ids": [{}], "expected": 0, "scorable": 0},
            },
        },
        "measurement": {},
    }

    issues = _coverage_pair_issues(malformed, malformed, [], [])

    assert any("expected item ids is invalid" in issue for issue in issues)
    assert any("text score rows do not match recorded coverage" in issue for issue in issues)


def test_compare_rows_reject_boolean_page_numbers(tmp_path):
    (tmp_path / "pages.jsonl").write_text(
        json.dumps({"item_id": "item", "document_id": "doc", "page": True}) + "\n"
    )

    _windows, rows, issues = _read_windows(tmp_path)

    assert rows == []
    assert "pages.jsonl has an invalid row at line 1" in issues[0]


@pytest.mark.parametrize("metric", [-1, 101, 10**400, float("nan")])
def test_compare_rows_reject_metrics_outside_the_protocol_scale(tmp_path, metric):
    (tmp_path / "pages.jsonl").write_text(
        json.dumps({"item_id": "item", "document_id": "doc", "page": 1, "teds": metric}) + "\n"
    )
    windows, rows, issues = _read_windows(tmp_path)
    assert not windows and not rows
    assert "pages.jsonl has an invalid row at line 1" in issues[0]


def test_compare_rejects_unreadable_scores_and_invalid_manifest_status(tmp_path, monkeypatch):
    data = tmp_path / "data"
    _tree(data, pages=(1,))
    run = _stub_toolbox(tmp_path, monkeypatch)
    assert cli.main(["run", "--dataset", "drdocbench", "--root", str(data)]) == 0
    path = run / "run-manifest.json"
    manifest = load_run_manifest(run)
    manifest["items"][f"{DOC}_p1"]["status"] = []
    path.write_text(json.dumps(manifest))
    (run / "pages.jsonl").write_bytes(b"\xff")
    report = compare_run_report(run, run)
    assert not report["measurement"]["gate_applied"]
    assert any("pages.jsonl is not UTF-8" in issue for issue in report["compatibility"]["issues"])
    assert any("run manifest missing or invalid (ValueError)" in issue
               for issue in report["compatibility"]["issues"])


def _stub_toolbox(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "VAR", tmp_path / "var")
    monkeypatch.setattr(cli.toolbox, "extract_structure", lambda image, provider: {
        "document": {"elements": [{"type": "text", "text": "Body", "reading_order": 0}]},
        "provenance": _provenance(),
    })
    return tmp_path / "var" / "drdocbench" / "dev" / "latest"


def test_score_covers_only_the_pages_of_the_run(tmp_path, monkeypatch):
    _tree(tmp_path / "data", pages=(1, 2, 3))
    run = _stub_toolbox(tmp_path, monkeypatch)
    data = ["--dataset", "drdocbench", "--root", str(tmp_path / "data")]

    assert cli.main(["run", *data]) == 0
    assert cli.main(["run", *data, "--sample", "1"]) == 0
    assert cli.main(["score", *data]) == 0

    assert sorted(p.name for p in (run / "predictions").glob("*.md")) == [f"{DOC}_p1.md"]
    assert json.loads((run / "report.json").read_text())["pages"] == 1


@pytest.mark.parametrize(
    ("command", "option"), [("run", "--sample"), ("download", "--limit")]
)
def test_negative_counts_fail_at_argument_parsing(
    command: str, option: str, monkeypatch
) -> None:
    """A negative count must fail at parsing, not slice or fail mid-run (#704)."""
    monkeypatch.setattr(
        cli.toolbox,
        "list_items",
        lambda *_args, **_kwargs: pytest.fail(
            "parsing must reject before the dataset download"
        ),
    )

    with pytest.raises(SystemExit) as caught:
        cli.main([command, "--dataset", "drdocbench", option, "-1"])

    assert caught.value.code == 2


def test_zero_sample_keeps_every_page(tmp_path, monkeypatch):
    """Zero keeps the current no-limit semantics for --sample (#704)."""
    _tree(tmp_path / "data", pages=(1, 2))
    run = _stub_toolbox(tmp_path, monkeypatch)
    data = ["--dataset", "drdocbench", "--root", str(tmp_path / "data")]

    assert cli.main(["run", *data, "--sample", "0"]) == 0

    assert sorted(path.name for path in (run / "predictions").glob("*.md")) == [
        f"{DOC}_p1.md",
        f"{DOC}_p2.md",
    ]


def test_score_without_ground_truth_fails(tmp_path, monkeypatch):
    _tree(tmp_path / "data", pages=(1,), gt=False)
    _stub_toolbox(tmp_path, monkeypatch)
    data = ["--dataset", "drdocbench", "--root", str(tmp_path / "data")]

    assert cli.main(["run", *data]) == 0
    assert cli.main(["score", *data]) == 1


def test_compare_prints_strict_json(tmp_path, capsys):
    for name in ("base", "candidate"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pages.jsonl").write_text(json.dumps(
            {"document_id": "doc", "page": 1, "text": 90.0, "reading_order": None, "teds": None}) + "\n")

    cli.main(["compare", str(tmp_path / "base"), str(tmp_path / "candidate")])

    out = json.loads(capsys.readouterr().out, parse_constant=lambda c: pytest.fail(f"non-JSON {c}"))
    assert out["tune_delta"] is None
    assert out["holdout_delta"] is None
    assert out["metric_deltas"] == {}


def test_compare_blocks_run_and_score_until_report_is_published(tmp_path, monkeypatch, capsys):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    candidate = _stub_toolbox(tmp_path, monkeypatch)
    base = candidate.with_name("base")
    data = ["--dataset", "drdocbench", "--root", str(root)]
    run_args = [*data, "--dataset-revision", "a" * 40]
    for run in (base, candidate):
        assert cli.main(["run", *run_args, "--run", run.name]) == 0
        assert cli.main(["score", *data, "--run", run.name]) == 0
    compare = ["compare", str(base), str(candidate)]
    comparison_path = candidate / "comparison.json"
    capsys.readouterr()

    with lock_run_directory(candidate):
        assert cli.main(compare) == 1
    assert "Run is already in use" in capsys.readouterr().err
    assert not comparison_path.exists()

    write_json = cli.atomic_write_json

    def try_replacing_runs_before_write(path, report):
        assert path == comparison_path
        assert report["compatibility"]["compatible"]
        for run in (base, candidate):
            for command, args in (("run", run_args), ("score", data)):
                assert cli.main([command, *args, "--run", run.name]) == 1
                assert "Run is already in use" in capsys.readouterr().err
            assert (run / "report.json").exists()
        write_json(path, report)

    with monkeypatch.context() as patch:
        patch.setattr(cli, "atomic_write_json", try_replacing_runs_before_write)
        assert cli.main(compare) == 1  # Identical predictions do not pass the improvement gate.
    assert json.loads(comparison_path.read_text())["compatibility"]["compatible"]

    # Once comparison has published, a fresh run can replace and invalidate its artifacts.
    assert cli.main(["run", *run_args]) == 0
    assert not comparison_path.exists()


def test_comparison_applies_gate_only_to_matching_verified_scores(tmp_path, monkeypatch):
    doc_ids = [next(str(i) for i in range(20) if partition(f"{i}_page_1") == subset)
               for subset in ("tune", "hold")]
    pages = []
    for doc_id in doc_ids:
        image = tmp_path / f"{doc_id}.jpg"
        image.write_bytes(b"input")
        reference = tmp_path / f"{doc_id}.md"
        reference.write_text("correct text\n\n$$x$$\n\n$$y$$\n")
        pages.append(BenchPage(doc_id, doc_id, 1, image, reference, {"subject": "MATH"}))

    base = tmp_path / "base"
    candidate = tmp_path / "candidate"

    def extract(image, provider):
        elements = [{"type": "text", "text": "incorrect baseline" if provider == "base"
                     else "correct text", "reading_order": 0},
                    {"type": "formula", "text": "x", "reading_order": 1},
                    {"type": "formula", "text": "y" if provider == "base" else "z",
                     "reading_order": 2}]
        return {"document": {"elements": elements}, "provenance": _provenance()}

    monkeypatch.setattr(cli.toolbox, "extract_structure", extract)

    def unexpected_math_configuration():
        pytest.fail("structure-only conversion consulted the remote math configuration")

    monkeypatch.setattr(core, "_SdkMathEnricher", unexpected_math_configuration)
    for run in (base, candidate):
        assert cli._run(pages, run, run.name, False, dataset="drdocbench", split="dev",
                        root=tmp_path, dataset_revision="a" * 40) == 0
        score_run(pages, run / "predictions", run)

    report = compare_run_report(base, candidate)
    assert report["measurement"]["gate_applied"]
    assert report["verdict"]["accepted"], report["verdict"]
    assert report["diagnostic_metric_deltas"]["cdm"]["tune"] == pytest.approx(-50.0)
    assert "tune_cdm" not in report["verdict"]["metric_deltas"]

    prediction = candidate / "predictions" / f"{pages[0].item_id}.md"
    original = prediction.read_bytes()
    prediction.write_text("substituted\n")
    score_run(pages, candidate / "predictions", candidate)
    prediction.write_bytes(original)
    report = compare_run_report(base, candidate)
    assert not report["measurement"]["gate_applied"]
    assert "candidate scored predictions or references do not match the run manifest" in (
        report["compatibility"]["issues"]
    )

    score_run(pages[:1], candidate / "predictions", candidate)
    report = compare_run_report(base, candidate)
    assert not report["measurement"]["gate_applied"]
    assert "candidate scored pages do not match its reference selection" in (
        report["compatibility"]["issues"]
    )

    score_run(pages, candidate / "predictions", candidate)
    manifest_path = candidate / "run-manifest.json"
    original_manifest = json.loads(manifest_path.read_text())
    mixed_manifest = json.loads(manifest_path.read_text())
    call = mixed_manifest["items"][pages[0].item_id]["observed_calls"][-1]
    call["toolbox_provenance"]["provider_version"] = "v2"
    manifest_path.write_text(json.dumps(mixed_manifest))
    report = compare_run_report(base, candidate)
    assert not report["measurement"]["gate_applied"]
    assert "candidate completed pages have conflicting Toolbox provenance" in report["compatibility"]["issues"]

    original_manifest["configuration"].pop("endpoint_path_sha256")
    original_manifest["identity"]["configuration"] = original_manifest["configuration"]
    original_manifest["identity_sha256"] = digest(original_manifest["identity"])
    manifest_path.write_text(json.dumps(original_manifest))
    score_run(pages, candidate / "predictions", candidate)
    report = compare_run_report(base, candidate)
    assert not report["measurement"]["gate_applied"]
    assert "candidate Toolbox endpoint paths are unverified" in report["compatibility"]["issues"]


def test_compare_rejects_old_scores_after_repairing_the_same_run(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _tree(root, pages=(1,))
    base = _stub_toolbox(tmp_path, monkeypatch)
    candidate = base.with_name("candidate")
    args = ["--dataset", "drdocbench", "--root", str(root), "--dataset-revision", "a" * 40]
    candidate_run = ["run", *args, "--run", "candidate"]
    candidate_score = ["score", *args[:-2], "--run", "candidate"]
    assert cli.main(["run", *args]) == 0
    assert cli.main(["score", *args[:-2]]) == 0
    assert cli.main(candidate_run) == 0
    assert cli.main(candidate_score) == 0
    assert compare_run_report(base, candidate)["compatibility"]["compatible"]
    before = load_run_manifest(candidate)
    old_scores = {
        name: (candidate / name).read_bytes() for name in ("report.json", "pages.jsonl")
    }
    (candidate / "predictions" / f"{DOC}_p1.md").write_text("corrupt")
    monkeypatch.setattr(cli.toolbox, "extract_structure", lambda *_: {
        "document": {"elements": []}, "provenance": _provenance(),
    })
    assert cli.main([*candidate_run, "--resume"]) == 0
    after = load_run_manifest(candidate)
    assert before["run_id"] == after["run_id"]
    assert before["items"][f"{DOC}_p1"]["artifacts"] != after["items"][f"{DOC}_p1"]["artifacts"]
    for name, payload in old_scores.items():
        (candidate / name).write_bytes(payload)

    report = compare_run_report(base, candidate)
    assert not report["measurement"]["gate_applied"]
    assert "candidate scored predictions or references do not match the run manifest" in (
        report["compatibility"]["issues"]
    )
    assert cli.main(candidate_score) == 0
    assert compare_run_report(base, candidate)["compatibility"]["compatible"]


def test_payload_to_canonical_enriches_math_via_sdk_operations(monkeypatch):
    import httpx
    import respx

    monkeypatch.setenv("TOOLBOX_BASE_URL", "http://toolbox-bench.test")
    monkeypatch.delenv("TOOLBOX_BASE_URLS", raising=False)
    monkeypatch.setenv("TOOLBOX_RETRIES", "0")
    result = {"document": {"elements": [{"type": "formula", "text": "$$x^2$$", "reading_order": 0}]}}

    with respx.mock() as router:
        convert = router.post("http://toolbox-bench.test/v1/capabilities/math.convert:execute").mock(
            return_value=httpx.Response(
                200, json={"status": "succeeded", "document": {"mathml": "<math><msup/></math>"}}
            )
        )
        verbalize = router.post(
            "http://toolbox-bench.test/v1/capabilities/math.verbalize:execute"
        ).mock(
            return_value=httpx.Response(
                200, json={"status": "succeeded", "document": {"verbalized": "x squared"}}
            )
        )
        canonical = core.payload_to_canonical(result)

    assert convert.called and verbalize.called
    block = canonical["sections"][0]["blocks"][0]
    assert block["type"] == "math"
    assert block["metadata"]["mathml"] == "<math><msup/></math>"
    assert block["alt_text"] == "x squared"


def test_payload_to_canonical_skips_further_math_calls_after_an_outage(monkeypatch):
    import httpx
    import respx

    monkeypatch.setenv("TOOLBOX_BASE_URL", "http://toolbox-bench.test")
    monkeypatch.delenv("TOOLBOX_BASE_URLS", raising=False)
    monkeypatch.setenv("TOOLBOX_RETRIES", "0")
    result = {
        "document": {
            "elements": [
                {"type": "formula", "text": "$$a$$", "reading_order": 0},
                {"type": "formula", "text": "$$b$$", "reading_order": 1},
            ]
        }
    }

    with respx.mock() as router:
        convert = router.post("http://toolbox-bench.test/v1/capabilities/math.convert:execute").mock(
            side_effect=httpx.ConnectError("refused")
        )
        verbalize = router.post(
            "http://toolbox-bench.test/v1/capabilities/math.verbalize:execute"
        ).mock(
            return_value=httpx.Response(
                400, json={"code": "invalid_input", "message": "bad latex"}
            )
        )
        canonical = core.payload_to_canonical(result)

    # Convert stops after the first outage; invalid_input only rejects each formula.
    assert convert.call_count == 1
    assert verbalize.call_count == 2
    warnings = canonical.get("technical_warnings") or []
    assert any("math.convert unavailable" in w for w in warnings)
    assert any("math.verbalize rejected" in w for w in warnings)
