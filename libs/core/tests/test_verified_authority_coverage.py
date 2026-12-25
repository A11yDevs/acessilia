"""``TOOLBOX_VERIFY_AUTHORITY`` reaches every identified call (#639, #1068).

The option used to stop at the extraction, the text normalization and the fusion
candidate, so the journal kept the URL of the other calls as their authority and
their results could not be recovered. Each call site is read from the source, so
a new one that leaves the option out fails here.
"""

from __future__ import annotations

import ast
from pathlib import Path

import acessilia_core

PACKAGE = Path(acessilia_core.__file__).parent
#: The legacy upload of the source: it has an identity only when the option is off.
UNVERIFIED = {("manifest/toolbox_extractor.py", "'upload'")}


def identified_calls() -> dict[tuple[str, str], str | None]:
    """Each ``remote_operation`` call site, and what it passes as ``verify_authority``."""
    found = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", None))
            if name != "remote_operation":
                continue
            passed = {item.arg: ast.unparse(item.value) for item in node.keywords}
            kind = passed["kind"] if "kind" in passed else ast.unparse(node.args[1])
            place = (path.relative_to(PACKAGE).as_posix(), kind)
            assert place not in found, f"two calls share the place {place}"
            found[place] = passed.get("verify_authority")
    return found


def test_every_identified_call_follows_the_option():
    calls = identified_calls()
    assert UNVERIFIED <= set(calls) and len(calls) >= 8
    left_out = {
        place: passed for place, passed in calls.items()
        if place not in UNVERIFIED and passed not in {
            "toolbox.verify_authority", "toolbox_config.verify_authority"}
    }
    assert not left_out, f"pass the job's verify_authority to remote_operation: {left_out}"
