"""Generate/check only #632's Core correlated-observation schemas."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from acessilia_core.observations.schema import correlated_observation_schema

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"
DESTINATIONS = {
    "1.0.0": SCHEMAS / "correlated_observation.schema.json",
    "1.1.0": SCHEMAS / "correlated_observation.v1.1.schema.json",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stale = False
    for version, destination in DESTINATIONS.items():
        expected = json.dumps(correlated_observation_schema(version), ensure_ascii=False, indent=2) + "\n"
        if not args.check:
            destination.write_text(expected, encoding="utf-8")
        elif not destination.is_file() or destination.read_text(encoding="utf-8") != expected:
            print(f"{destination.name} is stale; regenerate it")
            stale = True
    return int(stale)


if __name__ == "__main__":
    raise SystemExit(main())
