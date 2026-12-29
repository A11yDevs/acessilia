"""The words of a formula's text layer that a reading of the formula lost (#1274).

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
_COMMAND_RE = re.compile(r"\\([A-Za-z]+)")

#: Commands that print their own name.
_NAMED_FUNCTIONS = frozenset({
    "lim", "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
    "sinh", "cosh", "tanh", "log", "ln", "exp", "max", "min", "sup", "inf", "det",
})
_DOTLESS = {"i": "i", "imath": "i", "j": "j", "jmath": "j"}

#: Function names as pt-BR material prints them, and as LaTeX does. A reading
#: may use either for the same function.
_SAME_FUNCTION = (
    ("cossec", "csc"), ("cotg", "cot"), ("arctg", "arctan"), ("tgh", "tanh"), ("sen", "sin"),
)


def _fold(text: str) -> str:
    """Lower case, without accents, ligatures or dotless letters."""
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("\u0131", "i"))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _printed_letters(latex: str) -> str:
    """The letters and digits ``latex`` prints, in order and without spaces.

    A recognizer spaces the letters of a name (``\\mathrm{m a s s a}``) and
    writes accents as commands (``m\\acute{e}d i a``), so neither spaces nor
    commands may split a word.
    """
    latex = _ENVIRONMENT_RE.sub(" ", latex)
    latex = _COMMAND_RE.sub(
        lambda m: m.group(1) if m.group(1) in _NAMED_FUNCTIONS else _DOTLESS.get(m.group(1), ""),
        latex,
    )
    return "".join(char for char in _fold(latex) if char.isalnum())


def _spellings(word: str) -> set[str]:
    spellings = {word}
    for local, standard in _SAME_FUNCTION:
        if local in word:
            spellings.add(word.replace(local, standard))
        if standard in word:
            spellings.add(word.replace(standard, local))
    return spellings


def _occurrences(word: str, printed: str) -> int:
    """How often the letters of ``word`` are together in ``printed``, in any order.

    The order is free because the text layer may deliver the limits of an
    integral, or an index and an exponent, the other way round (``baf(x)``
    for ``\\int_{a}^{b} f(x)``).
    """
    letters = sorted(word)
    size = len(word)
    return sum(
        sorted(printed[start:start + size]) == letters
        for start in range(len(printed) - size + 1)
    )


def missing_words(latex: str, text_layer: str) -> tuple[str, ...]:
    """The words of ``text_layer`` that ``latex`` has fewer times, sorted.

    A word is a run of three or more Latin letters. Case, accents and the
    language of a function's name do not count as a difference. A run that is
    really a product of variables (``mgh``) is found too, because the reading
    is compared without spaces.
    """
    printed = _printed_letters(latex)
    # A text layer has no commands, but an extractor may have written LaTeX.
    text_layer = _COMMAND_RE.sub(
        lambda m: f" {m.group(1) if m.group(1) in _NAMED_FUNCTIONS else ''} ", text_layer
    )
    return tuple(sorted(
        word
        for word, count in Counter(_WORD_RE.findall(_fold(text_layer))).items()
        if sum(_occurrences(spelling, printed) for spelling in _spellings(word)) < count
    ))
