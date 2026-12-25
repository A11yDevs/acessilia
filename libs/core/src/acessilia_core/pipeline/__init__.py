"""The PDDL pipeline of the core (#402, ADR-0016).

``orchestrator`` runs ``execute``; ``preflight``, ``payload``,
``visual_failures``, ``toolbox``, ``elements``, ``obligations``, ``secondary``
and ``judge`` serve it, and
``enrichment/`` and ``handlers/`` hold its stages and method handlers. The
canonical document's modules gathered here from ``backend/pipeline`` (ADR-0016,
step 2): ``fusion`` (the dual-provider extraction), ``canonical_builder``
(the formulas' conversions and the sanitization) and ``validators`` (the bridge
to docstruct's validation, with the core's i18n).
"""
