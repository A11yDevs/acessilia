"""Source-bound causal inventory and offline whole-pipeline baseline (#934).

Reuse the existing AST metrics and differential pipeline. No runtime source,
fixture, historical reference, planner or capability implementation is changed.

The dynamic baseline measures the default internal backend (domain 2.4) only.
It is not a reference for a generic planner: a comparable Fast Downward
baseline is a separate protocol (ADR-0037, "Pilot and acceptance").
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import importlib.metadata
import json
import logging
import os
import platform
import re
import resource
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.architecture_metrics import iter_functions  # noqa: E402

INVENTORY = ROOT / "docs/architecture/causal-planning-inventory.json"
FAST_DOWNWARD_PIN = "scripts/planning/fast_downward.env"
# The importable modules under measurement and the source tree each must come
# from. A wheel or another checkout would run code the revision does not name.
RUNTIME_MODULES = {
    "acessilia_core": "libs/core/src", "acessilia_sdk": "libs/sdk/src", "docstruct": "libs/docstruct/src",
}
BACKEND = {
    "name": "internal", "class": "acessilia_core.planning.pddl_processor.InternalReferencePlanner",
    "domain_profile": "2.4",
    "intervals": {
        "compile_ms": "PddlProblemCompiler.compile: projection of the manifest and rendering of the problem text.",
        "search_ms": "InternalReferencePlanner.solve: in-process search; no translation, grounding or subprocess.",
        "pipeline_ms": "tests.differential.runner.run_case in a warm worker: bootstrap, every plan, execution, "
                       "replans, validation and canonical build; excludes interpreter start and imports.",
    },
}
RUNTIME_ROOTS = (
    "libs/core/src", "libs/sdk/src", "libs/docstruct/src", "backend", "tests/differential",
    "pyproject.toml", "libs/core/pyproject.toml", "libs/sdk/pyproject.toml", "libs/docstruct/pyproject.toml", "uv.lock",
)
CLASSIFICATIONS = {"policy", "projection", "causal", "mixed", "operational", "legacy-search", "verification"}


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def git(*arguments: str) -> str:
    return subprocess.check_output(["git", *arguments], cwd=ROOT, text=True)


def revision_of(revision: str) -> str:
    return git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()


def require_matching_runtime(revision: str) -> None:
    changed = git("diff", "--name-only", revision, "--", *RUNTIME_ROOTS).splitlines()
    untracked = git("ls-files", "--others", "--exclude-standard", "--", *RUNTIME_ROOTS).splitlines()
    if changed or untracked:
        raise ValueError("Runtime does not match measured revision: " + ", ".join(changed + untracked))


def require_runtime_provenance() -> dict:
    """The loaded runtime modules and domain come from this checkout's sources.

    ``require_matching_runtime`` compares files; this compares what Python
    actually imports, so an installed wheel or another checkout is refused.
    """
    import importlib

    from acessilia_core.planning.domain_bundle import DEFAULT_DOMAIN_PATH

    origins, wrong = {}, []
    for name, source in RUNTIME_MODULES.items():
        origin = Path(str(importlib.import_module(name).__file__)).resolve()
        expected = (ROOT / source).resolve()
        origins[name] = str(origin.relative_to(ROOT)) if origin.is_relative_to(ROOT) else str(origin)
        if not origin.is_relative_to(expected):
            wrong.append(f"{name} from {origin} (expected under {expected})")
    domain = Path(DEFAULT_DOMAIN_PATH).resolve()
    if not domain.is_relative_to((ROOT / "libs/core/src").resolve()):
        wrong.append(f"domain from {domain}")
    if wrong:
        raise ValueError("Runtime is not loaded from this checkout (install it editable from uv.lock): "
                         + "; ".join(wrong))
    return origins


def fast_downward_pin(revision: str) -> dict:
    """The CI pin as the measured revision states it; informative for this backend."""
    text = git("show", f"{revision}:{FAST_DOWNWARD_PIN}")
    return {"path": FAST_DOWNWARD_PIN, "sha256": digest(text.encode()), "text": text,
            "role": "informative: the measured internal backend does not run Fast Downward"}


def _definitions(node: ast.AST, prefix: tuple[str, ...] = ()) -> dict:
    result = {}
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scoped = (*prefix, child.name)
            result[".".join(scoped)] = child
            result.update(_definitions(child, scoped))
        else:
            result.update(_definitions(child, prefix))
    return result


def source_symbols(source: str, path: str) -> tuple[dict, list]:
    tree = ast.parse(source)
    functions = list(iter_functions(tree, path))
    definitions = _definitions(tree)
    symbols = {
        function.qualname: {
            "kind": "function", "line": definitions[function.qualname].lineno,
            "lines": function.lines, "complexity": function.complexity,
        }
        for function in functions
    }
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            symbols[node.name] = {"kind": "class", "line": node.lineno, "lines": node.end_lineno - node.lineno + 1}
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    symbols[target.id] = {"kind": "declaration", "line": node.lineno, "lines": node.end_lineno - node.lineno + 1}
    return symbols, functions


def static_baseline(revision: str, inventory: dict) -> dict:
    files, bindings, functions, texts, spans, per_rule = {}, {}, {}, {}, {}, {}
    ids = [rule["id"] for rule in inventory["rules"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate inventory rule id")
    for rule in inventory["rules"]:
        if rule["classification"] not in CLASSIFICATIONS or not rule["sources"]:
            raise ValueError(f"Invalid classification/sources: {rule['id']}")
        if not set(rule.get("roles", {})) <= CLASSIFICATIONS:
            raise ValueError(f"Invalid roles: {rule['id']}")
        rule_spans: dict[str, set[int]] = {}
        rule_declarations = 0
        for reference in rule["sources"]:
            path, symbol = reference.split("::", 1)
            if not path.startswith(("libs/core/src/", "libs/sdk/src/")) or not path.endswith(".py"):
                raise ValueError(f"Source outside measured packages: {reference}")
            if path not in files:
                source = git("show", f"{revision}:{path}")
                texts[path] = source.splitlines()
                declared, measured = source_symbols(source, path)
                functions[path] = declared
                files[path] = {
                    "sha256": digest(source.encode()), "physical_lines": len(source.splitlines()),
                    "nonblank_lines_including_comments_docstrings": sum(bool(line.strip()) for line in source.splitlines()),
                    "functions": len(measured), "max_approximate_mccabe": max((f.complexity for f in measured), default=0),
                    "sum_approximate_mccabe": sum(f.complexity for f in measured),
                }
            if symbol not in functions[path]:
                raise ValueError(f"Unknown source symbol: {reference}")
            bindings[reference] = functions[path][symbol]
            binding = bindings[reference]
            covered = range(binding["line"], binding["line"] + binding["lines"])
            if binding["kind"] == "function":
                spans.setdefault(path, set()).update(covered)
                rule_spans.setdefault(path, set()).update(covered)
            else:
                rule_declarations += sum(bool(texts[path][line - 1].strip()) for line in covered)
        per_rule[rule["id"]] = {
            "classification": rule["classification"], "family": rule.get("family"),
            "function_nonblank_span_lines": sum(
                bool(texts[path][line - 1].strip()) for path, lines in rule_spans.items() for line in lines
            ),
            "nonblank_class_and_declaration_lines": rule_declarations,
        }
    return {
        "curated_concerns": len(ids), "classifications": dict(sorted(Counter(r["classification"] for r in inventory["rules"]).items())),
        "modules": files, "referenced_symbols": bindings, "rules": per_rule,
        "families": {
            family: {"concerns": sum(1 for r in per_rule.values() if r["family"] == family),
                     "function_nonblank_span_lines": sum(
                         r["function_nonblank_span_lines"] for r in per_rule.values() if r["family"] == family)}
            for family in sorted({r["family"] for r in per_rule.values() if r["family"]})
        },
        "curated_function_nonblank_span_lines": sum(
            bool(texts[path][line - 1].strip()) for path, lines in spans.items() for line in lines
        ),
        "package_totals": {
            package: {key: sum(value[key] for path, value in files.items() if path.startswith(prefix))
                      for key in ("physical_lines", "nonblank_lines_including_comments_docstrings", "functions")}
            for package, prefix in (("core", "libs/core/src/"), ("sdk", "libs/sdk/src/"))
        },
        "counting_note": inventory["scope_note"],
    }


class PipelineMeter:
    """Observe existing calls with one pipeline per process and no changed results."""

    def __init__(self):
        self.compilations, self.searches, self.executions, self.calls = [], [], [], []
        self.phase, self.executor_depth = "bootstrap/enrichment", 0

    @contextlib.contextmanager
    def installed(self):
        from acessilia_core.execution.executor import ExecutorAgent
        from acessilia_core.pipeline import canonical_builder
        from acessilia_core.planning.pddl_processor import (
            InternalReferencePlanner,
            PddlProblemCompiler,
        )
        from tests.differential.fake_toolbox import FakeToolbox

        compile_original, solve_original = PddlProblemCompiler.compile, InternalReferencePlanner.solve
        execute_original, canonical_original = ExecutorAgent.execute, canonical_builder.build_canonical_document
        request_original = FakeToolbox.handle

        def compile_problem(compiler, *args, **kwargs):
            started = time.perf_counter()
            result = compile_original(compiler, *args, **kwargs)
            projection = result.projection
            self.compilations.append({
                "ms": (time.perf_counter() - started) * 1000, "problem_sha256": result.sha256,
                "problem_bytes": len(result.text.encode()), "obligations": len(projection.obligations),
                "dependency_edges": sum(len(item.dependencies) for item in projection.obligations.values()),
                "methods": len(projection.method_symbols), "initially_satisfied": len(projection.initially_satisfied),
            })
            return result

        def solve(planner, *args, **kwargs):
            started = time.perf_counter()
            result = solve_original(planner, *args, **kwargs)
            self.searches.append({"ms": (time.perf_counter() - started) * 1000,
                                  "steps": len(result.steps), "plan_json_bytes": len(result.model_dump_json().encode()),
                                  "statistics": dict(planner.last_statistics)})
            return result

        def execute(executor, *args, **kwargs):
            previous = self.phase
            self.phase, self.executor_depth = "executor", self.executor_depth + 1
            try:
                result = execute_original(executor, *args, **kwargs)
                self.executions.append({"status": result[1].status, "replan_required": result[1].replan_required,
                                        "results": len(result[1].steps)})
                return result
            finally:
                self.phase, self.executor_depth = previous, self.executor_depth - 1

        def canonical(*args, **kwargs):
            previous = self.phase
            self.phase = "canonical"
            try:
                return canonical_original(*args, **kwargs)
            finally:
                self.phase = previous

        def request(fake, incoming):
            match = re.search(r"/capabilities/([^/:]+):execute$", incoming.url.path)
            capability = match[1] if match else ("vlm" if incoming.url.path.startswith("/v1/vlm") else None)
            if capability:
                self.calls.append({"capability": capability, "phase": self.phase, "inside_executor": bool(self.executor_depth)})
            return request_original(fake, incoming)

        with patch.object(PddlProblemCompiler, "compile", compile_problem), patch.object(
            InternalReferencePlanner, "solve", solve
        ), patch.object(ExecutorAgent, "execute", execute), patch.object(
            canonical_builder, "build_canonical_document", canonical
        ), patch.object(FakeToolbox, "handle", request):
            yield self


def profile_case(case_path: Path, iterations: int) -> dict:
    from tests.differential.runner import run_case

    runs, first = [], None
    for _ in range(iterations):
        meter = PipelineMeter()
        started, cpu = time.perf_counter(), time.process_time()
        with meter.installed():
            result = run_case(case_path)
        elapsed_ms = (time.perf_counter() - started) * 1000
        cpu_ms = (time.process_time() - cpu) * 1000
        if result["unhandled"]:
            raise ValueError(f"Unhandled fixture calls: {result['unhandled']}")
        if Counter(call["capability"] for call in meter.calls) != Counter(result["calls"]):
            raise ValueError("Capability phase trace differs from the existing harness counters")
        canonical_sha = digest(json.dumps(result["canonical"], sort_keys=True, ensure_ascii=False).encode())
        stable = {"canonical_sha256": canonical_sha, "calls": result["calls"], "cacheable": result["cacheable"], "refused": result["refused"]}
        if first is not None and stable != first:
            raise ValueError("Pipeline baseline is not repeatable")
        first = stable
        runs.append({"pipeline_ms": elapsed_ms,
                     "core_cpu_ms": cpu_ms,
                     "compilations": meter.compilations, "searches": meter.searches,
                     "executions": meter.executions,
                     "capability_calls_by_phase": dict(sorted(Counter(
                         f"{call['phase']}:{call['capability']}" for call in meter.calls).items())),
                     "calls_outside_executor": sum(not call["inside_executor"] for call in meter.calls)})
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {"case": case_path.parent.name, **first, "runs": runs,
            "pipeline_median_ms": statistics.median(run["pipeline_ms"] for run in runs),
            "isolated_process_peak_rss_bytes": peak if sys.platform == "darwin" else peak * 1024}


def run_worker(revision: str, case: str, iterations: int) -> dict:
    command = [sys.executable, str(Path(__file__).resolve()), "--worker", "--revision", revision,
               "--case", case, "--iterations", str(iterations)]
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"Baseline worker failed ({case}): {result.stderr[-4000:]}")
    return json.loads(result.stdout.splitlines()[-1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--case", default="formulas")
    parser.add_argument("--inventory", type=Path, default=INVENTORY,
                        help="inventory to bind; use a frozen snapshot to reproduce a historical baseline")
    parser.add_argument("--static-only", action="store_true",
                        help="print the static measure of --inventory at --revision, read from Git; no runtime is run")
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("iterations must be positive")
    revision = revision_of(args.revision)
    inventory_path = args.inventory.resolve()
    inventory = json.loads(inventory_path.read_text())
    if args.static_only:
        print(json.dumps({"revision": revision, "inventory_sha256": digest(inventory_path.read_bytes()),
                          "static": static_baseline(revision, inventory)}, indent=2))
        return
    require_matching_runtime(revision)
    cases = ROOT / "tests/differential/cases"
    if args.worker:
        if args.case not in {path.parent.name for path in cases.glob("*/case.json")}:
            parser.error("unknown case")
        from acessilia_core.logger import logger

        require_runtime_provenance()
        logger.disable("acessilia_core")
        logging.getLogger("agno").setLevel(logging.CRITICAL)
        with contextlib.redirect_stdout(sys.stderr):
            result = profile_case(cases / args.case / "case.json", args.iterations)
        print(json.dumps(result))
        return
    if args.out is None:
        parser.error("--out is required")
    from acessilia_core import __version__
    from acessilia_core.planning.domain_bundle import DomainBundle
    from acessilia_core.planning.toolbox_gate import (
        LOCAL_METHODS,
        METHOD_OPTIONAL_CAPABILITIES,
        METHOD_TOOLBOX_REQUIREMENTS,
        NEVER_AVAILABLE_METHODS,
    )
    from tests.differential.runner import identity

    runtime_modules = require_runtime_provenance()
    domain = DomainBundle.load()
    payload = {
        "schema_version": 2, "revision": revision, "core_version": __version__,
        "python": platform.python_version(), "platform": platform.platform(),
        "machine": {"arch": platform.machine(), "processor": platform.processor(), "cpus": os.cpu_count()},
        "backend": BACKEND, "iterations": args.iterations, "runtime_modules": runtime_modules,
        "tool_sha256": digest(Path(__file__).read_bytes()), "inventory_sha256": digest(inventory_path.read_bytes()),
        "inventory_path": str(inventory_path.relative_to(ROOT)),
        "metric_tool_sha256": digest((ROOT / "scripts/architecture_metrics.py").read_bytes()),
        "lock_sha256": digest((ROOT / "uv.lock").read_bytes()),
        "installed_packages": {name: importlib.metadata.version(name) for name in (
            "acessilia-core", "acessilia-sdk", "acessilia-docstruct", "agno", "Pillow", "jsonschema",
        )},
        "fast_downward_ci_pin": fast_downward_pin(revision),
        "domain": {"version": domain.version, "sha256": domain.domain_sha256,
                   "description_sha256": domain.description_sha256, "bytes": domain.domain_path.stat().st_size,
                   "actions": re.findall(r"\(:action\s+([^\s)]+)", domain.domain_path.read_text())},
        "harness_identity": identity(), "static": static_baseline(revision, inventory),
        "method_placement": {"local_roles": dict(sorted(Counter(role for role, _ in LOCAL_METHODS.values()).items())),
                             "local_methods": {name: role for name, (role, _) in LOCAL_METHODS.items()},
                             "required_toolbox_methods": sorted(METHOD_TOOLBOX_REQUIREMENTS),
                             "optional_toolbox_methods": sorted(METHOD_OPTIONAL_CAPABILITIES),
                             "never_available": list(NEVER_AVAILABLE_METHODS)},
        "profiles": [run_worker(revision, path.parent.name, args.iterations) for path in sorted(cases.glob("*/case.json"))],
        "limits": ["Offline contract simulator; no real network, provider latency or server CPU is measured.",
                   "Catalogue/availability gate off and a fake Toolbox that does not fail: calls equal attempts here.",
                   "Each case has a fresh process; iterations share that worker. RSS includes imports and all iterations.",
                   "Approximate McCabe and nonblank module LOC are upper-bound maintenance indicators, not removable causal LOC; " +
                   "per-rule spans may overlap and a mixed symbol's span is not all causal.",
                   "Calls by phase are observed Toolbox requests, not one per action; a call outside the executor is not " +
                   "by itself a violation (bootstrap is legitimate; composite capabilities have their own granularity).",
                   "Default internal backend only; it is not a reference for a generic planner. Fast Downward is validated " +
                   "separately by pinned CI (#790); its comparable baseline is a separate protocol (ADR-0037)."],
    }
    args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
