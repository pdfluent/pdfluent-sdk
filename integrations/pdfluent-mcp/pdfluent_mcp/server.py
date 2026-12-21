"""An MCP server over the PDFluent SDK.

Nine tools over a local PDF an agent names by path: the document as markdown,
as plain text, as blocks or as tables; its metadata; a text search; its form
fields, and a filled copy of it. It runs over stdio, one process per client,
with no network listener and no upload.

What it may touch is decided before any tool runs. A path is read or written
only inside an allowed root: the roots given with ``--root`` or
``PDFLUENT_MCP_ROOTS`` at start, plus the roots the client offers through the
MCP ``roots`` capability. Without any root the server answers every call with
the same sentence saying so, rather than reading whatever the agent names.

Three more limits keep one call from eating the session: a document above
``--max-bytes`` is refused; one call returns at most ``--max-pages`` pages, so
a long document is read in windows through ``pages`` (the engine still parses
the whole document for every window, because what a block is gets decided
against the rest of it: the page cap bounds the output, not the work); and a
result above ``--max-output-chars`` is cut and says so.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import re
import sys
import tempfile
import warnings
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, TypeVar, Union
from urllib.parse import unquote, urlparse

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ClientCapabilities, RootsCapability, ToolAnnotations

from pdfluent_mcp import hosted, registry
from pdfluent import Document, EmptyFileError, FileDataError, PdfluentEncryptedError, PdfluentError

# What the engine raises for bytes that are not a PDF: the PyMuPDF-compatible
# names, which are RuntimeErrors rather than PdfluentErrors.
ENGINE_ERRORS = (PdfluentError, FileDataError, EmptyFileError)

T = TypeVar("T")

ROOTS_ENV = "PDFLUENT_MCP_ROOTS"
MAX_PAGES_ENV = "PDFLUENT_MCP_MAX_PAGES"
MAX_BYTES_ENV = "PDFLUENT_MCP_MAX_BYTES"
MAX_OUTPUT_ENV = "PDFLUENT_MCP_MAX_OUTPUT_CHARS"
DEFAULT_MAX_PAGES = 200
DEFAULT_MAX_BYTES = 100 * 1024 * 1024
DEFAULT_MAX_OUTPUT_CHARS = 200_000
MAX_QUERY_CHARS = 1000
SNIPPETS_PER_PAGE = 3
SNIPPET_RADIUS = 80
SEARCH_SNIPPET_PAGES = 20

INSTRUCTIONS = (
    "Read and fill local PDF files inside the allowed roots. Pass absolute paths in `files`. "
    "Use extract_markdown to read or quote a document, extract_text for the plain "
    "text layer, extract_tables for table data as rows, extract_blocks when you need "
    "the page and box of what you cite, info before reading a document you "
    "do not know, search to find the pages that mention something, and "
    "forms_fields then forms_fill (with an `output` path) to complete a form into a new "
    "file. Page numbers start at 1 in every tool that is also in the hosted API, and at 0 "
    "in extract_blocks and vision_advice. A page listed as needing "
    "vision has no text layer: nothing the text tools return for it is its content."
)

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
# Destructive because `overwrite=true` replaces an existing file; without it the
# tool refuses to touch anything that exists.
WRITES_A_FILE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)

# macOS and Windows filesystems fold case by default: two spellings, one file.
CASE_FOLDS = sys.platform in ("darwin", "win32")


@dataclass
class Limits:
    """What the server may touch, decided at start and never by a tool."""

    roots: List[str] = field(default_factory=list)
    max_pages: int = DEFAULT_MAX_PAGES
    max_bytes: int = DEFAULT_MAX_BYTES
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS

    @classmethod
    def from_env(cls) -> "Limits":
        roots = [r for r in os.environ.get(ROOTS_ENV, "").split(os.pathsep) if r]
        return cls(
            roots=[_canonical(r) for r in roots],
            max_pages=_positive(os.environ.get(MAX_PAGES_ENV), DEFAULT_MAX_PAGES, MAX_PAGES_ENV),
            max_bytes=_positive(os.environ.get(MAX_BYTES_ENV), DEFAULT_MAX_BYTES, MAX_BYTES_ENV),
            max_output_chars=_positive(os.environ.get(MAX_OUTPUT_ENV), DEFAULT_MAX_OUTPUT_CHARS, MAX_OUTPUT_ENV),
        )


def _positive(value: Optional[str], default: int, name: str) -> int:
    if value is None or value == "":
        return default
    try:
        number = int(value)
    except ValueError:
        raise SystemExit(f"{name} must be a positive integer, not {value!r}")
    if number <= 0:
        raise SystemExit(f"{name} must be a positive integer, not {value!r}")
    return number


def _canonical(path: str) -> str:
    """One spelling per file, so a symlink or ``..`` cannot step out of a root."""
    return os.path.realpath(os.path.abspath(os.path.expanduser(path)))


LIMITS = Limits.from_env()

server = MCPServer(name="pdfluent", instructions=INSTRUCTIONS)


# -- paths ---------------------------------------------------------------------


def _root_from_uri(uri: str) -> Optional[str]:
    """A client root as a local directory, or None when it is not a file URI."""
    parsed = urlparse(str(uri))
    if parsed.scheme != "file":
        return None
    path = unquote(parsed.path)
    if parsed.netloc and parsed.netloc != "localhost":
        # A URI with a host part is a network share on Windows: keep the UNC spelling.
        path = f"//{parsed.netloc}{path}"
    elif os.name == "nt" and path.startswith("/") and len(path) > 2 and path[2] == ":":
        path = path[1:]
    return _canonical(path)


async def _roots(ctx: Optional[Context]) -> List[str]:
    """Every root this call may touch: the configured ones plus the client's."""
    roots = list(LIMITS.roots)
    if ctx is None:
        return roots
    try:
        offers_roots = ctx.session.check_client_capability(ClientCapabilities(roots=RootsCapability()))
    except Exception:  # a session with no negotiated capabilities yet
        offers_roots = False
    if not offers_roots:
        return roots
    try:
        # Roots are deprecated in protocol 2026-07-28 (SEP-2577) and still the
        # way Claude Code names its directories; the SDK warns on every call,
        # which would reach the client's log once per tool call.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            listed = await ctx.session.list_roots()
    except Exception:
        # The client said it has roots and then did not answer: the configured
        # roots still stand, the client's do not get guessed.
        return roots
    for root in listed.roots:
        local = _root_from_uri(root.uri)
        if local is not None and local not in roots:
            roots.append(local)
    return roots


def _inside(path: str, roots: Sequence[str]) -> bool:
    for root in roots:
        try:
            if os.path.commonpath([path, root]) == root:
                return True
        except ValueError:  # different drives on Windows
            continue
    return False


def _refuse_outside(what: str, spelled: str, real: str, roots: Sequence[str]) -> None:
    """Refuse ``real`` outside the roots, naming the path as the caller spelled it.

    The refusal does not list the roots: a caller that is probing learns
    nothing from a refusal beyond the fact of it, and the user who configured
    the roots knows them.
    """
    if not roots:
        raise ToolError(
            f"cannot {what} {spelled!r}: no allowed roots. Start the server with "
            f"--root <directory> or set {ROOTS_ENV}, or use a client that offers "
            "MCP roots; the server reads and writes nothing outside them."
        )
    if not _inside(real, roots):
        raise ToolError(f"cannot {what} {spelled!r}: it is outside the allowed roots")


def _absolute(path: str) -> str:
    expanded = os.path.expanduser(path)
    if not os.path.isabs(expanded):
        raise ToolError(f"{path!r} is relative; pass the absolute path of the file")
    return expanded


def _readable_path(path: str, roots: Sequence[str]) -> str:
    """``path`` as the file to open, or a `ToolError` naming what is wrong."""
    real = _canonical(_absolute(path))
    _refuse_outside("read", path, real, roots)
    if not os.path.isfile(real):
        raise ToolError(f"no file at {path!r}; pass the path of a local PDF")
    size = os.path.getsize(real)
    if size > LIMITS.max_bytes:
        raise ToolError(
            f"{path!r} is {size} bytes, above the limit of {LIMITS.max_bytes} bytes "
            f"per document ({MAX_BYTES_ENV} or --max-bytes raises it)"
        )
    return real


def _same_file(a: str, b: str) -> bool:
    """Whether two canonical paths name one file: by inode where both exist
    (hard links, case), by case-folded spelling on a case-folding filesystem."""
    try:
        if os.path.samefile(a, b):
            return True
    except OSError:
        pass
    if CASE_FOLDS:
        return os.path.normcase(a).casefold() == os.path.normcase(b).casefold()
    return a == b


def _refuse_target(path: str, target: str, source: str, overwrite: bool) -> None:
    """The checks on a write target, run before the engine writes and again
    after, so the window between them is as narrow as a rename."""
    if os.path.islink(target):
        raise ToolError(f"cannot write {path!r}: it is a symbolic link; the server never writes through one")
    if os.path.isdir(target):
        raise ToolError(f"cannot write {path!r}: it is a directory; pass a file path")
    if _same_file(target, source):
        raise ToolError(
            f"cannot write {path!r}: it is the input file. Pass a different out_path; "
            "the original is left as it was."
        )
    if os.path.lexists(target) and not overwrite:
        raise ToolError(f"cannot write {path!r}: it already exists; pass overwrite=true to replace it")


def _writable_path(path: str, roots: Sequence[str], source: str, overwrite: bool) -> str:
    """``path`` as the file to write, or a `ToolError` naming what is wrong.

    The target itself is never resolved through a link: the directory is
    canonicalised, the last component is kept as written, and a link there
    is refused rather than followed.
    """
    expanded = _absolute(path)
    parent = _canonical(os.path.dirname(expanded))
    target = os.path.join(parent, os.path.basename(expanded))
    _refuse_outside("write", path, target, roots)
    if not os.path.isdir(parent):
        raise ToolError(f"cannot write {path!r}: its directory does not exist")
    _refuse_target(path, target, source, overwrite)
    return target


def _write_atomically(path: str, target: str, source: str, overwrite: bool, save: Callable[[str], None]) -> None:
    """Save into a temp file beside ``target`` and rename it into place.

    A save that fails leaves nothing behind; the target is checked again
    after the save, so a file or link that appeared meanwhile is refused.
    """
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".pdfluent-mcp-", suffix=".tmp")
    os.close(fd)
    try:
        save(tmp)
        _refuse_target(path, target, source, overwrite)
        os.replace(tmp, target)
        # mkstemp creates 0600; a file the user asked for gets the usual mode.
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(target, 0o666 & ~umask)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


# -- documents -----------------------------------------------------------------


def _open(real: str) -> Document:
    return Document(real)


def _page_list(doc: Document, pages: Optional[List[int]], real: str, one_based: bool = False) -> List[int]:
    """The 0-based pages one call reads, within the document and the cap.

    ``pages`` is numbered from 1 for the registry tools (like the hosted API) and from 0 for the
    two local-only tools; the messages use the numbering the caller used.
    """
    count = doc.page_count
    first = 1 if one_based else 0
    if pages is None:
        if count > LIMITS.max_pages:
            raise ToolError(
                f"{real!r} has {count} pages, above the limit of {LIMITS.max_pages} "
                f"per call; pass pages ({first}-based) to read it in windows, or raise "
                f"{MAX_PAGES_ENV}"
            )
        return list(range(count))
    if not pages:
        raise ToolError(f"pages is empty; omit it for the whole document or list {first}-based page numbers")
    wrong = [p for p in pages if not isinstance(p, int) or isinstance(p, bool) or p < first or p >= count + first]
    if wrong:
        raise ToolError(
            f"pages {wrong} are outside this document: it has {count} pages, numbered {first} to {count - 1 + first}"
        )
    wanted = sorted({p - first for p in pages})
    if len(wanted) > LIMITS.max_pages:
        raise ToolError(
            f"{len(wanted)} pages asked for, above the limit of {LIMITS.max_pages} per call; "
            f"ask for fewer pages or raise {MAX_PAGES_ENV}"
        )
    return wanted


def _readable(tool: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
    """A PDFluent error as a message the agent reads.

    The server hides the text of an exception it did not expect, which is right
    for a bug and wrong for "this file is not a PDF": the agent can act on that,
    so it is raised as a `ToolError`, whose message reaches the client.
    """

    @functools.wraps(tool)
    async def wrapped(*args: Any, **kwargs: Any) -> T:
        try:
            return await tool(*args, **kwargs)
        except ENGINE_ERRORS as exc:
            raise ToolError(f"{type(exc).__name__}: {_without_paths(str(exc))}") from exc

    return wrapped


_ABSOLUTE_PATH = re.compile(r"(?<![\w:])(?:/[^\s'\"]+|[A-Za-z]:\\[^\s'\"]+)")


def _without_paths(message: str) -> str:
    """An engine message with every absolute path replaced by its last component."""
    return _ABSOLUTE_PATH.sub(lambda m: os.path.basename(m.group(0)) or "<path>", message)


def _cap_text(text: str) -> str:
    """``text`` within the output limit, with the cut stated at the end."""
    limit = LIMITS.max_output_chars
    if len(text) <= limit:
        return text
    return (
        text[:limit]
        + f"\n\n[truncated: {limit} of {len(text)} characters shown; the limit is "
        f"--max-output-chars ({MAX_OUTPUT_ENV}). Ask for fewer pages.]"
    )


def _cap_json(out: Dict[str, Any], key: str) -> Dict[str, Any]:
    """``out`` with the list under ``key`` shortened until the JSON fits.

    The cut is stated under ``truncated`` with how many entries were kept
    of how many there were, so the agent knows it has not seen everything.
    """
    limit = LIMITS.max_output_chars
    items = out[key]
    total = len(items)
    if len(json.dumps(out)) <= limit:
        return out
    kept = total
    while kept > 0 and len(json.dumps(out)) > limit:
        kept = max(0, min(kept - 1, int(kept * limit / max(1, len(json.dumps(out))))))
        out[key] = items[:kept]
        out["truncated"] = {"key": key, "kept": kept, "total": total, "limit": MAX_OUTPUT_ENV}
    return out


async def _in_thread(fn: Callable[..., T], *args: Any) -> T:
    """Run the engine off the event loop, so the session still answers pings."""
    return await anyio.to_thread.run_sync(fn, *args)


def _block(block: Any) -> Dict[str, Any]:
    """One block as the fields it carries, and none it does not."""
    out: Dict[str, Any] = {
        "kind": block.kind,
        "text": block.text,
        "page": block.page,
        "bbox": list(block.bbox),
        # Null where no model spoke about this block: unknown, not low.
        "confidence": block.confidence,
    }
    for name in ("level", "ordinal", "row", "column", "row_span", "column_span", "header"):
        value = getattr(block, name)
        if value is not None:
            out[name] = value
    if block.continues_previous:
        out["continues_previous"] = True
    return out


def _advice(advice: Any) -> Dict[str, Any]:
    return {
        "page": advice.page,
        "needs_vision": advice.needs_vision,
        "no_text_layer": advice.no_text_layer,
        "low_confidence_table": advice.low_confidence_table,
        "figure": advice.figure,
    }


def _tables(blocks: Sequence[Any]) -> List[Dict[str, Any]]:
    """Table cells, in reading order, as tables of rows.

    Cells arrive row by row; a cell at row 0, column 0 (or on another page)
    starts a new table. A spanning cell is placed at its first row and column
    and the covered cells stay empty, so every row has the table's width.
    """
    tables: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    cells: List[Any] = []

    def finish() -> None:
        if current is None or not cells:
            return
        height = max(c.row + (c.row_span or 1) for c in cells)
        width = max(c.column + (c.column_span or 1) for c in cells)
        rows = [["" for _ in range(width)] for _ in range(height)]
        header_rows = 0
        for c in cells:
            rows[c.row][c.column] = c.text
            if c.header:
                header_rows = max(header_rows, c.row + 1)
        current["rows"] = rows
        current["header_rows"] = header_rows
        tables.append(current)

    for b in blocks:
        if b.kind != "table_cell" or b.row is None or b.column is None:
            continue
        starts_new = (
            current is None
            or b.page != current["page"]
            or (b.row == 0 and b.column == 0)
        )
        if starts_new:
            finish()
            current = {"page": b.page}
            cells = []
        cells.append(b)
    finish()
    return tables


def _snippets(text: str, query: str, case_insensitive: bool = True) -> List[str]:
    """Up to SNIPPETS_PER_PAGE windows of ``text`` around ``query``, case-folded unless told not to."""
    folded, needle = (text.casefold(), query.casefold()) if case_insensitive else (text, query)
    out: List[str] = []
    start = 0
    while len(out) < SNIPPETS_PER_PAGE:
        at = folded.find(needle, start)
        if at < 0:
            break
        lo, hi = max(0, at - SNIPPET_RADIUS), min(len(text), at + len(needle) + SNIPPET_RADIUS)
        window = " ".join(text[lo:hi].split())
        out.append(("…" if lo > 0 else "") + window + ("…" if hi < len(text) else ""))
        start = at + len(needle)
    return out


def _metadata(real: str, spelled: str) -> Dict[str, Any]:
    """The document described, named as the caller spelled it."""
    # Opening defers the unlock, so a document that needs a password says so
    # at the first read, not in the constructor.
    try:
        doc = Document(real)
        info = doc.metadata
        fields = doc.get_form_fields()
        advice = doc.vision_advice()
    except PdfluentEncryptedError as exc:
        return {
            "path": spelled,
            "bytes": os.path.getsize(real),
            "encrypted": True,
            "needs_password": True,
            "detail": _without_paths(str(exc)),
        }
    out: Dict[str, Any] = {
        "path": spelled,
        "bytes": os.path.getsize(real),
        "pages": doc.page_count,
        "title": info.title,
        "author": info.author,
        "subject": info.subject,
        "created": info.creation_date,
        "modified": info.mod_date,
        "format": info.format,
        "encrypted": info.encryption is not None,
        "encryption": info.encryption,
        "has_forms": bool(fields),
        "form_fields": len(fields),
        "signatures": len(doc.signatures()),
        "bookmarks": len(doc.bookmarks),
        "pages_needing_vision": [a.page for a in advice if a.needs_vision],
    }
    return out


# -- tools ---------------------------------------------------------------------


@server.tool(annotations=READ_ONLY)
@_readable
async def extract_blocks(
    path: str,
    pages: Optional[List[int]] = None,
    include_furniture: bool = False,
    ctx: Context = None,  # type: ignore[assignment]
) -> Dict[str, Any]:
    """A local PDF as blocks, in reading order, with where each one came from.

    Each block has ``kind`` (paragraph, heading, list_item, table_cell, header,
    footer), ``text``, ``page`` (0-based), ``bbox`` ([x0, y0, x1, y1] in PDF
    points, origin bottom-left) and ``confidence``: the probability of the
    learned model that decided the block's kind, or null where no model did --
    null means unknown, not low. Headings carry ``level``, list items ``level``
    and ``ordinal``, table cells ``row``, ``column``, ``row_span``,
    ``column_span`` and ``header``.

    ``pages_needing_vision`` lists the pages in the window whose text layer is
    missing: nothing this returns for them is the page's content.

    Args:
        path: The PDF's absolute path on this machine.
        pages: The 0-based pages to return; omit for the whole document, up to
            the server's page limit.
        include_furniture: Keep running heads and page numbers (kinds header and
            footer); they are left out by default because they repeat on every
            page and crowd out the content.
    """
    roots = await _roots(ctx)
    real = _readable_path(path, roots)

    def work() -> Dict[str, Any]:
        doc = _open(real)
        wanted = _page_list(doc, pages, real)
        blocks = [
            _block(b)
            for b in doc.extract_blocks(pages=wanted)
            if include_furniture or b.kind not in ("header", "footer")
        ]
        window = set(wanted)
        needing = [a.page for a in doc.vision_advice() if a.needs_vision and a.page in window]
        return _cap_json({"blocks": blocks, "pages_needing_vision": needing}, "blocks")

    return await _in_thread(work)


@server.tool(annotations=READ_ONLY)
@_readable
async def vision_advice(path: str, ctx: Context = None) -> Dict[str, Any]:  # type: ignore[assignment]
    """Which pages of a local PDF are worth sending to a vision model, and why.

    ``advice`` holds one entry per page. ``needs_vision`` is true when any reason holds. Today
    only ``no_text_layer`` is measured -- the page draws ink but yields no text,
    as a scan does; ``low_confidence_table`` and ``figure`` are always false
    until the engine can measure them.

    Args:
        path: The PDF's absolute path on this machine.
    """
    roots = await _roots(ctx)
    real = _readable_path(path, roots)
    return await _in_thread(lambda: _cap_json({"advice": [_advice(a) for a in _open(real).vision_advice()]}, "advice"))


# -- entry point ---------------------------------------------------------------


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="pdfluent-mcp",
        description="MCP server over the PDFluent SDK, over stdio.",
    )
    parser.add_argument(
        "--root",
        action="append",
        default=[],
        metavar="DIR",
        help=f"a directory the server may read and write in; repeatable. Also {ROOTS_ENV} "
        f"({os.pathsep!r}-separated) and the client's MCP roots.",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        metavar="N",
        help=f"pages one call may read (default {DEFAULT_MAX_PAGES}; also {MAX_PAGES_ENV})",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=None,
        metavar="N",
        help=f"largest document the server opens (default {DEFAULT_MAX_BYTES}; also {MAX_BYTES_ENV})",
    )
    parser.add_argument(
        "--max-output-chars",
        type=int,
        default=None,
        metavar="N",
        help=f"characters one tool result may hold before it is cut and says so "
        f"(default {DEFAULT_MAX_OUTPUT_CHARS}; also {MAX_OUTPUT_ENV})",
    )
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    return parser.parse_args(list(argv))


def configure(argv: Sequence[str]) -> Limits:
    """Apply the command line on top of the environment; returns the limits."""
    args = _parse(argv)
    if args.version:
        from pdfluent_mcp import __version__

        print(f"pdfluent-mcp {__version__}")
        raise SystemExit(0)
    for root in args.root:
        real = _canonical(root)
        if not os.path.isdir(real):
            raise SystemExit(f"--root {root!r} is not a directory")
        if real not in LIMITS.roots:
            LIMITS.roots.append(real)
    if args.max_pages is not None:
        LIMITS.max_pages = _positive(str(args.max_pages), DEFAULT_MAX_PAGES, "--max-pages")
    if args.max_bytes is not None:
        LIMITS.max_bytes = _positive(str(args.max_bytes), DEFAULT_MAX_BYTES, "--max-bytes")
    if args.max_output_chars is not None:
        LIMITS.max_output_chars = _positive(str(args.max_output_chars), DEFAULT_MAX_OUTPUT_CHARS, "--max-output-chars")
    return LIMITS


# -- registry tools ------------------------------------------------------------
#
# One tool per hosted operation, under the registry's name, so that this server's tool list and
# the hosted /mcp route's list are the same for the same registry version (pdfluent_mcp/registry.py).
# Pages are numbered from 1 here, as in the hosted API. The two tools with no hosted counterpart,
# extract_blocks and vision_advice, stay as they were and number pages from 0.

Work = Callable[[str, str, Dict[str, Any], Dict[str, Any]], Any]


def _w_open(real: str, opts: Dict[str, Any]) -> Document:
    return Document(real, opts["password"]) if opts.get("password") else _open(real)


def _w_markdown(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    doc = _w_open(real, opts)
    wanted = _page_list(doc, opts.get("pages"), real, one_based=True)
    return _cap_text(doc.extract_markdown(pages=wanted, quality=opts.get("quality") or "fast"))


def _w_text(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    doc = _w_open(real, opts)
    parts = []
    for index in _page_list(doc, opts.get("pages"), real, one_based=True):
        parts.append(f"<!-- page {index + 1} -->\n{doc[index].extract_text().strip()}")
    return _cap_text("\n\n".join(parts))


def _w_tables(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    doc = _w_open(real, opts)
    wanted = _page_list(doc, opts.get("pages"), real, one_based=True)
    tables = _tables(doc.extract_blocks(pages=wanted))
    for t in tables:
        t["page"] += 1
    return _cap_json({"tables": tables}, "tables")


def _w_search(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    query = opts.get("query") or ""
    if not query.strip():
        raise ToolError("query is empty; pass the text to look for")
    if len(query) > MAX_QUERY_CHARS:
        raise ToolError(f"query is {len(query)} characters, above the limit of {MAX_QUERY_CHARS}")
    if opts.get("regex"):
        raise ToolError("regex search is not available in the local server yet; the hosted API has it")
    doc = _w_open(real, opts)
    # The engine's search ignores case. The hosted API matches case unless asked not to, so a
    # page the engine finds is kept only when the query is really there.
    fold = bool(opts.get("case_insensitive"))
    found = []
    for index in sorted(set(doc.search(query))):
        text = doc[index].extract_text()
        if fold or query in text:
            found.append(index)
    snippets = []
    for index in found[:SEARCH_SNIPPET_PAGES]:
        for text in _snippets(doc[index].extract_text(), query, fold):
            snippets.append({"page": index + 1, "text": text})
    limit = opts.get("limit")
    pages = [i + 1 for i in found]
    return _cap_json({"query": query, "pages": pages[:limit] if limit else pages, "snippets": snippets}, "snippets")


def _w_info(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    out = _metadata(real, spelled)
    if "pages_needing_vision" in out:
        out["pages_needing_vision"] = [p + 1 for p in out["pages_needing_vision"]]
    return out


def _w_fields(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    fields = [
        {"name": f.name, "type": f.field_type, "value": f.value, "page": None if f.page is None else f.page + 1}
        for f in _w_open(real, opts).get_form_fields()
    ]
    return _cap_json({"fields": fields}, "fields")


def _w_fill(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    values = opts.get("values") or {}
    if not values:
        raise ToolError("values is empty; pass at least one field name and value")
    if opts.get("flatten"):
        raise ToolError("flatten is not available in the local server yet; the hosted API has it")
    doc = _w_open(real, opts)
    known = {f.name for f in doc.get_form_fields()}
    done, unknown = [], []
    for name, value in values.items():
        if name not in known:
            unknown.append(name)
            continue
        if isinstance(value, list):
            ok = doc.set_multi_select(name, [str(v) for v in value])
        else:
            ok = doc.set_form_field(name, str(value))
        (done if ok else unknown).append(name)
    if not done:
        raise ToolError(
            f"none of the fields {unknown} exist in {spelled!r}; nothing was written. "
            f"The document's fields are {sorted(known)}"
        )
    _write_atomically(extra["output"], extra["target"], real, extra["overwrite"], doc.save)
    return {"written": extra["target"], "set": done, "unknown": unknown}


def _save_to(extra: Dict[str, Any], real: str, save: Callable[[str], None]) -> None:
    _write_atomically(extra["output"], extra["target"], real, extra["overwrite"], save)


def _save_bytes(extra: Dict[str, Any], real: str, data: bytes) -> None:
    def save(tmp: str) -> None:
        with open(tmp, "wb") as handle:
            handle.write(data)

    _save_to(extra, real, save)


def _refuse(what: str) -> "ToolError":
    return ToolError(f"{what} is not available in the local server yet; the hosted API has it")


def _w_partition(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    if opts.get("keep_furniture"):
        raise _refuse("keep_furniture")
    doc = _w_open(real, opts)
    wanted = _page_list(doc, opts.get("pages"), real, one_based=True)
    text = doc.extract_elements(pages=wanted, quality=opts.get("quality") or "fast")
    if len(text) > LIMITS.max_output_chars:
        raise ToolError(
            f"the result is larger than {LIMITS.max_output_chars} characters; "
            f"ask for fewer pages or raise {MAX_OUTPUT_ENV}"
        )
    return json.loads(text)


def _w_merge(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    if opts.get("bookmarks") not in (None, "concat"):
        raise _refuse(f"bookmarks={opts['bookmarks']}")
    import pdfluent

    _save_to(extra, real, lambda tmp: pdfluent.merge_pdfs(extra["reals"], tmp))
    return {"written": extra["target"], "inputs": len(extra["reals"])}


def _w_pages(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    doc = _w_open(real, opts)
    action, given = opts.get("action"), opts.get("pages")
    if action not in ("rotate", "delete", "extract", "reorder"):
        raise ToolError("action must be rotate, delete, extract or reorder")
    wanted = _page_list(doc, given, real, one_based=True)
    order = [p - 1 for p in given]
    count = doc.page_count
    if action == "rotate":
        degrees = opts.get("degrees") or 90
        if degrees not in (90, 180, 270):
            raise ToolError("degrees must be 90, 180 or 270")
        for index in wanted:
            doc[index].set_rotation((doc[index].rotation + degrees) % 360)
    elif action == "delete":
        if len(wanted) >= count:
            raise ToolError("that would delete every page")
        doc.delete_pages(wanted)
    else:
        if action == "reorder" and sorted(order) != list(range(count)):
            raise ToolError("reorder takes every page exactly once")
        # Document.select kept the pages but sorted them before the pdfluent release that fixes it (#1235); the
        # methods added in the same release are how this server tells the two apart.
        if order != sorted(set(order)) and not hasattr(Document, "split"):
            raise ToolError("extract and reorder in another order need a newer pdfluent than the one installed")
        doc.select(order)
    _save_to(extra, real, doc.save)
    return {"written": extra["target"], "pages": doc.page_count}


def _w_encrypt(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    if opts.get("permissions"):
        raise _refuse("permissions")
    if opts.get("cipher") not in (None, "aes256"):
        raise _refuse(f"cipher={opts['cipher']}")
    if not opts.get("user_password"):
        raise ToolError("user_password is needed in the local server; the hosted API also accepts an owner password alone")
    doc = _w_open(real, opts)
    user, owner = opts["user_password"], opts.get("owner_password") or None
    _save_to(extra, real, lambda tmp: doc.encrypt(tmp, user, owner))
    return {"written": extra["target"]}


def _w_decrypt(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    import pdfluent

    if not opts.get("password"):
        raise ToolError("password is needed to decrypt")
    _save_to(extra, real, lambda tmp: pdfluent.decrypt_pdf(real, tmp, opts["password"]))
    return {"written": extra["target"]}


def _w_redact(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    for name in ("regex", "case_sensitive"):
        if opts.get(name):
            raise _refuse(name)
    if opts.get("regions"):
        raise _refuse("regions")
    terms = [t for t in (opts.get("terms") or []) if t]
    if not terms:
        raise ToolError("terms is empty; pass the texts to remove")
    doc = _w_open(real, opts)
    wanted = _page_list(doc, opts.get("pages"), real, one_based=True) if opts.get("pages") else [None]
    removed = 0
    for term in terms:
        for index in wanted:
            removed += doc.redact_text(term, index).areas_redacted
    _save_to(extra, real, doc.save)
    return {"written": extra["target"], "areas_redacted": removed}


def _w_flatten(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    doc = _w_open(real, opts)
    doc.bake(annots=opts.get("annotations", True), widgets=opts.get("forms", True))
    _save_to(extra, real, doc.save)
    return {"written": extra["target"]}


def _w_metadata(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    doc = _w_open(real, opts)
    meta = doc.metadata
    merged = {"title": meta.title, "author": meta.author, "subject": meta.subject, "keywords": meta.keywords}
    for key in ("title", "author", "subject"):
        if opts.get(key) is not None:
            merged[key] = opts[key]
    if opts.get("keywords") is not None:
        merged["keywords"] = ", ".join(opts["keywords"])
    doc.set_metadata({k: v for k, v in merged.items() if v is not None})
    _save_to(extra, real, doc.save)
    return {"written": extra["target"], **{k: v for k, v in merged.items() if v is not None}}


def _w_compress(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    if opts.get("preset") not in (None, "strict"):
        raise _refuse(f"preset={opts['preset']}")
    doc = _w_open(real, opts)
    _save_to(extra, real, lambda tmp: doc.ez_save(tmp, garbage=4, deflate=True))
    return {"written": extra["target"], "bytes_in": os.path.getsize(real), "bytes_out": os.path.getsize(extra["target"])}


def _zip_to(extra: Dict[str, Any], real: str, entries: List[Any]) -> None:
    import zipfile

    def save(tmp: str) -> None:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in entries:
                z.writestr(name, data)

    _save_to(extra, real, save)


def _w_images(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    doc = _w_open(real, opts)
    entries, manifest = [], []
    for index in _page_list(doc, opts.get("pages"), real, one_based=True):
        for image in doc[index].get_images(full=True):
            got = doc.extract_image(image[0])
            name = f"page-{index + 1}-image-{image[0]}.{got['ext']}"
            entries.append((name, got["image"]))
            manifest.append({"file": name, "page": index + 1, "width": got["width"], "height": got["height"]})
    entries.append(("manifest.json", json.dumps({"images": manifest})))
    _zip_to(extra, real, entries)
    return {"written": extra["target"], "images": len(manifest)}


def _w_to_images(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    dpi, fmt = opts.get("dpi", 150), opts.get("format") or "png"
    if not 36 <= dpi <= 300:
        raise ToolError("dpi must be from 36 to 300")
    if fmt not in ("png", "jpeg"):
        raise ToolError("format must be png or jpeg")
    doc = _w_open(real, opts)
    entries = [
        (f"page-{i + 1}.{'jpg' if fmt == 'jpeg' else fmt}", doc[i].get_pixmap(dpi=dpi).tobytes(fmt))
        for i in _page_list(doc, opts.get("pages"), real, one_based=True)
    ]
    _zip_to(extra, real, entries)
    return {"written": extra["target"], "images": len(entries)}


def _w_pdfa(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    import pdfluent

    if opts.get("profile") not in (None, "a2b"):
        raise _refuse(f"profile={opts['profile']}")
    report = pdfluent.validate_pdfa(real)
    return _cap_json(
        {
            "compliant": report.is_compliant,
            "level": report.pdfa_level,
            "errors": report.error_count,
            "warnings": report.warning_count,
            "issues": [
                {"rule": i.rule, "severity": i.severity, "message": i.message, "location": i.location}
                for i in report.issues
            ],
        },
        "issues",
    )


def _need(doc: Any, method: str) -> Callable[..., Any]:
    """A Document method added after pdfluent 1.4.0, or a message that says so."""
    found = getattr(doc, method, None)
    if found is None:
        raise ToolError(f"this tool needs a newer pdfluent than the one installed (Document.{method} is missing)")
    return found


def _w_split(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    parts = _need(_w_open(real, opts), "split")(opts.get("ranges"))
    _zip_to(extra, real, [(f"part-{i + 1:03}.pdf", data) for i, data in enumerate(parts)])
    return {"written": extra["target"], "parts": len(parts)}


def _w_watermark(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    color = opts.get("color")
    data = _need(_w_open(real, opts), "watermark")(
        opts.get("text") or "",
        font_size=opts.get("font_size", 48.0),
        opacity=opts.get("opacity", 0.3),
        rotation=opts.get("rotation", 45.0),
        color=tuple(color) if color else None,
        background=bool(opts.get("background")),
    )
    _save_bytes(extra, real, data)
    return {"written": extra["target"]}


def _w_replace_text(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    data, report = _need(_w_open(real, opts), "replace_text")(opts.get("replacements") or [])
    _save_bytes(extra, real, data)
    return {"written": extra["target"], **report}


def _w_forms_export(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    data = _need(_w_open(real, opts), "export_form_data")(opts.get("format") or "xfdf")
    _save_bytes(extra, real, data)
    return {"written": extra["target"], "bytes": len(data)}


def _w_forms_import(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    if os.path.getsize(extra["reals"][1]) > LIMITS.max_bytes:
        raise ToolError(f"the data file is larger than {LIMITS.max_bytes} bytes")
    with open(extra["reals"][1], "rb") as handle:
        form_data = handle.read()
    data = _need(_w_open(real, opts), "import_form_data")(form_data, opts.get("format") or "xfdf")
    _save_bytes(extra, real, data)
    return {"written": extra["target"]}


def _w_xfa_flatten(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    _save_bytes(extra, real, _need(_w_open(real, opts), "flatten_xfa")())
    return {"written": extra["target"]}


def _w_to_xlsx(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    _save_bytes(extra, real, _need(_w_open(real, opts), "to_xlsx")())
    return {"written": extra["target"]}


def _w_to_pptx(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    _save_bytes(extra, real, _need(_w_open(real, opts), "to_pptx")())
    return {"written": extra["target"]}


def _w_pdfa_convert(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    data, verdict = _need(_w_open(real, opts), "convert_to_pdfa")(opts.get("profile") or "a2b")
    _save_bytes(extra, real, data)
    return {"written": extra["target"], **verdict}


def _w_pdfua(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    return _cap_json(_need(_w_open(real, opts), "check_pdfua")(), "violations")


def _w_zugferd(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
    data = _need(_w_open(real, opts), "attach_zugferd")(opts.get("invoice") or {}, bool(opts.get("pdfa3", True)))
    _save_bytes(extra, real, data)
    return {"written": extra["target"]}


def _w_registry_binding(binding: Callable[[Any, Dict[str, Any]], Dict[str, Any]]) -> Work:
    def work(real: str, spelled: str, opts: Dict[str, Any], extra: Dict[str, Any]) -> Any:
        return binding(_w_open(real, opts), opts)

    return work


WORK: Dict[str, Work] = {
    "extract_markdown": _w_markdown,
    "extract_text": _w_text,
    "extract_tables": _w_tables,
    "search": _w_search,
    "info": _w_info,
    "forms_fields": _w_fields,
    "forms_fill": _w_fill,
    "partition": _w_partition,
    "pdf_merge": _w_merge,
    "pdf_pages": _w_pages,
    "pdf_encrypt": _w_encrypt,
    "pdf_decrypt": _w_decrypt,
    "pdf_redact": _w_redact,
    "pdf_flatten": _w_flatten,
    "pdf_metadata": _w_metadata,
    "pdf_compress": _w_compress,
    "extract_images": _w_images,
    "convert_to_images": _w_to_images,
    "pdfa_validate": _w_pdfa,
    "pdf_split": _w_split,
    "pdf_watermark": _w_watermark,
    "pdf_replace_text": _w_replace_text,
    "forms_export": _w_forms_export,
    "forms_import": _w_forms_import,
    "forms_xfa_flatten": _w_xfa_flatten,
    "convert_to_xlsx": _w_to_xlsx,
    "convert_to_pptx": _w_to_pptx,
    "pdfa_convert": _w_pdfa_convert,
    "pdfua_check": _w_pdfua,
    "zugferd_create": _w_zugferd,
    **{name: _w_registry_binding(fn) for name, fn in registry.BINDINGS.items()},
}

# Local-only arguments next to `files` and `options`: where a tool that writes puts its file.
WRITES = registry.WRITES


def _hosted_client() -> "Optional[hosted.HostedClient]":
    """The hosted API client when PDFLUENT_API_KEY is set, read at call time."""
    return hosted.HostedClient.from_env()


def _run_hosted(
    client: "hosted.HostedClient",
    op: Dict[str, Any],
    reals: List[str],
    opts: Dict[str, Any],
    output: Optional[str],
    overwrite: bool,
    roots: Sequence[str],
) -> Any:
    """Run a tool without a local binding on the hosted API. Results come back as the tool's result;
    a file result is written to `output` under the same fence as the local tools."""
    blobs: List[bytes] = []
    for real in reals:
        with open(real, "rb") as handle:
            blobs.append(handle.read())
    try:
        res = client.call(op, blobs, opts)
    except hosted.HostedError as e:
        raise ToolError(str(e)) from None
    kind = op["output"]
    if kind == "json":
        data = json.loads(res.body)
        # A top-level array would reach the client as one content item per element; keep one result.
        return data if isinstance(data, dict) else {"elements": data}
    if kind in ("text", "markdown"):
        return res.body.decode("utf-8", errors="replace")
    if not output:
        raise ToolError("output is missing; pass the path of the file to write")
    target = _writable_path(output, roots, reals[0], overwrite)
    _save_bytes({"target": target, "overwrite": overwrite, "output": output}, reals[0], res.body)
    return {"written": target, "credits": res.credits}


def _registry_tool(name: str) -> Callable[..., Awaitable[Any]]:
    op = registry.OPERATIONS[name]
    limits = op["limits"]
    work_fn = WORK.get(name)

    @_readable
    async def run(
        files: List[str],
        options: Optional[Dict[str, Any]] = None,
        output: Optional[str] = None,
        overwrite: bool = False,
        ctx: Context = None,  # type: ignore[assignment]
    ) -> Any:
        hosted = _hosted_client() if work_fn is None else None
        unavailable = work_fn is None and hosted is None
        if not unavailable and not limits["min_files"] <= len(files) <= limits["max_files"]:
            raise ToolError(
                f"{name} takes {limits['min_files']} to {limits['max_files']} files, not {len(files)}"
            )
        roots = await _roots(ctx)
        reals = [_readable_path(p, roots) for p in files]
        if unavailable:
            # The fence comes first: a tool that is not implemented here still refuses a path outside the roots, or an
            # output that exists, so its answer never depends on whether the path was legal (#1453).
            if name in WRITES and output and reals:
                _writable_path(output, roots, reals[0], overwrite)
            raise ToolError(
                f"{name} is not available in the local server yet; the hosted API has it "
                "(https://pdfluent.com/docs/api). Set PDFLUENT_API_KEY to run it there."
            )
        if hosted is not None:
            opts = options or {}

            def hosted_work() -> Any:
                return _run_hosted(hosted, op, reals, opts, output, overwrite, roots)

            return await _in_thread(hosted_work)
        extra: Dict[str, Any] = {}
        if name in WRITES:
            if not output:
                raise ToolError("output is missing; pass the path of the file to write")
            extra = {
                "output": output,
                "overwrite": overwrite,
                "reals": reals,
                "target": _writable_path(output, roots, reals[0], overwrite),
            }
        opts = options or {}

        def work() -> Any:
            out = work_fn(reals[0], files[0], opts, extra)
            if not isinstance(out, str) and len(json.dumps(out)) > LIMITS.max_output_chars:
                raise ToolError(
                    f"the result is larger than {LIMITS.max_output_chars} characters; "
                    f"ask for fewer pages or raise {MAX_OUTPUT_ENV}"
                )
            return out

        return await _in_thread(work)

    run.__name__ = name
    return run


REMOVED_IN = "0.4.0"

# The four tools that kept their name in 0.3.0 and changed their arguments. For one release they
# also take the 0.2 arguments, mapped onto the new ones; both are removed in 0.4.0.
LEGACY_ARGUMENT_TOOLS = ("extract_markdown", "extract_text", "extract_tables", "search")
_LEGACY_ARGUMENT_NOTE = (
    f" DEPRECATED: the 0.2 arguments `path`, `pages` (numbered from 0), `quality` and `query` are "
    f"still accepted and removed in {REMOVED_IN}; pass `files` and `options` instead."
)


def _with_legacy_arguments(name: str, target: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """`target` (a registry tool) that also answers to the 0.2 arguments of the tool of this name."""

    async def run(
        files: Optional[List[str]] = None,
        options: Optional[Dict[str, Any]] = None,
        output: Optional[str] = None,
        overwrite: bool = False,
        path: Optional[str] = None,
        pages: Optional[List[int]] = None,
        quality: Optional[str] = None,
        query: Optional[str] = None,
        ctx: Context = None,  # type: ignore[assignment]
    ) -> Any:
        legacy = {k: v for k, v in (("path", path), ("pages", pages), ("quality", quality), ("query", query)) if v is not None}
        if not legacy:
            return await target(files=files, options=options, output=output, overwrite=overwrite, ctx=ctx)
        if files is not None:
            raise ToolError(f"{name}: pass `files` or the deprecated `path`, not both")
        if path is None:
            raise ToolError(f"{name}: the deprecated arguments need `path`")
        allowed = {"extract_markdown": {"path", "pages", "quality"}, "extract_text": {"path", "pages"},
                   "extract_tables": {"path", "pages"}, "search": {"path", "query"}}[name]
        extra = sorted(set(legacy) - allowed)
        if extra:
            raise ToolError(f"{name} has no 0.2 argument {extra[0]}")
        opts = dict(options or {})
        clash = sorted((set(legacy) - {"path"}) & set(opts))
        if clash:
            raise ToolError(f"{name}: {clash[0]} is given both as a 0.2 argument and in options")
        if pages is not None:
            # 0.2 numbered pages from 0; page 0 of 0.2 is page 1 now.
            opts["pages"] = [p + 1 if isinstance(p, int) and not isinstance(p, bool) else p for p in pages]
        if quality is not None:
            opts["quality"] = quality
        if query is not None:
            opts["query"] = query
            # 0.2 search always ignored case; keep that for callers of the old arguments.
            opts.setdefault("case_insensitive", True)
        return await target(files=[path], options=opts or None, output=output, overwrite=overwrite, ctx=ctx)

    run.__name__ = name
    return run


def _register_registry_tools() -> None:
    for tool in registry.registered_tools():
        name = tool["name"]
        annotations = ToolAnnotations(
            read_only_hint=tool["annotations"]["readOnlyHint"],
            destructive_hint=tool["annotations"]["destructiveHint"],
            idempotent_hint=tool["annotations"]["idempotentHint"],
            open_world_hint=tool["annotations"]["openWorldHint"],
        )
        fn = _registry_tool(name)
        description = registry.local_description(tool, name in WRITES)
        if name in LEGACY_ARGUMENT_TOOLS:
            fn = _with_legacy_arguments(name, fn)
            description += _LEGACY_ARGUMENT_NOTE
        server.add_tool(
            fn,
            name=name,
            title=tool["title"],
            description=description,
            annotations=annotations,
            structured_output=False,
        )
        # The schema the hosted route publishes, with `files` as local paths.
        server._tool_manager.get_tool(name).parameters = registry.local_schema(tool, name in WRITES)


_register_registry_tools()


# -- deprecated aliases ----------------------------------------------------------
#
# The three 0.2.x tools that 0.3.0 renamed keep answering to their old names, with their old
# arguments, for one release. Each calls the new tool, so it has the new tool's behaviour (pages
# numbered from 1, case-sensitive search, ...), and its description says so. They go in 0.4.0.

DEPRECATED_ALIASES: Dict[str, str] = {
    "get_metadata": "info",
    "list_form_fields": "forms_fields",
    "fill_form": "forms_fill",
}


def _deprecation(old: str, new: str) -> str:
    return (
        f"DEPRECATED: `{old}` is the 0.2 name of `{new}` and is removed in {REMOVED_IN}; call `{new}` "
        f"(arguments `files` and `options`). This alias calls `{new}` and returns what it returns, "
        "so page numbers start at 1."
    )


async def get_metadata(path: str, ctx: Context = None) -> Any:  # type: ignore[assignment]
    return await _registry_tool("info")(files=[path], ctx=ctx)


async def list_form_fields(path: str, ctx: Context = None) -> Any:  # type: ignore[assignment]
    return await _registry_tool("forms_fields")(files=[path], ctx=ctx)


async def fill_form(  # type: ignore[no-untyped-def]
    path: str,
    values: Dict[str, Union[str, List[str]]],
    out_path: str,
    overwrite: bool = False,
    ctx: Context = None,  # type: ignore[assignment]
) -> Any:
    if not values:
        raise ToolError("values is empty; pass at least one field name and value")
    return await _registry_tool("forms_fill")(
        files=[path], options={"values": values}, output=out_path, overwrite=overwrite, ctx=ctx
    )


def _register_deprecated_aliases() -> None:
    for old, fn in (("get_metadata", get_metadata), ("list_form_fields", list_form_fields), ("fill_form", fill_form)):
        new = DEPRECATED_ALIASES[old]
        target = next(t for t in registry.TOOLS if t["name"] == new)
        server.add_tool(
            fn,
            name=old,
            title=f"{target['title']} (deprecated name)",
            description=_deprecation(old, new),
            annotations=WRITES_A_FILE if new in WRITES else READ_ONLY,
            structured_output=False,
        )


_register_deprecated_aliases()


def main(argv: Optional[Sequence[str]] = None) -> None:
    """Run the server over stdio, which is how every MCP client starts it."""
    configure(sys.argv[1:] if argv is None else argv)
    if not LIMITS.roots:
        # Not fatal: a client may offer roots after the handshake. Said once,
        # on stderr, where a client's log shows it.
        print(
            f"pdfluent-mcp: no --root and no {ROOTS_ENV}; only the client's MCP roots "
            "will be readable",
            file=sys.stderr,
        )
    server.run("stdio")


if __name__ == "__main__":
    main()
