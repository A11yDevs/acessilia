"""Prompt-loading utilities that assemble the system and region prompts for the vision model."""
from collections.abc import Sequence
from pathlib import Path

from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import LOG_PROMPT_FILE_NOT_FOUND
from acessilia_core.logger import logger
from docstruct.visual_text import bound_surrounding_items

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

MODE_MAP = {
    "detalhado": "detalhado.md",
    "medio": "medio.md",
    "normal": "medio.md",
    "baixo": "baixo.md",
    "ocr": "ocr.md",
}

#: Chemistry rules appended to the prompts whose answer may be a description
#: (a picture, a whole page): a drawn molecule is described, not transcribed
#: as a formula. Kept apart so both kinds of prompt share one wording.
CHEMISTRY_PROMPT = "quimica.md"
SURROUNDING_TEXT_PROMPT = "contexto_pagina.md"

REGION_PROMPT_MAP = {
    "formula_candidate": "formula_candidate.md",
    "regiao_imagem": "regiao_imagem.md",
    "regiao_texto_escaneado": "regiao_texto_escaneado.md",
    "regiao_tabela": "regiao_tabela.md",
    "regiao_tabela_grade": "regiao_tabela_grade.md",
    "regiao_formula": "regiao_formula.md",
}

def load_system_prompt(mode: str = "medio") -> str:
    """Load the system prompt for a description mode, falling back to the medio prompt when missing.

    Args:
        mode (str, "medio"): Description mode key from MODE_MAP; unknown modes fall back to "medio.md".

    Returns:
        str: The prompt file text, the medio fallback text when the mode file is absent, or a short built-in default when even the medio file is absent.
    """
    filename = MODE_MAP.get(mode, "medio.md")
    prompt_path = PROMPTS_DIR / filename
    if prompt_path.exists():
        return prompt_path.read_text(encoding="utf-8")
    logger.warning(
        t(LOG_PROMPT_FILE_NOT_FOUND).format(path=str(prompt_path))
    )
    fallback = PROMPTS_DIR / "medio.md"
    if fallback.exists():
        return fallback.read_text(encoding="utf-8")
    return "Você é um sistema de acessibilidade digital..."

def load_region_prompt(region_type: str) -> str:
    filename = REGION_PROMPT_MAP.get(region_type)
    if not filename:
        return ""
    prompt_path = PROMPTS_DIR / filename
    if prompt_path.exists():
        return prompt_path.read_text(encoding="utf-8")
    return ""

def load_chemistry_prompt() -> str:
    """The shared chemistry rules, or an empty string when the file is absent."""
    prompt_path = PROMPTS_DIR / CHEMISTRY_PROMPT
    if prompt_path.exists():
        return prompt_path.read_text(encoding="utf-8")
    logger.warning(t(LOG_PROMPT_FILE_NOT_FOUND).format(path=str(prompt_path)))
    return ""


def build_surrounding_text_prompt(surrounding_text: Sequence[str]) -> str:
    """Build the bounded page-context instruction listing text near an image (#263, #653)."""
    items = bound_surrounding_items(
        [text.strip() for text in surrounding_text if text and text.strip()]
    )
    if not items:
        return ""
    prompt_path = PROMPTS_DIR / SURROUNDING_TEXT_PROMPT
    header = (
        prompt_path.read_text(encoding="utf-8").strip()
        if prompt_path.exists()
        else ""
    )
    bullets = "\n".join(f"- {item}" for item in items)
    return f"{header}\n{bullets}" if header else bullets


def build_page_prompt(system_prompt: str, total_pages: int, page_num: int, is_pdf: bool) -> str:
    advanced_instructions = (
        "\n\nREGRAS DE FORMATAÇÃO E SEMÂNTICA:\n"
        "1. Se houver imagens, gráficos ou diagramas, forneça a audiodescrição entre colchetes.\n"
        "2. Preserve a ênfase do texto original usando Markdown apenas quando necessário.\n"
        "3. Para MATEMÁTICA: linearize fórmulas simples e use LaTeX para expressões complexas.\n"
        "4. Se um parágrafo termina com hífen ou parece continuar na próxima página, apenas transcreva-o."
    )
    prompt = system_prompt + advanced_instructions
    if is_pdf:
        prompt += f"\n\nEste e o documento de {total_pages} paginas. Voce esta processando a pagina {page_num} de {total_pages}."
    return prompt
