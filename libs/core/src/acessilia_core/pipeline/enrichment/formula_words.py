"""The words of a formula: those a reading lost, and how a reading writes them (#1274).

The agreement of a reading with the text layer counts single letters, digits
and symbols. A recognizer that reads "massa molar" as ``\\max\\max`` keeps most
of those letters, so the measure lets it through, and raising the threshold
refuses correct readings first. A word is what the reader hears, so
:func:`missing_words` looks for each one whole.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

#: Shorter runs of letters are variables (``at``, ``mv``) more often than words.
_MIN_LETTERS = 3
_WORD_RE = re.compile(rf"[a-z]{{{_MIN_LETTERS},}}")

_ENVIRONMENT_RE = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}(?:\s*\{[lcr|\s]*\})?")
#: Commands whose argument is not printed: a label, a reference, a color.
_UNPRINTED_RE = re.compile(r"\\(?:label|ref|eqref|color|textcolor|colorbox)\s*\{[^{}]*\}")
_COMMAND_RE = re.compile(r"\\([A-Za-z]+)")

#: Function names as pt-BR material prints them, and as LaTeX does. A reading
#: may use either for the same function. Only these two languages are covered.
_SAME_FUNCTION = (
    ("cossec", "csc"), ("cotgh", "coth"), ("cotg", "cot"), ("arctg", "arctan"),
    ("tgh", "tanh"), ("tg", "tan"), ("sen", "sin"),
)

#: Commands that print their own name, the pt-BR ones a model writes included.
_NAMED_FUNCTIONS = frozenset({
    "lim", "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
    "sinh", "cosh", "tanh", "coth", "log", "ln", "exp", "max", "min", "sup", "inf", "det",
    "arcsen", "senh", *(local for local, _ in _SAME_FUNCTION),
})
_DOTLESS = {"i": "i", "imath": "i", "j": "j", "jmath": "j"}


def _fold(text: str) -> str:
    """Lower case, without accents, ligatures or dotless letters."""
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("\u0131", "i"))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _without_layout(latex: str) -> str:
    return _UNPRINTED_RE.sub(" ", _ENVIRONMENT_RE.sub(" ", latex))


def _printed_letters(latex: str) -> str:
    """The letters and digits ``latex`` prints, in order and without spaces.

    A recognizer spaces the letters of a name (``\\mathrm{m a s s a}``) and
    writes accents as commands (``m\\acute{e}d i a``), so neither spaces nor
    commands may split a word.
    """
    latex = _COMMAND_RE.sub(
        lambda m: m.group(1) if m.group(1) in _NAMED_FUNCTIONS else _DOTLESS.get(m.group(1), ""),
        _without_layout(latex),
    )
    return "".join(char for char in _fold(latex) if char.isascii() and char.isalnum())


def _spellings(word: str) -> list[str]:
    """``word``, and the same with each function's name in the other language."""
    spellings = [word]
    for local, standard in _SAME_FUNCTION:
        for old, new in ((local, standard), (standard, local)):
            spellings += [spelling.replace(old, new) for spelling in spellings if old in spelling]
    return list(dict.fromkeys(spellings))


def _find(word: str, printed: str, *, any_order: bool) -> int:
    """Where ``word`` is in ``printed``, or -1; with ``any_order``, its letters together."""
    exact = printed.find(word)
    if exact >= 0 or not any_order:
        return exact
    letters, size = sorted(word), len(word)
    return next((
        start for start in range(len(printed) - size + 1)
        if sorted(printed[start:start + size]) == letters
    ), -1)


def missing_words(latex: str, text_layer: str) -> tuple[str, ...]:
    """The words of ``text_layer`` that ``latex`` has fewer times, sorted.

    A word is a run of three or more Latin letters. Case, accents and the
    language of a function's name do not count as a difference.

    The reading is compared as one run of letters, without spaces, so a word is
    found across the borders the recognizer drew (``m a s s a``), and so is a
    product of variables (``mgh``). Longer words are looked for first and each
    letter of the reading serves one word: "log" is not found inside the
    "logaritmo" that another word already took. In a reading with scripts the
    letters of a word may be in any order, because the text layer may deliver
    the limits of an integral, or an index and an exponent, the other way round
    (``baf(x)`` for ``\\int_{a}^{b} f(x)``).
    """
    printed = _printed_letters(latex)
    any_order = "_" in latex or "^" in latex
    # A symbol the text layer spells out ("alpha") is there by its command.
    symbols = Counter(_COMMAND_RE.findall(_without_layout(latex)))
    # A text layer has no commands, but an extractor may have written LaTeX.
    text_layer = _COMMAND_RE.sub(
        lambda m: f" {m.group(1) if m.group(1) in _NAMED_FUNCTIONS else ''} ",
        _without_layout(text_layer),
    )
    lost = set()
    words = _WORD_RE.findall(_fold(text_layer))
    for word in sorted(words, key=lambda word: (-len(word), word)):
        for spelling in _spellings(word):
            start = _find(spelling, printed, any_order=any_order)
            if start >= 0:
                printed = f"{printed[:start]} {printed[start + len(spelling):]}"
                break
        else:
            if symbols[word]:
                symbols[word] -= 1
            else:
                lost.add(word)
    return tuple(sorted(lost))


#: Text already marked as text, or two words or more, with spaces between, that are not.
_PROSE_RE = re.compile(
    r"\\(?:text\w*|mbox|mathrm|operatorname\*?)\s*\{[^{}]*\}"
    r"|(?<![\\\w])(?P<prose>[^\W\d_]+(?: +[^\W\d_]+)+)(?!\w)"
)


def _as_text(match: re.Match[str]) -> str:
    prose = match["prose"]
    if prose is None or sum(len(word) >= _MIN_LETTERS for word in prose.split()) < 2:
        return match[0]
    return rf"\text{{{prose}}}"


def spoken_latex(latex: str) -> str:
    """The LaTeX a vision model wrote, with its words kept for speech.

    The model copies what the page shows. A bare ``%`` starts a comment in LaTeX, so
    "% elemento = ..." became an empty formula, with nothing to speak. Words side by
    side are a product of letters: "massa molar" was spoken as one word.
    """
    return _PROSE_RE.sub(_as_text, re.sub(r"(?<!\\)%", r"\%", latex))
