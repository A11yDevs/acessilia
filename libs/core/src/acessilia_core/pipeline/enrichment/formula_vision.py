"""The vision model's reading of one formula crop, behind the shared breaker."""

from __future__ import annotations

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.salvage import RegionOwner
from acessilia_core.agents.vision_agent import VisionAgent


async def _formula_by_vision(
    vision: VisionAgent,
    breaker: ProviderBreaker,
    image_bytes: bytes,
    page_number: int,
    total_pages: int,
    mode: str,
    *,
    owner: RegionOwner | None = None,
) -> VisionOutput | None:
    """The vision model's reading of a formula crop, or ``None`` without one.

    The pictures and tables share the breaker, and they run around this
    stage: once the provider is declared down, the formula keeps its
    text-layer version (the behavior before the fallback) instead of paying
    two more 600 s deadlines. Only the vision fallback is gated;
    ``math.recognize`` is probed once per document through its own flag.
    """
    if breaker.open:
        return None
    output = await vision.describe_region(
        image_bytes=image_bytes,
        classification="formula",
        page_num=page_number,
        total_pages=total_pages,
        mode=mode,
        full_budget=True,
        owner=owner,
    )
    breaker.record(output is not None)
    return output


