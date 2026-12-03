"""Compare the 2.4 and causal planning profiles on the differential cases (#934 PR 4a, #1010).

ADR-0037 ("Pilot and acceptance") lets the causal profile replace the 2.4
default for a family only when, on equivalent cases and policies, the
delivered documents are semantically equivalent under a comparator and a
list of volatile fields fixed **before** comparing, and the capability calls,
counted by family, capability, attempt and result, do not grow.

This module is that method. It measures; it never turns a profile on. It
reuses the recorded harness (``runner.HARNESS_FILES``) without editing it,
so the references keep their identity: the orchestrator is swapped by patch,
and :class:`CatalogueToolbox` subclasses the fake to publish a catalogue and
record each call.

- :func:`run_profile_case` runs a case as ``runner.run_case`` does, for a
  profile, in a scenario (:data:`SCENARIOS`);
- every capability call is recorded once, under the fake's lock, with the
  phase it was made in (:class:`PhaseMeter`) and whether the transport
  answered 200;
- :class:`Volatile` entries validate themselves wherever they are built:
  never a field a reader gets (:data:`PROTECTED`), only named technical
  metadata, with a justification;
- :func:`experiment_of` tells a valid causal experiment from a fallback or
  an infrastructure error, which can never count as the causal profile's
  result;
- :func:`compare_profiles` and :func:`calls_report` give the verdicts.

The fake is a simulator: its figures say how many calls a profile makes and
how the transport answered, never a production latency, a provider's quality,
nor whether the core accepted a result.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import json
import shutil
import subprocess
import threading
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx

from tests.differential import jsonio, runner
from tests.differential.compare import differences
from tests.differential.fake_toolbox import _EXECUTE, FakeToolbox, installed

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
#: The staging catalogue captured for the core's contract tests: the versioned
#: snapshot the catalogue scenarios publish.
CATALOGUE = ROOT / "libs/core/tests/fixtures/toolbox-contract.json"
#: The volatile fields, fixed before any comparison.
VOLATILE = HERE / "profile_volatile.json"

PROFILES = ("obligations@2.4", "causal@1")


@dataclass(frozen=True)
class Scenario:
    """How a case is run, the same for both profiles."""

    gate: str
    catalogue: bool
    #: Capabilities the catalogue does not publish (unavailable).
    withheld: frozenset[str] = frozenset()
    #: Capabilities that answer 503 (a failure while executing).
    failing: frozenset[str] = frozenset()

    def describe(self) -> dict[str, Any]:
        return {"gate": self.gate, "catalogue": self.catalogue, "withheld": sorted(self.withheld),
                "failing": sorted(self.failing)}


SCENARIOS: dict[str, Scenario] = {
    # The baseline's control: no catalogue, the gate off. The causal profile
    # falls back to the 2.4 delivery here (#1063).
    "offline": Scenario(gate="off", catalogue=False),
    "catalogue": Scenario(gate="enforce", catalogue=True),
    "unavailable": Scenario(gate="enforce", catalogue=True, withheld=frozenset({"math.convert"})),
    "failing": Scenario(gate="enforce", catalogue=True, failing=frozenset({"math.verbalize"})),
}

FORMULA_CAPABILITIES = frozenset({"math.recognize", "math.convert", "math.verbalize"})
#: The phases a plan accounts for. A call in any other phase is outside the
#: plan, enrichment included: 2.4 reads formulas there, before it plans.
PLANNED_PHASES = frozenset({"executor", "causal-stage"})

#: Where a reader's document lives: a volatile field never reaches these.
PROTECTED = (
    "/sections", "/technical_warnings", "/accessibility", "/title", "/language", "/audit",
    "/schema_version", "/verbosity", "/audience",
    "/metadata/pddl_unsatisfied_obligations", "/metadata/pddl_unsatisfied_summary",
    "/metadata/pddl_visual_failures", "/metadata/accessibility_verified", "/metadata/page_count",
    "/metadata/pages",
)
#: The pointers the recorded harness already drops before any comparison
#: (``runner.VOLATILE_POINTERS``): recorded with every report, as part of the method.
INHERITED_VOLATILE = {
    "pointers": sorted(runner.VOLATILE_POINTERS),
    "justification": "The harness's own: the source's temporary path, and the ids and expected cost that "
                     "identify or price the planning state rather than the document (runner.VOLATILE_POINTERS).",
}
#: The reasons a call may grow, and only these (ADR-0037, #1010).
EXCEPTION_REASONS = frozenset({"strict-rederivation", "recovery", "better-result"})
#: The families and phases a call is counted in.
FAMILIES = ("formulas", "unattributed")
PHASES = ("enrichment", "executor", "causal-stage", "canonical")
#: The technical metadata pointers reviewed as volatile, and only these: a new
#: one is added here, in its own reviewed change, before it is used (#1065 review).
REVIEWED_VOLATILE = frozenset({"/metadata/pddl_causal_formulas"})
_GROWTH_TEXT = ("family", "capability", "case", "scenario", "reason", "justification", "evidence")
_OUTSIDE_TEXT = ("family", "capability", "phase", "scope", "justification", "owner", "exit_criterion")


def family_of(capability: str, phase: str) -> str:
    """``formulas`` for the math capabilities and anything the causal stage calls; ``unattributed`` otherwise.

    ``pdf.render`` and ``vlm`` serve several families, and outside the causal
    stage the call alone does not say which: they are counted apart, never
    guessed, and the totals compare every call.
    """
    if capability in FORMULA_CAPABILITIES or phase == "causal-stage":
        return "formulas"
    return "unattributed"


# --- the volatile fields -------------------------------------------------------------------------


@dataclass(frozen=True)
class Volatile:
    """A field that may differ without changing what a reader gets; checked when it is built.

    Only a technical metadata pointer reviewed as volatile
    (:data:`REVIEWED_VOLATILE`: a closed list, any other metadata is compared),
    without wildcards, that does not reach :data:`PROTECTED`, with a
    justification. However a comparison is called, no volatile field can hide
    an accessibility difference, nor an execution status.
    """

    path: str
    justification: str

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path.startswith("/metadata/"):
            raise ValueError(f"a volatile field is a technical metadata pointer (/metadata/...): {self.path!r}")
        if any(character in self.path for character in "*?["):
            raise ValueError(f"a volatile field names one pointer, without wildcards: {self.path}")
        if not isinstance(self.justification, str) or not self.justification.strip():
            raise ValueError(f"the volatile field {self.path} has no justification")
        if self.path not in REVIEWED_VOLATILE:
            raise ValueError(f"the volatile field {self.path} is not one of the reviewed technical pointers "
                             f"(REVIEWED_VOLATILE): {sorted(REVIEWED_VOLATILE)}")
        for protected in PROTECTED:
            if self.path.startswith(protected) or protected.startswith(self.path):
                raise ValueError(f"the volatile field {self.path} reaches {protected}, which a reader gets")

    def covers(self, pointer: str) -> bool:
        return pointer == self.path or pointer.startswith(self.path + "/")


def load_volatile(path: Path = VOLATILE) -> tuple[Volatile, ...]:
    """The volatile fields, each checked (:class:`Volatile`)."""
    return tuple(Volatile(entry.get("path"), entry.get("justification")) for entry in jsonio.load(path)["volatile"])


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- the verdicts ----------------------------------------------------------------------------------


def compare_profiles(reference: Any, candidate: Any, volatile: tuple[Volatile, ...]) -> dict[str, Any]:
    """Whether ``candidate`` (the causal profile's document) is equivalent to ``reference`` (2.4's).

    Structural: the same blocks, text, LaTeX, MathML, speech, alt text,
    structure and warnings. It does not claim mathematical equivalence.
    """
    if not all(isinstance(entry, Volatile) for entry in volatile):
        raise TypeError("the volatile fields are Volatile entries, checked when they are built")
    ignored, counted = [], []
    for difference in differences(reference, candidate):
        match = next((entry for entry in volatile if entry.covers(difference["path"])), None)
        if match is None:
            counted.append(difference)
        else:
            ignored.append({**difference, "justification": match.justification})
    return {"equivalent": not counted, "differences": counted, "volatile": ignored}


#: How a causal run ends, as the report sees it.
CAUSAL_RESULTS = ("completed", "incomplete", "fallback", "error", "skipped", "missing")


def experiment_of(stage: dict[str, Any] | None) -> dict[str, Any]:
    """Whether the causal profile actually ran, how it ended, and whether that may count toward acceptance.

    Valid: the stage planned and its loop ended, completed or not (an
    incomplete loop falls back by design, and is the causal profile's result
    in an adverse scenario). Invalid: no record, a skipped stage, or a
    fallback because it could not run (no catalogue, an error of the
    infrastructure, a handler defect, an untrusted checkpoint). A document
    from an invalid experiment is the 2.4 profile's, and says nothing of the
    causal one. ``eligible``: only a completed run is the causal profile's
    own delivery; an incomplete one is a valid, negative result, never by
    itself a reason to switch the family (#1065 review).
    """
    if stage is None:
        result = {"valid": False, "causal_result": "missing", "reason": "no causal stage record"}
    elif stage.get("outcome") == "skipped":
        result = {"valid": False, "causal_result": "skipped", "reason": stage.get("reason", "")}
    elif stage.get("fallback") is not None:
        if stage.get("outcome") == "incomplete":
            result = {"valid": True, "causal_result": "incomplete", "reason": stage.get("reason", "")}
        else:
            result = {"valid": False, "causal_result": "fallback" if stage.get("outcome") == "unavailable"
                      else "error", "reason": stage.get("reason", "")}
    elif stage.get("outcome") == "completed":
        result = {"valid": True, "causal_result": "completed", "reason": stage.get("message", "")}
    else:
        result = {"valid": False, "causal_result": "error", "reason": stage.get("message", "")}
    return {**result, "eligible": result["causal_result"] == "completed"}


@dataclass(frozen=True)
class Call:
    capability: str
    phase: str
    #: The fake answered 200. Not whether the core accepted the result: the
    #: simulator cannot see that (#1010), so it is never an acceptance alone.
    transport_ok: bool

    @property
    def family(self) -> str:
        return family_of(self.capability, self.phase)


def summarize(calls: list[Call]) -> dict[str, Any]:
    """Attempts and transport successes by family, capability and phase; the totals; those outside the plan."""
    table: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    outside: dict[str, Counter[str]] = {}
    for call in calls:
        cell = table.setdefault(call.family, {}).setdefault(call.capability, {}).setdefault(
            call.phase, {"attempts": 0, "transport_ok": 0})
        cell["attempts"] += 1
        cell["transport_ok"] += int(call.transport_ok)
        if call.phase not in PLANNED_PHASES:
            outside.setdefault(call.family, Counter())[f"{call.capability}@{call.phase}"] += 1
    return {
        "by_family": table,
        "attempts": dict(sorted(Counter(call.family for call in calls).items())),
        "by_family_capability": dict(sorted(Counter(f"{call.family}/{call.capability}" for call in calls).items())),
        "by_capability": dict(sorted(Counter(call.capability for call in calls).items())),
        "total": len(calls),
        "outside_plan": {family: dict(sorted(counts.items())) for family, counts in sorted(outside.items())},
    }


def _checked(entries: list[dict[str, Any]], text: tuple[str, ...], kind: str,
             numbers: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Exceptions with exactly their fields: non-empty text, and positive integers (never a bool)."""
    for entry in entries:
        if set(entry) != set(text) | set(numbers):
            raise ValueError(f"a {kind} exception has exactly {sorted(set(text) | set(numbers))}: {entry}")
        for name in text:
            if not isinstance(entry[name], str) or not entry[name].strip():
                raise ValueError(f"a {kind} exception's {name} is non-empty text: {entry}")
        for name in numbers:
            value = entry[name]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"a {kind} exception's {name} is a positive integer: {entry}")
        if entry["family"] not in FAMILIES:
            raise ValueError(f"a {kind} exception's family is one of {list(FAMILIES)}: {entry}")
    return entries


def calls_report(
    reference: dict[str, Any], candidate: dict[str, Any], *, case: str, scenario: str,
    growth: list[dict[str, Any]] | None = None, outside: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The call criteria, each reported apart.

    **Growth** is judged per family and capability (ADR-0037 counts by
    family). A growth exception names its family, capability, case and
    scenario, one of :data:`EXCEPTION_REASONS`, the largest delta it allows,
    a justification and the evidence; it explains only that delta, for that
    family and capability, in that case and scenario. The totals per
    capability and overall are diagnostics: a call moved between families
    (``pdf.render`` counted as formulas inside the causal stage, as
    unattributed outside it) shows as ``reallocated``, never as proof that a
    family did not grow.

    **Outside the plan**, an exception follows ADR-0037 and names the family,
    capability and the phase it covers (one outside the plan), a scope (its
    description), a justification, an owner and an exit criterion; it lists
    that phase only.

    Raw growth is reported whatever explains it.
    """
    growth = _checked(growth or [], _GROWTH_TEXT, "growth", numbers=("max_delta",))
    outside = _checked(outside or [], _OUTSIDE_TEXT, "outside-the-plan")
    for entry in growth:
        if entry["reason"] not in EXCEPTION_REASONS:
            raise ValueError(f"a growth exception's reason is one of {sorted(EXCEPTION_REASONS)}: {entry}")
    for entry in outside:
        if entry["phase"] not in PHASES or entry["phase"] in PLANNED_PHASES:
            raise ValueError(f"an outside-the-plan exception's phase is one outside the plan: {entry}")
    keys = sorted(set(reference["by_family_capability"]) | set(candidate["by_family_capability"]))
    rows = {}
    for key in keys:
        family, capability = key.split("/", 1)
        before = reference["by_family_capability"].get(key, 0)
        after = candidate["by_family_capability"].get(key, 0)
        allowed = [entry for entry in growth if (entry["family"], entry["capability"], entry["case"],
                                                 entry["scenario"]) == (family, capability, case, scenario)]
        delta = after - before
        explained = delta <= 0 or any(delta <= entry["max_delta"] for entry in allowed)
        rows[key] = {"family": family, "capability": capability, "reference": before, "candidate": after,
                     "delta": delta, "explained": explained, "exceptions": allowed}
    capabilities = {}
    for capability in sorted(set(reference["by_capability"]) | set(candidate["by_capability"])):
        before, after = reference["by_capability"].get(capability, 0), candidate["by_capability"].get(capability, 0)
        moved = any(row["delta"] != 0 for row in rows.values() if row["capability"] == capability)
        capabilities[capability] = {"reference": before, "candidate": after, "delta": after - before,
                                    "reallocated": before == after and moved}
    outside_rows = {}
    for family, counts in candidate["outside_plan"].items():
        listed = {f"{entry['capability']}@{entry['phase']}" for entry in outside if entry["family"] == family}
        unlisted = {key: count for key, count in counts.items() if key not in listed}
        outside_rows[family] = {"calls": counts, "unlisted": unlisted, "zero_or_listed": not unlisted}
    return {
        "by_family_capability": rows,
        "by_capability": capabilities,
        "totals": {"reference": reference["total"], "candidate": candidate["total"],
                   "delta": candidate["total"] - reference["total"]},
        "grew": any(row["delta"] > 0 for row in rows.values()),
        "do_not_grow": all(row["explained"] for row in rows.values()),
        "outside_plan": outside_rows,
        "outside_plan_zero_or_listed": all(row["zero_or_listed"] for row in outside_rows.values()),
    }


# --- running a case --------------------------------------------------------------------------------


class PhaseMeter:
    """The phase the pipeline is in, as the stages are entered; read once per call, under the fake's lock.

    The harness runs one case at a time, and its stages one after another
    (an executor or causal stage thread runs while the event loop waits), so
    the current phase is the one every concurrent call of that stage shares.
    """

    def __init__(self) -> None:
        self.phase = "enrichment"
        self._lock = threading.Lock()

    def current(self) -> str:
        with self._lock:
            return self.phase

    def _enter(self, phase: str) -> str:
        with self._lock:
            previous, self.phase = self.phase, phase
        return previous

    def _leave(self, previous: str) -> None:
        with self._lock:
            self.phase = previous

    @contextlib.contextmanager
    def installed(self) -> Iterator[PhaseMeter]:
        from acessilia_core.execution.executor import ExecutorAgent
        from acessilia_core.pipeline import canonical_builder, causal_runtime

        execute, canonical, stage = (ExecutorAgent.execute, canonical_builder.build_canonical_document,
                                     causal_runtime.run_causal_formulas)

        def within(phase, function):
            def run(*args, **kwargs):
                previous = self._enter(phase)
                try:
                    return function(*args, **kwargs)
                finally:
                    self._leave(previous)
            return run

        async def causal(*args, **kwargs):
            previous = self._enter("causal-stage")
            try:
                return await stage(*args, **kwargs)
            finally:
                self._leave(previous)

        with patch.object(ExecutorAgent, "execute", within("executor", execute)), patch.object(
            canonical_builder, "build_canonical_document", within("canonical", canonical)
        ), patch.object(causal_runtime, "run_causal_formulas", causal):
            yield self


class CatalogueToolbox(FakeToolbox):
    """The differential fake (subclassed, not edited), publishing a catalogue and recording each call once."""

    def __init__(self, case: dict[str, Any], *, catalogue: dict[str, Any] | None, meter: PhaseMeter,
                 **kwargs: Any) -> None:
        super().__init__(case, **kwargs)
        self.catalogue = catalogue
        self.meter = meter
        self.records: list[Call] = []
        self._records_lock = threading.Lock()

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if self.catalogue is not None and request.method == "GET":
            if path == "/v1/capabilities":
                return httpx.Response(200, json=self.catalogue["capabilities"])
            if path == "/v1/providers":
                return httpx.Response(200, json=self.catalogue["providers"])
        match = _EXECUTE.match(path)
        capability = match["capability"] if match else ("vlm" if path.startswith("/v1/vlm") else None)
        # The phase is read when the call arrives, and the call is recorded with
        # its own answer: one record per call, whatever runs concurrently.
        phase = self.meter.current() if capability else None
        response = super().handle(request)
        if capability is not None and phase is not None:
            with self._records_lock:
                self.records.append(Call(capability, phase, response.status_code == 200))
        return response


def scenario_catalogue(scenario: Scenario) -> dict[str, Any] | None:
    if not scenario.catalogue:
        return None
    published = jsonio.load(CATALOGUE)
    withheld = scenario.withheld
    return {
        "capabilities": [item for item in published["capabilities"] if item["id"] not in withheld],
        "providers": [{**item, "capabilities": [c for c in item["capabilities"] if c not in withheld]}
                      for item in published["providers"]],
    }


def run_profile_case(
    case_path: Path, *, profile: str, scenario: str, fast_downward: Path | None = None,
) -> dict[str, Any]:
    """``runner.run_case`` for ``profile`` in ``scenario``: the canonical document and the calls."""
    import backend.config.settings  # noqa: F401  (loads .env before the environment is cleaned)
    from acessilia_core.planning import toolbox_gate

    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    setting = SCENARIOS[scenario]
    case = copy.deepcopy(runner.load_case(case_path))
    failures = case.setdefault("failures", {})
    failures["capabilities"] = sorted(set(failures.get("capabilities") or []) | setting.failing)
    environment = {**case.get("environment", {}), "TOOLBOX_AVAILABILITY_GATE": setting.gate}

    def orchestrator(cls, settings):
        return cls(planner_backend="internal", preferred_plan=settings.pddl_preferred_plan, execute_dry_run=False,
                   enable_ocr=False, extractor_backend="toolbox", planning_profile=profile,
                   fast_downward=fast_downward if profile == "causal@1" else None)

    meter = PhaseMeter()
    with runner.hermetic_environment(environment) as workdir:
        fake = CatalogueToolbox(case, catalogue=scenario_catalogue(setting), meter=meter)
        source = workdir / f"{case_path.parent.name}.pdf"
        shutil.copy(runner.SOURCE_PDF, source)
        with patch.object(runner, "_orchestrator", orchestrator), patch.dict(toolbox_gate._caches, clear=True), \
                meter.installed(), installed(fake):
            canonical, cacheable = asyncio.run(runner._run(source, case.get("mode", "normal")))
    # Checked against the fake's own count (it appends under its lock): a call
    # lost or doubled by the recording fails the run instead of skewing it.
    if Counter(call.capability for call in fake.records) != Counter(fake.calls):
        raise RuntimeError("the calls recorded differ from the fake's own count: a call was lost or doubled")
    return {"canonical": runner.normalize(canonical), "calls": summarize(fake.records), "cacheable": cacheable,
            "unhandled": sorted(set(fake.unhandled))}


def method_identity(case_path: Path, scenario: str, fast_downward: Path | None) -> dict[str, Any]:
    """What a report depends on: the code, the harness and case, the policy and the backends."""
    import acessilia_core

    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                                check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):  # pragma: no cover - outside a checkout
        commit = "unknown"
    return {
        "commit": commit,
        "core_version": acessilia_core.__version__,
        "harness": runner.identity(),
        "case_sha256": _sha256(case_path),
        "scenario": {"name": scenario, **SCENARIOS[scenario].describe()},
        "volatile_sha256": _sha256(VOLATILE),
        "inherited_volatile": INHERITED_VOLATILE,
        "catalogue_sha256": _sha256(CATALOGUE),
        "profiles": {"obligations@2.4": {"backend": "internal"},
                     "causal@1": {"backend": "fast-downward", "driver": str(fast_downward) if fast_downward else None,
                                  "search": "astar(blind())"}},
    }


def compare_case(
    case_path: Path, scenario: str, *, fast_downward: Path | None,
    growth: list[dict[str, Any]] | None = None, outside: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Both profiles on one case and scenario, and the verdicts."""
    volatile = load_volatile()
    reference = run_profile_case(case_path, profile="obligations@2.4", scenario=scenario)
    candidate = run_profile_case(case_path, profile="causal@1", scenario=scenario, fast_downward=fast_downward)
    stage = candidate["canonical"].get("metadata", {}).get("pddl_causal_formulas")
    case = case_path.parent.name
    return {
        "schema": "profile-comparison@1",
        "case": case,
        "scenario": scenario,
        "method": method_identity(case_path, scenario, fast_downward),
        "experiment": experiment_of(stage),
        "documents": compare_profiles(reference["canonical"], candidate["canonical"], volatile),
        "calls": {"obligations@2.4": reference["calls"], "causal@1": candidate["calls"],
                  "verdict": calls_report(reference["calls"], candidate["calls"], case=case, scenario=scenario,
                                          growth=growth, outside=outside)},
        "causal_stage": stage,
        "unhandled": sorted(set(reference["unhandled"]) | set(candidate["unhandled"])),
    }


def dumps(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
