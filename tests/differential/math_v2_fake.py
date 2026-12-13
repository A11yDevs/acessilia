"""FakeToolbox subclass faithful to the published math.convert@2 / math.verbalize@2 contracts (#1112).

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched
(matching the :class:`~tests.differential.profiles.CatalogueToolbox` precedent
in ``tests/differential/profiles.py``).

Mirrors ``MathSpeechProvider`` from ``A11yDevs/acessilia-toolbox`` (Lot 2a,
#280):

- ``@1``: strict raw-LaTeX passthrough without ``docstruct`` preparation or
  ``"docstruct"`` provenance/cache identity.
- ``@2`` (``math.convert`` with ``direction="latex-to-mathml"`` and
  ``math.verbalize``): strips one outer delimiter pair via
  ``docstruct.text.latex.bare_latex`` (returning HTTP 400 ``invalid_input``
  without echoing raw input when empty), normalizes recognized named operators
  via ``docstruct.text.named_operators.normalize_named_operators``, and in
  ``math.verbalize@2`` for ``pt-BR`` applies ``speak_named_operators`` only to
  the speech input while keeping ``document["latex"]`` in canonical form.
  ``provenance.model_versions`` includes ``"docstruct"`` for ``@2`` only.
- ``math.convert`` with ``direction="mathml-to-latex"``: untouched in both
  ``@1`` and ``@2``, without ``"docstruct"`` in provenance.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import httpx

from docstruct.text.latex import bare_latex
from docstruct.text.named_operators import (
    normalize_named_operators,
    speak_named_operators,
)
from tests.differential import fake_toolbox
from tests.differential.fake_toolbox import (
    _EXECUTE,
    FakeToolbox,
    _error,
    _escape,
    _form,
    _latex,
)

#: The fake provider's declared docstruct version, deliberately independent of
#: the installed docstruct (#1188): the goldens hold this value, so a package
#: version bump must not change the fake's output.
DOCSTRUCT_VERSION = "0.6.3"
MATHML_TO_LATEX_VERSION = "1.0.0"


def _envelope(
    capability: str,
    version: int,
    provider: str,
    document: dict[str, Any],
    *,
    raw_input: str,
    parameters: dict[str, Any],
    model_versions: dict[str, str],
) -> httpx.Response:
    params_bytes = json.dumps(parameters, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return httpx.Response(
        200,
        json={
            "status": "succeeded",
            "capability": f"{capability}@{version}",
            "provider": provider,
            "artifacts": [],
            "document": document,
            "provenance": {
                "capability": capability,
                "capability_version": version,
                "provider": provider,
                "provider_version": "1.1.0" if version == 2 else "1.0.0",
                "input_fingerprints": [
                    "sha256:" + hashlib.sha256(raw_input.encode("utf-8")).hexdigest()
                ],
                "parameters_hash": "sha256:" + hashlib.sha256(params_bytes).hexdigest(),
                "model_versions": model_versions,
            },
        },
    )


class MathV2FakeToolbox(FakeToolbox):
    """Subclasses :class:`FakeToolbox` with versioned ``math.convert`` / ``math.verbalize``."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        #: Recorded wire calls for assertions: ``(capability, version, raw_expression, params)``.
        self.math_wire_calls: list[tuple[str, int, str, dict[str, Any]]] = []
        #: Effective expressions handed to the simulated math-speech engine.
        self.math_engine_inputs: list[tuple[str, int, str]] = []
        #: Last response provenance per capability, for cache/provenance assertions.
        self.math_provenances: list[dict[str, Any]] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        match = _EXECUTE.match(request.url.path)
        if match and request.method == "POST":
            capability = match["capability"]
            if capability in {"math.convert", "math.verbalize"}:
                self.calls.append(capability)
                if capability in self._failing_capabilities:
                    self.refused.append(capability)
                    return _error(
                        503,
                        "provider_unavailable",
                        f"{capability} fails on purpose (the case's failures)",
                    )
                form, files = _form(request)
                return self._handle_math(capability, form, files)
        return super()._handle(request)

    def _handle_math(
        self, capability: str, form: dict[str, str], files: dict[str, bytes]
    ) -> httpx.Response:
        raw_version = form.get("version") or "1"
        try:
            version = int(raw_version)
        except ValueError:
            return _error(400, "invalid_input", f"invalid capability version: {raw_version!r}")
        if version not in (1, 2):
            return _error(
                500,
                "provider_execution_error",
                f"{capability}@{version} is not implemented by the math-speech provider",
            )

        provider = form.get("provider", "math-speech")
        parameters = json.loads(form.get("parameters") or "{}")
        expression = _latex(form, files)
        self.math_wire_calls.append((capability, version, expression, parameters))

        if capability == "math.convert":
            direction = str(parameters.get("direction") or "latex-to-mathml")
            if direction == "mathml-to-latex":
                self.math_engine_inputs.append((capability, version, expression))
                document = {
                    "latex": expression,
                    "mathml": expression,
                    "direction": direction,
                }
                response = _envelope(
                    capability,
                    version,
                    provider,
                    document,
                    raw_input=expression,
                    parameters={"direction": direction},
                    model_versions={"mathml_to_latex": MATHML_TO_LATEX_VERSION},
                )
                self.math_provenances.append(response.json()["provenance"])
                return response

            if version == 2:
                bare = bare_latex(expression)
                if not bare:
                    return _error(
                        400,
                        "invalid_input",
                        "expression is empty once its outer delimiters are stripped",
                    )
                prepared = normalize_named_operators(bare)
            else:
                prepared = expression

            self.converted.append(prepared)
            self.math_engine_inputs.append((capability, version, prepared))
            document = {
                "latex": prepared,
                "mathml": (
                    '<math xmlns="http://www.w3.org/1998/Math/MathML">'
                    f"<mtext>{_escape(prepared)}</mtext></math>"
                ),
                "direction": direction,
            }
            model_versions = {"mathjax": "4.0.0", "mathcat": "0.6.0"}
            if version == 2:
                model_versions["docstruct"] = DOCSTRUCT_VERSION
            response = _envelope(
                capability,
                version,
                provider,
                document,
                raw_input=expression,
                parameters={"direction": direction},
                model_versions=model_versions,
            )
            self.math_provenances.append(response.json()["provenance"])
            return response

        # math.verbalize
        language = str(parameters.get("language") or "pt-BR")
        if version == 2:
            bare = bare_latex(expression)
            if not bare:
                return _error(
                    400,
                    "invalid_input",
                    "expression is empty once its outer delimiters are stripped",
                )
            canonical = normalize_named_operators(bare)
            speech_latex = speak_named_operators(canonical) if language == "pt-BR" else canonical
        else:
            canonical = expression
            speech_latex = expression

        self.math_engine_inputs.append((capability, version, speech_latex))
        document = {
            "latex": canonical,
            "verbalized": f"spoken {speech_latex}",
            "language": language,
        }
        model_versions = {"mathjax": "4.0.0", "mathcat": "0.6.0"}
        if version == 2:
            model_versions["docstruct"] = DOCSTRUCT_VERSION
        response = _envelope(
            capability,
            version,
            provider,
            document,
            raw_input=expression,
            parameters={"language": language},
            model_versions=model_versions,
        )
        self.math_provenances.append(response.json()["provenance"])
        return response


@contextlib.contextmanager
def use_math_v2_fake() -> Iterator[None]:
    """Swap :class:`FakeToolbox` for :class:`MathV2FakeToolbox` during ``runner.run_case``."""
    with patch.object(fake_toolbox, "FakeToolbox", MathV2FakeToolbox):
        yield
