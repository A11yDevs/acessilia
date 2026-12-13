"""#992 (D-F2-2 option A): the fusion guard never uses a block's own text as reference.

Two-provider pages run through ``fuse_extraction_payloads``; the oracle is the
delivered text, counted independently of the guard's own tokenizer.
"""

from __future__ import annotations

import re

from docstruct.fusion.payload import fuse_extraction_payloads

LOOP = " ".join(["5"] * 10)
LEGIT = " ".join(["ha"] * 7)  # a repetition one provider legitimately shows


def _payload(*texts: str) -> dict:
    return {
        "document": {
            "elements": [
                {"type": "paragraph", "text": text, "page_number": 1, "reading_order": i}
                for i, text in enumerate(texts, start=1)
            ]
        }
    }


def _fuse(primary: dict, secondary: dict) -> tuple[str, dict]:
    result = fuse_extraction_payloads(
        primary, secondary, primary_provider="docling", secondary_provider="mineru"
    )
    text = "\n\n".join(e["text"] for e in result["document"]["elements"])
    return text, result["fusion_evidence"]["pages"][0]["stats"]


def _longest_run(text: str, token: str) -> int:
    runs = re.findall(rf"(?:\b{re.escape(token)}\b\s*)+", text)
    return max((len(run.split()) for run in runs), default=0)


def test_loop_only_in_secondary_is_cut() -> None:
    text, stats = _fuse(_payload("Total 5 items"), _payload(f"Total {LOOP} items"))
    assert _longest_run(text, "5") < 5
    assert "Total" in text and "items" in text


def test_loop_only_in_primary_is_cut() -> None:
    text, stats = _fuse(_payload(f"Total {LOOP} items"), _payload("Total 5 items"))
    assert _longest_run(text, "5") < 5
    assert stats["repetition_tokens_cut"] > 0


def test_loop_in_both_is_corroborated_and_kept() -> None:
    """Characterization: identical runs in both providers are indistinguishable
    from a legitimate repetition without an independent page text (VLM oracle),
    which the fusion does not receive. Deferred to 0.4.0 with the delivered-
    representation guard."""
    text, _ = _fuse(_payload(f"Total {LOOP} items"), _payload(f"Total {LOOP} items"))
    assert _longest_run(text, "5") == 10


def test_loop_is_cut_without_cutting_the_other_providers_legitimate_repetition() -> None:
    primary = _payload(f"Laugh {LEGIT} end", f"Total {LOOP} items")
    secondary = _payload(f"Laugh {LEGIT} end", "Total 5 items")
    text, _ = _fuse(primary, secondary)
    assert _longest_run(text, "5") < 5
    assert _longest_run(text, "ha") == 7
