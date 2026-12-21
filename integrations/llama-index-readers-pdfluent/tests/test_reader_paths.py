# Copyright (c) 2026 Innovation Trigger B.V.
#
# Licensed under the MIT licence. See the LICENSE file in this repository --
# that file travels with the copy you received, which a URL does not.
"""Shared contracts for local and hosted reader paths."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from llama_index.readers.pdfluent import base

FILE = Path("fixtures/example.pdf")
EXTRA_INFO = {"source": "x", "page": 99, "team": "a"}
BBOX = [1, 2, 3, 4]
VECTOR = [0.25, 0.75]


@pytest.fixture(params=["local", "hosted", "embeddings"])
def reader_path(request, monkeypatch):
    monkeypatch.delenv("PDFLUENT_API_KEY", raising=False)
    path = request.param
    local_chunks = [
        SimpleNamespace(text=text, metadata={"source": str(FILE), "page": page, "bbox": BBOX})
        for page, text in enumerate(("First", "Second"))
    ]
    hosted_chunks = [
        {"text": chunk.text, "page_number": page, "bbox": BBOX, "embedding": VECTOR}
        for page, chunk in enumerate(local_chunks, start=1)
    ]
    local = Mock(return_value=local_chunks)
    hosted = Mock(return_value=hosted_chunks)
    embeddings = Mock(return_value={"chunks": hosted_chunks, "model": "answer-model"})
    monkeypatch.setattr(base, "iter_chunks", local)
    monkeypatch.setattr(base._api, "fetch_chunks", hosted)
    monkeypatch.setattr(base._api, "fetch_embeddings", embeddings)
    chunk_metadata = base._api.chunk_metadata

    def metadata_with_model(source, chunk):
        return {**chunk_metadata(source, chunk), "embedding_model": "chunk-model"}

    api_helpers = {
        "api_options": Mock(wraps=base._api.api_options),
        "chunk_metadata": Mock(side_effect=metadata_with_model),
        "embedding_metadata": Mock(wraps=base._api.embedding_metadata),
        "flatten_metadata": Mock(wraps=base._api.flatten_metadata),
    }
    for name, helper in api_helpers.items():
        monkeypatch.setattr(base._api, name, helper)
    config = {} if path == "local" else {"api_key": "test-key", "embed": path == "embeddings"}
    fetchers = {"local": local, "hosted": hosted, "embeddings": embeddings}
    return path, config, fetchers, api_helpers


def test_chunk_metadata_takes_precedence(reader_path):
    path, config, _, _ = reader_path
    docs = list(base.PDFluentReader(**config).lazy_load_data(FILE, EXTRA_INFO))
    assert [doc.text for doc in docs] == ["First", "Second"]
    for page, doc in enumerate(docs):
        assert doc.metadata["source"] == str(FILE)
        assert doc.metadata["page"] == page
        assert doc.metadata["team"] == "a"
        assert "embedding" not in doc.metadata
        assert doc.embedding == (VECTOR if path == "embeddings" else None)
        if path != "local":
            assert doc.metadata["embedding_model"] == (
                "answer-model" if path == "embeddings" else "chunk-model"
            )


def test_hidden_keys_are_copied_for_each_document(reader_path):
    _, config, _, _ = reader_path
    expected = list(base.HIDDEN_FROM_MODELS)
    first, second = base.PDFluentReader(**config).load_data(FILE)
    for doc in (first, second):
        assert doc.excluded_embed_metadata_keys == expected
        assert doc.excluded_llm_metadata_keys == expected
    first.excluded_embed_metadata_keys.append("embed-only")
    assert first.excluded_llm_metadata_keys == expected
    first.excluded_llm_metadata_keys.append("llm-only")
    assert first.excluded_embed_metadata_keys == [*expected, "embed-only"]
    assert second.excluded_embed_metadata_keys == expected
    assert second.excluded_llm_metadata_keys == expected
    assert base.HIDDEN_FROM_MODELS == expected


def test_dispatch_is_lazy_and_passes_path_as_string(reader_path):
    path, config, fetchers, api_helpers = reader_path
    docs = base.PDFluentReader(**config).lazy_load_data(FILE, unknown_option=True)
    for call in (*fetchers.values(), *api_helpers.values()):
        call.assert_not_called()
    assert next(docs).text == "First"
    for name, fetch in fetchers.items():
        if name == path:
            assert fetch.call_count == 1
            assert fetch.call_args.args == (str(FILE),)
        else:
            fetch.assert_not_called()
    if path != "local":
        metadata = api_helpers["chunk_metadata"]
        assert metadata.call_count == 1
        assert metadata.call_args.args[0] == str(FILE)


def test_load_data_matches_the_lazy_documents(reader_path):
    _, config, _, _ = reader_path
    reader = base.PDFluentReader(**config)
    eager = reader.load_data(FILE, EXTRA_INFO)
    lazy = list(reader.lazy_load_data(FILE, EXTRA_INFO))
    # Each call generates new document IDs.
    assert [doc.model_dump(exclude={"id_"}) for doc in eager] == [
        doc.model_dump(exclude={"id_"}) for doc in lazy
    ]


def test_metadata_is_flattened_on_every_path(reader_path):
    path, config, _, _ = reader_path
    docs = base.PDFluentReader(flatten_metadata=True, **config).load_data(FILE, EXTRA_INFO)
    assert len(docs) == 2
    for page, doc in enumerate(docs):
        assert doc.metadata["source"] == str(FILE)
        assert doc.metadata["page"] == page
        assert doc.metadata["team"] == "a"
        assert "bbox" not in doc.metadata
        assert [doc.metadata[f"bbox_{key}"] for key in ("x0", "y0", "x1", "y1")] == BBOX
        assert doc.embedding == (VECTOR if path == "embeddings" else None)
