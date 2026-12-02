"""Embedding generation via fastembed (ONNX-based, lazy-loaded)."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from fastembed import TextEmbedding


class EmbeddingFunc(Protocol):
    def __call__(self, text: str) -> bytes: ...


@dataclass
class FastEmbedder:
    """Lazy-loaded fastembed wrapper. Downloads model on first use."""

    model_name: str = "BAAI/bge-small-en-v1.5"
    dimensions: int = 384
    model: TextEmbedding | None = field(default=None, init=False, repr=False)

    def ensure_model(self) -> None:
        if self.model is None:
            from fastembed import TextEmbedding

            from rekal.config import model_cache_dir

            self.model = TextEmbedding(model_name=self.model_name, cache_dir=model_cache_dir())

    def __call__(self, text: str) -> bytes:
        self.ensure_model()
        assert self.model is not None
        embeddings = list(self.model.embed([text]))
        vec = embeddings[0].tolist()
        return struct.pack(f"{len(vec)}f", *vec)
