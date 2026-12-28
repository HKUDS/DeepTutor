"""Text and document-image retrieval using NVIDIA NIM's embeddings API."""

from __future__ import annotations

from dataclasses import replace
import re
from typing import Any

from deeptutor.services.embedding.validation import validate_embedding_batch

from .base import EmbeddingRequest, EmbeddingResponse
from .openai_compatible import OpenAICompatibleEmbeddingAdapter


class NvidiaNIMEmbeddingAdapter(OpenAICompatibleEmbeddingAdapter):
    """Opt in to query/passage roles without changing generic custom profiles."""

    SUPPORTS_INPUT_TYPE = True
    PROVIDER_NAME = "nvidia_nim"
    SUPPORTED_IMAGE_MIME_TYPES = frozenset({"image/png", "image/jpeg"})
    DEFAULT_MODEL = "nvidia/nemotron-3.5-embed-8b"
    MODELS_INFO = {
        DEFAULT_MODEL: {"default": 4096, "min_dim": 1},
        "nvidia/nemotron-3.5-embed-1b": {"default": 2048, "min_dim": 128},
    }

    def _should_send_dimensions(self, model_name: str | None) -> bool:
        """Send a requested dimension unless the profile explicitly opts out."""
        del model_name
        return self.send_dimensions is not False

    @classmethod
    def _content_input(cls, item: dict[str, Any], role: str) -> str:
        """NIM infers each item's modality from a string in the input array."""
        if not isinstance(item, dict) or len(item) != 1:
            raise ValueError("NVIDIA NIM expects one text or image per content item.")
        kind, value = next(iter(item.items()))
        if kind == "text" and isinstance(value, str) and value.strip():
            return value
        if kind != "image":
            raise ValueError("NVIDIA NIM expects non-empty text or an image.")
        if role != "passage":
            raise ValueError("NVIDIA NIM images require input_type='passage'.")
        match = (
            re.fullmatch(r"data:([^;,]+);base64,[A-Za-z0-9+/]+={0,2}", value)
            if isinstance(value, str)
            else None
        )
        if not match or match[1] not in cls.SUPPORTED_IMAGE_MIME_TYPES:
            raise ValueError("NVIDIA NIM images require a base64 PNG or JPEG data URL.")
        return value

    def _build_payload(self, request: EmbeddingRequest) -> dict[str, Any]:
        """Translate retrieval roles and flatten document images into NIM inputs."""
        roles = {
            None: "passage",  # Unqualified calls include connection checks.
            "search_document": "passage",
            "search_query": "query",
            "passage": "passage",
            "query": "query",
        }
        if request.input_type not in roles:
            raise ValueError(f"Unsupported NVIDIA NIM retrieval role: {request.input_type!r}")
        dimension = request.dimensions or self.dimensions
        model = request.model or self.model
        info = self.MODELS_INFO.get(model)
        if isinstance(info, dict) and dimension:
            lower, upper = info["min_dim"], info["default"]
            if type(dimension) is not int or not lower <= dimension <= upper:
                raise ValueError(f"{model} dimensions must be an integer from {lower} to {upper}.")
        if request.encoding_format not in {None, "float"}:
            raise ValueError("NVIDIA NIM embeddings require float encoding.")
        role = roles[request.input_type]
        if request.contents is not None:
            if not info:
                raise ValueError(
                    f"NVIDIA NIM model '{model}' does not support multimodal contents."
                )
            inputs = [self._content_input(item, role) for item in request.contents]
            request = replace(request, texts=inputs, contents=None)
        payload = super()._build_payload(request)
        payload["input_type"] = role
        payload["encoding_format"] = "float"
        if request.truncate is not None:
            payload["truncate"] = "END" if request.truncate else "NONE"
        return payload

    @staticmethod
    def _extract_embeddings_from_response(data: Any) -> list[list[float]]:
        """Restore input order and reject ambiguous provider response indices."""
        if isinstance(data, dict) and "error" in data:
            return OpenAICompatibleEmbeddingAdapter._extract_embeddings_from_response(data)
        rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not rows:
            raise ValueError("NVIDIA NIM response must contain a nonempty data array.")
        by_index = {}
        for row in rows:
            index = row.get("index") if isinstance(row, dict) else None
            if type(index) is not int or index < 0 or index in by_index:
                raise ValueError(
                    "NVIDIA NIM response has missing, invalid or duplicate vector indices."
                )
            by_index[index] = row.get("embedding")
        if set(by_index) != set(range(len(rows))):
            raise ValueError("NVIDIA NIM response has noncontiguous vector indices.")
        return validate_embedding_batch(
            [by_index[index] for index in range(len(rows))],
            expected_count=len(rows),
            binding="nvidia_nim",
            model=str(data.get("model") or ""),
        )

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        """Use the shared transport, then validate one vector per input."""
        items = request.contents if request.contents is not None else request.texts
        if not items:
            self._build_payload(request)
            return EmbeddingResponse([], request.model or self.model, 0, {})
        response = await super().embed(request)
        if len(response.embeddings) != len(items):
            raise ValueError(
                "NVIDIA NIM returned an unexpected number of vectors for the input batch."
            )
        expected_dim = request.dimensions or self.dimensions
        if expected_dim and self.send_dimensions is not False:
            if response.dimensions != expected_dim:
                raise ValueError(
                    f"NVIDIA NIM returned dimension {response.dimensions}; expected {expected_dim}."
                )
        return response

    def get_model_info(self) -> dict[str, Any]:
        """Only enable image indexing for known Nemotron 3.5 Embed models."""
        return {
            **super().get_model_info(),
            "provider": self.PROVIDER_NAME,
            "multimodal": self.model in self.MODELS_INFO,
            "supports_variable_dimensions": self.model in self.MODELS_INFO,
        }
