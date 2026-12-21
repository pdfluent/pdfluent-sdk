"""The registry-driven tools: the local server lists what the hosted /mcp route lists.

`pdfluent_mcp/tools.json` is the hosted route's `tools/list` for one registry version (a test in
crates/pdfluent-ops fails when the file is not what the generator prints). The local server must
list every one of those tools, with the same title, annotations and options schema; only `files`
differs, because here it is a list of local paths.
"""

import os

import pdfluent
import pytest

from pdfluent_mcp import registry
from pdfluent_mcp.server import DEPRECATED_ALIASES
from test_server import ACROFORM_PDF, ALL_TOOLS, FIXTURES, ROOT, STRUCTURED_PDF, _call, _error, _payload, _session



def _raw(tool, arguments, **kwargs):
    """A call exactly as given: test_server._call would translate an old name to the new tool."""

    async def body(session):
        return await session.call_tool(tool, arguments)

    return _session(body, **kwargs)


def _listed():
    async def body(session):
        return await session.list_tools()

    return {t.name: t for t in _session(body, args=ROOT).tools}


def test_every_hosted_tool_is_listed_with_the_same_title_annotations_and_options():
    listed = _listed()
    for tool in registry.registered_tools():
        name = tool["name"]
        assert name in listed, f"{name} is hosted but not local"
        got = listed[name]
        assert got.title == tool["title"], name
        assert got.input_schema["properties"]["options"] == tool["inputSchema"]["properties"]["options"], name
        extra_required = ["output"] if name in registry.WRITES else []
        assert got.input_schema["required"] == tool["inputSchema"]["required"] + extra_required, name
        hints = tool["annotations"]
        assert got.annotations.read_only_hint == hints["readOnlyHint"], name
        assert got.annotations.destructive_hint == hints["destructiveHint"], name
        if name in registry.WRITES:
            assert {"output", "overwrite"} <= set(got.input_schema["properties"]), "a tool that writes takes a path"
            assert "output" in got.input_schema["required"]
        files = got.input_schema["properties"]["files"]
        assert files["items"] == {"type": "string"}, "files are local paths here"
        assert files["minItems"] == tool["inputSchema"]["properties"]["files"]["minItems"], name
        assert files["maxItems"] == tool["inputSchema"]["properties"]["files"]["maxItems"], name
        assert "base64" not in got.description, name


def test_the_local_list_is_the_hosted_list_plus_the_two_local_only_tools():
    listed = _listed()
    assert set(listed) == {t["name"] for t in registry.registered_tools()} | {"extract_blocks", "vision_advice"} | set(DEPRECATED_ALIASES)
    # The hosted-only render integrations are in the registry and deliberately not offered locally.
    assert registry.NOT_OFFERED == {"convert_html", "convert_url", "convert_email", "convert_template", "convert_office", "pdf_sign"}
    sync_only = {op["tool"] for op in registry.REGISTRY["operations"] if op["sync_only"]}
    assert registry.NOT_OFFERED <= {t["name"] for t in registry.TOOLS} | sync_only
    assert sync_only == {"pdf_sign"}, "an operation that takes a certificate is in no tool list, here or hosted"
    assert not registry.NOT_OFFERED & set(listed)
    assert set(ALL_TOOLS) <= set(listed)


def test_the_shipped_files_agree_with_each_other():
    # The synchronous-only operations (pdf_sign takes a certificate) are in the registry and in no tool list.
    offered = [op["tool"] for op in registry.REGISTRY["operations"] if not op["sync_only"]]
    assert [t["name"] for t in registry.TOOLS] == offered
    assert [op["tool"] for op in registry.REGISTRY["operations"] if op["sync_only"]] == ["pdf_sign"]
    for tool in registry.TOOLS:
        assert tool["inputSchema"]["properties"]["options"] == registry.OPERATIONS[tool["name"]]["options_schema"]


def test_every_binding_is_a_registry_tool_and_calls_something_the_wheel_has():
    assert set(registry.BINDINGS) == set(registry.BINDING_CALLS)
    for name, calls in registry.BINDING_CALLS.items():
        assert name in registry.OPERATIONS
        for attribute in calls:
            assert hasattr(pdfluent.Document, attribute), f"{name} calls Document.{attribute}, which is gone"


def test_info_describes_a_document():
    out = _payload(_call("info", {"files": [STRUCTURED_PDF]}, args=ROOT))
    assert out["pages"] == 2
    assert set(out) >= {"title", "author", "has_forms", "encrypted"}


def test_forms_fields_lists_the_fields_of_a_form():
    out = _payload(_call("forms_fields", {"files": [ACROFORM_PDF]}, args=ROOT))
    assert out["fields"], out
    assert all({"name", "type", "value", "page"} <= set(f) for f in out["fields"])
    assert _payload(_call("forms_fields", {"files": [STRUCTURED_PDF]}, args=ROOT))["fields"] == []


def test_signatures_verify_reports_an_unsigned_document_as_having_none():
    assert _payload(_call("signatures_verify", {"files": [STRUCTURED_PDF]}, args=ROOT))["signatures"] == []


def test_extract_chunks_numbers_pages_from_one_like_the_hosted_api():
    first = _payload(_call("extract_chunks", {"files": [STRUCTURED_PDF], "options": {"pages": [1]}}, args=ROOT))
    second = _payload(_call("extract_chunks", {"files": [STRUCTURED_PDF], "options": {"pages": [2]}}, args=ROOT))
    assert first["chunks"] and second["chunks"]
    assert first != second, "page 1 and page 2 are different pages"


def test_a_pdfluent_without_the_method_a_tool_needs_says_so():
    from pdfluent_mcp import server
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError, match="newer pdfluent"):
        server._need(object(), "split")
    assert server._need(pdfluent.Document(STRUCTURED_PDF), "extract_chunks")


def test_the_file_count_follows_the_registry_limits():
    message = _error(_call("info", {"files": [STRUCTURED_PDF, ACROFORM_PDF]}, args=ROOT))
    assert "takes 1 to 1 files, not 2" in message


def test_a_path_outside_the_roots_is_refused_like_the_hand_written_tools_refuse_it(tmp_path):
    outside = tmp_path / "x.pdf"
    outside.write_bytes(open(STRUCTURED_PDF, "rb").read())
    message = _error(_call("info", {"files": [str(outside)]}, args=ROOT))
    assert "outside" in message or "allowed" in message, message
    assert _error(_call("info", {"files": [str(outside)]}, args=()))  # and no roots reads nothing


def test_every_0_2_name_still_resolves_and_the_renamed_ones_say_they_are_deprecated():
    listed = _listed()
    # The nine tools of 0.2.0.
    for old in ("extract_markdown", "extract_text", "extract_tables", "extract_blocks", "get_metadata",
                "search", "list_form_fields", "fill_form", "vision_advice"):
        assert old in listed, f"{old} no longer resolves"
    for old, new in (("get_metadata", "info"), ("list_form_fields", "forms_fields"), ("fill_form", "forms_fill")):
        description = listed[old].description
        assert "DEPRECATED" in description and f"`{new}`" in description and "0.4.0" in description, old
    assert "DEPRECATED" not in listed["info"].description


def test_the_deprecated_names_call_the_new_tools_with_their_old_arguments(tmp_path):
    meta = _raw("get_metadata", {"path": STRUCTURED_PDF}, args=ROOT)
    assert not meta.is_error, meta.content
    assert _payload(meta) == _payload(_call("info", {"files": [STRUCTURED_PDF]}, args=ROOT))

    fields = _raw("list_form_fields", {"path": ACROFORM_PDF}, args=ROOT)
    assert not fields.is_error, fields.content
    assert _payload(fields) == _payload(_call("forms_fields", {"files": [ACROFORM_PDF]}, args=ROOT))

    args = (*ROOT, "--root", str(tmp_path))
    old_out, new_out = tmp_path / "old.pdf", tmp_path / "new.pdf"
    values = {"Email": "a@b.test"}
    filled = _raw("fill_form", {"path": ACROFORM_PDF, "values": values, "out_path": str(old_out)}, args=args)
    assert not filled.is_error, filled.content
    new = _call("forms_fill", {"files": [ACROFORM_PDF], "options": {"values": values}, "output": str(new_out)}, args=args)
    assert not new.is_error, new.content
    assert old_out.read_bytes()[:4] == b"%PDF" and old_out.stat().st_size == new_out.stat().st_size


def test_a_deprecated_name_keeps_the_fences_of_the_tool_it_calls(tmp_path):
    outside = tmp_path / "x.pdf"
    outside.write_bytes(open(STRUCTURED_PDF, "rb").read())
    assert _error(_raw("get_metadata", {"path": str(outside)}, args=ROOT))
    assert "values is empty" in _error(_raw("fill_form", {"path": ACROFORM_PDF, "values": {}, "out_path": "/x.pdf"}, args=ROOT))
    # An output outside the roots is refused, as for forms_fill.
    assert _error(_raw("fill_form", {"path": ACROFORM_PDF, "values": {"a": "b"}, "out_path": str(tmp_path / "o.pdf")}, args=ROOT))


def _same(old_tool, old_args, new_args):
    old = _raw(old_tool, old_args, args=ROOT)
    new = _raw(old_tool, new_args, args=ROOT)
    assert not old.is_error, old.content
    assert not new.is_error, new.content
    assert old.content[0].text == new.content[0].text
    return old.content[0].text


def test_extract_markdown_still_takes_path_pages_from_zero_and_quality():
    text = _same("extract_markdown", {"path": STRUCTURED_PDF, "pages": [1], "quality": "fast"},
                 {"files": [STRUCTURED_PDF], "options": {"pages": [2], "quality": "fast"}})
    assert "| Band |" in text and "Safety rules" not in text, "0.2 page 1 is the second page"
    assert _same("extract_markdown", {"path": STRUCTURED_PDF}, {"files": [STRUCTURED_PDF]})


def test_extract_text_still_takes_path_and_pages_from_zero():
    text = _same("extract_text", {"path": STRUCTURED_PDF, "pages": [0]},
                 {"files": [STRUCTURED_PDF], "options": {"pages": [1]}})
    assert text.startswith("<!-- page 1 -->")


def test_extract_tables_still_takes_path_and_pages_from_zero():
    text = _same("extract_tables", {"path": STRUCTURED_PDF, "pages": [0, 1]},
                 {"files": [STRUCTURED_PDF], "options": {"pages": [1, 2]}})
    assert "tables" in text


def test_search_still_takes_path_and_query_and_still_ignores_case():
    text = _same("search", {"path": STRUCTURED_PDF, "query": "safety"},
                 {"files": [STRUCTURED_PDF], "options": {"query": "safety", "case_insensitive": True}})
    assert "Safety" in text, "0.2 search ignored case, so a lower-case query finds the heading"
    # The new arguments are unchanged: case-sensitive unless told otherwise.
    strict = _raw("search", {"files": [STRUCTURED_PDF], "options": {"query": "safety"}}, args=ROOT)
    assert "Safety" not in strict.content[0].text


def test_the_0_2_arguments_are_refused_when_mixed_with_the_new_ones_or_unknown_for_the_tool():
    both = _raw("extract_text", {"path": STRUCTURED_PDF, "files": [STRUCTURED_PDF]}, args=ROOT)
    assert "not both" in _error(both)
    clash = _raw("extract_text", {"path": STRUCTURED_PDF, "pages": [0], "options": {"pages": [1]}}, args=ROOT)
    assert "both as a 0.2 argument and in options" in _error(clash)
    assert "no 0.2 argument" in _error(_raw("extract_text", {"path": STRUCTURED_PDF, "query": "x"}, args=ROOT))
    assert "page" in _error(_raw("extract_text", {"path": STRUCTURED_PDF, "pages": [-1]}, args=ROOT)).lower()
    outside = _raw("extract_text", {"path": "/etc/hosts"}, args=ROOT)
    assert _error(outside), "the fence applies to the 0.2 argument too"


def test_the_four_tools_say_their_0_2_arguments_are_deprecated_and_the_hosted_schema_is_unchanged():
    listed = _listed()
    for name in ("extract_markdown", "extract_text", "extract_tables", "search"):
        assert "DEPRECATED" in listed[name].description and "0.4.0" in listed[name].description, name
        assert "path" not in listed[name].input_schema["properties"], "the listed schema stays the hosted one"
    assert "DEPRECATED" not in listed["partition"].description


def test_pages_are_numbered_from_one_and_page_zero_is_refused():
    text = _error(_call("extract_text", {"files": [STRUCTURED_PDF], "options": {"pages": [0]}}, args=ROOT))
    assert "[0]" in text and "numbered 1 to 2" in text
    ok = _call("extract_text", {"files": [STRUCTURED_PDF], "options": {"pages": [1]}}, args=ROOT)
    assert not ok.is_error and ok.content[0].text.startswith("<!-- page 1 -->")


def test_what_the_local_server_cannot_do_yet_is_refused_by_name_not_ignored():
    regex = _error(_call("search", {"files": [STRUCTURED_PDF], "options": {"query": "Sa.ety", "regex": True}}, args=ROOT))
    assert "regex" in regex and "hosted API" in regex
    flat = _error(_call("forms_fill", {"files": [ACROFORM_PDF], "output": "/x.pdf",
                                       "options": {"values": {"a": "b"}, "flatten": True}}, args=ROOT))
    assert "hosted API" in flat or "outside" in flat


def test_forms_fill_needs_an_output_path(tmp_path):
    text = _error(_call("forms_fill", {"files": [ACROFORM_PDF], "options": {"values": {"a": "b"}}}, args=ROOT))
    assert "output is missing" in text
