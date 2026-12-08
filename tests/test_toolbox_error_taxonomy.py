"""The Toolbox error-taxonomy checker notices a new published code."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_toolbox_error_taxonomy.py"


def _module():
    spec = importlib.util.spec_from_file_location("check_toolbox_error_taxonomy", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_new_toolbox_code_fails_until_the_sdk_fixture_records_it(tmp_path: Path) -> None:
    source = tmp_path / "errors.py"
    source.write_text(
        "class ToolboxError(Exception):\n"
        "    code = 'internal_error'\n"
        "    http_status = 500\n\n"
        "class NewError(ToolboxError):\n"
        "    code = 'new_code'\n"
        "    http_status = 418\n",
        encoding="utf-8",
    )
    fixture = tmp_path / "fixture.json"
    fixture.write_text(
        json.dumps(
            {
                "entries": [
                    {"status": 500, "code": "internal_error", "expected": "ToolboxError"}
                ]
            }
        ),
        encoding="utf-8",
    )
    module = _module()

    assert module.source_pairs(source) == {(500, "internal_error"), (418, "new_code")}
    assert module.main(["--source", str(source), "--fixture", str(fixture)]) == 1
