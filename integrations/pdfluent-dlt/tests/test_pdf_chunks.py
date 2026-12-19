"""The dlt resource over fixtures/structured.pdf, loaded into DuckDB on disk.

No network and no account: dlt's duckdb destination is a local file. The
fixture is a heading and three list items on page 1 and a table on page 2.
"""

import os

import dlt
import duckdb
import pytest

from pdfluent_dlt import iter_rows, pdf_chunks

STRUCTURED_PDF = os.path.join(os.path.dirname(__file__), "..", "..", "..", "fixtures", "structured.pdf")


def _pipeline(tmp_path, name="pdfluent_dlt_test"):
    return dlt.pipeline(
        pipeline_name=name,
        destination=dlt.destinations.duckdb(str(tmp_path / "out.duckdb")),
        dataset_name="docs",
        pipelines_dir=str(tmp_path / "pipelines"),
    )


def _query(tmp_path, sql):
    con = duckdb.connect(str(tmp_path / "out.duckdb"), read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_rows_are_flat_and_name_their_source():
    rows = list(iter_rows([STRUCTURED_PDF], chunks=False))
    assert [r["type"] for r in rows] == ["title", "list_item", "list_item", "list_item", "table"]
    first = rows[0]
    assert first["source"] == STRUCTURED_PDF
    assert first["bbox_x1"] > first["bbox_x0"] and "bbox" not in first
    assert rows[1]["heading_path"] == "Safety rules"
    assert isinstance(rows[0]["source_element_ids"], str)


def test_bytes_and_named_bytes_are_sources():
    data = open(STRUCTURED_PDF, "rb").read()
    named = list(iter_rows([("upload.pdf", data)], chunks=False))
    assert {r["source"] for r in named} == {"upload.pdf"}
    assert [r["text"] for r in named] == [r["text"] for r in iter_rows([data], chunks=False)]


def test_the_resource_loads_into_duckdb(tmp_path):
    info = _pipeline(tmp_path).run(pdf_chunks([STRUCTURED_PDF], chunks=False))
    assert not info.has_failed_jobs
    rows = _query(tmp_path, "select type, page, heading_path from docs.pdf_chunks order by page, element_id")
    assert len(rows) == 5
    assert {r[0] for r in rows} == {"title", "list_item", "table"}
    assert ("table", 2, "Safety rules") in [(r[0], r[1], r[2] or "") for r in rows]
    # One table, not one per list column.
    tables = {r[0] for r in _query(tmp_path, "select table_name from information_schema.tables where table_schema = 'docs'")}
    assert "pdf_chunks" in tables and not any(t.startswith("pdf_chunks__") for t in tables)


def test_loading_the_same_file_twice_does_not_duplicate_rows(tmp_path):
    pipeline = _pipeline(tmp_path)
    pipeline.run(pdf_chunks([STRUCTURED_PDF], chunks=False))
    pipeline.run(pdf_chunks([STRUCTURED_PDF], chunks=False))
    assert _query(tmp_path, "select count(*) from docs.pdf_chunks") == [(5,)]


def test_pdfluent_floor_is_the_release_that_has_columnar():
    """pdfluent.columnar first shipped in 1.5.0; a lower floor installs and then fails on import."""
    import pathlib
    import re

    text = (pathlib.Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    match = re.search(r'"pdfluent>=(\d+)\.(\d+)\.(\d+)"', text)
    assert match, "pdfluent-dlt must declare a pdfluent floor"
    assert tuple(int(x) for x in match.groups()) >= (1, 5, 0)
