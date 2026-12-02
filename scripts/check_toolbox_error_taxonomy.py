"""Compare the SDK error-taxonomy fixture with the published Toolbox source.

The SDK owns the Python exception types; the Toolbox owns the published codes
and statuses. CI downloads ``core/errors.py`` from the selected Toolbox ref and
runs this script. A code/status added, removed or changed in the Toolbox fails
until the SDK fixture (and therefore its mapping test) is updated.

Usage:
    python scripts/check_toolbox_error_taxonomy.py --source errors.py \
        --fixture libs/sdk/tests/fixtures/toolbox_error_codes.json
"""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path


def source_pairs(path: Path) -> set[tuple[int, str]]:
    """The ``(http_status, code)`` pairs declared by the Toolbox error classes."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    pairs: set[tuple[int, str]] = set()
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        code: str | None = None
        status: int | None = None
        for statement in node.body:
            if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
                continue
            target = statement.targets[0]
            if not isinstance(target, ast.Name) or not isinstance(statement.value, ast.Constant):
                continue
            if target.id == "code" and isinstance(statement.value.value, str):
                code = statement.value.value
            elif target.id == "http_status" and isinstance(statement.value.value, int):
                status = statement.value.value
        if code is not None and status is not None:
            pairs.add((status, code))
    return pairs


def fixture_pairs(path: Path) -> set[tuple[int, str]]:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    return {
        (entry["status"], entry["code"])
        for entry in fixture["entries"]
        if entry.get("source", True)
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    args = parser.parse_args(argv)

    published = source_pairs(args.source)
    recorded = fixture_pairs(args.fixture)
    missing = sorted(published - recorded)
    stale = sorted(recorded - published)
    if missing or stale:
        for status, code in missing:
            print(f"Toolbox error not classified in the SDK fixture: {status} {code}")
        for status, code in stale:
            print(f"SDK fixture records no longer published Toolbox error: {status} {code}")
        return 1
    print(f"SDK fixture matches {len(published)} published Toolbox error pairs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
