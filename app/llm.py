"""JSON-mode chat with a local Ollama model, with a fallback model."""

import json
import logging

import httpx

from app.config import Settings, get_settings

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class _ModelMissing(Exception):
    pass


class ChatLLM:
    def __init__(
        self,
        settings: Settings | None = None,
        model: str | None = None,
        fallback_model: str | None = None,
        client: httpx.Client | None = None,
    ):
        self.settings = settings or get_settings()
        self.model = model or self.settings.ollama_chat_model
        self.fallback_model = (
            fallback_model if fallback_model is not None else (self.settings.ollama_fallback_chat_model)
        )
        self._client = client
        self.last_model: str | None = None

    def _post(self, model: str, system: str, user: str) -> str:
        url = self.settings.ollama_url.rstrip("/") + "/api/chat"
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": "json",
            "stream": False,
            "options": {"temperature": 0},
        }
        if self._client is not None:
            r = self._client.post(url, json=body)
        else:
            r = httpx.post(url, json=body, timeout=self.settings.ollama_timeout_s)
        if r.status_code == 404:
            raise _ModelMissing(model)
        r.raise_for_status()
        return r.json().get("message", {}).get("content", "")

    def json_chat(self, system: str, user: str) -> dict:
        models = [self.model]
        if self.fallback_model and self.fallback_model != self.model:
            models.append(self.fallback_model)
        last_err: Exception | None = None
        for i, model in enumerate(models):
            try:
                content = self._post(model, system, user)
            except (_ModelMissing, httpx.ConnectError) as e:
                last_err = e
                if i + 1 < len(models):
                    nxt = models[i + 1]
                    log.warning("chat model %s unavailable (%s); trying %s", model, type(e).__name__, nxt)
                continue
            except (httpx.HTTPError, ValueError) as e:
                raise LLMError(f"chat request to {model} failed: {e}") from e
            self.last_model = model
            try:
                data = json.loads(content)
            except (json.JSONDecodeError, TypeError) as e:
                raise LLMError(f"{model} returned invalid JSON") from e
            if isinstance(data, list):
                data = {"matches": data}
            if not isinstance(data, dict):
                raise LLMError(f"{model} returned non-object JSON")
            return data
        raise LLMError(f"no chat model available: {last_err!r}")
