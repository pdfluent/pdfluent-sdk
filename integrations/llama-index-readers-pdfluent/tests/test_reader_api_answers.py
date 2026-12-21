# Copyright (c) 2026 Innovation Trigger B.V. All rights reserved.
"""The hosted-API client's request, scrub and metadata helpers, with ``urlopen`` replaced."""

import io
import json
import urllib.error

import pytest

from llama_index.readers.pdfluent import _api

KEY = "pk-secret"
BYOK_KEY = "byok-secret"


@pytest.fixture(autouse=True)
def clear_api_configuration(monkeypatch):
    for name in (
        "PDFLUENT_API_KEY",
        "PDFLUENT_API_URL",
        "PDFLUENT_BYOK_EMBEDDING_KEY",
        "PDFLUENT_BYOK_EMBEDDING_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


class Answer:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def urlopen(monkeypatch):
    """Replace the opener's open; ``stub.requests`` records the Request, ``stub.next`` sets the outcome."""

    class Stub:
        requests = []
        outcome = Answer(b'{"chunks": []}')

        def __call__(self, request, timeout=None):
            self.requests.append(request)
            if isinstance(self.outcome, BaseException):
                raise self.outcome
            return self.outcome

    stub = Stub()
    stub.requests = []
    monkeypatch.setattr(_api._OPENER, "open", stub)
    return stub


def http_error(code, body):
    return urllib.error.HTTPError("https://h", code, "x", {}, io.BytesIO(body))


def post(**kw):
    kw.setdefault("api_key", KEY)
    kw.setdefault("api_url", "https://h")
    kw.setdefault("options", {})
    return _api._post(_api.CHUNKS_PATH, b"%PDF", **kw)


def test_resolve_key_reads_the_environment(monkeypatch):
    monkeypatch.setenv("PDFLUENT_API_KEY", "k")
    assert _api.resolve_key(None) == "k"
    assert _api.resolve_key("") == "k"
    assert _api.resolve_key("own") == "own"


def test_resolve_key_without_either_is_none():
    assert _api.resolve_key(None) is None


def test_byok_base_url_without_key_is_refused():
    with pytest.raises(ValueError, match="a BYOK base URL needs a BYOK embedding key"):
        _api.Byok.resolve(None, "https://b")


def test_byok_from_environment(monkeypatch):
    monkeypatch.setenv("PDFLUENT_BYOK_EMBEDDING_KEY", "s")
    byok = _api.Byok.resolve(None, None)
    assert repr(byok) == "Byok(set)"
    assert byok.headers() == {"x-byok-embedding-key": "s"}


def test_byok_without_anything_is_none():
    assert _api.Byok.resolve(None, None) is None


def test_multipart_body_and_content_type():
    body, content_type = _api._multipart(b"%PDF", {"a": 1})
    boundary = content_type.split("boundary=")[1]
    assert content_type.startswith("multipart/form-data; ")
    assert b'filename="in.pdf"' in body
    assert b'{"a": 1}' in body
    assert body.endswith(f"--{boundary}--\r\n".encode())


def test_post_goes_to_the_given_url_without_double_slash(urlopen):
    post(api_url="https://h/")
    request = urlopen.requests[0]
    assert request.full_url == "https://h/v1/extract/chunks"
    assert request.get_header("X-api-key") == KEY


def test_post_falls_back_to_the_environment_url(urlopen, monkeypatch):
    monkeypatch.setenv("PDFLUENT_API_URL", "https://env")
    post(api_url=None)
    assert urlopen.requests[0].full_url == "https://env/v1/extract/chunks"


def test_post_falls_back_to_the_default_url(urlopen):
    post(api_url=None)
    assert urlopen.requests[0].full_url == "https://api.pdfluent.com/v1/extract/chunks"


def test_embeddings_call_sends_both_byok_headers(urlopen):
    byok = _api.Byok(BYOK_KEY, "https://b")
    _api.fetch_embeddings_bytes(b"%PDF", api_key=KEY, api_url="https://h", options={}, byok=byok)
    request = urlopen.requests[0]
    assert request.full_url == "https://h/v1/extract/embeddings"
    assert request.get_header("X-byok-embedding-key") == BYOK_KEY
    assert request.get_header("X-byok-embedding-base-url") == "https://b"


def test_error_body_with_code_and_message(urlopen):
    body = json.dumps({"error": {"code": "insufficient_credits", "message": "Buy"}}).encode()
    urlopen.outcome = http_error(402, body)
    with pytest.raises(_api.ApiError) as raised:
        post()
    assert str(raised.value) == "402 insufficient_credits: Buy"


def test_error_body_that_is_not_json(urlopen):
    urlopen.outcome = http_error(500, b"oops")
    with pytest.raises(_api.ApiError) as raised:
        post()
    assert str(raised.value) == "the hosted API answered 500"


def test_error_message_echoing_the_keys_is_scrubbed(urlopen):
    text = f"bad {KEY} and {BYOK_KEY}"
    body = json.dumps({"error": {"code": "x", "message": text}}).encode()
    urlopen.outcome = http_error(400, body)
    with pytest.raises(_api.ApiError) as raised:
        post(byok=_api.Byok(BYOK_KEY))
    assert str(raised.value) == "400 x: bad [redacted] and [redacted]"


@pytest.mark.parametrize("failure", [urllib.error.URLError("down"), TimeoutError()])
def test_unreachable_host(urlopen, failure):
    urlopen.outcome = failure
    with pytest.raises(_api.ApiError, match="^the hosted API is not reachable$"):
        post()


def test_api_options_pages_are_one_based_and_optional_fields_omitted():
    options = _api.api_options(
        pages=[0, 2],
        quality="fast",
        chunking_strategy="basic",
        max_characters=500,
        overlap=0,
        new_after_n_chars=None,
        combine_text_under_n_chars=10,
    )
    assert options["pages"] == [1, 3]
    assert "new_after_n_chars" not in options


def test_chunk_metadata_defaults_and_optional_fields():
    plain = _api.chunk_metadata("a.pdf", {})
    assert plain["page"] == 0
    assert "parent_id" not in plain and "language" not in plain
    full = _api.chunk_metadata("a.pdf", {"parent_id": "p", "language": "nl"})
    assert full["parent_id"] == "p" and full["language"] == "nl"


def test_flatten_metadata_rules():
    flat = _api.flatten_metadata(
        {
            "bbox": [1, 2, 3, 4],
            "section_path": ["A", "B"],
            "extra": {"b": 1, "a": 2},
            "gone": None,
            "embedding": [0.5],
            "page": 3,
        }
    )
    assert (flat["bbox_x0"], flat["bbox_y0"], flat["bbox_x1"], flat["bbox_y1"]) == (1, 2, 3, 4)
    assert flat["section_path"] == "A > B"
    assert flat["extra"] == '{"a":2,"b":1}'
    assert "gone" not in flat
    assert flat["embedding"] == [0.5]
    assert flat["page"] == 3


def test_flatten_metadata_keeps_a_short_bbox_as_json():
    assert _api.flatten_metadata({"bbox": [1, 2, 3]}) == {"bbox": "[1,2,3]"}


def test_embedding_metadata_of_an_empty_answer():
    meta = _api.embedding_metadata({})
    assert meta["data_left_eu"] is False


@pytest.mark.parametrize("body", [b'{"error": "rate limited"}', b'{"error": null}'])
def test_error_whose_error_is_not_an_object(urlopen, body):
    urlopen.outcome = http_error(429, body)
    with pytest.raises(_api.ApiError) as raised:
        post()
    assert str(raised.value) == "the hosted API answered 429"
    assert KEY not in str(raised.value)


@pytest.mark.parametrize("body", [b"<html>", b"[]"])
def test_success_body_that_is_not_a_json_object(urlopen, body):
    urlopen.outcome = Answer(body)
    with pytest.raises(_api.ApiError) as raised:
        _api.fetch_chunks_bytes(b"%PDF", api_key=KEY, api_url="https://h", options={})
    assert str(raised.value) == "the hosted API sent an answer that is not a JSON object"
    assert KEY not in str(raised.value)
