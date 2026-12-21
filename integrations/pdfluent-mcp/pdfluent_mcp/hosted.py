"""A small client for the hosted PDFluent API, standard library only.

The local MCP server runs most tools on this machine. With ``PDFLUENT_API_KEY`` set, the tools it
has no local binding for (for example ``extract_embeddings`` and ``compat_unstructured_general``)
run on the hosted API instead, with the same options. Documents are sent for that call only; the
service keeps nothing. The key is read from the environment, sent in the ``x-api-key`` header and
never written anywhere.

Your own provider key and destination (BYOK, pass-through only): ``PDFLUENT_BYOK_EMBEDDING_KEY`` (and
``PDFLUENT_BYOK_EMBEDDING_BASE_URL``) for ``extract_embeddings``, ``PDFLUENT_BYOK_DESTINATION_URL`` (and
``PDFLUENT_BYOK_DESTINATION_AUTH``) to have a result delivered to your destination. They are sent in
request headers for the call that needs them, used by the service for that one call, and never stored by
us. This client never writes them to disk or a log, never puts them in a repr, and removes them from any
error text. They come from the environment because a tool argument would travel through the
conversation with the model.
"""

# Copyright (c) 2026 Innovation Trigger B.V.
#
# Licensed under the MIT licence. See the LICENSE file in this repository --
# that file travels with the copy you received, which a URL does not.

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional

KEY_ENV = "PDFLUENT_API_KEY"
URL_ENV = "PDFLUENT_API_URL"
BYOK_EMBEDDING_KEY_ENV = "PDFLUENT_BYOK_EMBEDDING_KEY"
BYOK_EMBEDDING_URL_ENV = "PDFLUENT_BYOK_EMBEDDING_BASE_URL"
BYOK_MODEL_KEY_ENV = "PDFLUENT_BYOK_MODEL_KEY"
BYOK_MODEL_URL_ENV = "PDFLUENT_BYOK_MODEL_BASE_URL"
BYOK_DESTINATION_URL_ENV = "PDFLUENT_BYOK_DESTINATION_URL"
BYOK_DESTINATION_AUTH_ENV = "PDFLUENT_BYOK_DESTINATION_AUTH"

# The operation whose provider call uses the customer's own embedding key.
_EMBEDDING_OP = "extract.embeddings"
# The operations that always run a language model; quality "max" runs one on any operation.
_MODEL_OPS = frozenset({"extract.schema", "ai.classify", "ai.query", "ai.summarize"})
DEFAULT_URL = "https://api.pdfluent.com"


class HostedError(Exception):
    """The hosted API refused or failed. The message names the cause and never carries the key."""


@dataclass
class HostedResult:
    """A successful answer: the body, its content type and what the call cost."""

    body: bytes
    content_type: str
    credits: Optional[int]
    pages: Optional[int]


def _multipart(files: List[bytes], options: Optional[Mapping[str, Any]]) -> "tuple[bytes, str]":
    boundary = "----pdfluent" + uuid.uuid4().hex
    out = b""
    for data in files:
        out += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="in.pdf"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode() + data + b"\r\n"
    if options:
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="options"\r\n\r\n'.encode()
        out += json.dumps(options).encode() + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return out, f"multipart/form-data; boundary={boundary}"


class HostedClient:
    """Calls registry operations over REST."""

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_URL,
        timeout: float = 300.0,
        *,
        byok_embedding_key: Optional[str] = None,
        byok_embedding_base_url: Optional[str] = None,
        byok_destination_url: Optional[str] = None,
        byok_destination_auth: Optional[str] = None,
        byok_model_key: Optional[str] = None,
        byok_model_base_url: Optional[str] = None,
    ) -> None:
        if not api_key:
            raise ValueError("an API key is needed")
        if byok_embedding_base_url and not byok_embedding_key:
            raise ValueError("a BYOK base URL needs a BYOK embedding key")
        if byok_model_base_url and not byok_model_key:
            raise ValueError("a BYOK model base URL needs a BYOK model key")
        if byok_destination_auth and not byok_destination_url:
            raise ValueError("a BYOK destination credential needs a BYOK destination URL")
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        # Held for the calls that need them; no repr, log or error shows them.
        self._embedding = {
            k: v
            for k, v in (("x-byok-embedding-key", byok_embedding_key), ("x-byok-embedding-base-url", byok_embedding_base_url))
            if v
        }
        self._model = {
            k: v
            for k, v in (("x-byok-model-key", byok_model_key), ("x-byok-model-base-url", byok_model_base_url))
            if v
        }
        self._destination = {
            k: v
            for k, v in (("x-byok-destination-url", byok_destination_url), ("x-byok-destination-auth", byok_destination_auth))
            if v
        }

    def _secrets(self) -> List[str]:
        return [self._key, *self._embedding.values(), *self._model.values(), *self._destination.values()]

    def __repr__(self) -> str:  # the key stays out of logs and tracebacks
        return f"HostedClient(base_url={self.base_url!r})"

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> Optional["HostedClient"]:
        env = os.environ if env is None else env
        key = env.get(KEY_ENV, "").strip()
        if not key:
            return None
        return cls(
            key,
            env.get(URL_ENV, DEFAULT_URL),
            byok_embedding_key=env.get(BYOK_EMBEDDING_KEY_ENV, "").strip() or None,
            byok_embedding_base_url=env.get(BYOK_EMBEDDING_URL_ENV, "").strip() or None,
            byok_model_key=env.get(BYOK_MODEL_KEY_ENV, "").strip() or None,
            byok_model_base_url=env.get(BYOK_MODEL_URL_ENV, "").strip() or None,
            byok_destination_url=env.get(BYOK_DESTINATION_URL_ENV, "").strip() or None,
            byok_destination_auth=env.get(BYOK_DESTINATION_AUTH_ENV, "").strip() or None,
        )

    def call(self, op: Mapping[str, Any], files: List[bytes], options: Optional[Mapping[str, Any]] = None) -> HostedResult:
        """Run one registry operation (an entry of registry.json)."""
        body, content_type = _multipart(files, options)
        headers = {"content-type": content_type, "x-api-key": self._key}
        # The embedding key goes only with the operation that embeds; a destination goes with any.
        if op.get("id") == _EMBEDDING_OP:
            headers.update(self._embedding)
        # The model key goes only where a model runs: the schema and ai operations and quality "max".
        if op.get("id") in _MODEL_OPS or (options or {}).get("quality") == "max":
            headers.update(self._model)
        headers.update(self._destination)
        request = urllib.request.Request(
            self.base_url + op["path"],
            data=body,
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                headers = {k.lower(): v for k, v in response.headers.items()}
                return HostedResult(
                    body=response.read(),
                    content_type=headers.get("content-type", ""),
                    credits=_int(headers.get("x-pdfluent-credits")),
                    pages=_int(headers.get("x-pdfluent-pages")),
                )
        except urllib.error.HTTPError as e:
            raise HostedError(_scrub(_describe(e.code, e.read()), self._secrets())) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise HostedError("the hosted API is not reachable") from None


def _scrub(text: str, secrets: List[str]) -> str:
    """Remove every secret from a message: a provider can echo what it received."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def _int(value: Optional[str]) -> Optional[int]:
    return int(value) if value is not None and value.isdigit() else None


def _describe(status: int, raw: bytes) -> str:
    try:
        err: Dict[str, Any] = json.loads(raw)["error"]
        return f"{status} {err.get('code', '')}: {err.get('message', '')}".strip()
    except (ValueError, KeyError, TypeError):
        return f"the hosted API answered {status}"
