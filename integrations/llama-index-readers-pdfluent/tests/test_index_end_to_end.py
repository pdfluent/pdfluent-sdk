"""PDF -> LlamaIndex reader -> an in-memory vector index -> a retrieval that finds the chunk.

No network: the default in-memory vector store and a small deterministic
embedding model defined here. What this pins is that our ``Document`` objects
build a LlamaIndex index unchanged and the retrieved nodes keep our metadata,
and that ``flatten_metadata=True`` leaves only scalars.
"""

import hashlib
import os
import re

from llama_index.core import VectorStoreIndex
from llama_index.core.embeddings import BaseEmbedding
from llama_index.core.schema import Document

from llama_index.readers.pdfluent import PDFluentReader

STRUCTURED_PDF = os.path.join(os.path.dirname(__file__), "..", "..", "..", "fixtures", "structured.pdf")
SCALARS = (str, int, float, bool)


class HashEmbedding(BaseEmbedding):
    """A bag of hashed words: texts that share words are close, which is all retrieval needs here."""

    def _vector(self, text: str):
        vec = [0.0] * 64
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16) % 64] += 1.0
        return vec

    def _get_query_embedding(self, query: str):
        return self._vector(query)

    async def _aget_query_embedding(self, query: str):
        return self._vector(query)

    def _get_text_embedding(self, text: str):
        return self._vector(text)


def _index(docs):
    return VectorStoreIndex.from_documents(docs, embed_model=HashEmbedding(), show_progress=False)


def test_documents_build_an_index_and_retrieval_keeps_the_metadata():
    docs = PDFluentReader().load_data(STRUCTURED_PDF)
    assert all(isinstance(d, Document) for d in docs)
    retriever = _index(docs).as_retriever(similarity_top_k=1)

    target = docs[1]
    hit = retriever.retrieve(target.text)[0].node
    assert hit.get_content() == target.text
    assert hit.metadata["kind"] == "list_item" and hit.metadata["page"] == 0
    assert len(hit.metadata["bbox"]) == 4
    assert hit.metadata["source"] == STRUCTURED_PDF


def test_every_chunk_is_retrievable():
    docs = PDFluentReader().load_data(STRUCTURED_PDF)
    nodes = _index(docs).as_retriever(similarity_top_k=len(docs)).retrieve("anything")
    assert sorted(n.node.metadata["kind"] for n in nodes) == sorted(d.metadata["kind"] for d in docs)


def test_flattened_metadata_is_scalar_only_and_indexes():
    docs = PDFluentReader(flatten_metadata=True, hierarchical=True).load_data(STRUCTURED_PDF)
    for doc in docs:
        assert all(isinstance(v, SCALARS) for v in doc.metadata.values()), doc.metadata
        assert "bbox" not in doc.metadata and doc.metadata["bbox_y1"] > doc.metadata["bbox_y0"]
    hit = _index(docs).as_retriever(similarity_top_k=1).retrieve(docs[1].text)[0].node
    assert hit.get_content() == docs[1].text
    assert hit.metadata["bbox_x1"] > hit.metadata["bbox_x0"]
