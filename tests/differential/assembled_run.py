"""The differential run over a Core that asks the Toolbox to assemble the document.

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched, like
the fakes beside it. ``runner._run`` still speaks to the trees the references
were recorded from, whose orchestrator returned the pages and whose Core built
the document; :func:`install` replaces it for this tree. The assembly is
answered by ``canonical_prepare_support``, which composes the same Docstruct
code the Core used to call, so the documents must still equal the references.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from tests.differential import runner


async def _run(source: Path, mode: str, checkpoints: Any = None) -> tuple[dict[str, Any], bool]:
    # Imported here: the settings read the environment when they are built.
    from acessilia_core.pipeline.assembly import DocumentOptions
    from acessilia_core.pipeline.delivery import deliver_run
    from acessilia_core.pipeline.orchestrator import PddlAccessibilityOrchestrator
    from acessilia_core.ports import RunPorts
    from acessilia_core.verbosity import verbosity_for_mode
    from backend.config.core_config import core_config_from_settings
    from backend.config.settings import Settings
    from backend.services.model_calls import get_model_calls

    settings = Settings()
    config = core_config_from_settings(settings)
    orchestrator = runner._orchestrator(PddlAccessibilityOrchestrator, settings)
    run = await orchestrator.execute(
        source, source.parent, None, mode=mode,
        config=config, model_calls=get_model_calls(), ports=runner._ports(RunPorts, checkpoints),
    )
    delivery = await asyncio.to_thread(
        deliver_run,
        run,
        DocumentOptions(
            title=source.stem,
            language="pt-BR",
            verbosity=verbosity_for_mode(mode),
            source_name=source.name,
        ),
        source_path=str(source),
        toolbox=config.toolbox,
    )
    return delivery.document, bool(run.payload.get("cacheable", True))


def install() -> None:
    runner._run = _run


def install_in_a_process() -> None:
    """For a child process, which has no ``conftest`` to answer the assembly."""
    import pytest
    from canonical_prepare_support import CanonicalPrepareRecorder

    install()
    CanonicalPrepareRecorder().install(pytest.MonkeyPatch())


__all__ = ["install", "install_in_a_process"]
