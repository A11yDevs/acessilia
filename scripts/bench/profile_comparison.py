"""Compare the 2.4 and causal planning profiles on the differential cases (#934 PR 4a, #1010).

    uv run python -m scripts.bench.profile_comparison --fast-downward <path> \\
        [--case formulas --case inline-math ...] [--scenario catalogue ...] [--out report.json]

Runs each case under both profiles in each scenario (``tests.differential.
profiles.SCENARIOS``) and writes one report per case and scenario: whether
the documents are equivalent under the volatile fields fixed in
``tests/differential/profile_volatile.json``, and the capability calls by
family, capability, phase, attempt and accepted result, with the verdict
that they do not grow. The causal profile needs Fast Downward
(``scripts/planning/fast_downward_docker.sh``, or ``$ACESSILIA_FAST_DOWNWARD``).

The Toolbox is the differential simulator: the report counts calls, never a
production latency or a provider's quality.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests.differential import profiles, runner  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--case", action="append", help="a case under tests/differential/cases (default: all)")
    parser.add_argument("--scenario", action="append", choices=sorted(profiles.SCENARIOS),
                        help="a scenario (default: all)")
    parser.add_argument("--fast-downward", type=Path, default=os.environ.get("ACESSILIA_FAST_DOWNWARD"),
                        help="the Fast Downward driver the causal profile plans with")
    parser.add_argument("--out", type=Path, help="where to write the JSON report (default: stdout)")
    arguments = parser.parse_args(argv)
    if arguments.fast_downward is None:
        parser.error("the causal profile needs Fast Downward: --fast-downward or $ACESSILIA_FAST_DOWNWARD")
    cases = arguments.case or sorted(path.parent.name for path in runner.CASES.glob("*/case.json"))
    scenarios = arguments.scenario or list(profiles.SCENARIOS)
    reports = [
        profiles.compare_case(runner.CASES / case / "case.json", scenario, fast_downward=arguments.fast_downward)
        for case in cases for scenario in scenarios
    ]
    text = profiles.dumps({"comparisons": reports})
    if arguments.out:
        arguments.out.parent.mkdir(parents=True, exist_ok=True)
        arguments.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
