"""Minimal client for a local Ollama server (standard library only).

Privacy is enforced in code: only loopback URLs are accepted and HTTP proxies are
ignored, so hardware data cannot leave the machine through this client.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Optional
from urllib.parse import urlsplit

LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class LLMError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, url: str = "http://127.0.0.1:11434", model: str = "qwen2.5:3b", timeout: float = 90):
        parts = urlsplit(url)
        if parts.scheme != "http" or parts.hostname not in LOOPBACK:
            raise ValueError("the model server must be on this machine (http://127.0.0.1:...)")
        self.url, self.model, self.timeout = url.rstrip("/"), model, timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request(self, path: str, payload: Optional[dict] = None, timeout: Optional[float] = None) -> dict:
        body = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(self.url + path, body, {"Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=timeout or self.timeout) as response:
                return json.load(response)
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
            raise LLMError(str(error)) from error

    def available(self) -> bool:
        """True when the server is up and the configured model has been pulled."""
        try:
            models = self._request("/api/tags", timeout=1.5).get("models", [])
        except (LLMError, AttributeError):
            return False
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        return any(m.get("name") == wanted for m in models)

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        reply = self._request("/api/chat", {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 8192},  # room for schemas and results
        })
        message = reply.get("message") if isinstance(reply, dict) else None
        if not isinstance(message, dict):
            raise LLMError("unexpected reply from the model server")
        return message
