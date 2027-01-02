"""Volcengine Ark batched text and per-item multimodal embeddings."""

from __future__ import annotations

import asyncio

import httpx

from deeptutor.services.config.embedding_endpoint import (
    is_volcengine_vision_embedding_model,
    volcengine_embedding_dim,
    volcengine_embedding_endpoint,
)
from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled

from .base import BaseEmbeddingAdapter, EmbeddingProviderError, EmbeddingRequest, EmbeddingResponse


class VolcengineEmbeddingAdapter(BaseEmbeddingAdapter):
    _MAX_RETRIES = 4
    _RATE_LIMIT_BACKOFF = 2.0

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        model = request.model or self.model
        if not model:
            raise ValueError("An Ark embedding model is required.")
        vision = is_volcengine_vision_embedding_model(model)
        url = self.base_url or volcengine_embedding_endpoint(model)
        if request.contents and not vision:
            raise ValueError("Ark text models require text inputs.")
        if vision:
            # Ark fuses an entire multimodal request into a single vector.
            items = request.contents or [{"text": text} for text in request.texts]
            batches = [[self._input_item(item)] for item in items]
        else:
            batches = [request.texts] if request.texts else []
        if not batches:
            raise ValueError("At least one embedding input is required.")
        key = self._key_pool.next() if self._key_pool else self.api_key
        headers = {"Authorization": f"Bearer {key}", **self.extra_headers}
        timeout = httpx.Timeout(self.request_timeout, connect=10)
        vectors: list[list[float]] = []
        usage: dict[str, int | float] = {}
        for inputs in batches:
            payload = {"model": model, "input": inputs, "encoding_format": "float"}
            dimensions = request.dimensions or self.dimensions
            if dimensions:
                payload["dimensions"] = dimensions
            result = await self._post(url, payload, headers, timeout, model)
            rows = result.get("data")
            if vision and isinstance(rows, dict):
                rows = [rows]
            if not isinstance(rows, list) or len(rows) != len(inputs):
                raise EmbeddingProviderError("Ark returned an unexpected number of vectors.")
            if any(isinstance(row, dict) and "index" in row for row in rows):
                indices = [row.get("index") if isinstance(row, dict) else None for row in rows]
                if any(type(index) is not int for index in indices) or set(indices) != set(
                    range(len(inputs))
                ):
                    raise EmbeddingProviderError(
                        "Ark embedding response indices must identify each input exactly once."
                    )
                rows = sorted(rows, key=lambda row: row["index"])
            for row in rows:
                vector = row.get("embedding") if isinstance(row, dict) else None
                if (
                    not isinstance(vector, list)
                    or not vector
                    or any(not isinstance(value, (float, int)) for value in vector)
                    or (vectors and len(vector) != len(vectors[0]))
                ):
                    raise EmbeddingProviderError("Ark returned an invalid embedding vector.")
                vectors.append(vector)
            for field, count in (result.get("usage") or {}).items():
                if isinstance(count, (int, float)):
                    usage[field] = usage.get(field, 0) + count
        return EmbeddingResponse(vectors, model, len(vectors[0]), usage)

    @staticmethod
    def _input_item(item):
        if "text" in item:
            return {"type": "text", "text": item["text"]}
        for key in ("image", "video"):
            if key in item:
                kind = key + "_url"
                return {"type": kind, kind: {"url": item[key]}}
        raise ValueError("Ark multimodal input must contain text, image, or video.")

    async def _post(
        self,
        url: str,
        payload: dict,
        headers: dict[str, str],
        timeout: httpx.Timeout,
        model_name: str,
    ) -> dict:
        last_exc: Exception | None = None
        for attempt in range(1 + self._MAX_RETRIES):
            try:
                async with httpx.AsyncClient(
                    timeout=timeout, verify=not disable_ssl_verify_enabled()
                ) as client:
                    response = await client.post(url, json=payload, headers=headers)
                if response.status_code == 429 and attempt < self._MAX_RETRIES:
                    await asyncio.sleep(self._RATE_LIMIT_BACKOFF * attempt)
                    continue
                if response.status_code >= 500 and attempt < self._MAX_RETRIES:
                    # Ark vision embedding occasionally returns a transient
                    # InternalServiceError (500) even for valid requests —
                    # retry with backoff like the 429 path.
                    await asyncio.sleep(min(2**attempt, 8))
                    continue
                if response.status_code >= 400:
                    raise EmbeddingProviderError(
                        f"Volcengine embedding request failed: {response.status_code} - {response.text[:500]}",
                        status=response.status_code,
                        body=response.text[:500],
                        model=model_name,
                        url=url,
                        provider="volcengine",
                    )
                data = response.json()
                error = data.get("error") if isinstance(data, dict) else None
                if error:
                    raise EmbeddingProviderError(
                        f"Volcengine embedding API error: {error}",
                        status=response.status_code,
                        body=str(error)[:500],
                        model=model_name,
                        url=url,
                        provider="volcengine",
                    )
                if not isinstance(data, dict):
                    raise EmbeddingProviderError(
                        "Volcengine embedding returned a non-object payload.",
                        model=model_name,
                        url=url,
                        provider="volcengine",
                        body=str(data)[:300],
                    )
                return data
            except EmbeddingProviderError:
                raise
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt < self._MAX_RETRIES:
                    await asyncio.sleep(min(2**attempt, 8))
        raise EmbeddingProviderError(
            f"Volcengine embedding request failed after retries: {last_exc}",
            model=model_name,
            url=url,
            provider="volcengine",
        )

    def get_model_info(self) -> dict:
        return {
            "provider": "volcengine",
            "model": self.model,
            "dimensions": self.dimensions or volcengine_embedding_dim(self.model),
            "multimodal": is_volcengine_vision_embedding_model(self.model),
        }
