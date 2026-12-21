# Copyright (c) 2026 Innovation Trigger B.V. All rights reserved.
"""Pin loader dispatch, metadata and validation without reading a PDF."""

from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from langchain_pdfluent import PDFluentLoader, _api, document_loaders


@pytest.fixture(autouse=True)
def clear_api_environment(monkeypatch):
    for name in ("PDFLUENT_API_KEY", _api.BYOK_KEY_ENV, _api.BYOK_URL_ENV):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def paths(monkeypatch):
    backend = Mock()
    backend.api_options.side_effect = _api.api_options
    backend.chunk_metadata.side_effect = _api.chunk_metadata
    monkeypatch.setattr(document_loaders, "iter_chunks", backend.iter_chunks)
    for name in ("api_options", "fetch_chunks", "fetch_embeddings",
                 "chunk_metadata", "embedding_metadata"):
        monkeypatch.setattr(_api, name, getattr(backend, name))
    return backend


@pytest.mark.parametrize("flatten", [False, True])
def test_local_path(paths, tmp_path, flatten):
    pdf = tmp_path / "input.pdf"
    model_dir = tmp_path / "layout"
    table_model_dir = tmp_path / "table"
    paths.iter_chunks.return_value = iter([
        SimpleNamespace(text="first", metadata={"section_path": ["A", "B"]}),
        SimpleNamespace(text="second", metadata={"page": 2}),
    ])
    loader = PDFluentLoader(
        pdf, mode="markdown", include_furniture=True, first_page=1, page_count=3,
        hierarchical=True, max_chars=321, pages=(1, 2), quality="balanced",
        model_dir=model_dir, table_model_dir=table_model_dir, flatten_metadata=flatten,
    )

    documents = loader.lazy_load()
    assert paths.mock_calls == []
    first = next(documents)
    assert paths.mock_calls == [call.iter_chunks(
        str(pdf), mode="markdown", include_furniture=True, first_page=1, page_count=3,
        hierarchical=True, max_chars=321, pages=[1, 2], quality="balanced",
        model_dir=str(model_dir), table_model_dir=str(table_model_dir),
    )]
    assert first.page_content == "first"
    assert first.metadata == {"section_path": "A > B" if flatten else ["A", "B"]}
    assert [(doc.page_content, doc.metadata) for doc in documents] == [
        ("second", {"page": 2}),
    ]


@pytest.mark.parametrize("flatten", [False, True])
@pytest.mark.parametrize("embed", [False, True])
def test_hosted_paths(paths, tmp_path, embed, flatten):
    pdf = tmp_path / "input.pdf"
    vector = [0.25, 0.75]
    chunk = {
        "text": "first", "page_number": 3, "type": "paragraph",
        "bbox": [1, 2, 3, 4], "element_id": "first", "source_element_ids": ["item"],
    }
    second = {**chunk, "text": "second", "page_number": 4}
    extra = {"kind": "embedded", "embedding": [0.0], "embedding_region": "global"}
    if embed:
        chunk["embedding"] = vector
        second["embedding"] = [0.5, 0.5]
    answer = {"chunks": [chunk, second]}
    paths.fetch_chunks.return_value = [chunk, second]
    paths.fetch_embeddings.return_value = answer
    paths.embedding_metadata.return_value = extra
    api_url = "https://example.test"
    loader = PDFluentLoader(
        pdf, api_key="test-key", api_url=api_url, pages=(2, 3), quality="balanced",
        chunking_strategy="by_page", max_characters=500, overlap=20,
        new_after_n_chars=400, combine_text_under_n_chars=30,
        embed=embed, embedding_model="test-model", embedding_region="global",
        byok_embedding_key="test-byok" if embed else None, flatten_metadata=flatten,
    )

    documents = loader.lazy_load()
    assert paths.mock_calls == []
    first = next(documents)
    options = {
        "pages": [3, 4], "quality": "balanced", "chunking_strategy": "by_page",
        "max_characters": 500, "overlap": 20, "new_after_n_chars": 400,
        "combine_text_under_n_chars": 30,
    }
    if embed:
        options.update(model="test-model", region="global")
        byok = paths.fetch_embeddings.call_args.kwargs["byok"]
        assert byok.headers() == {"x-byok-embedding-key": "test-byok"}
        fetch_calls = [
            call.fetch_embeddings(str(pdf), api_key="test-key", api_url=api_url,
                                  options=options, byok=byok),
            call.embedding_metadata(answer),
        ]
    else:
        fetch_calls = [call.fetch_chunks(str(pdf), api_key="test-key", api_url=api_url,
                                         options=options)]
    expected_calls = [
        call.api_options(
            pages=[2, 3], quality="balanced", chunking_strategy="by_page",
            max_characters=500, overlap=20, new_after_n_chars=400,
            combine_text_under_n_chars=30, embedding_model="test-model" if embed else None,
            embedding_region="global" if embed else None,
        ),
        *fetch_calls,
        call.chunk_metadata(str(pdf), chunk),
    ]
    assert paths.mock_calls == expected_calls

    expected = {
        "source": str(pdf), "page": 2, "kind": "paragraph", "element_id": "first",
        "source_element_ids": '["item"]' if flatten else ["item"],
    }
    if flatten:
        expected.update(bbox_x0=1, bbox_y0=2, bbox_x1=3, bbox_y1=4)
    else:
        expected["bbox"] = [1, 2, 3, 4]
    if embed:
        expected.update(kind="embedded", embedding_region="global", embedding=vector)
    assert first.page_content == "first"
    assert first.metadata == expected
    remaining = list(documents)
    assert [doc.page_content for doc in remaining] == ["second"]
    expected["page"] = 3
    if embed:
        expected["embedding"] = [0.5, 0.5]
    assert remaining[0].metadata == expected
    assert paths.mock_calls == [*expected_calls, call.chunk_metadata(str(pdf), second)]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        pytest.param(
            {"mode": "unknown", "api_key": "test-key", "byok_embedding_key": "test-byok"},
            f"mode must be one of {document_loaders.MODES}, not 'unknown'",
            id="unknown-mode-before-byok",
        ),
        pytest.param(
            {"byok_embedding_key": "test-byok"},
            "a BYOK embedding key is only used with embed=True",
            id="byok-without-embed-or-api-key",
        ),
        pytest.param(
            {"embed": True, "mode": "markdown", "first_page": 1},
            "embed=True needs API mode: pass api_key or set PDFLUENT_API_KEY",
            id="embed-without-api-key",
        ),
        pytest.param(
            {"api_key": "test-key", "mode": "markdown", "first_page": 1},
            "API mode returns chunks: use mode='blocks'",
            id="api-mode-before-page-window",
        ),
        pytest.param(
            {"api_key": "test-key", "first_page": 1},
            "API mode selects pages with `pages=[...]`, counted from 0",
            id="api-first-page",
        ),
        pytest.param(
            {"api_key": "test-key", "page_count": 0},
            "API mode selects pages with `pages=[...]`, counted from 0",
            id="api-zero-page-count",
        ),
    ],
)
def test_refusal_order(kwargs, message):
    with pytest.raises(ValueError) as error:
        PDFluentLoader("input.pdf", **kwargs)
    assert str(error.value) == message
