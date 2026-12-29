"""Validated output contracts shared by the Vision and Data agents."""

from __future__ import annotations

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


class TableGrid(AgentOutput):
    """A table without merged cells, one string per cell.

    ``DataOutput`` repeats five fields for every cell, and the vision model
    writes every one of them: 11 rows of 3 cells took 1,548 tokens, of which
    about 100 were the table (#370). This is the short form the model is asked
    for first. It can only say what a plain grid says, so ``as_data_output``
    refuses any answer that is not one, and the caller asks for the long form.
    """

    columns: int = Field(ge=1, description="Number of columns of the table.")
    merged_cells: bool = Field(
        description="Whether any cell spans more than one row or more than one column."
    )
    header_rows: int = Field(
        ge=0, description="Number of top rows that only name the columns; 0 when there is none."
    )
    first_column_header: bool = Field(
        description="Whether the first column names the rows, instead of being data like the others."
    )
    rows: list[list[str]] = Field(
        min_length=1,
        description=(
            "Every row, top to bottom, header rows included. Each row has exactly "
            "`columns` strings, one per cell, left to right; an empty cell is an empty string."
        ),
    )
    caption: str | None = Field(default=None, description="Visible table caption, if present.")
    notes: list[str] = Field(
        default_factory=list,
        description="Visible notes or footnotes associated with the table, in reading order.",
    )
    language: str = Field(
        min_length=2,
        max_length=35,
        description="BCP 47 language tag of the table's text, or 'und' when unknown.",
    )
    confidence: float = Field(
        ge=0.0, le=1.0, description="Confidence in the extraction, from 0 to 1."
    )
    warnings: list[str] = Field(
        default_factory=list, description="Uncertainties such as illegible cells."
    )

    def not_a_grid(self) -> str | None:
        """Why the long form is needed, or ``None`` when this answer is a whole grid."""
        if self.merged_cells:
            return "the table has merged cells"
        widths = sorted({len(row) for row in self.rows})
        if widths != [self.columns]:
            return f"rows of {widths} cells in a table of {self.columns} columns"
        if self.header_rows >= len(self.rows):
            return f"{self.header_rows} header rows in {len(self.rows)} rows"
        return None

    def as_data_output(self) -> "DataOutput":
        """The same table in the form the pipeline reads."""

        def cell(row: int, column: int, text: str) -> DataCell:
            if row < self.header_rows:
                return DataCell(text=text, header=True, scope="col")
            if column == 0 and self.first_column_header and self.columns > 1:
                return DataCell(text=text, header=True, scope="row")
            return DataCell(text=text)

        return DataOutput(
            kind="table",
            rows=[
                DataRow(cells=[cell(r, c, text) for c, text in enumerate(row)])
                for r, row in enumerate(self.rows)
            ],
            caption=self.caption,
            notes=self.notes,
            language=self.language,
            confidence=self.confidence,
            warnings=self.warnings,
        )


StructuredOutput = VisionOutput | DataOutput
OutputModel = TypeVar("OutputModel", bound=AgentOutput)


def validate_structured_run(response: Any, schema: type[OutputModel]) -> OutputModel:
    """Reject unsuccessful agent runs before interpreting their content."""
    content = run_content(response)
    status = getattr(response, "status", None)
    if status is not None and status != RunStatus.completed:
        raise RunIncompleteError(status, content)
    return validate_structured_content(content, schema)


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
