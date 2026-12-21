"""The hosted API client, and the MCP tools that run on it when PDFLUENT_API_KEY is set.

A local HTTP server stands in for the hosted API: no real call, no real key.
"""

import json
import os
import threading
import http.server

import pytest

from pdfluent_mcp import hosted
from test_server import FIXTURES, ROOT, STRUCTURED_PDF, _call, _error, _payload


class _Fake:
    def __init__(self, status=200, body=b'{"ok": true}', content_type="application/json"):
        self.requests = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                outer.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, self.rfile.read(n)))
                self.send_response(status)
                self.send_header("content-type", content_type)
                self.send_header("x-pdfluent-credits", "8")
                self.send_header("x-pdfluent-pages", "2")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def fake():
    f = _Fake(body=json.dumps({"model": "bge-m3", "chunk_count": 1, "chunks": []}).encode())
    yield f
    f.close()


OP = {"path": "/v1/extract/embeddings", "output": "json"}


def test_the_client_sends_the_key_the_file_and_the_options_and_reads_the_cost(fake):
    client = hosted.HostedClient("sk-test-key", fake.url)
    res = client.call(OP, [b"%PDF-fake"], {"model": "bge-m3"})
    path, headers, body = fake.requests[0]
    assert path == "/v1/extract/embeddings"
    assert headers["x-api-key"] == "sk-test-key"
    assert b"%PDF-fake" in body and b'"model": "bge-m3"' in body
    assert (res.credits, res.pages) == (8, 2)
    assert json.loads(res.body)["model"] == "bge-m3"


def test_the_key_never_shows_in_repr_or_errors():
    client = hosted.HostedClient("sk-very-secret", "http://127.0.0.1:1")
    assert "sk-very-secret" not in repr(client)
    with pytest.raises(hosted.HostedError) as e:
        client.call(OP, [b"x"], None)
    assert "sk-very-secret" not in str(e.value)


def test_an_error_answer_names_its_code():
    f = _Fake(status=402, body=b'{"error": {"code": "insufficient_credits", "message": "Buy credits."}}')
    try:
        with pytest.raises(hosted.HostedError, match="402 insufficient_credits"):
            hosted.HostedClient("k", f.url).call(OP, [b"x"], None)
    finally:
        f.close()


def test_from_env_needs_a_key():
    assert hosted.HostedClient.from_env({}) is None
    c = hosted.HostedClient.from_env({"PDFLUENT_API_KEY": "k", "PDFLUENT_API_URL": "http://h.test/"})
    assert c is not None and c.base_url == "http://h.test"


def test_a_tool_without_a_local_binding_runs_on_the_hosted_api_when_a_key_is_set(fake):
    env = {"PDFLUENT_API_KEY": "sk-test-key", "PDFLUENT_API_URL": fake.url}
    out = _payload(_call("extract_embeddings", {"files": [STRUCTURED_PDF], "options": {"model": "bge-m3"}}, args=ROOT, env=env))
    assert out["model"] == "bge-m3"
    path, headers, body = fake.requests[0]
    assert path == "/v1/extract/embeddings" and headers["x-api-key"] == "sk-test-key"
    assert len(body) > 1000, "the PDF travelled as the request body"


def test_the_same_tool_without_a_key_says_how_to_enable_it():
    env = {"PDFLUENT_API_KEY": ""}
    assert "PDFLUENT_API_KEY" in _error(_call("extract_embeddings", {"files": [STRUCTURED_PDF]}, args=ROOT, env=env))


def test_the_hosted_api_failing_is_a_tool_error_without_the_key():
    f = _Fake(status=402, body=b'{"error": {"code": "insufficient_credits", "message": "Buy credits."}}')
    try:
        env = {"PDFLUENT_API_KEY": "sk-secret-123", "PDFLUENT_API_URL": f.url}
        text = _error(_call("extract_embeddings", {"files": [STRUCTURED_PDF]}, args=ROOT, env=env))
        assert "insufficient_credits" in text and "sk-secret-123" not in text
    finally:
        f.close()


def test_the_unstructured_style_tool_runs_on_the_hosted_api_with_its_options():
    f = _Fake(body=json.dumps([{"type": "Title", "element_id": "x", "text": "Safety rules", "metadata": {}}]).encode())
    try:
        env = {"PDFLUENT_API_KEY": "sk-test-key", "PDFLUENT_API_URL": f.url}
        out = _payload(_call("compat_unstructured_general", {"files": [STRUCTURED_PDF], "options": {"strategy": "fast"}}, args=ROOT, env=env))
        assert out["elements"][0]["type"] == "Title"
        path, headers, body = f.requests[0]
        assert path == "/v1/compat/unstructured/general" and b'"strategy": "fast"' in body
    finally:
        f.close()


def test_the_schema_tool_runs_on_the_hosted_api_and_sends_the_model_key_from_the_environment():
    f = _Fake(body=json.dumps({"data": {"title": "Safety"}, "model": "gemini-2.5-flash-lite"}).encode())
    try:
        env = {"PDFLUENT_API_KEY": "sk-test-key", "PDFLUENT_API_URL": f.url, "PDFLUENT_BYOK_MODEL_KEY": "sk-model-canary"}
        schema = {"type": "object", "properties": {"title": {"type": "string"}}}
        out = _payload(_call("extract_schema", {"files": [STRUCTURED_PDF], "options": {"schema": schema}}, args=ROOT, env=env))
        assert out["data"]["title"] == "Safety"
        path, headers, body = f.requests[0]
        assert path == "/v1/extract/schema" and headers["x-byok-model-key"] == "sk-model-canary"
        assert "sk-model-canary" not in json.dumps(out)
    finally:
        f.close()


def test_the_ai_tools_run_on_the_hosted_api_and_send_the_model_key_from_the_environment():
    cases = {
        "ai_classify": ("/v1/ai/classify", {"labels": ["report", "invoice"]}),
        "ai_query": ("/v1/ai/query", {"question": "What is it about?"}),
        "ai_summarize": ("/v1/ai/summarize", {"length": "short"}),
    }
    for tool, (route, options) in cases.items():
        f = _Fake(body=json.dumps({"model": "gemini-2.5-flash-lite", "usage": {"input_tokens": 1}}).encode())
        try:
            env = {"PDFLUENT_API_KEY": "sk-test-key", "PDFLUENT_API_URL": f.url, "PDFLUENT_BYOK_MODEL_KEY": "sk-model-canary"}
            out = _payload(_call(tool, {"files": [STRUCTURED_PDF], "options": options}, args=ROOT, env=env))
            path, headers, body = f.requests[0]
            assert path == route and headers["x-byok-model-key"] == "sk-model-canary", tool
            assert "sk-model-canary" not in json.dumps(out), tool
        finally:
            f.close()


def test_the_ai_tools_say_they_need_the_hosted_api_without_a_key():
    for tool in ("ai_classify", "ai_query", "ai_summarize"):
        text = _error(_call(tool, {"files": [STRUCTURED_PDF], "options": {}}, args=ROOT, env={"PDFLUENT_API_KEY": ""}))
        assert "PDFLUENT_API_KEY" in text, tool


# -- your own provider key and destination: pass-through only --------------------------------------

CANARY = "sk-canary-7f3a9c1e-DO-NOT-LEAK"
EMBED_OP = {"id": "extract.embeddings", "path": "/v1/extract/embeddings", "output": "json"}
INFO_OP = {"id": "info", "path": "/v1/info", "output": "json"}


def test_the_embedding_key_goes_with_the_embedding_operation_only_and_a_destination_with_any(fake):
    client = hosted.HostedClient(
        "sk-test-key", fake.url,
        byok_embedding_key=CANARY, byok_embedding_base_url="https://api.example.com/v1",
        byok_destination_url="https://hooks.example.com/in", byok_destination_auth="Bearer dest-secret",
    )
    client.call(EMBED_OP, [b"%PDF-fake"], {"model": "m"})
    client.call(INFO_OP, [b"%PDF-fake"], None)
    _, embed_headers, _ = fake.requests[0]
    _, info_headers, _ = fake.requests[1]
    assert embed_headers["x-byok-embedding-key"] == CANARY
    assert embed_headers["x-byok-embedding-base-url"] == "https://api.example.com/v1"
    assert "x-byok-embedding-key" not in info_headers, "the provider key goes only where it is used"
    for h in (embed_headers, info_headers):
        assert h["x-byok-destination-url"] == "https://hooks.example.com/in"
        assert h["x-byok-destination-auth"] == "Bearer dest-secret"


SCHEMA_OP = {"id": "extract.schema", "path": "/v1/extract/schema", "output": "json"}
PARTITION_OP = {"id": "partition", "path": "/v1/partition", "output": "json"}


def test_the_model_key_goes_only_where_a_model_runs(fake):
    client = hosted.HostedClient(
        "sk-test-key", fake.url, byok_model_key=CANARY, byok_model_base_url="https://openrouter.ai/api/v1",
    )
    client.call(SCHEMA_OP, [b"%PDF-fake"], {"schema": {"type": "object"}})
    client.call(PARTITION_OP, [b"%PDF-fake"], {"quality": "max"})
    client.call(PARTITION_OP, [b"%PDF-fake"], {})
    client.call(INFO_OP, [b"%PDF-fake"], None)
    sent = [h for _, h, _ in fake.requests]
    assert sent[0]["x-byok-model-key"] == CANARY and sent[0]["x-byok-model-base-url"] == "https://openrouter.ai/api/v1"
    assert sent[1]["x-byok-model-key"] == CANARY
    assert "x-byok-model-key" not in sent[2] and "x-byok-model-key" not in sent[3]
    assert CANARY not in repr(client)
    with pytest.raises(ValueError) as e:
        hosted.HostedClient("sk-test-key", fake.url, byok_model_base_url="https://openrouter.ai/api/v1")
    assert CANARY not in str(e.value)


def test_the_byok_values_come_from_the_environment(fake):
    env = {
        "PDFLUENT_API_KEY": "k", "PDFLUENT_API_URL": fake.url,
        "PDFLUENT_BYOK_EMBEDDING_KEY": CANARY, "PDFLUENT_BYOK_DESTINATION_URL": "https://hooks.example.com/in",
    }
    client = hosted.HostedClient.from_env(env)
    client.call(EMBED_OP, [b"x"], None)
    headers = fake.requests[0][1]
    assert headers["x-byok-embedding-key"] == CANARY and "x-byok-destination-auth" not in headers


def test_a_byok_value_alone_is_refused_without_naming_it():
    for kw in ({"byok_embedding_base_url": "https://x.example.com"}, {"byok_destination_auth": CANARY}):
        with pytest.raises(ValueError) as e:
            hosted.HostedClient("k", "http://127.0.0.1:1", **kw)
        assert CANARY not in str(e.value)


def test_no_byok_value_is_in_a_repr_a_log_an_error_or_a_file(monkeypatch, caplog, capsys, tmp_path):
    import builtins
    import logging

    caplog.set_level(logging.DEBUG)
    monkeypatch.chdir(tmp_path)
    real, writes = builtins.open, []

    def spy(file, mode="r", *a, **k):
        if any(c in str(mode) for c in "wax+"):
            writes.append(str(file))
        return real(file, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)

    class Echo:
        """A server that answers an error quoting the key it was sent."""

        def __init__(self):
            outer = self

            class H(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a):
                    pass

                def do_POST(self):
                    n = int(self.headers.get("content-length") or 0)
                    self.rfile.read(n)
                    body = json.dumps({"error": {"code": "embedding_upstream_failed",
                                                 "message": "provider said " + self.headers.get("x-byok-embedding-key", "")
                                                 + " " + self.headers.get("x-byok-destination-auth", "")}}).encode()
                    self.send_response(500)
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
            self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
            threading.Thread(target=self.server.serve_forever, daemon=True).start()

    echo = Echo()
    try:
        client = hosted.HostedClient("sk-test-key", echo.url, byok_embedding_key=CANARY,
                                     byok_destination_url="https://hooks.example.com/CANARY-URL",
                                     byok_destination_auth="Bearer CANARY-AUTH")
        shown = " ".join([repr(client), str(client), repr(vars(client).keys())])
        assert CANARY not in shown and "CANARY-AUTH" not in shown
        with pytest.raises(hosted.HostedError) as raised:
            client.call(EMBED_OP, [b"x"], None)
        text = str(raised.value)
        assert CANARY not in text and "CANARY-AUTH" not in text and "[redacted]" in text
    finally:
        echo.server.shutdown()
    out, err = capsys.readouterr()
    assert CANARY not in out + err + caplog.text and "CANARY-AUTH" not in out + err + caplog.text
    assert writes == [] and list(tmp_path.iterdir()) == [], "nothing is written to disk"


def test_the_embedding_tool_sends_the_key_from_the_servers_environment(fake):
    env = {"PDFLUENT_API_KEY": "sk-test-key", "PDFLUENT_API_URL": fake.url, "PDFLUENT_BYOK_EMBEDDING_KEY": CANARY}
    result = _call("extract_embeddings", {"files": [STRUCTURED_PDF], "options": {"model": "m"}}, args=ROOT, env=env)
    out = _payload(result)
    assert out["model"] == "bge-m3"
    assert fake.requests[0][1]["x-byok-embedding-key"] == CANARY
    assert CANARY not in json.dumps(out), "the key is not echoed to the model"


def test_the_barcode_tool_runs_on_the_hosted_api_and_returns_its_json():
    body = {"pages_read": 1, "barcodes": [{"page": 1, "format": "qr_code", "value": "https://pdfluent.com/", "bbox": [0, 0, 1, 1]}], "mrz": [], "skipped": []}
    f = _Fake(body=json.dumps(body).encode())
    try:
        env = {"PDFLUENT_API_KEY": "sk-test-key", "PDFLUENT_API_URL": f.url}
        out = _payload(_call("barcodes_read", {"files": [STRUCTURED_PDF], "options": {"formats": ["qr_code"]}}, args=ROOT, env=env))
        assert out["barcodes"][0]["value"] == "https://pdfluent.com/"
        path, headers, sent = f.requests[0]
        assert path == "/v1/barcodes/read" and b'"formats": ["qr_code"]' in sent
    finally:
        f.close()


def test_the_ocr_and_page_box_tools_write_the_hosted_result_to_the_output_path(tmp_path):
    for tool, path, options in [
        ("ocr_searchable", "/v1/ocr/searchable", {"language": "eng"}),
        ("pdf_page_boxes", "/v1/pdf/page-boxes", {"action": "set", "boxes": {"crop_box": [0, 0, 100, 100]}}),
    ]:
        f = _Fake(body=b"%PDF-1.7 result", content_type="application/pdf")
        try:
            env = {"PDFLUENT_API_KEY": "sk-test-key", "PDFLUENT_API_URL": f.url}
            target = tmp_path / (tool + ".pdf")
            result = _call(
                tool,
                {"files": [STRUCTURED_PDF], "options": options, "output": str(target)},
                args=(*ROOT, "--root", str(tmp_path)),
                env=env,
            )
            assert not result.is_error, result.content
            assert f.requests[0][0] == path
            assert target.read_bytes() == b"%PDF-1.7 result"
        finally:
            f.close()


def test_the_new_hosted_only_tools_say_how_to_enable_them_without_a_key(tmp_path):
    env = {"PDFLUENT_API_KEY": ""}
    # The output lies inside an allowed root: the write fence is checked before the "not available" answer (#1453), so a
    # path outside the roots would be refused as outside, which test_registry_bound.py holds.
    for tool in ("ocr_searchable", "barcodes_read", "pdf_page_boxes"):
        text = _error(_call(tool, {"files": [STRUCTURED_PDF], "options": {"action": "read"}, "output": str(tmp_path / "x.pdf")},
                            args=(*ROOT, "--root", str(tmp_path)), env=env))
        assert "PDFLUENT_API_KEY" in text, tool
