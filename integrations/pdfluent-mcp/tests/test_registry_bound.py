"""One test per registry tool the local server runs, on a real fixture, and the way the others refuse.

Each tool that writes takes an `output` path inside the allowed roots; the tests read the written
file back with the SDK, not with the tool that wrote it.
"""

import json
import os
import zipfile

import pdfluent
import pytest

from pdfluent_mcp import registry, server
from test_server import ACROFORM_PDF, FIXTURES, MULTI_PAGE_PDF, ROOT, STRUCTURED_PDF, _call, _error, _payload

REPO_FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "fixtures")
KNOWN_IMAGES_PDF = os.path.join(REPO_FIXTURES, "known-images.pdf")


def _args(tmp_path):
    return (*ROOT, "--root", REPO_FIXTURES, "--root", str(tmp_path))


def _write(tool, tmp_path, files, options=None, name="out.pdf", **extra):
    out = str(tmp_path / name)
    arguments = {"files": files, "output": out, **extra}
    if options is not None:
        arguments["options"] = options
    result = _call(tool, arguments, args=_args(tmp_path))
    return result, out


def _text(path):
    doc = pdfluent.Document(path)
    return "\n".join(doc[i].get_text() for i in range(doc.page_count))


def test_search_matches_case_unless_told_not_to():
    def pages(query, **options):
        out = _payload(_call("search", {"files": [STRUCTURED_PDF], "options": {"query": query, **options}}, args=ROOT))
        return out["pages"], out["snippets"]

    assert pages("Safety")[0] == [1]
    assert pages("SAFETY")[0] == [], "the hosted API matches case by default"
    folded_pages, snippets = pages("SAFETY", case_insensitive=True)
    assert folded_pages == [1] and snippets and "safety" in snippets[0]["text"].lower()
    exact_pages, exact_snippets = pages("Safety")
    assert all("Safety" in s["text"] for s in exact_snippets)


def test_partition_returns_the_typed_elements():
    out = _payload(_call("partition", {"files": [STRUCTURED_PDF]}, args=ROOT))
    assert out["elements"][0]["type"] == "title" and out["elements"][0]["text"] == "Safety rules"
    assert out["elements"][0]["page_number"] == 1
    assert "keep_furniture" in _error(_call("partition", {"files": [STRUCTURED_PDF], "options": {"keep_furniture": True}}, args=ROOT))


def test_pdf_merge_joins_the_files_in_order(tmp_path):
    result, out = _write("pdf_merge", tmp_path, [STRUCTURED_PDF, ACROFORM_PDF])
    assert not result.is_error, result.content
    assert pdfluent.Document(out).page_count == pdfluent.Document(STRUCTURED_PDF).page_count + pdfluent.Document(ACROFORM_PDF).page_count
    # Reading the text of a merged file trips a debug assertion in the engine's text device (see the
    # issue filed with this change), so the order is checked by page size: the inputs differ.
    sizes = [pdfluent.Document(out)[i].rect.x1 for i in range(3)]
    expected = [pdfluent.Document(STRUCTURED_PDF)[0].rect.x1] * 2 + [pdfluent.Document(ACROFORM_PDF)[0].rect.x1]
    assert sizes == expected
    assert "bookmarks" in _error(_write("pdf_merge", tmp_path, [STRUCTURED_PDF, ACROFORM_PDF], {"bookmarks": "flatten"}, "x.pdf")[0])


def test_pdf_pages_rotates_deletes_extracts_and_reorders(tmp_path):
    rotated = _write("pdf_pages", tmp_path, [STRUCTURED_PDF], {"action": "rotate", "pages": [2], "degrees": 180}, "rot.pdf")
    assert not rotated[0].is_error, rotated[0].content
    doc = pdfluent.Document(rotated[1])
    assert (doc[0].rotation, doc[1].rotation) == (0, 180)
    deleted = _write("pdf_pages", tmp_path, [MULTI_PAGE_PDF], {"action": "delete", "pages": [1, 2]}, "del.pdf")
    assert pdfluent.Document(deleted[1]).page_count == pdfluent.Document(MULTI_PAGE_PDF).page_count - 2
    extracted = _write("pdf_pages", tmp_path, [STRUCTURED_PDF], {"action": "extract", "pages": [2]}, "ext.pdf")
    assert pdfluent.Document(extracted[1]).page_count == 1 and "Band" in _text(extracted[1])
    reordered = _write("pdf_pages", tmp_path, [STRUCTURED_PDF], {"action": "reorder", "pages": [2, 1]}, "re.pdf")
    assert "Band" in pdfluent.Document(reordered[1])[0].get_text()
    assert "Safety rules" in pdfluent.Document(reordered[1])[1].get_text()
    back = _write("pdf_pages", tmp_path, [reordered[1]], {"action": "extract", "pages": [2, 1]}, "back.pdf")
    assert "Safety rules" in pdfluent.Document(back[1])[0].get_text(), "extract keeps the order asked for"
    assert "exactly once" in _error(_write("pdf_pages", tmp_path, [STRUCTURED_PDF], {"action": "reorder", "pages": [2]}, "bad.pdf")[0])
    assert "every page" in _error(_write("pdf_pages", tmp_path, [STRUCTURED_PDF], {"action": "delete", "pages": [1, 2]}, "bad2.pdf")[0])


def test_pdf_encrypt_locks_the_file_and_pdf_decrypt_opens_it(tmp_path):
    locked, lock_path = _write("pdf_encrypt", tmp_path, [STRUCTURED_PDF], {"user_password": "pw", "owner_password": "owner"}, "locked.pdf")
    assert not locked.is_error, locked.content
    assert "needs_password" in json.dumps(_payload(_call("info", {"files": [lock_path]}, args=_args(tmp_path))))
    wrong = _write("pdf_decrypt", tmp_path, [lock_path], {"password": "nope"}, "bad.pdf")
    assert wrong[0].is_error and not os.path.exists(wrong[1])
    opened, open_path = _write("pdf_decrypt", tmp_path, [lock_path], {"password": "pw"}, "open.pdf")
    assert not opened.is_error, opened.content
    assert "Safety rules" in _text(open_path)
    assert "permissions" in _error(_write("pdf_encrypt", tmp_path, [STRUCTURED_PDF], {"user_password": "a", "permissions": {"copy": False}}, "p.pdf")[0])


def test_pdf_redact_removes_the_term_from_the_text(tmp_path):
    result, out = _write("pdf_redact", tmp_path, [STRUCTURED_PDF], {"terms": ["Standing"]}, "red.pdf")
    assert not result.is_error, result.content
    assert _payload(result)["areas_redacted"] >= 1
    text = _text(out)
    assert "Standing" not in text and "Day" in text
    assert "empty" in _error(_write("pdf_redact", tmp_path, [STRUCTURED_PDF], {"terms": []}, "e.pdf")[0])
    assert "regex" in _error(_write("pdf_redact", tmp_path, [STRUCTURED_PDF], {"terms": ["a"], "regex": True}, "r.pdf")[0])


def test_pdf_flatten_turns_the_form_into_page_content(tmp_path):
    assert pdfluent.Document(ACROFORM_PDF).get_form_fields()
    result, out = _write("pdf_flatten", tmp_path, [ACROFORM_PDF])
    assert not result.is_error, result.content
    assert pdfluent.Document(out).get_form_fields() == []


def test_pdf_metadata_sets_what_is_given_and_keeps_the_rest(tmp_path):
    first, one = _write("pdf_metadata", tmp_path, [STRUCTURED_PDF], {"author": "Ada"}, "one.pdf")
    assert not first.is_error, first.content
    second, two = _write("pdf_metadata", tmp_path, [one], {"title": "Report", "keywords": ["a", "b"]}, "two.pdf")
    meta = pdfluent.Document(two).metadata
    assert (meta.title, meta.author, meta.keywords) == ("Report", "Ada", "a, b")


def test_pdf_compress_writes_a_valid_smaller_or_equal_file(tmp_path):
    result, out = _write("pdf_compress", tmp_path, [MULTI_PAGE_PDF])
    assert not result.is_error, result.content
    assert pdfluent.Document(out).page_count == pdfluent.Document(MULTI_PAGE_PDF).page_count
    assert _payload(result)["bytes_out"] <= _payload(result)["bytes_in"]
    assert "preset" in _error(_write("pdf_compress", tmp_path, [MULTI_PAGE_PDF], {"preset": "lossy"}, "l.pdf")[0])


def test_extract_images_zips_every_image_with_a_manifest(tmp_path):
    result, out = _write("extract_images", tmp_path, [KNOWN_IMAGES_PDF], name="images.zip")
    assert not result.is_error, result.content
    with zipfile.ZipFile(out) as z:
        manifest = json.loads(z.read("manifest.json"))["images"]
        assert len(manifest) == 2 == _payload(result)["images"]
        for entry in manifest:
            assert len(z.read(entry["file"])) > 0 and entry["page"] == 1


def test_convert_to_images_renders_one_image_per_page(tmp_path):
    result, out = _write("convert_to_images", tmp_path, [STRUCTURED_PDF], {"dpi": 72}, "pages.zip")
    assert not result.is_error, result.content
    with zipfile.ZipFile(out) as z:
        assert sorted(z.namelist()) == ["page-1.png", "page-2.png"]
        assert z.read("page-1.png").startswith(b"\x89PNG")
    jpeg = _write("convert_to_images", tmp_path, [STRUCTURED_PDF], {"dpi": 72, "format": "jpeg", "pages": [2]}, "j.zip")
    with zipfile.ZipFile(jpeg[1]) as z:
        assert z.namelist() == ["page-2.jpg"] and z.read("page-2.jpg").startswith(b"\xff\xd8")
    assert "dpi" in _error(_write("convert_to_images", tmp_path, [STRUCTURED_PDF], {"dpi": 5}, "d.zip")[0])


def test_pdfa_validate_reports_an_ordinary_pdf_as_not_conforming():
    out = _payload(_call("pdfa_validate", {"files": [STRUCTURED_PDF]}, args=ROOT))
    assert out["compliant"] is False and out["errors"] > 0 and out["issues"]
    assert {"rule", "severity", "message"} <= set(out["issues"][0])
    assert "profile" in _error(_call("pdfa_validate", {"files": [STRUCTURED_PDF], "options": {"profile": "a1b"}}, args=ROOT))


@pytest.mark.parametrize("tool", sorted(registry.WRITES - registry.HOSTED_ONLY))
def test_every_tool_that_writes_keeps_the_write_fence(tool, tmp_path):
    options = {
        "forms_fill": {"values": {"a": "b"}}, "pdf_pages": {"action": "rotate", "pages": [1]},
        "pdf_encrypt": {"user_password": "x"}, "pdf_decrypt": {"password": "x"}, "pdf_redact": {"terms": ["a"]},
    }.get(tool, {})
    files = [STRUCTURED_PDF, ACROFORM_PDF] if tool in ("pdf_merge", "forms_import") else [STRUCTURED_PDF]
    outside = str(tmp_path / "outside.pdf")
    assert "outside" in _error(_call(tool, {"files": files, "output": outside, "options": options}, args=ROOT)).lower()
    assert not os.path.exists(outside)
    inside = tmp_path / "exists.pdf"
    inside.write_bytes(b"keep me")
    text = _error(_call(tool, {"files": files, "output": str(inside), "options": options}, args=_args(tmp_path)))
    assert "exists" in text or "overwrite" in text, text
    assert inside.read_bytes() == b"keep me", "an existing file is never touched without overwrite"


@pytest.mark.parametrize("tool", sorted(registry.WRITES & registry.HOSTED_ONLY))
def test_a_hosted_only_tool_that_writes_says_so_without_an_api_key(tool, tmp_path):
    """No local binding, so no local write to fence: the call names the hosted API and writes nothing (#1458)."""
    outside = str(tmp_path / "outside.pdf")
    text = _error(_call(tool, {"files": [STRUCTURED_PDF], "output": outside, "options": {}}, args=ROOT)).lower()
    assert "hosted" in text, text
    assert not os.path.exists(outside)


def test_every_registry_tool_runs_here_and_each_has_a_test_in_this_file():
    local = set(registry.OPERATIONS) - registry.HOSTED_ONLY - registry.NOT_OFFERED  # those run only hosted
    assert set(server.WORK) == local, "a registry tool without a local binding"
    tests = os.path.dirname(os.path.abspath(__file__))
    source = "".join(open(os.path.join(tests, f)).read() for f in os.listdir(tests) if f.startswith("test_") and f.endswith(".py"))
    for name in registry.OPERATIONS:
        assert f'"{name}"' in source, f"{name} is never called by a test"


# -- the tools that need a Document method newer than pdfluent 1.4.0 --------------------------


def _needs(method):
    return pytest.mark.skipif(
        not hasattr(pdfluent.Document, method),
        reason=f"SKIPPED (not a pass): the installed pdfluent has no Document.{method}",
    )


@_needs("split")
def test_pdf_split_zips_the_parts(tmp_path):
    result, out = _write("pdf_split", tmp_path, [STRUCTURED_PDF], name="parts.zip")
    assert not result.is_error, result.content
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == ["part-001.pdf", "part-002.pdf"]
        assert "Band" in pdfluent.Document(stream=z.read("part-002.pdf"))[0].get_text()
    ranged = _write("pdf_split", tmp_path, [STRUCTURED_PDF], {"ranges": "2,1-2"}, "r.zip")
    with zipfile.ZipFile(ranged[1]) as z:
        assert [pdfluent.Document(stream=z.read(n)).page_count for n in z.namelist()] == [1, 2]
    assert "outside" in _error(_write("pdf_split", tmp_path, [STRUCTURED_PDF], {"ranges": "9"}, "b.zip")[0])


@_needs("watermark")
def test_pdf_watermark_puts_the_text_on_every_page(tmp_path):
    result, out = _write("pdf_watermark", tmp_path, [STRUCTURED_PDF], {"text": "DRAFT", "rotation": 0, "color": [1, 0, 0]})
    assert not result.is_error, result.content
    doc = pdfluent.Document(out)
    assert all("DRAFT" in doc[i].get_text() for i in range(doc.page_count))
    assert _error(_write("pdf_watermark", tmp_path, [STRUCTURED_PDF], {"text": ""}, "e.pdf")[0])


@_needs("replace_text")
def test_pdf_replace_text_changes_the_text_and_reports_every_match(tmp_path):
    result, out = _write("pdf_replace_text", tmp_path, [STRUCTURED_PDF], {"replacements": [{"find": "Safety", "replace": "Health"}]})
    assert not result.is_error, result.content
    assert _payload(result)["replacements_applied"] == 1 and _payload(result)["replacements_failed"] == 0
    text = _text(out)
    assert "Health rules" in text and "Safety" not in text


@_needs("export_form_data")
def test_forms_export_and_forms_import_round_trip_a_value(tmp_path):
    filled = _write("forms_fill", tmp_path, [ACROFORM_PDF], {"values": {"Email": "round@trip.test"}}, "filled.pdf")
    assert not filled[0].is_error, filled[0].content
    exported = _write("forms_export", tmp_path, [filled[1]], {"format": "fdf"}, "data.fdf")
    assert not exported[0].is_error, exported[0].content
    assert b"round@trip.test" in open(exported[1], "rb").read()
    imported = _write("forms_import", tmp_path, [ACROFORM_PDF, exported[1]], {"format": "fdf"}, "imported.pdf")
    assert not imported[0].is_error, imported[0].content
    values = {f.name: f.value for f in pdfluent.Document(imported[1]).get_form_fields()}
    assert values["Email"] == "round@trip.test"
    assert "format" in _error(_write("forms_export", tmp_path, [filled[1]], {"format": "json"}, "x.json")[0]).lower()


@_needs("flatten_xfa")
def test_forms_xfa_flatten_makes_a_static_pdf(tmp_path):
    xfa = os.path.join(REPO_FIXTURES, "xfa-data", "xd_14_empty_collection.pdf")
    result, out = _write("forms_xfa_flatten", tmp_path, [xfa])
    assert not result.is_error, result.content
    assert pdfluent.Document(out).page_count >= 1
    assert "XFA" in _error(_write("forms_xfa_flatten", tmp_path, [STRUCTURED_PDF], name="n.pdf")[0])


@_needs("to_xlsx")
def test_convert_to_xlsx_and_pptx_write_office_files(tmp_path):
    xlsx = _write("convert_to_xlsx", tmp_path, [STRUCTURED_PDF], name="t.xlsx")
    pptx = _write("convert_to_pptx", tmp_path, [STRUCTURED_PDF], name="t.pptx")
    assert not xlsx[0].is_error and not pptx[0].is_error
    assert "xl/workbook.xml" in zipfile.ZipFile(xlsx[1]).namelist()
    assert "ppt/presentation.xml" in zipfile.ZipFile(pptx[1]).namelist()


@_needs("convert_to_pdfa")
def test_pdfa_convert_writes_a_pdf_and_reports_the_verdict(tmp_path):
    result, out = _write("pdfa_convert", tmp_path, [STRUCTURED_PDF], {"profile": "a2b"})
    assert not result.is_error, result.content
    assert isinstance(_payload(result)["compliant"], bool)
    assert pdfluent.validate_pdfa(out).is_compliant == _payload(result)["compliant"]
    assert "Safety rules" in _text(out)


@_needs("check_pdfua")
def test_pdfua_check_reports_an_untagged_document():
    out = _payload(_call("pdfua_check", {"files": [STRUCTURED_PDF]}, args=ROOT))
    assert out["compliant"] is False and out["violation_count"] > 0
    assert {"rule", "message", "severity"} <= set(out["violations"][0])


@_needs("attach_zugferd")
def test_zugferd_create_embeds_the_invoice(tmp_path):
    party = lambda n: {"name": n, "address": {"country_code": "NL"}}  # noqa: E731
    invoice = {
        "profile": "Minimum", "invoice_number": "INV-2026-1", "type_code": "380", "issue_date": "2026-11-13",
        "seller": party("Seller B.V."), "buyer": party("Buyer B.V."), "line_items": [], "currency": "EUR",
        "tax_basis_total": 100.0, "tax_total": 21.0, "grand_total": 121.0, "due_payable": 121.0,
        "charge_total": 0.0, "allowance_total": 0.0,
    }
    result, out = _write("zugferd_create", tmp_path, [STRUCTURED_PDF], {"invoice": invoice, "pdfa3": False})
    assert not result.is_error, result.content
    doc = pdfluent.Document(out)
    assert "factur-x.xml" in doc.embfile_names()
    assert "INV-2026-1" in doc.embfile_get("factur-x.xml").decode()
