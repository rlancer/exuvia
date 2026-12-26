"""The models this project calls, on the endpoint its nodes have.

``OPENROUTER_API_KEY`` as a project variable, or ``EXUVIA_NODE_LLM_BASE_URL`` on
the server for a gateway of your own that serves both kinds of model.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

READER = "anthropic/claude-haiku-5.5"  # reads each filing's risk factors
EMBEDDER = "openai/text-embedding-3-small"
DIMENSIONS = 512


def embed(texts: list[str]) -> np.ndarray:
    """A unit vector per text, as int8: a quarter of the bytes to read from
    storage, and the ranking barely moves."""
    import openai

    key = os.environ.get("OPENROUTER_API_KEY")
    url = "https://openrouter.ai/api/v1" if key else os.environ.get("EXUVIA_NODE_LLM_BASE_URL")
    if not url:
        raise RuntimeError("Set OPENROUTER_API_KEY in this project's variables: the search index needs an embedding model.")
    client = openai.OpenAI(api_key=key or "no-key", base_url=url, max_retries=5)

    def batch(start: int) -> list[list[float]]:
        answer = client.embeddings.create(model=EMBEDDER, input=texts[start : start + 128], dimensions=DIMENSIONS)
        return [item.embedding for item in sorted(answer.data, key=lambda item: item.index)]

    with ThreadPoolExecutor(8) as pool:
        vectors = np.array([v for part in pool.map(batch, range(0, len(texts), 128)) for v in part])
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    # Scaled by each vector's own largest number: cosine similarity ignores length.
    return np.round(vectors / np.abs(vectors).max(axis=1, keepdims=True) * 127).astype(np.int8)
