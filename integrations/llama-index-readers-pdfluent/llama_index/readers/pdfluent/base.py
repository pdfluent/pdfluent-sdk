"""A LlamaIndex reader over PDFluent's structured extraction (#630).

One LlamaIndex ``Document`` per chunk of :func:`pdfluent.chunks.iter_chunks`:
a paragraph, a heading, a list item or a whole table, in reading order, each
with ``source``, ``page`` (0-based), ``kind``, ``bbox`` and -- where a learned
model decided the kind -- ``confidence`` in its metadata. ``mode="markdown"``
gives one ``Document`` per page instead, ``mode="document"`` one ``Document``
for the whole selection.

``quality="balanced"`` runs the layout-model tier of ``pdfluent`` 1.2 on the
markdown modes; it needs the model weights (``pdfluent models install layout``).

The geometry and the confidence are for citing and highlighting, not for
reading, so they are excluded from what the embedding model and the LLM see;
``source``, ``page``, ``kind`` and ``section`` stay in.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Union

from llama_index.core.readers.base import BaseReader
from llama_index.core.schema import Document
from pdfluent.chunks import MODES, iter_chunks

from . import _api

# Metadata a retriever cites with and a model has no use reading.
HIDDEN_FROM_MODELS = [
    "bbox",
    "confidence",
    "level",
    "continues_previous",
    "toc_items",
    "tables",
    "pages",
]


class PDFluentReader(BaseReader):
    """Read a PDF as structure-aware documents with PDFluent.

    Works on its own and as a ``file_extractor`` of ``SimpleDirectoryReader``.

    Example:
        .. code-block:: python

            from llama_index.readers.pdfluent import PDFluentReader

            documents = PDFluentReader().load_data("report.pdf")
    """

    def __init__(
        self,
        *,
        mode: str = "blocks",
        quality: str = "fast",
        model_dir: Optional[Union[str, Path]] = None,
        table_model_dir: Optional[Union[str, Path]] = None,
        include_furniture: bool = False,
        first_page: int = 0,
        page_count: Optional[int] = None,
        pages: Optional[Sequence[int]] = None,
        hierarchical: bool = False,
        max_chars: int = 2000,
        api_key: Optional[str] = None,
        api_url: Optional[str] = None,
        chunking_strategy: str = "by_title",
        max_characters: int = 1000,
        overlap: int = 100,
        new_after_n_chars: Optional[int] = None,
        combine_text_under_n_chars: int = 0,
        embed: bool = False,
        embedding_model: Optional[str] = None,
        embedding_region: str = "eu",
        byok_embedding_key: Optional[str] = None,
        byok_embedding_base_url: Optional[str] = None,
        flatten_metadata: bool = False,
    ) -> None:
        """Initialize the reader.

        Args:
            mode: ``"blocks"`` for one document per block (a table is one
                block), ``"markdown"`` for one document per page, or
                ``"document"`` for one document holding the markdown of every
                selected page.
            quality: ``"fast"`` (default) or ``"balanced"``, the layout-model
                tier. The tier assembles markdown, so ``"balanced"`` goes with
                ``mode="markdown"`` or ``"document"``; with ``"blocks"`` the
                engine refuses it.
            model_dir: Where the balanced tier finds its weights; ``None``
                uses ``PDFLUENT_MODEL_DIR`` or the per-user model directory.
            table_model_dir: Directory of the table-structure model; opts the
                balanced tier's tables into it. ``None`` leaves it off.
            include_furniture: Keep the running heads and page numbers the
                document repeats on every page; left out by default.
            first_page: First page to read, counted from zero.
            page_count: How many pages from ``first_page``; ``None`` for the
                rest of the document.
            pages: An explicit list of 0-based pages, instead of the
                ``first_page`` / ``page_count`` window.
            hierarchical: Add ``section_path`` (the enclosing headings) to
                every document and split long tables by rows.
            max_chars: Size budget for a split table; read with
                ``hierarchical=True``.
            api_key: Read the chunks from the hosted PDFluent API instead of
                the local engine (API mode). The ``PDFLUENT_API_KEY``
                environment variable does the same. The file is sent for that
                call and not kept.
            api_url: Another base URL for the hosted API (API mode only).
            chunking_strategy: ``"by_title"`` (default), ``"basic"``,
                ``"by_page"`` or ``"structure"`` (API mode only).
            max_characters: Largest chunk in characters (API mode only).
            overlap: Characters shared by pieces of a long element (API mode).
            new_after_n_chars: Close a chunk at this size (API mode only).
            combine_text_under_n_chars: Merge short sections (API mode only).
            embed: API mode only. Also embed every chunk through the hosted API (OpenRouter) and put
                the vector on the document. The call goes to the EU region unless
                ``embedding_region="global"``, which sends the text outside the EU and says so in the
                metadata (``data_left_eu``).
            embedding_model: The model for ``embed=True``. Default: the service's default
                (``mistral-embed``). With your own key it is required and passed on as you wrote it.
            embedding_region: ``"eu"`` (default) or ``"global"``.
            byok_embedding_key: Your own embedding provider key (BYOK), for this embeddings call
                only. Or set ``PDFLUENT_BYOK_EMBEDDING_KEY``. It is sent in a request header, used
                for that call by the service, and never stored, logged or written to disk. With it
                you pay the processing credits only.
            byok_embedding_base_url: The OpenAI-compatible base URL of your provider (public https).
            flatten_metadata: Make every metadata value a scalar, for vector stores that reject lists
                (Chroma, Pinecone, Milvus): ``bbox`` becomes ``bbox_x0`` to ``bbox_y1``, ``section_path``
                one string, other lists and dicts JSON text. See ``_api.flatten_metadata``.
        """
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
        self.mode = mode
        self.quality = quality
        self.model_dir = None if model_dir is None else str(model_dir)
        self.table_model_dir = None if table_model_dir is None else str(table_model_dir)
        self.include_furniture = include_furniture
        self.first_page = first_page
        self.page_count = page_count
        self.pages = None if pages is None else list(pages)
        self.hierarchical = hierarchical
        self.max_chars = max_chars
        self.api_key = _api.resolve_key(api_key)
        self.api_url = api_url
        self.chunking_strategy = chunking_strategy
        self.max_characters = max_characters
        self.overlap = overlap
        self.new_after_n_chars = new_after_n_chars
        self.combine_text_under_n_chars = combine_text_under_n_chars
        self.embed = embed
        self.embedding_model = embedding_model
        self.embedding_region = embedding_region
        self.flatten_metadata = flatten_metadata
        # The key is held here for the embeddings call and shows up in no repr.
        if (byok_embedding_key or byok_embedding_base_url) and not embed:
            raise ValueError("a BYOK embedding key is only used with embed=True")
        self._byok = _api.Byok.resolve(byok_embedding_key, byok_embedding_base_url) if embed else None
        if embed and self.api_key is None:
            raise ValueError("embed=True needs API mode: pass api_key or set PDFLUENT_API_KEY")
        if self.api_key is not None:
            if mode != "blocks":
                raise ValueError("API mode returns chunks: use mode='blocks'")
            if first_page != 0 or page_count is not None:
                raise ValueError("API mode selects pages with `pages=[...]`, counted from 0")

    def __repr__(self) -> str:
        return f"PDFluentReader(api={self.api_key is not None})"

    def _meta(self, meta: Dict[str, Any]) -> Dict[str, Any]:
        return _api.flatten_metadata(meta) if self.flatten_metadata else meta

    def _document(
        self, text: str, metadata: Dict[str, Any], embedding: Optional[List[float]] = None
    ) -> Document:
        embedding_fields = {} if embedding is None else {"embedding": embedding}
        return Document(
            text=text,
            metadata=metadata,
            excluded_embed_metadata_keys=list(HIDDEN_FROM_MODELS),
            excluded_llm_metadata_keys=list(HIDDEN_FROM_MODELS),
            **embedding_fields,
        )

    def _api_documents(
        self, file: Union[str, Path], extra_info: Optional[Dict[str, Any]]
    ) -> Iterable[Document]:
        options = _api.api_options(
            pages=self.pages, quality=self.quality, chunking_strategy=self.chunking_strategy,
            max_characters=self.max_characters, overlap=self.overlap,
            new_after_n_chars=self.new_after_n_chars,
            combine_text_under_n_chars=self.combine_text_under_n_chars,
            embedding_model=self.embedding_model if self.embed else None,
            embedding_region=self.embedding_region if self.embed else None,
        )
        if self.embed:
            answer = _api.fetch_embeddings(
                str(file), api_key=self.api_key, api_url=self.api_url, options=options, byok=self._byok
            )
            extra = _api.embedding_metadata(answer)
            for chunk in answer["chunks"]:
                metadata = self._meta(
                    {**(extra_info or {}), **_api.chunk_metadata(str(file), chunk), **extra}
                )
                yield self._document(_api.chunk_text(chunk), metadata, _api.chunk_embedding(chunk))
            return
        for chunk in _api.fetch_chunks(
            str(file), api_key=self.api_key, api_url=self.api_url, options=options
        ):
            metadata = self._meta({**(extra_info or {}), **_api.chunk_metadata(str(file), chunk)})
            yield self._document(_api.chunk_text(chunk), metadata)

    def _local_documents(
        self, file: Union[str, Path], extra_info: Optional[Dict[str, Any]]
    ) -> Iterable[Document]:
        for chunk in iter_chunks(
            str(file),
            mode=self.mode,
            include_furniture=self.include_furniture,
            first_page=self.first_page,
            page_count=self.page_count,
            hierarchical=self.hierarchical,
            max_chars=self.max_chars,
            pages=self.pages,
            quality=self.quality,
            model_dir=self.model_dir,
            table_model_dir=self.table_model_dir,
        ):
            metadata = self._meta({**(extra_info or {}), **chunk.metadata})
            yield self._document(chunk.text, metadata)

    def lazy_load_data(
        self, file: Union[str, Path], extra_info: Optional[Dict[str, Any]] = None, **_: Any
    ) -> Iterable[Document]:
        """Yield one ``Document`` per chunk of ``file``, in reading order.

        ``extra_info`` is merged into every document's metadata, which is how
        ``SimpleDirectoryReader`` passes its file metadata.
        """
        documents = self._api_documents if self.api_key is not None else self._local_documents
        yield from documents(file, extra_info)

    def load_data(
        self,
        file: Union[str, Path],
        extra_info: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> List[Document]:
        """Every ``Document`` of ``file``, in reading order."""
        return list(self.lazy_load_data(file, extra_info, **kwargs))
