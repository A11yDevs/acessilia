"""Compare the 2.4 and causal planning profiles on the differential cases (#934 PR 4a, #1010).

ADR-0037 ("Pilot and acceptance") lets the causal profile replace the 2.4
default for a family only when, on equivalent cases and policies, the
delivered documents are semantically equivalent under a comparator and a
list of volatile fields fixed **before** comparing, and the capability calls,
counted by family, capability, attempt and accepted result, do not grow.

This module is that method. It reuses the recorded harness
(``runner.HARNESS_FILES``) without changing it, so the references keep their
identity:

- :func:`run_profile_case` runs a case as ``runner.run_case`` does, with the
  orchestrator built for a profile and a :class:`CatalogueToolbox` that, in
  the catalogue scenarios, publishes the versioned staging catalogue
  (``CATALOGUE``) with the availability gate on;
- :class:`PhaseMeter` tags every capability call with the phase it was made
  in (enrichment, executor, causal stage, canonical build) and whether the
  fake accepted it;
- :func:`load_volatile` reads the volatile fields, refusing any that reaches
  a field a reader gets (``PROTECTED``): normalization never masks an
  accessibility difference;
- :func:`compare_profiles` and :func:`calls_report` give the verdict.

The fake is a simulator: its figures say how many calls a profile makes and
which ones it accepts, never a production latency or a provider's quality.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import json
import shutil
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx

from tests.differential import jsonio, runner
from tests.differential.compare import differences
from tests.differential.fake_toolbox import FakeToolbox, installed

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


SCENARIOS: dict[str, Scenario] = {
    # The baseline's control: no catalogue, the gate off. The causal profile
    # falls back to the 2.4 delivery here (#1063).
    "offline": Scenario(gate="off", catalogue=False),
    "catalogue": Scenario(gate="enforce", catalogue=True),
    "unavailable": Scenario(gate="enforce", catalogue=True, withheld=frozenset({"math.convert"})),
    "failing": Scenario(gate="enforce", catalogue=True, failing=frozenset({"math.verbalize"})),
}

#: The family each call belongs to. ``pdf.render`` and ``vlm`` serve several
#: families: they count as formulas inside the causal stage, and as
#: ``shared`` elsewhere, where the call alone does not say which.
FORMULA_CAPABILITIES = frozenset({"math.recognize", "math.convert", "math.verbalize"})
PHASES = ("enrichment", "executor", "causal-stage", "canonical")
#: The phases a plan accounts for: a call elsewhere is made outside the plan.
PLANNED_PHASES = frozenset({"executor", "causal-stage"})

#: Where a reader's document lives: a volatile entry never reaches these.
PROTECTED = (
    "/sections", "/technical_warnings", "/accessibility", "/title", "/language", "/audit",
    "/schema_version", "/verbosity", "/audience",
    "/metadata/pddl_unsatisfied_obligations", "/metadata/pddl_unsatisfied_summary",
    "/metadata/pddl_visual_failures", "/metadata/accessibility_verified", "/metadata/page_count",
    "/metadata/pages",
)
#: The reasons a call may grow, and only these (ADR-0037, #1010).
EXCEPTION_REASONS = frozenset({"strict-rederivation", "recovery", "better-result"})


def family_of(capability: str, phase: str) -> str:
    if capability in FORMULA_CAPABILITIES:
        return "formulas"
    if phase == "causal-stage":
        return "formulas"
    return "shared"


# --- the volatile fields -------------------------------------------------------------------------


@dataclass(frozen=True)
class Volatile:
    path: str
    justification: str


def _literal_prefix(pattern: str) -> str:
    """The part of a pointer pattern before its first wildcard."""
    for index, character in enumerate(pattern):
        if character in "*?[":
            return pattern[:index]
    return pattern


def _reaches_protected(pattern: str) -> str | None:
    prefix = _literal_prefix(pattern)
    for protected in PROTECTED:
        if prefix.startswith(protected) or protected.startswith(prefix):
            return protected
    return None


def load_volatile(path: Path = VOLATILE) -> tuple[Volatile, ...]:
    """The volatile fields; raises when one is unjustified or reaches a protected field."""
    entries = jsonio.load(path)["volatile"]
    volatile = []
    for entry in entries:
        pointer, justification = entry.get("path"), entry.get("justification")
        if not isinstance(pointer, str) or not pointer.startswith("/"):
            raise ValueError(f"a volatile field is a JSON pointer pattern: {pointer!r}")
        if not isinstance(justification, str) or not justification.strip():
            raise ValueError(f"the volatile field {pointer} has no justification")
        protected = _reaches_protected(pointer)
        if protected is not None:
            raise ValueError(f"the volatile field {pointer} reaches {protected}, which a reader gets")
        volatile.append(Volatile(pointer, justification))
    return tuple(volatile)


def volatile_digest(path: Path = VOLATILE) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- the comparison ------------------------------------------------------------------------------


def _matches(pointer: str, volatile: Volatile) -> bool:
    from fnmatch import fnmatchcase

    return fnmatchcase(pointer, volatile.path) or fnmatchcase(pointer, volatile.path + "/*")


def compare_profiles(reference: Any, candidate: Any, volatile: tuple[Volatile, ...]) -> dict[str, Any]:
    """Whether ``candidate`` (the causal profile's document) is equivalent to ``reference`` (2.4's).

    Structural: the same blocks, text, LaTeX, MathML, speech, alt text,
    structure and warnings. It does not claim mathematical equivalence.
    """
    found = differences(reference, candidate)
    ignored, counted = [], []
    for difference in found:
        match = next((entry for entry in volatile if _matches(difference["path"], entry)), None)
        if match is None:
            counted.append(difference)
        else:
            ignored.append({**difference, "justification": match.justification})
    return {"equivalent": not counted, "differences": counted, "volatile": ignored}


@dataclass
class Call:
    capability: str
    phase: str
    accepted: bool

    @property
    def family(self) -> str:
        return family_of(self.capability, self.phase)


def summarize(calls: list[Call]) -> dict[str, Any]:
    """Attempts and accepted calls by family, capability and phase, and those outside the plan."""
    table: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    outside: Counter[str] = Counter()
    for call in calls:
        cell = table.setdefault(call.family, {}).setdefault(call.capability, {}).setdefault(
            call.phase, {"attempts": 0, "accepted": 0})
        cell["attempts"] += 1
        cell["accepted"] += int(call.accepted)
        if call.phase not in PLANNED_PHASES and call.phase != "enrichment":
            outside[call.family] += 1
    attempts = Counter(call.family for call in calls)
    return {"by_family": table, "attempts": dict(sorted(attempts.items())),
            "outside_plan": dict(sorted(outside.items()))}


def calls_report(
    reference: dict[str, Any], candidate: dict[str, Any], exceptions: list[dict[str, str]] | None = None
) -> dict[str, Any]:
    """Whether the candidate's calls grow, by family, and the exceptions that explain it."""
    allowed: dict[str, list[dict[str, str]]] = {}
    for exception in exceptions or []:
        if exception.get("reason") not in EXCEPTION_REASONS:
            raise ValueError(f"an exception needs one of {sorted(EXCEPTION_REASONS)}: {exception}")
        allowed.setdefault(exception["family"], []).append(exception)
    families = sorted(set(reference["attempts"]) | set(candidate["attempts"]))
    verdict = {}
    for family in families:
        before, after = reference["attempts"].get(family, 0), candidate["attempts"].get(family, 0)
        grew = after > before
        verdict[family] = {
            "reference": before, "candidate": after, "grew": grew,
            "explained": grew and family in allowed, "exceptions": allowed.get(family, []),
        }
    return {"families": verdict,
            "do_not_grow": all(not item["grew"] or item["explained"] for item in verdict.values())}


# --- running a case --------------------------------------------------------------------------------


class CatalogueToolbox(FakeToolbox):
    """The differential fake, publishing a catalogue and recording whether it accepted each call."""

    def __init__(self, case: dict[str, Any], *, catalogue: dict[str, Any] | None, **kwargs: Any) -> None:
        super().__init__(case, **kwargs)
        self.catalogue = catalogue
        self.outcomes: list[tuple[str, bool]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if self.catalogue is not None and request.method == "GET":
            if path == "/v1/capabilities":
                return httpx.Response(200, json=self.catalogue["capabilities"])
            if path == "/v1/providers":
                return httpx.Response(200, json=self.catalogue["providers"])
        response = super().handle(request)
        match = runner_execute(path)
        if match is not None:
            self.outcomes.append((match, response.status_code == 200))
        elif path.startswith("/v1/vlm"):
            self.outcomes.append(("vlm", response.status_code == 200))
        return response


def runner_execute(path: str) -> str | None:
    from tests.differential.fake_toolbox import _EXECUTE

    match = _EXECUTE.match(path)
    return match["capability"] if match else None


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


@dataclass
class PhaseMeter:
    """The phase each call is made in, observed without changing a result."""

    phase: str = "enrichment"
    phases: list[str] = field(default_factory=list)

    @contextlib.contextmanager
    def installed(self, fake: CatalogueToolbox) -> Iterator[PhaseMeter]:
        from acessilia_core.execution.executor import ExecutorAgent
        from acessilia_core.pipeline import canonical_builder, causal_runtime

        execute, canonical, stage = (ExecutorAgent.execute, canonical_builder.build_canonical_document,
                                     causal_runtime.run_causal_formulas)
        handle = fake.handle

        def within(phase, function):
            def run(*args, **kwargs):
                previous, self.phase = self.phase, phase
                try:
                    return function(*args, **kwargs)
                finally:
                    self.phase = previous
            return run

        async def causal(*args, **kwargs):
            previous, self.phase = self.phase, "causal-stage"
            try:
                return await stage(*args, **kwargs)
            finally:
                self.phase = previous

        def tagged(request):
            before = len(fake.outcomes)
            response = handle(request)
            self.phases.extend([self.phase] * (len(fake.outcomes) - before))
            return response

        with patch.object(ExecutorAgent, "execute", within("executor", execute)), patch.object(
            canonical_builder, "build_canonical_document", within("canonical", canonical)
        ), patch.object(causal_runtime, "run_causal_formulas", causal), patch.object(fake, "handle", tagged):
            yield self


def run_profile_case(
    case_path: Path, *, profile: str, scenario: str, fast_downward: Path | None = None,
) -> dict[str, Any]:
    """``runner.run_case`` for ``profile`` in ``scenario``: the canonical document and the calls, by phase."""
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

    with runner.hermetic_environment(environment) as workdir:
        fake = CatalogueToolbox(case, catalogue=scenario_catalogue(setting))
        source = workdir / f"{case_path.parent.name}.pdf"
        shutil.copy(runner.SOURCE_PDF, source)
        meter = PhaseMeter()
        # The meter wraps the fake's handler before the transport takes it.
        with patch.object(runner, "_orchestrator", orchestrator), patch.dict(toolbox_gate._caches, clear=True), \
                meter.installed(fake), installed(fake):
            canonical, cacheable = asyncio.run(runner._run(source, case.get("mode", "normal")))
    calls = [Call(capability, phase, accepted)
             for (capability, accepted), phase in zip(fake.outcomes, meter.phases, strict=True)]
    return {"canonical": runner.normalize(canonical), "calls": summarize(calls), "cacheable": cacheable,
            "unhandled": sorted(set(fake.unhandled))}


def compare_case(
    case_path: Path, scenario: str, *, fast_downward: Path | None, exceptions: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Both profiles on one case and scenario, and the verdict."""
    volatile = load_volatile()
    reference = run_profile_case(case_path, profile="obligations@2.4", scenario=scenario)
    candidate = run_profile_case(case_path, profile="causal@1", scenario=scenario, fast_downward=fast_downward)
    return {
        "case": case_path.parent.name,
        "scenario": scenario,
        "method": {"volatile_sha256": volatile_digest(), "catalogue_sha256":
                   hashlib.sha256(CATALOGUE.read_bytes()).hexdigest(), "profiles": list(PROFILES)},
        "documents": compare_profiles(reference["canonical"], candidate["canonical"], volatile),
        "calls": {"obligations@2.4": reference["calls"], "causal@1": candidate["calls"],
                  "verdict": calls_report(reference["calls"], candidate["calls"], exceptions)},
        "causal_stage": candidate["canonical"].get("metadata", {}).get("pddl_causal_formulas"),
        "unhandled": sorted(set(reference["unhandled"]) | set(candidate["unhandled"])),
    }


def dumps(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
