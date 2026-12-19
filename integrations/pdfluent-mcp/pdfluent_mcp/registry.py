"""The hosted API's operation registry, as the local server sees it.

`registry.json` and `tools.json` are generated from `crates/pdfluent-ops` (`pdfluent-ops-gen
registry` and `mcp`) and shipped in the wheel; a test in that crate fails when either file is not
what the generator prints. The local server lists one tool per registry operation under the
registry's own name, so its tool list and the remote `/mcp` route's list are the same for the
same registry version. What differs by design is the file input: `files` here are absolute paths
inside the allowed roots, where the hosted route takes base64 content.

Release 2 (this one): the ten hand-written tools are gone. Every registry tool is listed; the ones
with a binding on this machine run (extract_markdown, extract_text, extract_tables, search, info,
extract_chunks, signatures_verify, forms_fields, forms_fill), and the others answer that the hosted
API has them. Pages are numbered from 1, like the hosted API. `forms_fill` takes two arguments the
hosted route has no use for, `output` and `overwrite`, because here the file is written, not returned.
Two tools stay that have no hosted counterpart: `extract_blocks` and `vision_advice`, which number
pages from 0.
"""

# Copyright (c) 2026 Innovation Trigger B.V.
#
# Licensed under the MIT licence. See the LICENSE file in this repository --
# that file travels with the copy you received, which a URL does not.

from __future__ import annotations

import copy
import json
import os
from typing import Any, Callable, Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name: str) -> Any:
    with open(os.path.join(_HERE, name), encoding="utf-8") as handle:
        return json.load(handle)


REGISTRY: Dict[str, Any] = _load("registry.json")
TOOLS: List[Dict[str, Any]] = _load("tools.json")
OPERATIONS: Dict[str, Dict[str, Any]] = {op["tool"]: op for op in REGISTRY["operations"]}

_REMOTE_FILES = "Input files are sent base64 encoded in `files`."
_LOCAL_FILES = "Input files are absolute paths on this machine, inside the allowed roots, in `files`."


def local_schema(tool: Dict[str, Any], writes: bool = False) -> Dict[str, Any]:
    """The remote tool's input schema with `files` as local paths.

    A tool that returns a file hosted returns it as content; here it writes it, so it takes the
    path in `output` (and `overwrite`), which the hosted route has no use for.
    """
    schema = copy.deepcopy(tool["inputSchema"])
    if writes:
        schema["properties"]["output"] = {
            "type": "string",
            "description": "Absolute path of the file to write, inside the allowed roots",
        }
        schema["properties"]["overwrite"] = {
            "type": "boolean",
            "default": False,
            "description": "Replace the file if it exists; without it an existing file is never touched",
        }
        schema["required"] = [*schema["required"], "output"]
    files = schema["properties"]["files"]
    schema["properties"]["files"] = {
        "type": "array",
        "description": "Absolute paths of PDF files on this machine",
        "items": {"type": "string"},
        "minItems": files["minItems"],
        "maxItems": files["maxItems"],
    }
    return schema


def local_description(tool: Dict[str, Any], writes: bool = False) -> str:
    text = tool["description"].replace(_REMOTE_FILES, _LOCAL_FILES)
    return text + (" The result is written to the path in `output`." if writes else "")


def _pages(options: Dict[str, Any]) -> Optional[List[int]]:
    """The registry numbers pages from one; the binding from zero."""
    pages = options.get("pages")
    if pages is None:
        return None
    return [p - 1 for p in pages]


# -- bindings: (open document, options) -> result ---------------------------------


def extract_chunks(doc: Any, options: Dict[str, Any]) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {
        "max_characters": options.get("max_characters", 1500),
        "overlap": options.get("overlap", 100),
    }
    if options.get("pages") is not None:
        kwargs["pages"] = _pages(options)
    if options.get("quality"):
        kwargs["quality"] = options["quality"]
    text = doc.extract_chunks(**kwargs)
    try:
        return {"chunks": json.loads(text)}
    except (TypeError, ValueError):
        return {"chunks": text}


def signatures_verify(doc: Any, options: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "signatures": [
            {"field_name": s.field_name, "status": s.status, "reason": s.reason}
            for s in doc.verify_signatures()
        ]
    }


# Tools whose binding is a pure function of the open document. The others (extract_markdown,
# extract_text, extract_tables, search, info, forms_fields, forms_fill) are in server.py, because
# they share the server's page window, output cap and write fence.
BINDINGS: Dict[str, Callable[[Any, Dict[str, Any]], Dict[str, Any]]] = {
    "extract_chunks": extract_chunks,
    "signatures_verify": signatures_verify,
}

# What each binding calls on `pdfluent.Document`; a test checks they still exist.
BINDING_CALLS: Dict[str, List[str]] = {
    "extract_chunks": ["extract_chunks"],
    "signatures_verify": ["verify_signatures"],
}

# Tools that return a file when hosted and write one here, at the path in `output`.
WRITES = {
    "forms_fill", "pdf_merge", "pdf_pages", "pdf_encrypt", "pdf_decrypt", "pdf_redact", "pdf_flatten",
    "pdf_metadata", "pdf_compress", "extract_images", "convert_to_images",
    "pdf_split", "pdf_watermark", "pdf_replace_text", "forms_export", "forms_import", "forms_xfa_flatten",
    "convert_to_xlsx", "convert_to_pptx", "pdfa_convert", "zugferd_create",
    "ocr_searchable", "pdf_page_boxes",
}

# Registry tools with no local binding by design: they need a service this machine does not have (an
# embedding provider, the Unstructured-style element list). They run only on the hosted API, when
# PDFLUENT_API_KEY is set (hosted.py); without it they say so.
# `ocr_searchable`, `barcodes_read` and `pdf_page_boxes` have no local binding yet: the local server
# offers them and runs them on the hosted API.
HOSTED_ONLY = {
    "extract_embeddings", "compat_unstructured_general", "extract_schema",
    "ocr_searchable", "barcodes_read", "pdf_page_boxes",
    "ai_classify", "ai_query", "ai_summarize",
}

# Registry tools held back because a hand-written tool still has their name. None since release 2.
LEGACY_NAMES: tuple = ()


# Hosted integrations (a headless browser in the render service, LibreOffice in the office service):
# the registry lists them, but this server runs on one machine without those services, so it does
# not offer them at all, not even as a call to the hosted API (unlike HOSTED_ONLY, which is offered
# and runs hosted).
#
# `pdf_sign` is also here, and is in no tool list at all (`sync_only` in registry.json): it takes the
# customer's certificate as a form field of one REST request, which a tool call would carry through a
# model's context.
NOT_OFFERED = {"convert_html", "convert_url", "convert_email", "convert_template", "convert_office", "pdf_sign"}


def registered_tools() -> List[Dict[str, Any]]:
    """The registry tools this release adds to the server."""
    return [t for t in TOOLS if t["name"] not in LEGACY_NAMES and t["name"] not in NOT_OFFERED]
