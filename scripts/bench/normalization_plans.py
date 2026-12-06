"""Compare actual old/new detector plans over real Toolbox HTTP (#948).

Each worker is a fresh Core process. The old detector is compiled from the
specified immutable revision as a benchmark oracle, never a runtime fallback.
"""

from __future__ import annotations

import argparse
import ast
import json
import logging
import platform
import resource
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "libs/core/tests")]

import httpx  # noqa: E402

from acessilia_core.execution.executor import ExecutorAgent, MethodRegistry  # noqa: E402
from acessilia_core.logger import logger  # noqa: E402
from acessilia_core.manifest import detectors  # noqa: E402
from acessilia_core.manifest.builder import inspect_document_needs  # noqa: E402
from acessilia_core.manifest.detectors.text import TEXT_NORMALIZATION_ELEMENT_TYPES  # noqa: E402
from acessilia_core.manifest.detectors.types import NeedCandidate  # noqa: E402
from acessilia_core.manifest.models import ManifestElement  # noqa: E402
from acessilia_core.pipeline.handlers.text_normalization import _handle_norm_fix_method  # noqa: E402
from acessilia_core.planning.planner_agent import PlannerAgent  # noqa: E402
from acessilia_core.ports import RunPorts  # noqa: E402
from backend.config.settings import settings  # noqa: E402
from backend.services.operation_registry import JobOperations, OperationRegistry  # noqa: E402
from docstruct.text.latex import normalize_latex  # noqa: E402
from docstruct.text.norm_fix import norm_fix  # noqa: E402
from scripts.bench.text_normalization import (  # noqa: E402
    Wire,
    build_element,
    build_manifest,
    core_config,
    process_sample,
    storage_sample,
)

CASES = ("dense", "mixed", "clean", "four-pages", "count-limit", "byte-limit")


def legacy_detector(ref):
    source = subprocess.check_output([
        "git", "show", f"{ref}:libs/core/src/acessilia_core/manifest/detectors/text.py",
    ], cwd=ROOT, text=True)
    node = next(item for item in ast.parse(source).body
                if isinstance(item, ast.FunctionDef) and item.name == "detect_text_and_formula_normalizations")
    namespace = {
        "ManifestElement": ManifestElement, "NeedCandidate": NeedCandidate,
        "norm_fix": norm_fix, "normalize_latex": normalize_latex,
        "TEXT_NORMALIZATION_ELEMENT_TYPES": TEXT_NORMALIZATION_ELEMENT_TYPES,
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), f"{ref}:detector", "exec"), namespace)
    return namespace[node.name]


def elements_for(case):
    count = 257 if case == "count-limit" else 64
    if case == "byte-limit":
        count = 2
    elements = []
    for index in range(count):
        changed = case != "clean" and (case != "mixed" or index == 0)
        text = f"Line {index}: " + ("ﬁ a-\nb-\nc. " if changed else "Already clean. ")
        text += "x" * 524_220 if case == "byte-limit" else "Body prose. " * 4
        element = build_element(f"e{index}", "paragraph", text=text, reading_order=index + 1)
        element.page_number = index // 16 + 1 if case == "four-pages" else 1
        elements.append(element)
    return elements


def worker(args):
    logger.disable("acessilia_core")
    logging.getLogger("agno").setLevel(logging.CRITICAL)
    config = core_config()
    config = replace(config, toolbox=replace(
        config.toolbox, base_url=args.base_url, base_urls="", api_key=args.api_key,
        retries=0, use_remote_cache=args.cache, timeout_seconds=30,
    ))
    detector = legacy_detector(args.legacy_ref) if args.policy == "legacy" else detectors.detect_text_and_formula_normalizations
    elements = elements_for(args.case)
    expected = [norm_fix(element.text) for element in elements]
    wire, records = Wire(args.delay_ms), []

    async def measured_send(client, request, *args, **kwargs):
        return await wire.send(client, request, *args, **kwargs)

    with tempfile.TemporaryDirectory(prefix="normalization-plan-") as directory, patch.object(
        settings, "data_dir", Path(directory)
    ), patch.object(detectors, "detect_text_and_formula_normalizations", detector), patch.object(
        httpx.AsyncClient, "send", measured_send
    ):
        for iteration in range(args.iterations):
            started, cpu = time.perf_counter(), time.process_time()
            observations, obligations = inspect_document_needs(elements)
            manifest = build_manifest([element.model_copy(deep=True) for element in elements], obligations)
            manifest.observations = observations
            roots = [item.id for item in obligations if item.kind == "normalize-text"]
            planned_at = time.perf_counter()
            _, plan = PlannerAgent().plan(manifest, selected_roots=roots)
            planning_ms = (time.perf_counter() - planned_at) * 1000
            ports = replace(RunPorts.none(), operations=JobOperations(f"job-{iteration}", OperationRegistry()))
            registry = MethodRegistry()
            registry.register("norm-fix", partial(_handle_norm_fix_method, config=config, ports=ports))
            result, report = ExecutorAgent(registry).execute(plan, manifest)
            assert report.status == "completed", report
            assert [element.text for element in result.elements] == expected
            records.append({
                "latency_ms": (time.perf_counter() - started) * 1000,
                "cpu_ms": (time.process_time() - cpu) * 1000,
                "planning_ms": planning_ms, "goals": len(roots),
                "plan_steps": len(plan.steps), "selected_targets": sum(
                    len(item.target_ids) for item in obligations if item.id in roots
                ),
            })
        if settings.db_path.exists():
            with sqlite3.connect(settings.db_path) as connection:
                rows = connection.execute("SELECT COUNT(*) FROM operation_journal").fetchone()[0]
            journal_bytes = settings.db_path.stat().st_size
        else:
            rows = journal_bytes = 0
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "policy": args.policy, "case": args.case, "runs": records,
        "latency_median_ms": statistics.median(item["latency_ms"] for item in records),
        "core_isolated_peak_rss_bytes": peak if sys.platform == "darwin" else peak * 1024,
        "requests": len(wire.records), "journal_rows": rows, "journal_bytes": journal_bytes,
        "request_body_bytes": sum(item["request_body_bytes"] for item in wire.records),
        "response_body_bytes": sum(item.get("response_body_bytes", 0) for item in wire.records),
        "cache_hits": sum(item.get("cache_hit", False) for item in wire.records),
        "max_request_body_bytes": max((item["request_body_bytes"] for item in wire.records), default=0),
        "one_pass_text_parity": True,
    }


def run_child(args, policy, case, *, cache=False):
    command = [sys.executable, str(Path(__file__).resolve()), "--worker",
               "--base-url", args.base_url, "--api-key", args.api_key,
               "--legacy-ref", args.legacy_ref, "--iterations", str(args.iterations),
               "--delay-ms", str(args.delay_ms), "--policy", policy, "--case", case]
    if cache:
        command.append("--cache")
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=True)
    return json.loads(result.stdout.splitlines()[-1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--api-key", default="normalization-benchmark")
    parser.add_argument("--legacy-ref", default="0dc033a4d5d5a8d410b79faf7d1b0081bd310f43")
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--delay-ms", type=float, default=5)
    parser.add_argument("--server-pid", type=int)
    parser.add_argument("--storage-root", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--policy", choices=("legacy", "page"), default="page")
    parser.add_argument("--case", choices=CASES, default="dense")
    parser.add_argument("--cache", action="store_true")
    args = parser.parse_args()
    if args.iterations < 1 or args.delay_ms < 0:
        parser.error("iterations must be positive; delay must be nonnegative")
    if args.worker:
        print(json.dumps(worker(args)))
        return
    if args.out is None:
        parser.error("--out is required")
    before = {"server": process_sample(args.server_pid), "storage": storage_sample(args.storage_root)}
    profiles = [run_child(args, policy, case) for case in CASES for policy in ("legacy", "page")]
    concurrent = []
    for policy in ("legacy", "page"):
        with ThreadPoolExecutor(max_workers=4) as pool:
            started = time.perf_counter()
            children = list(pool.map(lambda _: run_child(args, policy, "dense"), range(4)))
        concurrent.append({"policy": policy, "jobs": children, "wall_ms": (time.perf_counter() - started) * 1000})
    payload = {
        "schema": 1, "core": "0.3.35", "legacy_ref": args.legacy_ref,
        "platform": platform.platform(), "python": platform.python_version(),
        "synthetic_request_delay_ms": args.delay_ms, "iterations": args.iterations,
        "before": before, "profiles": profiles, "concurrent": concurrent,
        "warm_cache": run_child(args, "page", "dense", cache=True),
        "after": {"server": process_sample(args.server_pid), "storage": storage_sample(args.storage_root)},
        "limitations": ["Loopback qualification, not production latency.",
                         "Timing covers detector, planner, executor and normalization HTTP; extraction/export excluded.",
                         "Isolated worker RSS includes Python and imported libraries; it is not incremental allocation.",
                         "Storage totals aggregate all runs; retention and remote journaling remain #956/#958."],
    }
    args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
