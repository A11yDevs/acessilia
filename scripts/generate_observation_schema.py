"""Generate/check only #632's Core correlated-observation schema."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from acessilia_core.observations.schema import correlated_observation_schema

ROOT = Path(__file__).resolve().parents[1]
DESTINATION = ROOT / "schemas/correlated_observation.schema.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    expected = json.dumps(correlated_observation_schema(), ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if not DESTINATION.is_file() or DESTINATION.read_text(encoding="utf-8") != expected:
            print("correlated_observation.schema.json is stale; regenerate it")
            return 1
    else:
        DESTINATION.write_text(expected, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
