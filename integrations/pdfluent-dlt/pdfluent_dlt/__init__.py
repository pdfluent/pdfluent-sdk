"""A dlt resource over PDFluent.

``pdf_chunks`` reads PDFs in your process and yields one row per retrieval chunk
(or per element) in the column schema of ``pdfluent.columnar``. dlt then loads the
rows into whichever destination you configure, with your own credentials in your
own dlt secrets. Nothing is sent to PDFluent and no credential passes through
this package.

Rows are flat: ``bbox`` is ``bbox_x0`` to ``bbox_y1``, ``heading_path`` is one
string joined by `` > ``, and ``source_element_ids`` is JSON text, so dlt creates
one table, not one table per list (a table's rows are JSON text in `metadata__rows`). ``source`` names the file and, with
``element_id``, is the merge key: loading the same file twice does not duplicate
rows.
"""

# Copyright (c) 2026 Innovation Trigger B.V.
#
# Licensed under the MIT licence. See the LICENSE file in this repository --
# that file travels with the copy you received, which a URL does not.

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, Tuple, Union

import dlt

__all__ = ["pdf_chunks", "iter_rows"]

Source = Union[str, Path, bytes, Tuple[str, bytes]]


def _flat(row: Dict[str, Any], source: str) -> Dict[str, Any]:
    """One JSONL row of ``pdfluent.columnar`` made flat for a relational destination."""
    out: Dict[str, Any] = {"source": source}
    for key, value in row.items():
        if key == "bbox":
            for name, number in zip(("x0", "y0", "x1", "y1"), value):
                out[f"bbox_{name}"] = number
        elif key == "heading_path":
            out[key] = " > ".join(value)
        elif key == "source_element_ids":
            out[key] = json.dumps(value)
        elif key == "metadata":
            # A table's rows are a list; as JSON text they stay in this table.
            out[key] = {**value, "rows": json.dumps(value.get("rows", []))}
        else:
            out[key] = value
    return out


def _open(item: Source):
    """The display name and the opened document."""
    from pdfluent import Document

    if isinstance(item, tuple):
        name, data = item
    elif isinstance(item, (bytes, bytearray)):
        name, data = "document.pdf", bytes(item)
    else:
        return str(item), Document(str(item))
    return name, Document(data)


def iter_rows(
    sources: Iterable[Source],
    *,
    chunks: bool = True,
    max_characters: int = 1500,
    overlap: int = 100,
    **selection: Any,
) -> Iterator[Dict[str, Any]]:
    """Yield the flat rows of every source, without dlt state. ``selection`` takes
    ``pages``, ``quality`` and the other options of ``Document.extract_table``."""
    for item in sources:
        name, doc = _open(item)
        with doc:
            text = doc.extract_table(
                format="jsonl", chunks=chunks, max_characters=max_characters,
                overlap=overlap, **selection,
            )
        for line in text.splitlines():
            yield _flat(json.loads(line), name)


@dlt.resource(
    name="pdf_chunks",
    primary_key=("source", "element_id"),
    write_disposition="merge",
    # Null in a run of element rows, so named here to keep the column in the destination.
    columns={"chunk_id": {"data_type": "text"}, "parent_id": {"data_type": "text"}},
)
def pdf_chunks(
    sources: Iterable[Source],
    *,
    chunks: bool = True,
    max_characters: int = 1500,
    overlap: int = 100,
    **selection: Any,
):
    """A dlt resource: ``dlt.pipeline(...).run(pdf_chunks(["a.pdf", "b.pdf"]))``.

    ``sources`` are paths, raw ``bytes`` or ``(name, bytes)`` pairs. Rows merge on
    ``(source, element_id)``.
    """
    yield from iter_rows(
        sources, chunks=chunks, max_characters=max_characters, overlap=overlap, **selection
    )
