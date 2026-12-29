"""The words a reading of a formula lost (#1274).

The readings are answers of ``pp-formulanet`` on staging, 2026-12-29.
"""

from __future__ import annotations

import pytest

from acessilia_core.pipeline.enrichment.formula_words import missing_words, spoken_latex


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
    # Letters of one word do not serve another: a substring, and two windows that overlap.
    (r"\text{volume da solucao}", "sol volume da solucao", ("sol",)),
    (r"\text{anana}", "ana ana ana", ("ana",)),
    # The same letters in another order, where nothing moved them.
    (r"\text{roma}", "amor", ("amor",)),
    # What a command takes without printing it.
    (r"\label{massa}\color{red}m", "massa red", ("massa", "red")),
    # A unit spelled out and read as its symbol: refused, and the text of the document stays.
    (r"F=5\,\mathrm{N}", "F = 5 newton", ("newton",)),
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
    # Function names as commands of their own, and two in one run.
    (r"\sen x+\tg y+\arctg z", "sen x + tg y + arctg z"),
    (r"\sin\cot x", "sencotg x"),
    # A symbol the text layer spells out.
    (r"\alpha+\sum_{i}x_{i}", "alpha + sum xi"),
    # A hyphen, and a digit between the letters on both sides.
    (r"\text{auto-indu\c{c}\~{a}o}", "auto-induc\u0327a\u0303o"),
    (r"v_{0max}", "v0max"),
    # In a reading with scripts the order of the letters is free: accepted on purpose.
    (r"\text{roma}_{1}", "amor"),
    # The text layer spaced the letters, or they are only two: there is no word to look for.
    (r"x", "m a s s a"),
    (r"x", "kg de"),
    # An extractor that wrote LaTeX itself.
    (r"\begin{aligned}x&=1\end{aligned}", r"\begin{aligned}x&=1\end{aligned}"),
    (r"\frac{a}{b}", r"\frac{a}{b}"),
    ("x", ""),
])
def test_a_reading_with_every_word_loses_none(latex: str, text: str) -> None:
    assert missing_words(latex, text) == ()


@pytest.mark.parametrize(("written", "spoken"), [
    # Slide 36 of case 006, as the vision model wrote it.
    (
        r"% elemento = \frac{n \times massa molar do elemento}{massa molar do composto} \times 100\%",
        r"\% elemento = \frac{n \times \text{massa molar do elemento}}"
        r"{\text{massa molar do composto}} \times 100\%",
    ),
    (r"\frac{\text{massa total da amostra}}{2}", r"\frac{\text{massa total da amostra}}{2}"),
    # Variables, a lone word and the names of commands are left alone.
    (r"a b = mgh", r"a b = mgh"),
    (r"\alpha x + \sin y", r"\alpha x + \sin y"),
    (r"d = massa", r"d = massa"),
    ("", ""),
])
def test_the_words_a_vision_model_writes_are_kept_for_speech(written: str, spoken: str) -> None:
    assert spoken_latex(written) == spoken
