"""What the DOCX and PDF/UA exports of a canonical document share.

``document.export.docx@2`` and ``document.export.pdf_ua@2`` follow
``canonical-export@2``: the request and the answer of
:mod:`acessilia_sdk.toolbox.clients.canonical_export`, plus a report on the
formulas the renderer refused. Which runtime versions are acceptable is the
caller's decision, from the envelope's ``provenance``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

from acessilia_sdk.toolbox.clients.canonical_export import (
    CanonicalDocumentClient,
    ExpectedExport,
)
from acessilia_sdk.toolbox.errors import ToolboxContractViolation, ToolboxInvalidInput

CONTRACT = "canonical-export@2"
CAPABILITY_VERSION = 2
#: The largest request version 2 accepts.
MAX_REQUEST_BYTES = 16 * 1024 * 1024
#: The most renders a caller may authorize after the first one.
MAX_RECOVERY_ATTEMPTS = 8
STOP_REASONS = frozenset({"complete", "attempts", "time"})
REJECTIONS = frozenset({"undefined_command", "render_failed"})


class CanonicalRenderClient(CanonicalDocumentClient):
    """Renders a canonical document into one file format on the Toolbox."""

    capability: ClassVar[str]
    format_name: ClassVar[str]
    media_type: ClassVar[str]
    #: Leading bytes every valid file starts with.
    magic: ClassVar[bytes]

    async def _render(
        self,
        document: Mapping[str, Any],
        output_path: Path,
        *,
        revision: str,
        lang: str,
        max_attempts: int,
        object_markers: Mapping[str, str] | None,
        use_remote_cache: bool | None,
    ) -> dict[str, Any]:
        if not 0 <= max_attempts <= MAX_RECOVERY_ATTEMPTS:
            raise ToolboxInvalidInput(
                f"{self.capability}@{CAPABILITY_VERSION} accepts 0 to "
                f"{MAX_RECOVERY_ATTEMPTS} recovery attempts, not {max_attempts}"
            )
        recovery: dict[str, Any] = {"policy": "none"}
        if max_attempts:
            recovery = {"policy": "degrade_math", "max_attempts": max_attempts}
        options: dict[str, Any] = {"lang": lang}
        if object_markers is not None:
            options["object_markers"] = dict(object_markers)
        return await self._export_document(
            document,
            output_path,
            expected=ExpectedExport(
                self.capability,
                CAPABILITY_VERSION,
                CONTRACT,
                self.format_name,
                self.media_type,
                self.magic,
            ),
            revision=revision,
            options=options,
            recovery=recovery,
            max_request_bytes=MAX_REQUEST_BYTES,
            use_remote_cache=use_remote_cache,
            check_result=lambda result: self._check_recovery(result, max_attempts),
        )

    def _check_recovery(self, result: dict[str, Any], max_attempts: int) -> None:
        """Refuse a report that contradicts itself or what was authorized."""
        report = result.get("recovery")
        report = report if isinstance(report, dict) else {}
        attempts, total = report.get("attempts"), report.get("total_formulas")
        degraded = report.get("degraded_formulas")
        valid = (
            type(attempts) is int
            and 0 <= attempts <= max_attempts
            and type(total) is int
            and total >= 0
            and isinstance(degraded, list)
            and all(type(index) is int and 0 <= index < total for index in degraded)
            and degraded == sorted(set(degraded))
            # A file with formulas as text comes only from another attempt.
            and bool(degraded) <= bool(attempts)
            and report.get("stopped_by") in STOP_REASONS
            and (report.get("rejection") in REJECTIONS if attempts else report.get("rejection") is None)
        )
        if not valid:
            raise ToolboxContractViolation(
                f"{self.capability} returned an invalid recovery report"
            )


__all__ = [
    "CAPABILITY_VERSION",
    "CONTRACT",
    "MAX_RECOVERY_ATTEMPTS",
    "MAX_REQUEST_BYTES",
    "CanonicalRenderClient",
]
