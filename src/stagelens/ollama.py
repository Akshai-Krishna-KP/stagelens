"""One bounded, connection-pooled HTTP interface to the local Ollama service."""

import json

import httpx

from .model_names import is_cloud_tag, normalize_name


class ModelError(RuntimeError):
    pass


class CloudModelError(ModelError):
    pass


class OllamaClient(httpx.Client):
    def __init__(self, timeout: float = 120, *, transport=None):
        super().__init__(base_url="http://127.0.0.1:11434", timeout=timeout,
                         trust_env=False, transport=transport)
        self._metadata: dict[str, dict] = {}

    def _json(self, method: str, path: str, *, model: str = "", **kwargs) -> dict:
        try:
            with self.stream(method, path, **kwargs) as response:
                if response.status_code == 404 and model:
                    raise ModelError(f"Model {model!r} is unavailable. Run: ollama pull {model}")
                if response.is_error:
                    raise ModelError(f"Ollama rejected the request (HTTP {response.status_code}).")
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > 2_000_000:
                        raise ModelError("Ollama response exceeds the 2 MB limit.")
            data = json.loads(content)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise ModelError("Ollama request timed out; try a smaller diff or model, or increase --timeout.") from exc
        except (httpx.HTTPError, ConnectionError) as exc:
            raise ModelError("Cannot reach local Ollama. Start it with: ollama serve") from exc
        except ValueError as exc:
            raise ModelError("Ollama returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise ModelError("Ollama returned an unexpected response.")
        return data

    def models(self, *, running: bool = False, timeout: float = 5) -> list[dict]:
        data = self._json("GET", "/api/ps" if running else "/api/tags", timeout=timeout)
        models = data.get("models")
        if not isinstance(models, list) or any(not isinstance(item, dict) for item in models):
            raise ModelError("Ollama returned an invalid model list.")
        for item in models:
            if not isinstance(item.get("model") or item.get("name"), str):
                raise ModelError("Ollama returned an invalid model name.")
            for field in ("size", "size_vram"):
                value = item.get(field, 0)
                if type(value) is not int or value < 0:
                    raise ModelError("Ollama returned an invalid model size.")
        return models

    def show(self, name: str, *, timeout: float | None = None) -> dict:
        try:
            key = normalize_name(name)
            if is_cloud_tag(key.rsplit(":", 1)[1]):
                raise CloudModelError("Cloud-backed models are unsupported; choose a local model.")
        except ValueError as exc:
            raise ModelError(str(exc)) from exc
        if key not in self._metadata:
            options = {} if timeout is None else {"timeout": timeout}
            data = self._json("POST", "/api/show", model=name, json={"model": name}, **options)
            if data.get("remote_host") or data.get("remote_model"):
                raise CloudModelError("Cloud-backed models are unsupported; choose a local model.")
            if not isinstance(data.get("model_info", {}), dict):
                raise ModelError("Ollama returned invalid model metadata.")
            self._metadata[key] = data
        return self._metadata[key]

    def chat(self, **payload) -> dict:
        return self._json("POST", "/api/chat", model=payload["model"], json=payload)
