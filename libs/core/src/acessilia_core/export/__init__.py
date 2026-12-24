"""Deterministic exporters built on the canonical accessible document model.

Gathered here from ``backend/export`` (ADR-0016, step 2): ``exporters/``
(TXT, DOCX, PDF/UA, MP3, DrBench Markdown), ``pandoc_exporter`` (the audited
export to each format, all rendered by the Toolbox), ``canonical_export`` (the
TXT and HTML call and its checks), ``delivery_operations`` (the journaled
identity of the delivery's Toolbox calls), ``markers`` (the object markers' labels) and
``messages`` (the export's msgids: the default title and the export errors).
"""
