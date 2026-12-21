"""PDF -> LangChain loader -> an in-memory vector store -> a search that finds the chunk.

No network: ``InMemoryVectorStore`` and a deterministic fake embedding, both in
langchain-core. What this pins is that our ``Document`` objects go into a
LangChain store unchanged and come back with the metadata a retriever cites,
and that ``flatten_metadata=True`` leaves only scalars for stores that need them.
"""

import os

from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.vectorstores import InMemoryVectorStore

from langchain_pdfluent import PDFluentLoader

STRUCTURED_PDF = os.path.join(os.path.dirname(__file__), "..", "..", "..", "fixtures", "structured.pdf")
SCALARS = (str, int, float, bool)


def _store(docs):
    store = InMemoryVectorStore(DeterministicFakeEmbedding(size=32))
    ids = store.add_documents(docs)
    assert len(ids) == len(docs)
    return store


def test_documents_go_into_a_langchain_store_and_come_back_with_their_metadata():
    docs = PDFluentLoader(STRUCTURED_PDF).load()
    assert all(isinstance(d, Document) for d in docs)
    store = _store(docs)

    # The fake embedding is a hash of the text: the exact text is the nearest vector.
    hit = store.similarity_search("Safety rules", k=1)[0]
    assert hit.page_content == "Safety rules"
    assert hit.metadata["kind"] == "heading"
    assert hit.metadata["page"] == 0
    assert len(hit.metadata["bbox"]) == 4

    table_text = [d for d in docs if d.metadata["kind"] == "table"][0].page_content
    table_hit = store.similarity_search(table_text, k=1)[0]
    assert table_hit.metadata["kind"] == "table" and table_hit.metadata["page"] == 1


def test_a_metadata_filter_selects_by_kind():
    store = _store(PDFluentLoader(STRUCTURED_PDF).load())
    found = store.similarity_search("anything", k=10, filter=lambda d: d.metadata["kind"] == "list_item")
    assert len(found) == 3


def test_flattened_metadata_is_scalar_only():
    docs = PDFluentLoader(STRUCTURED_PDF, flatten_metadata=True, hierarchical=True).load()
    for doc in docs:
        assert all(isinstance(v, SCALARS) for v in doc.metadata.values()), doc.metadata
        assert "bbox" not in doc.metadata
        assert doc.metadata["bbox_x1"] > doc.metadata["bbox_x0"]
    assert any(" > " in d.metadata["section_path"] or d.metadata["section_path"] for d in docs if "section_path" in d.metadata)
    store = _store(docs)
    assert store.similarity_search("Safety rules", k=1)[0].page_content == "Safety rules"


def test_unflattened_metadata_keeps_the_bbox_list():
    docs = PDFluentLoader(STRUCTURED_PDF).load()
    assert isinstance(docs[0].metadata["bbox"], list)
