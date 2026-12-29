"""The words a reading of a formula lost (#1274).

The readings are answers of ``pp-formulanet`` on staging, 2026-12-29.
"""

from __future__ import annotations

import pytest

from acessilia_core.pipeline.enrichment.formula_words import missing_words


@pytest.mark.parametrize(("latex", "text", "lost"), [
    (
        r"\%elemento=\frac{n\times\max\max\max do elemento}{\max\max\max do control\%}\times100\%",
        "% elemento = n × massa molar do elemento massa molar do composto × 100%",
        ("composto", "massa", "molar"),
    ),
    (
        r"\text{Massa spectral do elemento}=\frac{\text{massa do elemento an amostra}}"
        r"{\text{massa total da amostra}}",
        "Massa percentual do elemento = massa do elemento na amostra massa total da amostra",
        ("percentual",),
    ),
    (
        r"C=\frac{\mathrm{q u a n t i d a d e~d e~s o l u t o~(m o l)}}"
        r"{\mathrm{v o l u m e~d a~s o l u g\tilde{a}o~(L)}}",
        "C = quantidade de soluto (mol) volume da solução (L)",
        ("solucao",),
    ),
    # Read once, printed twice.
    (r"\frac{\text{massa}}{x}", "massa massa", ("massa",)),
])
def test_a_word_that_was_dropped_or_replaced_is_missing(
    latex: str, text: str, lost: tuple[str, ...]
) -> None:
    assert missing_words(latex, text) == lost


@pytest.mark.parametrize(("latex", "text"), [
    # Letters spaced by the recognizer, an accent as a command, an environment.
    (
        r"\begin{array}{r}{v_{\mathrm{m\acute{e}d i a}}=\frac{\Delta s}{\Delta t}}\end{array}",
        "vmédia = Δs Δt",
    ),
    (r"\mathrm{D e n s i d a d e}={\frac{\mathrm{m a s s a}}{\mathrm{v o l u m e}}}", "Densidade = massa volume"),
    # An accent the recognizer did not see, and one the text layer detached.
    (r"\frac{\mathrm{c a s o s~f a v o r\acute{a}v e i s}}{\mathrm{c a s o s~p o s s i v e i s}}",
     "casos favoráveis casos poss\u0131\u0301veis"),
    (r"\mathrm{v e l o c i d a d e~m\acute{e}d i a}", "velocidade m´edia"),
    # Function names in either language.
    (r"\mathrm{s e n}\theta=\frac{a}{b}", "sen θ = a b"),
    (r"\operatorname*{l i m}_{x\to0}{\frac{\sin x}{x}}=1", "lim x→0 senx x = 1"),
    (r"T_{\max}-T_{\min}", "Tmáx − Tmín"),
    # Products of variables, and limits the text layer prints the other way round.
    (r"P V=n R T", "PV = nRT"),
    (r"E_{p}=m g h", "Ep = mgh"),
    (r"\int_{a}^{b}f(x)dx", "∫baf(x)dx"),
    (r"\omega=2\pi f L", "ω = 2πfL"),
    # An extractor that wrote LaTeX itself.
    (r"\frac{a}{b}", r"\frac{a}{b}"),
    ("x", ""),
])
def test_a_reading_with_every_word_loses_none(latex: str, text: str) -> None:
    assert missing_words(latex, text) == ()
