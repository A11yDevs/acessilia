"""Validated output contracts shared by the Vision and Data agents."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Annotated, Any, Literal, TypeVar

from agno.run.base import RunStatus
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from acessilia_core.agents.run_helpers import RunIncompleteError, run_content

VISION_SCHEMA_INSTRUCTION = (
    "Retorne somente o objeto estruturado solicitado: use kind='description' e "
    "description para conteúdo visual/textual, ou kind='formula' e formula_latex "
    "quando a região for predominantemente uma fórmula matemática (um desenho de "
    "molécula é kind='description'). Não preencha formula_latex "
    "quando kind='description'. Em uma imagem, informe institutional_logo=true "
    "somente quando ela for um logotipo, brasão, emblema ou selo institucional, e "
    "false para fotografia, retrato, ícone, mapa, código QR, gráfico, diagrama ou "
    "outra imagem. Sempre informe language, confidence, mentioned_elements e "
    "warnings."
)

PAGE_INSPECTION_INSTRUCTION = (
    "O extrator estrutural não encontrou nenhum elemento nesta página. Decida se ela "
    "tem conteúdo. Use kind='blank' quando a página estiver em branco: só fundo, "
    "ruído de digitalização, sombra de dobra ou apenas o número da página. Caso "
    "contrário, use kind='content' e, em description, transcreva o texto visível e "
    "descreva os elementos visuais de forma acessível e completa. Sempre informe "
    "language, confidence e warnings."
)

DATA_SCHEMA_INSTRUCTION = (
    "Retorne somente o objeto estruturado solicitado: use kind='table' com rows/cells "
    "para tabelas, incluindo caption e notes quando visíveis, ou kind='formula' com "
    "latex para fórmulas. Sempre informe language, confidence e warnings."
)


#: Bounds of the lists that follow a description. They reach the model in the
#: schema, and a server that decodes by it (llama.cpp) cannot write past them:
#: 006.pdf, page 23 (a periodic table), had its whole description and then
#: listed element names, or commented on one, until ``max_tokens`` (#370).
MAX_MENTIONED_ELEMENTS = 40
MAX_MENTIONED_ELEMENT_CHARS = 80
MAX_VISION_WARNINGS = 10
MAX_VISION_WARNING_CHARS = 300
_VISION_LIST_BOUNDS = {
    "mentioned_elements": (MAX_MENTIONED_ELEMENTS, MAX_MENTIONED_ELEMENT_CHARS),
    "warnings": (MAX_VISION_WARNINGS, MAX_VISION_WARNING_CHARS),
}


def _blank_to_none(value: Any) -> Any:
    """Treat a provider's blank optional string as an absent value."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


class AgentOutput(BaseModel):
    """Base contract that rejects fields outside the declared agent schema."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class VisionOutput(AgentOutput):
    """Structured visual description, optionally representing a formula."""

    classification_uncertain: bool = Field(
        default=False,
        description="For formula-candidate inspection only: true when the region cannot be reliably classified as mathematics or described as non-mathematical content.",
    )

    kind: Literal["description", "formula"] = Field(
        description="Whether the region is a visual description or a mathematical formula; a drawn molecule is a description."
    )
    description: str = Field(
        default="",
        description="Objective accessible description or transcription of the visible content.",
    )
    language: str = Field(
        min_length=2,
        max_length=35,
        description=(
            "Model-reported BCP 47 language tag for the description, or 'und' when unknown; "
            "metadata only, not an independently verified quality signal."
        ),
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            "Model-reported confidence in the extracted visual information, from 0 to 1; "
            "metadata only, not an independently calibrated quality signal."
        ),
    )
    mentioned_elements: list[
        Annotated[str, StringConstraints(max_length=MAX_MENTIONED_ELEMENT_CHARS)]
    ] = Field(
        default_factory=list,
        max_length=MAX_MENTIONED_ELEMENTS,
        description="Concrete visual elements explicitly mentioned in the description.",
    )
    institutional_logo: bool | None = Field(
        default=None,
        description=(
            "For a picture: true only when the region is an institutional logo, coat "
            "of arms, emblem or seal; false for a photograph, portrait, icon, map, QR "
            "code, chart, diagram or other image; null when the region is not a "
            "picture or this cannot be told."
        ),
    )
    formula_latex: str | None = Field(
        default=None,
        description="LaTeX when the region contains predominantly a mathematical formula, never for a drawn molecule or a written chemical formula.",
    )
    warnings: list[
        Annotated[str, StringConstraints(max_length=MAX_VISION_WARNING_CHARS)]
    ] = Field(
        default_factory=list,
        max_length=MAX_VISION_WARNINGS,
        description="Uncertainties such as illegible or partially occluded content.",
    )

    @field_validator("mentioned_elements", "warnings", mode="before")
    @classmethod
    def bound_lists(cls, value: Any, info: ValidationInfo) -> Any:
        """Cut a list to its bounds, for a provider that ignores the schema's.

        These lists are evidence about the description, never its content, so a
        longer one is shortened instead of costing the whole answer.
        """
        if not isinstance(value, list):
            return value
        items, chars = _VISION_LIST_BOUNDS[info.field_name or ""]
        return [item[:chars] if isinstance(item, str) else item for item in value[:items]]

    @field_validator("formula_latex", mode="before")
    @classmethod
    def normalize_empty_formula_latex(cls, value: Any) -> Any:
        """Treat a provider's empty optional string as an absent formula."""
        return _blank_to_none(value)

    @model_validator(mode="after")
    def validate_content(self) -> "VisionOutput":
        # Models sometimes label a region 'description' and fill formula_latex as
        # well (006.pdf, page 29: a description plus formula_latex='NaCl'). The
        # answer is usable, so it is reconciled instead of discarded: consumers
        # read only the field that matches kind. With a description, the region
        # stays a description and the LaTeX is dropped; with only the LaTeX, the
        # region becomes a formula, so the element is built as type='formula'.
        # Either way a warning keeps the model's original answer in the evidence,
        # which records the reconciled object. The reconciled object no longer
        # meets the condition, so revalidating it changes nothing.
        # The inverse, kind='formula' with a description and no formula_latex, is
        # still rejected: there the content kind asks for is missing, not extra.
        # Only for a picture is it a description (``picture_answer``).
        if self.kind == "description" and self.formula_latex is not None:
            if self.description:
                self.warnings.append(
                    f"formula_latex dropped because kind is 'description': {self.formula_latex}"
                )
                self.formula_latex = None
            else:
                self.warnings.append(
                    "kind changed from 'description' to 'formula': "
                    "only formula_latex was provided"
                )
                self.kind = "formula"
        if self.kind == "description" and not self.description:
            raise ValueError("description is required when kind is 'description'")
        if self.kind == "formula" and not self.formula_latex:
            raise ValueError("formula_latex is required when kind is 'formula'")
        if self.kind == "description" and self.formula_latex is not None:
            raise ValueError("formula_latex is only allowed when kind is 'formula'")
        return self


class PageInspectionOutput(AgentOutput):
    """Visual inspection of a whole page the structural extractor left empty."""

    kind: Literal["content", "blank"] = Field(
        description="Whether the page has content to describe or is blank."
    )
    description: str = Field(
        default="",
        description="Accessible transcription and description of the page; empty when blank.",
    )
    language: str = Field(
        min_length=2,
        max_length=35,
        description="Model-reported BCP 47 language tag of the description, or 'und'.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Model-reported confidence in the decision, from 0 to 1; metadata only.",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Uncertainties such as faint, partial or illegible content.",
    )

    @model_validator(mode="after")
    def validate_content(self) -> "PageInspectionOutput":
        if self.kind == "content" and not self.description:
            raise ValueError("description is required when kind is 'content'")
        return self


class DataCell(AgentOutput):
    """One table cell with the structural attributes used by the canonical AST."""

    text: str = Field(description="Cell contents; use an empty string for a visible empty cell.")
    header: bool = Field(default=False, description="Whether this cell names other cells. A value is data, not a header.")
    scope: Literal["none", "row", "col", "rowgroup", "colgroup"] = Field(
        default="none",
        description=(
            "What a header cell names: its column (col), several columns (colgroup), "
            "its row (row) or several rows (rowgroup). none for a data cell."
        ),
    )
    rowspan: int = Field(default=1, ge=1, description="Number of rows occupied by the cell.")
    colspan: int = Field(default=1, ge=1, description="Number of columns occupied by the cell.")


class DataRow(AgentOutput):
    """One ordered row in a table."""

    cells: list[DataCell] = Field(min_length=1)


class DataOutput(AgentOutput):
    """Structured extraction of either a table or a mathematical formula."""

    kind: Literal["table", "formula"]
    rows: list[DataRow] = Field(
        default_factory=list,
        description="Ordered table rows; required for table output and empty for formulas.",
    )
    latex: str | None = Field(
        default=None,
        description="Extracted LaTeX; required for formula output and absent for tables.",
    )
    caption: str | None = Field(default=None, description="Visible table caption, if present.")
    notes: list[str] = Field(
        default_factory=list,
        description="Visible notes or footnotes associated with the table, in reading order.",
    )
    language: str = Field(
        min_length=2,
        max_length=35,
        description=(
            "Model-reported BCP 47 language tag for textual content, or 'und' when unknown; "
            "metadata only, not an independently verified quality signal."
        ),
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            "Model-reported confidence in the extraction, from 0 to 1; metadata only, "
            "not an independently calibrated quality signal."
        ),
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Uncertainties such as illegible cells or ambiguous mathematical symbols.",
    )

    @field_validator("latex", "caption", mode="before")
    @classmethod
    def normalize_empty_optional_strings(cls, value: Any) -> Any:
        """Treat blank optional fields as absent, as some providers emit empty strings."""
        return _blank_to_none(value)

    @model_validator(mode="after")
    def validate_content(self) -> "DataOutput":
        if self.kind == "table":
            if not self.rows:
                raise ValueError("rows are required when kind is 'table'")
            if self.latex is not None:
                raise ValueError("latex is only allowed when kind is 'formula'")
        else:
            if not self.latex:
                raise ValueError("latex is required when kind is 'formula'")
            if self.rows:
                raise ValueError("rows are only allowed when kind is 'table'")
            if self.caption is not None:
                raise ValueError("caption is only allowed when kind is 'table'")
            if self.notes:
                raise ValueError("notes are only allowed when kind is 'table'")
        return self

    def table_rows(self) -> list[list[str]]:
        """Return the simple row representation retained for compatibility."""
        return [[cell.text for cell in row.cells] for row in self.rows]


StructuredOutput = VisionOutput | DataOutput
OutputModel = TypeVar("OutputModel", bound=AgentOutput)


#: Shortest text that describes a whole slide, or a picture the model answered
#: with drawing code: less is its title, without what it shows. In 006.pdf, slide 7 (a bar chart), one answer had only
#: "Metals : Density", none of the 20 values.
MIN_SLIDE_DESCRIPTION_CHARS = 40

_LATEX_TEXT = re.compile(r"\\(?:text|textbf|textit|textrm|mathrm|mbox)\s*\{([^{}]*)\}")
_MATH_SIGN = re.compile(r"[=^_+<>\\\u2190-\u22ff]")
_LATEX_DRAWING = re.compile(r"\\begin\s*\{(?:tikzpicture|axis|picture|figure|tabular)")
_WORD = re.compile(r"[^\W\d_]{3,}")


def _prose_of(latex: str) -> str | None:
    """The text of a ``formula_latex`` that has words and no mathematics, or ``None``."""
    text = _LATEX_TEXT.sub(r"\1", latex).replace("\\\\", "\n")
    text = re.sub(r"\\([%$&#])", r"\1", text).strip()
    if _MATH_SIGN.search(text) or len(_WORD.findall(text)) < 2:
        return None
    return text


def _formula_fields(content: Any) -> dict[str, Any] | None:
    """The fields of a run's content that calls the region a formula, or ``None``.

    A text or a list that is absent or ``null`` is empty in them.
    """
    if isinstance(content, VisionOutput):
        content = content.model_dump()
    elif isinstance(content, str):
        try:
            content = json.loads(_strip_json_fence(content))
        except ValueError:
            return None  # the schema says what is wrong with it
    if not isinstance(content, dict) or content.get("kind") != "formula":
        return None
    fields = {name: value for name, value in content.items() if value is not None}
    fields = {"formula_latex": "", "description": "", "warnings": [], **fields}
    typed = isinstance(fields["warnings"], list) and all(
        isinstance(fields[name], str) for name in ("formula_latex", "description")
    )
    return fields if typed else None


def picture_answer(content: Any, *, whole_slide: bool) -> Any:
    """The answer about a picture, with a drawing called a formula made a description.

    A model may call a chart a formula, with ``formula_latex`` blank, copied from
    the description or written as TikZ code (006.pdf, slide 7). The first was
    refused, and the job failed; the others turned the chart into a formula. The
    answer about a picture is a description when its LaTeX has no mathematics, and
    so is every answer about a ``whole_slide``: a slide is more than the formula on
    it, and for the same chart the model once answered only an invented formula,
    delivered without the values or a warning. An answer without the text such a picture needs is left
    without LaTeX, for the schema to refuse and the caller to ask again. A formula
    candidate does not come here: there, an answer without LaTeX says nothing about
    the region.

    Args:
        content (Any): The run's content: a model, a mapping or a JSON string.
        whole_slide (bool): Whether the picture is a whole slide.

    Returns:
        ``content`` unchanged, or the fields of the description it holds.
    """
    fields = _formula_fields(content)
    if fields is None:
        return content
    latex, description = fields["formula_latex"].strip(), fields["description"].strip()
    drawn = _LATEX_DRAWING.search(latex) is not None
    prose = None if drawn else _prose_of(latex)
    text = max(description, prose or "", key=len)
    enough = len(text) >= MIN_SLIDE_DESCRIPTION_CHARS
    mathematics = bool(latex) and prose is None and not drawn
    if mathematics and not whole_slide:
        return content
    if not text or (whole_slide or drawn) and not enough:
        return {**fields, "formula_latex": None}
    change = f"formula_latex dropped: {latex}" if mathematics else "formula_latex had no mathematics"
    return {
        **fields,
        "kind": "description",
        "description": text,
        "formula_latex": None,
        "warnings": [
            f"kind changed from 'formula' to 'description'; {change}",
            *fields["warnings"],
        ],
    }


def validate_structured_run(
    response: Any,
    schema: type[OutputModel],
    *,
    reconcile: Callable[[Any], Any] | None = None,
) -> OutputModel:
    """Reject unsuccessful agent runs before interpreting their content.

    ``reconcile`` settles the content of a completed run before the schema does
    (``picture_answer``).
    """
    content = run_content(response)
    status = getattr(response, "status", None)
    if status is not None and status != RunStatus.completed:
        raise RunIncompleteError(status, content)
    return validate_structured_content(reconcile(content) if reconcile else content, schema)


def validate_structured_content(content: Any, schema: type[OutputModel]) -> OutputModel:
    """Validate Agno content returned as a model, mapping, or JSON string.

    Some providers wrap otherwise valid structured JSON in a Markdown fence.
    Accept an optional whole-content ``json`` (or unlabelled) fence without
    weakening validation of the enclosed payload.
    """
    if isinstance(content, schema):
        return content
    if isinstance(content, str):
        return schema.model_validate_json(_strip_json_fence(content))
    return schema.model_validate(content)


def _strip_json_fence(content: str) -> str:
    """Remove a Markdown fence only when it encloses the entire JSON payload."""
    stripped = content.strip()
    lines = stripped.splitlines()
    if len(lines) < 3 or lines[-1].strip() != "```":
        return content

    opening = lines[0].strip().casefold()
    if opening not in {"```", "```json"}:
        return content
    return "\n".join(lines[1:-1]).strip()
