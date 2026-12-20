# Copyright (c) 2026 Innovation Trigger B.V. All rights reserved.
"""Pins of the hosted-API client's request shape, answer rules and metadata defaults.

No network: ``urlopen`` is replaced by a stub that records the request.
"""

import http.server
import io
import json
import threading
import urllib.error

import pytest

from llama_index.readers.pdfluent import _api

KEY = "pk-secret"
BYOK_KEY = "byok-secret"
BYOK_URL = "https://byok.example/v1"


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
    """Replace the opener's open; ``stub.requests`` records the Request, ``stub.outcome`` sets the answer."""

    class Stub:
        def __init__(self):
            self.requests = []
            self.outcome = Answer(b'{"chunks": []}')

        def __call__(self, request, timeout=None):
            self.requests.append(request)
            if isinstance(self.outcome, BaseException):
                raise self.outcome
            return self.outcome

    stub = Stub()
    monkeypatch.setattr(_api._OPENER, "open", stub)
    return stub


def http_error(code, body):
    return urllib.error.HTTPError("https://h", code, "x", {}, io.BytesIO(body))


def post(path=_api.CHUNKS_PATH, pdf=b"%PDF", **kw):
    kw.setdefault("api_key", KEY)
    kw.setdefault("api_url", "https://h")
    kw.setdefault("options", {})
    return _api._post(path, pdf, **kw)


def test_chunks_post_goes_to_the_chunks_path_with_the_key_and_no_byok_header(urlopen):
    post()
    request = urlopen.requests[0]
    assert request.full_url == "https://h/v1/extract/chunks"
    assert request.get_method() == "POST"
    assert request.get_header("X-api-key") == KEY
    assert not request.has_header("X-byok-embedding-key")
    assert not request.has_header("X-byok-embedding-base-url")


def test_embeddings_post_carries_the_byok_key_and_the_base_url_when_given(urlopen):
    byok = _api.Byok(BYOK_KEY, BYOK_URL)
    post(_api.EMBEDDINGS_PATH, byok=byok)
    request = urlopen.requests[0]
    assert request.full_url == "https://h/v1/extract/embeddings"
    assert request.get_header("X-byok-embedding-key") == BYOK_KEY
    assert request.get_header("X-byok-embedding-base-url") == BYOK_URL


def test_embeddings_post_without_a_base_url_has_no_base_url_header(urlopen):
    post(_api.EMBEDDINGS_PATH, byok=_api.Byok(BYOK_KEY))
    request = urlopen.requests[0]
    assert request.get_header("X-byok-embedding-key") == BYOK_KEY
    assert not request.has_header("X-byok-embedding-base-url")


def test_multipart_body_holds_the_pdf_bytes_unchanged_and_the_options(urlopen):
    pdf = b"%PDF-1.7\r\n--not-a-boundary\r\n\x00\xff\r\n--"
    post(pdf=pdf, options={"quality": "high"})
    request = urlopen.requests[0]
    body = request.data
    boundary = request.get_header("Content-type").split("boundary=")[1]
    file_part = body.split(f"--{boundary}".encode())[1]
    assert file_part.split(b"\r\n\r\n", 1)[1] == pdf + b"\r\n"
    assert pdf in body
    assert b'name="options"\r\n\r\n{"quality": "high"}\r\n' in body
    assert body.endswith(f"--{boundary}--\r\n".encode())


def test_a_402_body_with_code_and_message(urlopen):
    body = json.dumps({"error": {"code": "code", "message": "message"}}).encode()
    urlopen.outcome = http_error(402, body)
    with pytest.raises(_api.ApiError) as raised:
        post()
    assert str(raised.value) == "402 code: message"


def test_an_error_that_is_a_string_gives_the_status_only(urlopen):
    urlopen.outcome = http_error(402, b'{"error": "nope"}')
    with pytest.raises(_api.ApiError) as raised:
        post()
    assert str(raised.value) == "the hosted API answered 402"


def test_an_answer_that_is_a_json_list_is_refused(urlopen):
    urlopen.outcome = Answer(b"[]")
    with pytest.raises(_api.ApiError, match="not a JSON object"):
        post()


def test_fetch_chunks_bytes_returns_the_chunks_list(urlopen):
    urlopen.outcome = Answer(b'{"chunks": [{"text": "a"}]}')
    chunks = _api.fetch_chunks_bytes(b"%PDF", api_key=KEY, api_url="https://h", options={})
    assert chunks == [{"text": "a"}]


def test_chunk_metadata_counts_pages_from_zero():
    assert _api.chunk_metadata("s", {"page_number": 3})["page"] == 2


def test_chunk_metadata_without_a_page_number_is_page_zero():
    assert _api.chunk_metadata("s", {})["page"] == 0


def test_api_options_without_pages_has_no_pages_key():
    options = _api.api_options(
        quality="fast",
        chunking_strategy="by_title",
        max_characters=500,
        new_after_n_chars=None,
        overlap=0,
        pages=None,
        combine_text_under_n_chars=0,
    )
    assert "pages" not in options
    assert "model" not in options
    assert "region" not in options


def test_api_options_with_a_model_and_a_region_sets_both():
    options = _api.api_options(
        quality="fast",
        chunking_strategy="by_title",
        max_characters=500,
        new_after_n_chars=None,
        overlap=0,
        pages=[0, 2],
        combine_text_under_n_chars=0,
        embedding_model="m",
        embedding_region="eu",
    )
    assert options["pages"] == [1, 3]
    assert options["model"] == "m"
    assert options["region"] == "eu"


def test_embedding_metadata_of_an_empty_answer_did_not_leave_the_eu():
    meta = _api.embedding_metadata({})
    assert meta["data_left_eu"] is False
    assert meta["embedding_model"] is None
    assert meta["embedding_region"] is None


def test_byok_resolve_takes_the_environment_key_for_an_empty_argument(monkeypatch):
    monkeypatch.setenv("PDFLUENT_BYOK_EMBEDDING_KEY", "env-byok")
    byok = _api.Byok.resolve("", None)
    assert byok.headers() == {"x-byok-embedding-key": "env-byok"}


def test_repr_of_a_byok_holds_neither_key():
    text = repr(_api.Byok(BYOK_KEY, BYOK_URL))
    assert BYOK_KEY not in text
    assert BYOK_URL not in text


@pytest.mark.parametrize("code", [400, 401, 402, 429, 500])
def test_no_api_error_text_holds_either_key(urlopen, code):
    echo = json.dumps({"error": {"code": KEY, "message": f"{BYOK_KEY} {BYOK_URL}"}}).encode()
    urlopen.outcome = http_error(code, echo)
    with pytest.raises(_api.ApiError) as raised:
        post(_api.EMBEDDINGS_PATH, byok=_api.Byok(BYOK_KEY, BYOK_URL))
    for secret in (KEY, BYOK_KEY, BYOK_URL):
        assert secret not in str(raised.value)


def test_unreachable_host_text_holds_neither_key(urlopen):
    urlopen.outcome = urllib.error.URLError(f"{KEY} {BYOK_KEY}")
    with pytest.raises(_api.ApiError) as raised:
        post(_api.EMBEDDINGS_PATH, byok=_api.Byok(BYOK_KEY))
    assert str(raised.value) == "the hosted API is not reachable"


def test_chunks_post_never_carries_byok_headers_even_with_a_byok_given(urlopen):
    _api.fetch_chunks_bytes(
        b"%PDF", api_key=KEY, api_url="https://h", options={}, byok=_api.Byok(BYOK_KEY, BYOK_URL)
    )
    request = urlopen.requests[0]
    assert request.full_url == "https://h/v1/extract/chunks"
    assert not request.has_header("X-byok-embedding-key")
    assert not request.has_header("X-byok-embedding-base-url")


class RedirectServer:
    """A loopback server that answers every request with a redirect and records the requests."""

    def __init__(self, status):
        outer = self
        self.paths = []
        self.keys = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("content-length", 0)))
                outer.paths.append(self.path)
                outer.keys.append(self.headers.get("x-api-key"))
                self.send_response(status)
                self.send_header("Location", "http://other.example/")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_refused_and_not_followed(status):
    with RedirectServer(status) as server:
        with pytest.raises(_api.ApiError) as raised:
            post(api_url=server.url, byok=_api.Byok(BYOK_KEY, BYOK_URL))
    assert str(raised.value) == "the hosted API redirected the request; not following it with your key"
    assert server.paths == ["/v1/extract/chunks"]


@pytest.mark.parametrize("key", [f"{KEY}\n", f"{KEY}\r", f"{KEY}\x00", KEY + "\u20ac"])
def test_an_api_key_that_is_not_a_header_value_is_an_api_error_without_the_key(urlopen, key):
    with pytest.raises(_api.ApiError) as raised:
        post(api_key=key)
    assert str(raised.value) == "the API key is not a valid header value"
    assert KEY not in str(raised.value)
    assert urlopen.requests == []


@pytest.mark.parametrize("key", [f"{BYOK_KEY}\r", BYOK_KEY + "\u20ac"])
def test_a_byok_key_that_is_not_a_header_value_is_an_api_error_without_the_key(urlopen, key):
    with pytest.raises(_api.ApiError) as raised:
        post(_api.EMBEDDINGS_PATH, byok=_api.Byok(key))
    assert "BYOK" in str(raised.value)
    assert BYOK_KEY not in str(raised.value)
    assert urlopen.requests == []


def test_a_byok_base_url_with_a_newline_is_an_api_error_without_the_url(urlopen):
    with pytest.raises(_api.ApiError) as raised:
        post(_api.EMBEDDINGS_PATH, byok=_api.Byok(BYOK_KEY, "https://b.example/\nx"))
    assert "BYOK" in str(raised.value)
    assert "b.example" not in str(raised.value)
    assert urlopen.requests == []


FETCH = dict(api_key=KEY, api_url="https://h", options={})


@pytest.mark.parametrize(
    "body",
    [b"{}", b'{"chunks": null}', b'{"chunks": {"a": 1}}', b'{"chunks": "ab"}', b'{"chunks": ["x"]}'],
)
def test_chunks_answer_without_a_list_of_objects_is_an_api_error(urlopen, body):
    urlopen.outcome = Answer(body)
    with pytest.raises(_api.ApiError, match="the hosted API sent no chunks list"):
        _api.fetch_chunks_bytes(b"%PDF", **FETCH)


@pytest.mark.parametrize("body", [b"{}", b'{"chunks": null}', b'{"chunks": ["x"]}'])
def test_embeddings_answer_without_a_list_of_objects_is_an_api_error(urlopen, body):
    urlopen.outcome = Answer(body)
    with pytest.raises(_api.ApiError, match="the hosted API sent no chunks list"):
        _api.fetch_embeddings_bytes(b"%PDF", byok=_api.Byok(BYOK_KEY), **FETCH)


@pytest.mark.parametrize("page", [None, "x", 0, -2, True, 1.5])
def test_chunk_metadata_falls_back_to_page_zero_for_a_bad_page_number(page):
    assert _api.chunk_metadata("s", {"page_number": page})["page"] == 0


@pytest.mark.parametrize("chunk", [{}, {"text": None}, {"text": 3}])
def test_a_chunk_without_text_is_an_api_error(chunk):
    with pytest.raises(_api.ApiError, match="the hosted API sent a chunk without text"):
        _api.chunk_text(chunk)


@pytest.mark.parametrize(
    "chunk",
    [{"text": "a"}, {"text": "a", "embedding": None}, {"text": "a", "embedding": []},
     {"text": "a", "embedding": ["x"]}, {"text": "a", "embedding": [True]}],
)
def test_a_chunk_without_an_embedding_is_an_api_error(chunk):
    with pytest.raises(_api.ApiError, match="the hosted API sent a chunk without an embedding"):
        _api.chunk_embedding(chunk)


def test_a_whole_chunk_gives_its_text_and_its_embedding_as_floats():
    assert _api.chunk_text({"text": "a"}) == "a"
    assert _api.chunk_embedding({"embedding": [1, 0.5]}) == [1.0, 0.5]


NO_TEXT = b'{"chunks": [{"page_number": 1}]}'
NO_EMBEDDING = b'{"chunks": [{"text": "a", "page_number": 1}], "model": "m"}'


@pytest.mark.parametrize("body,embed,what", [(NO_TEXT, False, "text"), (NO_EMBEDDING, True, "an embedding")])
def test_the_reader_answers_a_chunk_without_a_field_with_an_api_error(urlopen, tmp_path, body, embed, what):
    from llama_index.readers.pdfluent import PDFluentReader

    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    urlopen.outcome = Answer(body)
    with pytest.raises(_api.ApiError, match=f"a chunk without {what}"):
        PDFluentReader(api_key=KEY, api_url="https://h", embed=embed).load_data(str(pdf))
