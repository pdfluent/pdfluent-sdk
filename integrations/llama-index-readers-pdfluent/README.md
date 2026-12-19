# llama-index-readers-pdfluent

A [LlamaIndex](https://github.com/run-llama/llama_index) reader for
[PDFluent](https://pdfluent.com). It reads a PDF with PDFluent's structured
extraction and hands LlamaIndex `Document`s in reading order, with the page and
box each came from in its metadata so an answer can cite its source. Everything
runs locally by default: the PDF does not leave your machine unless you pass an API key (see
[API mode](#api-mode)).

## Install

```bash
pip install llama-index-readers-pdfluent
```

It needs Python 3.9 or later and `pdfluent` 1.6.0 or later, which pip pulls in
automatically. It also depends on `llama-index-core` (MIT).

## Quick start

```python
from llama_index.readers.pdfluent import PDFluentReader

docs = PDFluentReader().load_data("report.pdf")
print(docs[0].text, docs[0].metadata["page"])
```

A runnable notebook, PDF to `VectorStoreIndex` in about ten lines with a
local embedding and no API key, is in
[`examples/pdf_to_index.ipynb`](examples/pdf_to_index.ipynb).

## Modes

`mode` decides what one `Document` is.

### Blocks mode

One document per paragraph, heading, list item or table (a table is one
document), in reading order. This is the default.

```python
from llama_index.readers.pdfluent import PDFluentReader

reader = PDFluentReader()
for doc in reader.lazy_load_data("report.pdf"):
    print(doc.metadata["kind"], doc.metadata["page"], doc.metadata["bbox"])
```

### Markdown mode

One document per page, as markdown. Pass `quality="balanced"` for the
layout-model tier (see below).

```python
from llama_index.readers.pdfluent import PDFluentReader

pages = PDFluentReader(mode="markdown").load_data("report.pdf")
print(len(pages), "pages")
print(pages[0].text[:200])
```

### Document mode

One document for the whole selection: the markdown of every selected page,
joined by a blank line. `metadata["pages"]` lists the pages it covers.

```python
from llama_index.readers.pdfluent import PDFluentReader

whole = PDFluentReader(mode="document", pages=[0, 2]).load_data("report.pdf")
print(whole[0].metadata["pages"])
```

## Quality and pages

`quality` is `"fast"` (default) or `"balanced"`, the layout-model tier of
`pdfluent` 1.2. The balanced tier assembles markdown, so it goes with
`mode="markdown"` or `mode="document"`; with `mode="blocks"` the engine refuses
it and says so. It needs the model weights, installed once with the
`pdfluent` command-line tool:

```bash
pdfluent models install layout tables
```

```python
from llama_index.readers.pdfluent import PDFluentReader

PDFluentReader(mode="markdown", quality="balanced").load_data("report.pdf")
```

`pages=[0, 3]` loads exactly those pages (0-based); `first_page` and
`page_count` load a window.

## Every PDF in a directory

```python
from llama_index.core import SimpleDirectoryReader
from llama_index.readers.pdfluent import PDFluentReader

documents = SimpleDirectoryReader(
    "pdfs/", file_extractor={".pdf": PDFluentReader()}
).load_data()
```

## Options

| Argument | Default | What it does |
|---|---|---|
| `mode` | `"blocks"` | `"blocks"`, `"markdown"` (one document per page) or `"document"` (one document). |
| `quality` | `"fast"` | `"fast"` or `"balanced"` (markdown and document modes). |
| `model_dir` | `None` | Where the balanced tier finds its weights; `None` uses `PDFLUENT_MODEL_DIR` or the per-user model directory. |
| `table_model_dir` | `None` | Directory of the table-structure model; opts the balanced tier's tables into it. |
| `include_furniture` | `False` | Keep the running heads and page numbers a document repeats on every page. |
| `first_page`, `page_count` | `0`, `None` | Load a window of pages. |
| `pages` | `None` | Load exactly these 0-based pages instead of the window. |
| `hierarchical`, `max_chars` | `False`, `2000` | Add `section_path` and split long tables by rows. |

## Metadata

| Key | Value |
|---|---|
| `source` | the path the PDF was loaded from |
| `page` | 0-based page index (blocks and markdown modes) |
| `pages` | the 0-based pages a document covers (document mode) |
| `kind` | `paragraph`, `heading`, `list_item`, `table`, `header`, `footer`; `page` in markdown mode; `document` in document mode |
| `bbox` | `[x0, y0, x1, y1]` in points, origin at the bottom left of the page, y up (blocks mode) |
| `confidence` | the learned model's probability for `kind`, only where a model decided it |
| `section` | the last heading above the chunk |
| `section_path` | the enclosing headings (`hierarchical=True`) |
| `level` | a heading's level, 1 to 3 |
| `continues_previous` | `True` on the second half of a paragraph a page break cut in two |
| `toc_items` | the outline entries pointing at the page, as `[level, title, page]` triples (markdown and document modes) |
| `tables` | one `{"bbox", "rows", "columns"}` per table on the page (markdown mode) |

`bbox`, `toc_items` and `tables` are lists. The geometry and the confidence are
for citing and highlighting, so they are excluded from what the embedding model
and the LLM see; `source`, `page`, `kind` and `section` stay in.

## Benchmarks

<!-- No number goes into this README without an ID in CLAIMS.md. -->

The [pdfluent-bench](https://github.com/pdfluent/pdfluent-bench) repository
documents how PDFluent measures extraction quality and publishes the results.

## Licence

MIT. See [LICENSE](https://github.com/pdfluent/pdfluent-sdk/blob/main/LICENSE). Copyright (c) 2026 Innovation Trigger B.V.

## API mode

With an `api_key` (or the `PDFLUENT_API_KEY` environment variable) the chunks come from the hosted
PDFluent API instead of the local engine: `PDFluentReader(api_key="...").load_data("report.pdf")`. The PDF is sent for that call and the service
keeps nothing. API mode returns chunks (`mode="blocks"`), selects pages with `pages=[...]` counted
from 0, and adds the chunking options `chunking_strategy` (`"by_title"`, `"basic"`, `"by_page"`),
`max_characters`, `overlap`, `new_after_n_chars` and `combine_text_under_n_chars`. The key is sent in
the `x-api-key` header and never appears in a repr or an error message.
