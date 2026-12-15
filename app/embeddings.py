"""Text embeddings via a local Ollama (nomic-embed-text)."""

import hashlib
import math

import httpx

from app.config import Settings, get_settings

DOC_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "


class EmbeddingError(Exception):
    pass


class Embedder:
    def __init__(self, settings: Settings | None = None, client: httpx.Client | None = None):
        self.settings = settings or get_settings()
        self.model = self.settings.ollama_embed_model
        self._client = client

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        url = self.settings.ollama_url.rstrip("/") + "/api/embed"
        try:
            if self._client is not None:
                r = self._client.post(url, json={"model": self.model, "input": texts})
            else:
                r = httpx.post(
                    url, json={"model": self.model, "input": texts}, timeout=self.settings.ollama_timeout_s
                )
            r.raise_for_status()
            vectors = r.json().get("embeddings")
        except (httpx.HTTPError, ValueError) as e:
            raise EmbeddingError(f"embedding request failed: {e}") from e
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbeddingError("embedding response had an unexpected shape")
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed([DOC_PREFIX + t for t in texts])

    def embed_query(self, text: str) -> list[float]:
        return self.embed([QUERY_PREFIX + text])[0]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def profile_hash(text: str, model: str | None = None) -> str:
    """sha256 of the profile text plus the embedding model name (re-embed when either changes)."""
    model = model or get_settings().ollama_embed_model
    return hashlib.sha256(f"{model}\n{text}".encode()).hexdigest()
