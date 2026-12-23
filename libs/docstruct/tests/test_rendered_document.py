"""One canonical document rendered as TXT and as HTML.

The TXT drops the blocks its profile excludes and reads a table row by row; the
HTML has a table of contents, table captions and the header cells the table
declares. The core rendered both in process until the Toolbox took the export
over (AEP-0028, task 12A-2); its tests of the renderers live here now.
"""

from __future__ import annotations

from docstruct.export.html import document_to_html
from docstruct.export.txt import document_to_txt_lines


def _sample_document() -> dict:
    return {
        "title": "Sample document",
        "language": "en-US",
        "metadata": {"origin": "test"},
        "sections": [
            {
                "id": "sec-1",
                "title": "Main section",
                "level": 1,
                "blocks": [
                    {
                        "id": "blk-1",
                        "type": "paragraph",
                        "text": "Plain paragraph.",
                        "verbosity": "basic",
                    },
                    {
                        "id": "blk-2",
                        "type": "paragraph",
                        "text": "Technical content.",
                        "verbosity": "technical",
                    },
                    {
                        "id": "blk-3",
                        "type": "list",
                        "ordered": False,
                        "items": ["Item 1", "Item 2"],
                        "verbosity": "basic",
                    },
                    {
                        "id": "blk-4",
                        "type": "table",
                        "table_ast": {
                            "caption": "Summary of values",
                            "header": [
                                {
                                    "cells": [
                                        {"text": "Column A", "scope": "col"},
                                        {"text": "Column B", "scope": "col"},
                                    ]
                                }
                            ],
                            "body": [
                                {
                                    "cells": [
                                        {"text": "1"},
                                        {"text": "2"},
                                    ]
                                },
                                {
                                    "cells": [
                                        {"text": "3"},
                                        {"text": ""},
                                    ]
                                }
                            ],
                        },
                        "verbosity": "basic",
                    },
                    {
                        "id": "blk-5",
                        "type": "details",
                        "title": "Remark",
                        "text": "Collapsible text.",
                        "verbosity": "basic",
                    },
                ],
                "children": [
                    {
                        "id": "sec-1-1",
                        "title": "Subsection",
                        "level": 2,
                        "blocks": [
                            {
                                "id": "blk-6",
                                "type": "paragraph",
                                "text": "Child of the section.",
                                "verbosity": "basic",
                            }
                        ],
                        "children": [],
                    }
                ],
            }
        ],
    }


def test_render_txt_filters_technical_blocks_and_renders_tables():
    text = "\n".join(document_to_txt_lines(_sample_document(), profile="txt"))

    assert "Technical content." not in text
    assert "Plain paragraph." in text
    assert "- Item 1" in text
    assert "Table: Summary of values" in text
    assert "Row 1: Column A: 1; Column B: 2" in text
    assert "Child of the section." in text


def test_render_html_includes_toc_and_table_but_no_technical_metadata():
    html = document_to_html(_sample_document(), profile="html")

    assert '<nav class="toc"' in html
    assert '<table id="blk-4">' in html
    assert 'role="region" aria-labelledby="blk-4-caption"' in html
    assert '<caption id="blk-4-caption">Summary of values</caption>' in html
    assert '<th scope="col">Column A</th>' in html
    assert "<tbody><tr><td>1</td><td>2</td></tr><tr><td>3</td><td></td></tr></tbody>" in html
    assert "Remark" in html
    assert "<aside" not in html


def test_render_html_uses_cell_level_row_headers():
    document = _sample_document()
    table = document["sections"][0]["blocks"][3]
    table["table_ast"] = {
        "body": [
            {
                "cells": [
                    {"text": "January", "header": True, "scope": "row"},
                    {"text": "10"},
                ]
            },
            {
                "cells": [
                    {"text": "February", "header": True, "scope": "row"},
                    {"text": "12"},
                ]
            },
        ]
    }

    html = document_to_html(document, profile="html")

    assert '<th scope="row">January</th><td>10</td>' in html
    assert '<th scope="row">February</th><td>12</td>' in html
    assert "<thead>" not in html


def test_render_html_treats_explicit_scope_as_header_semantics():
    document = _sample_document()
    table = document["sections"][0]["blocks"][3]
    table["table_ast"] = {
        "body": [
            {
                "cells": [
                    {"text": "January", "scope": "row"},
                    {"text": "10"},
                ]
            },
            {
                "cells": [
                    {"text": "February", "scope": "row"},
                    {"text": "12"},
                ]
            },
        ]
    }

    html = document_to_html(document, profile="html")

    assert '<th scope="row">January</th><td>10</td>' in html
    assert '<th scope="row">February</th><td>12</td>' in html
    assert "<thead>" not in html
