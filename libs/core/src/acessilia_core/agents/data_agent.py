"""DataAgent: validated extraction of tables and mathematical formulas.

Each call has a hard deadline and no implicit OpenAI SDK retries. A transient
transport error follows the existing degradation path; the table stage's
reread and retry-pass budgets remain separate from this per-call bound.

Abandoning the await does not stop the thread: it retains its connection and
per-call Agent/model client until the provider finishes or the process stops.
The application supplies a shared runner with bounded admission; abandoned
calls retain its capacity, independently of transient event loops (#276).
"""

from __future__ import annotations

import asyncio
from typing import Any

from agno.agent import Agent
from agno.media import Image
from pydantic import ValidationError

from acessilia_core.agents.ai_client import get_agno_model
from acessilia_core.agents.failures import (
    AgentOutputMismatch,
    format_traceback,
    short_validation_error,
    should_degrade,
)
from acessilia_core.agents.model_call_policy import (
    ADMISSION_RETRIES,
    ADMISSION_RETRY_SECONDS,
    model_call_deadline,
)
from acessilia_core.agents.model_calls import (
    AdmissionRetryTracker,
    ModelCallClosed,
    ModelCallRejected,
    ModelCallRunner,
    current_model_calls,
)
from acessilia_core.agents.output_schemas import (
    DATA_SCHEMA_INSTRUCTION,
    AgentOutput,
    DataOutput,
    TableGrid,
    validate_structured_run,
)
from acessilia_core.agents.prompt_tools import load_region_prompt
from acessilia_core.config import ModelConfig, ToolboxConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_DATA_AGENT_GRID_REFUSED,
    LOG_DATA_AGENT_PROCESSING_REGION,
    LOG_DATA_AGENT_PROMPT_NOT_FOUND,
    LOG_DATA_AGENT_REGION_ERROR,
)
from acessilia_core.logger import logger

# Region classification to region prompt key mapping.
DATA_PROMPT_KEY_MAP = {
    "table": "regiao_tabela",
    "formula": "regiao_formula",
}

#: The prompt of the short form of a table (``TableGrid``), complete by itself.
_GRID_PROMPT_KEY = "regiao_tabela_grade"


class DataAgent:
    """Processes table and formula regions with a vision model."""

    def __init__(
        self, *, models: ModelConfig, toolbox: ToolboxConfig,
        model_calls: ModelCallRunner | None = None,
    ) -> None:
        """The run's model configuration (``ModelConfig``: client, budgets, timeout)
        and its Toolbox (the gateway with ``ai_client == "toolbox"``)."""
        self.models = models
        self.toolbox = toolbox
        self.model_calls = model_calls if model_calls is not None else current_model_calls()

    def _build_agent(
        self, classification: str, timeout_seconds: int, schema: type[AgentOutput] = DataOutput
    ) -> Agent:
        """The provider agent for one region kind and call deadline."""
        return Agent(
            name="DataAgent",
            model=get_agno_model(
                self.models,
                self.toolbox,
                max_tokens=(
                    self.models.data_agent_max_tokens
                    if classification == "table"
                    else None
                ),
                timeout_seconds=timeout_seconds,
                max_retries=0,
            ),
            output_schema=schema,
            telemetry=False,
        )

    async def _ask(
        self,
        image_bytes: bytes,
        classification: str,
        page_num: int,
        prompt: str,
        schema: type[AgentOutput],
    ) -> Any:
        """One model call with its deadline, asked again only after a local admission rejection."""
        timeout_seconds = self.models.data_agent_timeout_seconds
        agent = self._build_agent(classification, timeout_seconds, schema)

        def _run_data():
            return agent.run(input=prompt, images=[Image(content=image_bytes)])

        admission = AdmissionRetryTracker(self.model_calls, kind="data")
        for attempt in range(ADMISSION_RETRIES + 1):
            try:
                return await admission.run(
                    _run_data, timeout=model_call_deadline(timeout_seconds),
                    label=f"DataAgent/{classification}/page-{page_num}",
                )
            except ModelCallClosed:
                raise  # shutdown is lifecycle, not a retryable admission rejection
            except ModelCallRejected:
                # Local admission pressure is not the provider failing: it
                # gets one retry, like a timeout, and must not be logged as
                # a region error (#590).
                if attempt >= ADMISSION_RETRIES:
                    raise
                await asyncio.sleep(ADMISSION_RETRY_SECONDS)
        raise AssertionError("unreachable: the last rejection is raised")

    async def _read_grid(
        self, image_bytes: bytes, page_num: int, min_columns: int
    ) -> DataOutput | None:
        """The table read in the short form, or ``None`` when the long one is needed.

        The answer must be a whole grid with at least ``min_columns`` columns. In
        006.pdf, slide 3, whose picture has a gap between the second column and the
        third, the short form left the third out and looked complete.
        """
        prompt = load_region_prompt(_GRID_PROMPT_KEY)
        if not prompt:
            return None
        response = await self._ask(image_bytes, "table", page_num, prompt, TableGrid)
        try:
            grid = validate_structured_run(response, TableGrid)
        except ValidationError as error:
            why: str | None = short_validation_error(error)
        else:
            why = grid.not_a_grid()
            if why is None and grid.columns < min_columns:
                why = f"{grid.columns} columns, the table has {min_columns}"
            if why is None:
                return grid.as_data_output()
        logger.info(t(LOG_DATA_AGENT_GRID_REFUSED).format(page_num=page_num, reason=why))
        return None

    async def process_region(
        self,
        image_bytes: bytes,
        classification: str,
        page_num: int = 0,
        fallback_text: str = "",
        min_columns: int | None = None,
    ) -> DataOutput | None:
        """Extract a table or formula into a validated Pydantic model.

        ``fallback_text`` remains in the public signature for compatibility;
        the orchestrator applies that trusted extractor text only when this
        method returns ``None``.

        ``min_columns`` is how many columns the table is known to have. With it, a
        table is asked for in the short form first (``TableGrid``), which costs about
        a fifth of the tokens; the long form follows only when that answer is not a
        whole grid of at least that width.

        Returns:
            The validated extraction, or ``None`` when the provider call or
            the answer validation fails. A defect in this agent's own code,
            or a fatal local failure, propagates instead of becoming ``None``.
        """
        prompt_key = DATA_PROMPT_KEY_MAP.get(classification, "")
        prompt = load_region_prompt(prompt_key)

        if not prompt:
            logger.warning(
                t(LOG_DATA_AGENT_PROMPT_NOT_FOUND).format(
                    page_num=page_num,
                    type=classification,
                )
            )
            return None

        prompt = f"{prompt}\n\n{DATA_SCHEMA_INSTRUCTION}"

        try:
            logger.debug(
                t(LOG_DATA_AGENT_PROCESSING_REGION).format(
                    page_num=page_num,
                    size=len(image_bytes),
                    type=classification,
                )
            )

            if classification == "table" and min_columns is not None:
                grid = await self._read_grid(image_bytes, page_num, min_columns)
                if grid is not None:
                    return grid

            response = await self._ask(image_bytes, classification, page_num, prompt, DataOutput)
            result = validate_structured_run(response, DataOutput)
            if result.kind != classification:
                raise AgentOutputMismatch(
                    f"DataAgent returned kind={result.kind!r} for classification={classification!r}"
                )
            return result

        except ModelCallRejected:
            raise
        except Exception as error:
            if not should_degrade(error):
                raise
            logger.critical(
                t(LOG_DATA_AGENT_REGION_ERROR).format(
                    page_num=page_num,
                    type=classification,
                    error=error,
                    tb=format_traceback(error),
                )
            )
            return None
