"""The Core refuses a provider that recognizes content, whoever built its config (#1262).

The configs here are given to the Core directly, without the service's settings.
A refused run sends nothing: the source is not uploaded and no extraction is asked for.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from core_config_support import core_config, default_core_config

from acessilia_core.agents.informational_structural import InformationalStructuralAgent
from acessilia_core.config import CoreConfig
from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_core.pipeline.extraction import extract_structure
from acessilia_core.pipeline.fusion import extract_fused
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.toolbox.clients import ToolboxStructureClient

FIXTURE_PDF = Path(__file__).parent / "fixtures" / "tutorials" / "java-oo-3pgs.pdf"
REFUSED = ("nougat", "teleocr", "mineru-hyb")


class Sent(Exception):
    """A request reached the transport."""


@pytest.fixture
def sent(monkeypatch) -> list[str]:
    """The paths the run asked for; each request ends the run."""
    paths: list[str] = []

    async def record(_transport, request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        raise Sent(request.url.path)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", record)
    return paths


def _config(primary: str, *, mode: str = "single", secondary: str = "mineru") -> CoreConfig:
    providers = {**default_core_config().toolbox.providers, "toolbox_provider": primary}
    return core_config(
        toolbox={"providers": providers, "use_artifact_store": True},
        fusion={"mode": mode, "secondary_provider": secondary},
    )


def _extract(
    config: CoreConfig,
    *,
    presentation: bool = False,
    extractor: ToolboxManifestExtractor | None = None,
) -> None:
    asyncio.run(
        extract_structure(
            InformationalStructuralAgent(extractor),
            FIXTURE_PDF,
            presentation=presentation,
            config=config,
            operations=None,
        )
    )


@pytest.mark.parametrize("mode", ["single", "dual"])
@pytest.mark.parametrize("provider", REFUSED)
def test_a_refused_primary_sends_nothing(sent, provider, mode) -> None:
    with pytest.raises(ValueError, match=rf"toolbox_provider.*got '{provider}'"):
        _extract(_config(provider, mode=mode))

    assert sent == []


@pytest.mark.parametrize("provider", REFUSED)
def test_a_refused_secondary_sends_nothing_in_dual_mode(sent, provider) -> None:
    with pytest.raises(ValueError, match=rf"fusion\.secondary_provider.*got '{provider}'"):
        _extract(_config("docling", mode="dual", secondary=provider))

    assert sent == []


def test_the_provider_of_an_injected_client_is_the_one_checked(sent) -> None:
    client = make_toolbox_client(
        ToolboxStructureClient, default_core_config().toolbox, provider="nougat"
    )

    with pytest.raises(ValueError, match="got 'nougat'"):
        _extract(_config("docling"), extractor=ToolboxManifestExtractor(client=client))

    assert sent == []


@pytest.mark.parametrize(
    ("config", "presentation"),
    [
        (_config("docling"), False),
        (_config("mineru"), False),
        (_config(""), False),
        (_config("docling", mode="dual"), False),
        # The secondary is not called, so it is not checked.
        (_config("docling", secondary="nougat"), False),
        (_config("docling", mode="dual", secondary="nougat"), True),
    ],
    ids=["docling", "mineru", "default", "dual", "unused in single", "unused in a presentation"],
)
def test_an_accepted_run_reaches_the_toolbox(sent, config, presentation) -> None:
    with pytest.raises(Sent):
        _extract(config, presentation=presentation)

    assert sent


@pytest.mark.parametrize(
    ("primary", "secondary"), [("nougat", "mineru"), ("docling", "mineru-hyb")]
)
def test_the_planned_fusion_refuses_the_same_providers(sent, primary, secondary) -> None:
    config = _config(primary, mode="dual", secondary=secondary)

    with pytest.raises(ValueError, match="must be one of docling, mineru"):
        asyncio.run(
            extract_fused(
                FIXTURE_PDF,
                secondary_provider=config.fusion.secondary_provider,
                toolbox=config.toolbox,
            )
        )

    assert sent == []
