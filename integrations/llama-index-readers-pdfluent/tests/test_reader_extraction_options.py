"""The 1.2 extraction options and a real document, end to end.

Every test here opens a real PDF from the repository (the structured fixture
every binding suite reads, and the IRS Form 1040 in crates/pdfluent/tests/fixtures/) through the built
``pdfluent`` wheel -- nothing is stubbed -- and checks content and metadata.
"""

import io
import json
import os
import re
import sys
from contextlib import redirect_stdout

import pytest
import pdfluent
from llama_index.core.schema import Document, MetadataMode

from llama_index.readers.pdfluent import PDFluentReader

REPO = os.path.join(os.path.dirname(__file__), "..", "..", "..")
STRUCTURED_PDF = os.path.join(REPO, "fixtures", "structured.pdf")
# The public copy: corpus/ stays out of the published tree (docs/PUBLIC_TREE.toml), this one does not.
FORM_1040_PDF = os.path.join(REPO, "crates", "pdfluent", "tests", "fixtures", "f1040.pdf")
EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")


def test_a_real_form_loads_in_blocks_mode_with_content_and_metadata():
    docs = PDFluentReader().load_data(FORM_1040_PDF)

    assert docs and all(isinstance(d, Document) for d in docs)
    text = "\n".join(d.text for d in docs)
    assert "1040 U.S. Individual Income Tax Return" in text
    for doc in docs:
        assert doc.metadata["source"] == FORM_1040_PDF
        assert isinstance(doc.metadata["page"], int)
        assert doc.metadata["kind"] in {
            "paragraph", "heading", "list_item", "table", "header", "footer",
        }
    assert {d.metadata["page"] for d in docs} == {0, 1}


def test_lazy_load_is_a_generator_and_load_is_its_list():
    loader = PDFluentReader()
    lazy = loader.lazy_load_data(STRUCTURED_PDF)

    assert iter(lazy) is lazy
    assert [d.text for d in lazy] == [d.text for d in loader.load_data(STRUCTURED_PDF)]


def test_markdown_mode_on_a_real_form_gives_one_document_per_page():
    pages = PDFluentReader(mode="markdown").load_data(FORM_1040_PDF)

    assert [d.metadata["page"] for d in pages] == [0, 1]
    assert all(d.metadata["kind"] == "page" for d in pages)
    assert all(d.metadata["source"] == FORM_1040_PDF for d in pages)
    # A heading ("## ...", since the shipped kordoc heading rules) or bold
    # line: either way the form title stands on a line of its own.
    assert re.search(
        r"^(## |\*\*)1040 U\.S\. Individual Income Tax Return",
        pages[0].text,
        re.MULTILINE,
    )


def test_document_mode_gives_one_document_for_the_selected_pages():
    docs = PDFluentReader(mode="document").load_data(STRUCTURED_PDF)

    assert len(docs) == 1
    assert docs[0].metadata["kind"] == "document"
    assert docs[0].metadata["pages"] == [0, 1]
    assert docs[0].metadata["source"] == STRUCTURED_PDF
    assert "page" not in docs[0].metadata
    assert docs[0].text.startswith("# Safety rules")
    assert "| Band | Units | Rate |" in docs[0].text


def test_pages_picks_exactly_those_pages_in_every_mode():
    blocks = PDFluentReader(pages=[1]).load_data(STRUCTURED_PDF)
    markdown = PDFluentReader(mode="markdown", pages=[1]).load_data(STRUCTURED_PDF)
    document = PDFluentReader(mode="document", pages=[1]).load_data(STRUCTURED_PDF)

    assert {d.metadata["page"] for d in blocks} == {1}
    assert [d.metadata["page"] for d in markdown] == [1]
    assert document[0].metadata["pages"] == [1]
    assert "Safety rules" not in document[0].text


def test_a_page_outside_the_document_is_refused_with_its_number():
    with pytest.raises(ValueError, match="99"):
        PDFluentReader(mode="markdown", pages=[99]).load_data(STRUCTURED_PDF)


def test_quality_reaches_the_engine():
    # An unknown tier is refused by the engine, naming the value: proof the
    # option travels loader -> chunks -> binding rather than being dropped.
    with pytest.raises(pdfluent.PdfluentValidationError, match="turbo"):
        PDFluentReader(mode="markdown", quality="turbo").load_data(STRUCTURED_PDF)
    with pytest.raises(pdfluent.PdfluentValidationError, match="turbo"):
        PDFluentReader(mode="blocks", quality="turbo").load_data(STRUCTURED_PDF)


def test_the_balanced_tier_is_markdown_only_and_blocks_mode_says_so():
    with pytest.raises(pdfluent.PdfluentValidationError, match="markdown"):
        PDFluentReader(mode="blocks", quality="balanced").load_data(STRUCTURED_PDF)


def test_the_balanced_tier_loads_markdown_when_its_weights_are_installed():
    pages = _balanced_markdown_or_skip(
        lambda: PDFluentReader(mode="markdown", quality="balanced").load_data(STRUCTURED_PDF)
    )

    assert [d.metadata["page"] for d in pages] == [0, 1]
    assert "Safety rules" in pages[0].text


def test_hierarchical_adds_the_section_path():
    docs = PDFluentReader(hierarchical=True).load_data(STRUCTURED_PDF)

    assert all("section_path" in d.metadata for d in docs)
    assert docs[1].metadata["section_path"] == ["Safety rules"]


def test_the_example_notebook_runs_against_a_real_pdf(monkeypatch):
    monkeypatch.setenv("PDFLUENT_EXAMPLE_PDF", STRUCTURED_PDF)
    out = _run_notebook(os.path.join(EXAMPLES, "pdf_to_index.ipynb"))

    hits = [line for line in out.splitlines() if line[:1].isdigit()]
    assert len(hits) == 2
    assert all(line.split()[1] in {"heading", "list_item", "table"} for line in hits)


def _run_notebook(path):
    """Execute a notebook's code cells in order, minus the pip line, and return stdout."""
    with open(path, encoding="utf-8") as handle:
        cells = json.load(handle)["cells"]
    scope = {"__name__": "__notebook__"}
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        for cell in cells:
            if cell["cell_type"] != "code":
                continue
            source = "".join(cell["source"])
            if source.lstrip().startswith("%pip"):
                continue
            exec(compile(source, path, "exec"), scope)
    return buffer.getvalue()


def _balanced_markdown_or_skip(load):
    """Run a balanced-tier load; without the weights, say so and skip."""
    try:
        return load()
    except pdfluent.PdfluentError as error:
        # No weights, no ort build, or an ONNX Runtime this machine cannot
        # load (an x86 Python on an arm64 runtime, say): the tier is not
        # here, which is not the loader's failure.
        if "is not available" in str(error) or "ONNX Runtime" in str(error):
            print(f"SKIPPED (not a pass): balanced tier unavailable: {error}", file=sys.stderr)
            pytest.skip(str(error))
        raise


def test_markdown_bookkeeping_is_kept_from_the_models_and_the_page_is_not():
    doc = PDFluentReader(mode="markdown").load_data(STRUCTURED_PDF)[0]

    for mode in (MetadataMode.EMBED, MetadataMode.LLM):
        seen = doc.get_metadata_str(mode)
        assert "toc_items" not in seen and "tables" not in seen
        assert "page" in seen and "kind" in seen
