# pdfluent-dlt

A [dlt](https://dlthub.com) resource over PDFluent. It reads PDFs in your own process and yields one row per retrieval chunk, so dlt can load them into any dlt destination: DuckDB, Postgres, Snowflake, BigQuery, Databricks, Qdrant, Weaviate, a filesystem or bucket, and the others dlt supports.

Destination credentials stay in your own dlt secrets. Nothing is sent to PDFluent.

```bash
pip install pdfluent-dlt
```

```python
import dlt
from pdfluent_dlt import pdf_chunks

pipeline = dlt.pipeline("pdfs", destination="duckdb", dataset_name="docs")
pipeline.run(pdf_chunks(["report.pdf", "contract.pdf"]))
```

Rows follow the column schema of `pdfluent.columnar` (`element_id`, `type`, `text`, `page`, `heading_path`, `chunk_id`, `parent_id`, `metadata`, and the box as `bbox_x0` to `bbox_y1`), plus `source`, the file the row came from. Rows merge on `(source, element_id)`, so loading the same file twice does not duplicate them.

Options: `chunks=False` for one row per element instead of per chunk, `max_characters` and `overlap` for the chunk budget, and `pages`, `quality` and the other selection options of `Document.extract_table`.

## Licence

MIT. See `LICENSE`. Copyright (c) 2026 Innovation Trigger B.V.
