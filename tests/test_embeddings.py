"""Tests for embedding generation."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from rekal.config import model_cache_dir
from rekal.embeddings import FastEmbedder

from .conftest import EMBED_DIMENSIONS, deterministic_embed


def test_deterministic_embed_shape() -> None:
    result = deterministic_embed("test")
    assert len(result) == EMBED_DIMENSIONS * 4  # 384 floats * 4 bytes each


def test_deterministic_embed_deterministic() -> None:
    a = deterministic_embed("hello world")
    b = deterministic_embed("hello world")
    assert a == b


def test_deterministic_embed_different_inputs() -> None:
    a = deterministic_embed("hello")
    b = deterministic_embed("world")
    assert a != b


def test_deterministic_embed_normalized() -> None:
    data = deterministic_embed("test normalization")
    floats = struct.unpack(f"{EMBED_DIMENSIONS}f", data)
    norm = sum(f * f for f in floats) ** 0.5
    assert abs(norm - 1.0) < 0.01


def test_model_cache_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FASTEMBED_CACHE_PATH", raising=False)
    assert model_cache_dir() == str(Path.home() / ".rekal" / "models")
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", "/tmp/custom")
    assert model_cache_dir() == "/tmp/custom"


def test_fast_embedder_loads_once_and_embeds() -> None:
    # The real ONNX model (downloaded on first use, cached after): every CLI
    # store and query recall goes through this path.
    embed = FastEmbedder()
    first = embed("hello world")
    model = embed.model
    assert len(first) == EMBED_DIMENSIONS * 4
    assert embed("hello world") == first
    assert embed.model is model
