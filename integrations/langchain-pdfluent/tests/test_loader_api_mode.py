"""API mode: the loader reads its chunks from the hosted API. A local HTTP server plays the API."""

import http.server
import json
import os
import threading

import pytest

from langchain_pdfluent import PDFluentLoader

STRUCTURED_PDF = os.path.join(os.path.dirname(__file__), "..", "..", "..", "fixtures", "structured.pdf")
CHUNKS = {"chunks": [
    {"element_id": "chunk-1", "type": "composite", "text": "Safety rules\n\nWear boots.", "page_number": 1,
     "bbox": [1, 2, 3, 4], "parent_id": None, "language": "en", "source_element_ids": ["a", "b"]},
    {"element_id": "chunk-2", "type": "table", "text": "Band | Units", "page_number": 2,
     "bbox": [1, 2, 3, 4], "parent_id": "a", "language": "en", "source_element_ids": ["t"]},
]}


class Api:
    def __init__(self, status=200, body=None):
        self.seen = []
        outer, payload = self, json.dumps(body if body is not None else CHUNKS).encode()

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                outer.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, self.rfile.read(n)))
                self.send_response(status)
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def api():
    a = Api()
    yield a
    a.server.shutdown()


def test_api_mode_returns_one_document_per_hosted_chunk_with_zero_based_pages(api):
    docs = PDFluentLoader(STRUCTURED_PDF, api_key="sk-test-key", api_url=api.url).load()
    assert [d.page_content for d in docs] == ["Safety rules\n\nWear boots.", "Band | Units"]
    assert [d.metadata["page"] for d in docs] == [0, 1]
    assert docs[1].metadata["kind"] == "table" and docs[1].metadata["parent_id"] == "a"
    assert docs[0].metadata["source_element_ids"] == ["a", "b"]
    path, headers, body = api.seen[0]
    assert path == "/v1/extract/chunks" and headers["x-api-key"] == "sk-test-key"
    assert b'"chunking_strategy": "by_title"' in body and len(body) > 1000


def test_options_and_one_based_pages_are_sent(api):
    list(PDFluentLoader(STRUCTURED_PDF, api_key="k", api_url=api.url, pages=[0, 1],
                        chunking_strategy="by_page", max_characters=300, combine_text_under_n_chars=50).lazy_load())
    body = api.seen[0][2].decode("latin-1")
    assert '"pages": [1, 2]' in body and '"chunking_strategy": "by_page"' in body
    assert '"max_characters": 300' in body and '"combine_text_under_n_chars": 50' in body


def test_the_environment_key_turns_api_mode_on(api, monkeypatch):
    monkeypatch.setenv("PDFLUENT_API_KEY", "sk-env")
    monkeypatch.setenv("PDFLUENT_API_URL", api.url)
    list(PDFluentLoader(STRUCTURED_PDF).lazy_load())
    assert api.seen[0][1]["x-api-key"] == "sk-env"


def test_without_a_key_nothing_goes_over_the_network(monkeypatch):
    monkeypatch.delenv("PDFLUENT_API_KEY", raising=False)
    assert PDFluentLoader(STRUCTURED_PDF).api_key is None


def test_the_key_stays_out_of_the_repr_and_the_errors():
    loader = PDFluentLoader(STRUCTURED_PDF, api_key="sk-very-secret", api_url="http://127.0.0.1:1")
    assert "sk-very-secret" not in repr(loader)
    with pytest.raises(Exception) as e:
        loader.load()
    assert "sk-very-secret" not in str(e.value)


def test_an_api_refusal_names_its_code():
    a = Api(status=402, body={"error": {"code": "insufficient_credits", "message": "Buy credits."}})
    try:
        with pytest.raises(RuntimeError, match="402 insufficient_credits"):
            PDFluentLoader(STRUCTURED_PDF, api_key="k", api_url=a.url).load()
    finally:
        a.server.shutdown()


def test_api_mode_refuses_options_it_cannot_honour():
    with pytest.raises(ValueError):
        PDFluentLoader(STRUCTURED_PDF, api_key="k", mode="markdown")
    with pytest.raises(ValueError):
        PDFluentLoader(STRUCTURED_PDF, api_key="k", first_page=2)


CANARY = "sk-canary-7f3a9c1e-DO-NOT-LEAK"


class EmbApi:
    """A hosted API that answers /v1/extract/embeddings, and can echo the key it received in an error."""

    def __init__(self, echo_error=False):
        self.seen = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                headers = {k.lower(): v for k, v in self.headers.items()}
                outer.seen.append((self.path, headers, self.rfile.read(n)))
                if echo_error:
                    payload = json.dumps({"error": {"code": "embedding_upstream_failed",
                                                    "message": "provider said: " + headers.get("x-byok-embedding-key", "")}}).encode()
                    status = 500
                elif self.path.endswith("/embeddings"):
                    payload = json.dumps({"model": "mistralai/mistral-embed-2312", "region": "eu", "data_left_eu": False,
                                          "chunks": [dict(c, embedding=[0.5, 0.25]) for c in CHUNKS["chunks"]]}).encode()
                    status = 200
                else:
                    payload = json.dumps(CHUNKS).encode()
                    status = 200
                self.send_response(status)
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def _writes(monkeypatch):
    """Records every open() for writing: the clients must write nothing."""
    import builtins

    real, writes = builtins.open, []

    def spy(file, mode="r", *a, **k):
        if any(c in str(mode) for c in "wax+"):
            writes.append(str(file))
        return real(file, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    return writes


def test_embed_sends_the_vectors_and_the_byok_key_on_the_embeddings_call_only(monkeypatch):
    a = EmbApi()
    monkeypatch.setenv("PDFLUENT_BYOK_EMBEDDING_KEY", CANARY)
    # Not embedding: the key in the environment is not sent with a chunks call.
    list(PDFluentLoader(STRUCTURED_PDF, api_key='k', api_url=a.url).lazy_load())
    assert a.seen[0][0] == "/v1/extract/chunks" and "x-byok-embedding-key" not in a.seen[0][1]
    # Embedding: the key goes with this one call, and the vectors and the region come back.
    docs = list(PDFluentLoader(STRUCTURED_PDF, api_key='k', api_url=a.url, embed=True, embedding_model='codestral-embed', embedding_region='eu').lazy_load())
    path, headers, body = a.seen[1]
    assert path == "/v1/extract/embeddings" and headers["x-byok-embedding-key"] == CANARY
    assert b'"model": "codestral-embed"' in body and b'"region": "eu"' in body
    assert [d.metadata['embedding'] for d in docs] == [[0.5, 0.25], [0.5, 0.25]]
    assert all(d.metadata["embedding_model"] == "mistralai/mistral-embed-2312" and d.metadata["data_left_eu"] is False for d in docs)


def test_the_key_can_be_given_per_object_with_its_base_url(monkeypatch):
    monkeypatch.delenv("PDFLUENT_BYOK_EMBEDDING_KEY", raising=False)
    a = EmbApi()
    list(PDFluentLoader(STRUCTURED_PDF, api_key='k', api_url=a.url, embed=True, embedding_model='text-embedding-3-small', byok_embedding_key=CANARY, byok_embedding_base_url='https://api.example.com/v1').lazy_load())
    headers = a.seen[0][1]
    assert headers["x-byok-embedding-key"] == CANARY and headers["x-byok-embedding-base-url"] == "https://api.example.com/v1"


def test_the_key_is_never_in_a_repr_a_log_a_message_a_document_or_a_file(monkeypatch, caplog, capsys, tmp_path):
    import logging

    caplog.set_level(logging.DEBUG)
    monkeypatch.delenv("PDFLUENT_BYOK_EMBEDDING_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    writes = _writes(monkeypatch)
    a = EmbApi()
    obj = PDFluentLoader(STRUCTURED_PDF, api_key='k', api_url=a.url, embed=True, embedding_model='m', byok_embedding_key=CANARY)
    docs = list(obj.lazy_load())
    shown = " ".join([repr(obj), str(obj), repr(vars(obj)), str(docs), repr([d.metadata for d in docs])])
    assert CANARY not in shown
    out, err = capsys.readouterr()
    assert CANARY not in out + err + caplog.text
    assert writes == [] and list(tmp_path.iterdir()) == [], "nothing is written to disk"
    # A provider that echoes the key in its error does not get it into ours.
    e = EmbApi(echo_error=True)
    bad = PDFluentLoader(STRUCTURED_PDF, api_key='k', api_url=e.url, embed=True, embedding_model='m', byok_embedding_key=CANARY)
    with pytest.raises(RuntimeError) as raised:
        list(bad.lazy_load())
    assert CANARY not in str(raised.value) and "[redacted]" in str(raised.value)
    assert CANARY not in caplog.text


def test_a_key_without_embedding_or_without_api_mode_is_refused_without_naming_it(monkeypatch):
    monkeypatch.delenv("PDFLUENT_API_KEY", raising=False)
    monkeypatch.delenv("PDFLUENT_BYOK_EMBEDDING_KEY", raising=False)
    for kw in (dict(api_key="k", byok_embedding_key=CANARY),
               dict(embed=True, byok_embedding_key=CANARY),
               dict(api_key="k", embed=True, byok_embedding_base_url="https://x.example.com")):
        with pytest.raises(ValueError) as e:
            PDFluentLoader(STRUCTURED_PDF, **kw)
        assert CANARY not in str(e.value)
