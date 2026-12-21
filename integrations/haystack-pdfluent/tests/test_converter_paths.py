# Copyright (c) 2026 Innovation Trigger B.V. All rights reserved.
"""Converter routing and metadata contracts without hosted requests."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from haystack.dataclasses import ByteStream

from pdfluent_haystack import PDFluentConverter, _api

PDF_BYTES = b"%PDF-test"
CHUNK = {"text": "A chunk", "page_number": 2, "type": "text", "bbox": [1, 2, 3, 4]}
VECTOR = [0.25, 0.75]


@pytest.fixture(autouse=True)
def clear_api_configuration(monkeypatch):
    for name in (
        "PDFLUENT_API_KEY",
        "PDFLUENT_BYOK_EMBEDDING_KEY",
        "PDFLUENT_BYOK_EMBEDDING_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def hosted(monkeypatch):
    chunks = Mock(return_value=[CHUNK])
    answer = {"chunks": [{**CHUNK, "embedding": VECTOR}]}
    embeddings = Mock(return_value=answer)
    embedding_metadata = Mock(return_value={"page": 5, "kind": "embedded", "source": "service.pdf"})
    monkeypatch.setattr(_api, "fetch_chunks_bytes", chunks)
    monkeypatch.setattr(_api, "fetch_embeddings_bytes", embeddings)
    monkeypatch.setattr(_api, "embedding_metadata", embedding_metadata)
    return SimpleNamespace(
        chunks=chunks, embeddings=embeddings, embedding_metadata=embedding_metadata, answer=answer
    )


@pytest.fixture
def engine(monkeypatch):
    import pdfluent.chunks

    paths = []

    def iter_chunks(path, **options):
        paths.append(Path(path))
        assert paths[-1].read_bytes() == PDF_BYTES
        yield SimpleNamespace(
            text=CHUNK["text"],
            metadata={"source": "engine.pdf", "page": 1, "kind": "text", "bbox": CHUNK["bbox"]},
        )

    chunks = Mock(side_effect=iter_chunks)
    monkeypatch.setattr(pdfluent.chunks, "iter_chunks", chunks)
    return SimpleNamespace(chunks=chunks, paths=paths)


@pytest.mark.parametrize(
    ("stream_meta", "name"), [({}, "stream"), ({"file_path": "reports/sample.pdf"}, "reports/sample.pdf")]
)
def test_stream_source_name(hosted, stream_meta, name):
    converter = PDFluentConverter(api_key="test-key")
    [document] = converter.run(sources=[ByteStream(data=PDF_BYTES, meta=stream_meta)])["documents"]

    assert document.meta["source"] == name
    assert hosted.chunks.call_args.args == (PDF_BYTES,)


def test_path_source_reads_bytes(tmp_path, hosted):
    source = tmp_path / "report.pdf"
    source.write_bytes(PDF_BYTES)
    converter = PDFluentConverter(api_key="test-key")

    [document] = converter.run(sources=[source])["documents"]

    assert document.content == CHUNK["text"]
    assert document.meta["source"] == str(source)
    assert hosted.chunks.call_args.args == (PDF_BYTES,)


@pytest.mark.parametrize("mode", ["api", "embed", "local"])
@pytest.mark.parametrize("flatten", [False, True], ids=["nested", "flattened"])
def test_caller_metadata_wins(mode, flatten, hosted, request):
    options = {"flatten_metadata": flatten}
    if mode == "local":
        request.getfixturevalue("engine")
    else:
        options.update(api_key="test-key", embed=mode == "embed")
    converter = PDFluentConverter(**options)
    # Dropping the caller's bbox after the merge must also drop the old coordinates.
    extra = {"source": "caller.pdf", "page": 8, "bbox": None, "tags": ["caller"]}

    [document] = converter.run(sources=[ByteStream(data=PDF_BYTES)], meta=extra)["documents"]

    assert document.meta["source"] == "caller.pdf"
    assert document.meta["page"] == 8
    assert document.meta["kind"] == ("embedded" if mode == "embed" else "text")
    if flatten:
        assert not any(key.startswith("bbox") for key in document.meta)
        assert document.meta["tags"] == '["caller"]'
    else:
        assert document.meta["bbox"] is None
        assert document.meta["tags"] == ["caller"]


def test_embedding_metadata_overrides_chunk_metadata(hosted):
    converter = PDFluentConverter(
        api_key="test-key", embed=True, embedding_model="test-model", embedding_region="global"
    )

    [document] = converter.run(sources=[ByteStream(data=PDF_BYTES)])["documents"]

    assert document.embedding == VECTOR
    assert document.meta["source"] == "service.pdf"
    assert document.meta["page"] == 5
    assert document.meta["kind"] == "embedded"
    assert document.meta["bbox"] == CHUNK["bbox"]
    hosted.embedding_metadata.assert_called_once_with(hosted.answer)
    hosted.chunks.assert_not_called()
    assert hosted.embeddings.call_args.args == (PDF_BYTES,)
    options = hosted.embeddings.call_args.kwargs["options"]
    assert options["model"] == "test-model"
    assert options["region"] == "global"


def test_embedding_options_are_none_without_embed(monkeypatch, hosted):
    api_options = Mock(wraps=_api.api_options)
    monkeypatch.setattr(_api, "api_options", api_options)
    converter = PDFluentConverter(api_key="test-key", embedding_model="test-model", embedding_region="global")

    converter.run(sources=[ByteStream(data=PDF_BYTES)])

    assert api_options.call_args.kwargs["embedding_model"] is None
    assert api_options.call_args.kwargs["embedding_region"] is None
    options = hosted.chunks.call_args.kwargs["options"]
    assert "model" not in options
    assert "region" not in options
    hosted.embeddings.assert_not_called()
    hosted.embedding_metadata.assert_not_called()


def test_local_options_and_cleanup(engine):
    converter = PDFluentConverter(quality="balanced", pages=[1, 3], max_chars=321)

    [document] = converter.run(sources=[ByteStream(data=PDF_BYTES, meta={"file_path": "local.pdf"})])["documents"]

    [path] = engine.paths
    engine.chunks.assert_called_once_with(str(path), mode="blocks", quality="balanced", pages=[1, 3], max_chars=321)
    assert document.meta["source"] == "local.pdf"
    assert not path.exists()


def test_local_cleanup_on_engine_error(monkeypatch):
    import pdfluent.chunks

    paths = []

    def fail(path, **options):
        paths.append(Path(path))
        assert paths[-1].read_bytes() == PDF_BYTES
        raise RuntimeError("engine error")

    monkeypatch.setattr(pdfluent.chunks, "iter_chunks", fail)

    with pytest.raises(RuntimeError, match="engine error"):
        PDFluentConverter().run(sources=[ByteStream(data=PDF_BYTES)])

    [path] = paths
    assert not path.exists()


@pytest.mark.parametrize(
    ("options", "meta", "message"),
    [
        ({"embed": True}, None, "embed=True needs API mode"),
        ({}, [], "meta as a list needs one entry per source"),
    ],
    ids=["embed-without-key", "short-meta-list"],
)
def test_validation_precedes_source_read(tmp_path, options, meta, message):
    with pytest.raises(ValueError, match=message):
        PDFluentConverter(**options).run(sources=[tmp_path / "missing.pdf"], meta=meta)
