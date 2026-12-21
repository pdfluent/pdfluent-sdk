# Changelog

## 0.4.0

Hosted prices follow the live price list (registry credit measurement run
`cpu-20261127-04170e0b`): page-priced operations cost 8 credits per page (was 3), and the
operations priced per block of pages cost 10 credits per 50 pages (was 1 per 10).

Registry version 5 adds three tools. None has a local binding yet: with `PDFLUENT_API_KEY` set the
server runs them on the hosted API, without it they say how to enable them.

- `ocr_searchable`: a scanned PDF becomes a searchable PDF (writes a file to `output`).
- `barcodes_read`: barcodes, QR codes and machine-readable zones per page, with the pages that
  could not be read listed as skipped.
- `pdf_page_boxes`: read or set the media, crop, trim, bleed and art boxes.

## 0.3.0

Breaking, before 1.0. The local server now lists the hosted API's tools under the hosted API's
names (`pdfluent_mcp/tools.json` is the hosted route's `tools/list`), so an agent that learns one
learns both.

### Renamed tools

| 0.2.0 | 0.3.0 |
|---|---|
| `get_metadata` | `info` |
| `list_form_fields` | `forms_fields` |
| `fill_form` | `forms_fill` |
| `extract_markdown`, `extract_text`, `extract_tables`, `search` | same names, new arguments |

Deprecated aliases: `get_metadata`, `list_form_fields` and `fill_form` still answer, with their 0.2
arguments (`path`, `values`, `out_path`, `overwrite`). Each calls the new tool, so it returns what
the new tool returns (pages from 1), and its description says it is deprecated. **They are removed
in 0.4.0.** The four tools that kept their name
(`extract_markdown`, `extract_text`, `extract_tables`, `search`) also still take their 0.2
arguments (`path`; `pages` numbered from 0; `quality`; `query`), mapped onto `files` and `options`
(`search` keeps ignoring case when called this way). The listed schema is the hosted one, so a
client that validates calls against it must send `files`. **The 0.2 arguments are removed in
0.4.0.**

### Changed arguments

- `path` becomes `files`, a list of absolute paths; the tool's settings move into `options`
  (`pages`, `quality`, `query`, `values`, `password`).
- `pages` start at 1, as in the hosted API (they started at 0). Page numbers in results follow:
  `<!-- page N -->`, `tables[].page`, `search` pages and snippets, `info.pages_needing_vision`.
- `fill_form(path, values, out_path)` is `forms_fill(files, options={values}, output)`. Every
  tool that returns a file when hosted takes `output` (and `overwrite`) here and writes it, under
  the same checks as before: inside the allowed roots, never over an existing file or a symbolic
  link without `overwrite`.
- `search` honours `options.case_insensitive`; the default is a case-sensitive match, like the
  hosted API. In 0.2.0 it always ignored case.

### Added

- Every hosted tool is listed, and every one runs on your machine: `partition`, `extract_chunks`,
  `extract_images`, `convert_to_images`, `signatures_verify`, `pdf_merge`, `pdf_split`, `pdf_pages`,
  `pdf_encrypt`, `pdf_decrypt`, `pdf_redact`, `pdf_replace_text`, `pdf_watermark`, `pdf_flatten`,
  `pdf_metadata`, `pdf_compress`, `forms_export`, `forms_import`, `forms_xfa_flatten`,
  `convert_to_xlsx`, `convert_to_pptx`, `pdfa_validate`, `pdfa_convert`, `pdfua_check` and
  `zugferd_create`. Options a local tool cannot honour yet (`regex` search, `lossy` compression,
  `permissions`, PDF/A profiles other than `a2b` for validation, ...) are refused by name, never
  ignored.
- The tools from `pdf_split` to `zugferd_create` that came late (`pdf_split`, `pdf_watermark`,
  `pdf_replace_text`, `forms_export`, `forms_import`, `forms_xfa_flatten`, `convert_to_xlsx`,
  `convert_to_pptx`, `pdfa_convert`, `pdfua_check`, `zugferd_create`) need a `pdfluent` newer than
  1.4.0, whose `Document` has the matching methods; with 1.4.0 they answer that a newer
  `pdfluent` is needed.

### Kept

`extract_blocks` and `vision_advice` have no hosted counterpart and stay, with pages from 0.

## 0.2.0

Read, search and fill local PDFs from MCP clients: nine tools over the PDFluent SDK, inside
allowed roots.
