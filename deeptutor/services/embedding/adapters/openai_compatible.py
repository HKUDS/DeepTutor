"""OpenAI-compatible embedding adapter for OpenAI, Azure, HuggingFace, LM Studio, etc."""

from dataclasses import replace
import json
import logging
from typing import Any, Dict

import httpx

from deeptutor.services.embedding.request_options import (
    embedding_dimension_field,
    should_send_embedding_dimensions,
)
from deeptutor.services.llm.error_mapping import parse_retry_after_seconds
from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled

from .base import (
    BaseEmbeddingAdapter,
    EmbeddingProviderError,
    EmbeddingRequest,
    EmbeddingResponse,
    looks_like_multimodal_embedding_model,
)

logger = logging.getLogger(__name__)


def rejects_absent_encoding_format(status_code: int, body: str) -> bool:
    """Whether *body* is a gateway refusing the request for lacking the param.

    Two gateways impose opposite requirements and neither can be satisfied by
    picking a default: SiliconFlow rejects `encoding_format` when it is
    present (#651, which is why it is omitted), and ModelScope rejects it when
    absent — it reads the missing field as `''` and answers `encoding_format
    must be 'float' or 'base64', got ''` (#934). Both constraints belong to
    the gateway, not to the model, so a model-family rule would key off the
    wrong thing: the same Qwen3-Embedding weights are served by gateways on
    both sides of the disagreement.

    Recover from what the provider actually said instead. The body must name
    the parameter *and* name the value we are about to send, so a gateway
    complaining that `encoding_format` is unsupported does not trigger a retry
    that would fail the same way.
    """
    if status_code != 400:
        return False
    lowered = body.lower()
    return "encoding_format" in lowered and "float" in lowered


def _merge_usage(*usages: Dict[str, Any]) -> Dict[str, Any]:
    """Sum the usage counters of several sub-batches into one response shape.

    Token counts are additive, so they are summed; anything non-numeric keeps
    its first value, which keeps the merged dict looking like a single call.
    """
    merged: Dict[str, Any] = {}
    for usage in usages:
        for key, value in usage.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                merged.setdefault(key, value)
            else:
                merged[key] = merged.get(key, 0) + value
    return merged


class OpenAICompatibleEmbeddingAdapter(BaseEmbeddingAdapter):
    NO_KEY_SENTINEL = "sk-no-key-required"
    PROVIDER_NAME = "openai_compat"

    MODELS_INFO = {
        "text-embedding-3-large": {"default": 3072, "dimensions": [256, 512, 1024, 3072]},
        "text-embedding-3-small": {"default": 1536, "dimensions": [512, 1536]},
        "text-embedding-ada-002": 1536,
    }

    def _auth_api_key(self) -> str:
        """Return a real API key, suppressing local-provider placeholder keys."""
        key = self._key_pool.next() if self._key_pool else str(self.api_key or "").strip()
        if key == self.NO_KEY_SENTINEL:
            return ""
        return key

    def _set_auth_header(self, headers: dict[str, str], api_key: str) -> None:
        header = "api-key" if self.api_version else "Authorization"
        headers.pop(header, None)
        if api_key:
            headers[header] = api_key if self.api_version else f"Bearer {api_key}"

    @staticmethod
    def _extract_embeddings_from_response(data: Any) -> list[list[float]]:
        """
        Extract embeddings from different OpenAI-compatible response schemas.

        Supported shapes include:
        - {"data": [{"embedding": [...]}, ...]}
        - {"embeddings": [[...], ...]}
        - {"embedding": [...]}  (Ollama /api/embeddings)
        - {"result": {"data": [{"embedding": [...]}, ...]}}
        - {"output": {"embeddings": [[...], ...]}}
        """
        if not isinstance(data, dict):
            raise ValueError(f"Embedding response is not a JSON object: type={type(data).__name__}")

        # Some providers return HTTP 200 with {"error": ...} payload.
        if "error" in data:
            err = data.get("error")
            if isinstance(err, dict):
                msg = (
                    err.get("message")
                    or err.get("msg")
                    or err.get("detail")
                    or json.dumps(err, ensure_ascii=False)
                )
                code = err.get("code")
                etype = err.get("type")
                raise ValueError(
                    f"Embedding provider returned error payload: "
                    f"message={msg}, code={code}, type={etype}"
                )
            raise ValueError(f"Embedding provider returned error payload: {err}")

        candidates = []
        # Standard OpenAI schema
        if isinstance(data.get("data"), list):
            candidates.append(data["data"])
        # Common proxy schema
        if isinstance(data.get("embeddings"), list):
            candidates.append(data["embeddings"])
        # Ollama /api/embeddings returns singular "embedding" as a flat vector
        if isinstance(data.get("embedding"), list):
            emb = data["embedding"]
            if emb and isinstance(emb[0], (int, float)):
                candidates.append([emb])
            else:
                candidates.append(emb)
        # Nested result/output variants
        result = data.get("result")
        if isinstance(result, dict):
            if isinstance(result.get("data"), list):
                candidates.append(result["data"])
            if isinstance(result.get("embeddings"), list):
                candidates.append(result["embeddings"])
        output = data.get("output")
        if isinstance(output, dict):
            if isinstance(output.get("data"), list):
                candidates.append(output["data"])
            if isinstance(output.get("embeddings"), list):
                candidates.append(output["embeddings"])

        for c in candidates:
            if not c:
                continue
            first = c[0]
            # list of {"embedding":[...]}
            if isinstance(first, dict) and "embedding" in first:
                if any(isinstance(item, dict) and "index" in item for item in c):
                    # An explicit provider index identifies the input, not the
                    # position of this row in the response array. Do not let a
                    # partial/duplicate mapping silently attach vectors to the
                    # wrong documents. Index-free proxy schemas retain their
                    # historical positional behavior.
                    indices = [item.get("index") if isinstance(item, dict) else None for item in c]
                    # Google's endpoint is protobuf-backed. proto3 JSON omits a
                    # field at its default, so `index: 0` is absent on exactly
                    # one row of an otherwise indexed batch. Fill only that
                    # missing 0. Do not guess another gap: the check below
                    # still requires the indices to cover every input once.
                    omitted = [
                        position
                        for position, item in enumerate(c)
                        if isinstance(item, dict) and "index" not in item
                    ]
                    if len(omitted) == 1:
                        indices[omitted[0]] = 0
                    if any(type(index) is not int for index in indices) or set(indices) != set(
                        range(len(c))
                    ):
                        raise ValueError(
                            "Embedding response indices must identify each input exactly once."
                        )
                    return [
                        item.get("embedding") or []
                        for _, item in sorted(zip(indices, c), key=lambda pair: pair[0])
                    ]
                return [item.get("embedding") or [] for item in c if isinstance(item, dict)]
            # list of vectors [[...], ...]
            if isinstance(first, list):
                return [item for item in c if isinstance(item, list)]

        keys = sorted(list(data.keys()))
        raise ValueError(
            "Cannot parse embeddings from response JSON. "
            f"Top-level keys={keys}, expected one of: data/embedding/embeddings/result/output."
        )

    _MAX_RETRIES = 5
    _MAX_RATE_LIMIT_RETRIES = 8
    _RETRY_BACKOFF = 1.0
    _RATE_LIMIT_BACKOFF = 5.0

    def _should_send_dimensions(self, model_name: str | None) -> bool:
        """Decide whether to attach `dimensions` to the request payload.

        Tri-state semantics driven by `self.send_dimensions`:
        * ``True``  -> always send (user explicitly opted in)
        * ``False`` -> never send (user explicitly opted out)
        * ``None``  -> auto: send for known model families that accept the
          OpenAI-style ``dimensions`` parameter — OpenAI ``text-embedding-3*``,
          Qwen3-Embedding, Qwen3-VL-Embedding.
        """
        return should_send_embedding_dimensions(
            binding=self.binding,
            model=model_name,
            # ``embed`` only calls this hook when a request dimension exists.
            # Keep the historical one-argument override contract used by
            # provider adapters such as Gemini.
            dimension=self.dimensions or 1,
            send_dimensions=self.send_dimensions,
        )

    def _build_payload(self, request: EmbeddingRequest) -> dict[str, Any]:
        """Build provider parameters independently of the shared HTTP transport."""
        # Multimodal: pass `contents` through as `input` only for model names
        # that clearly advertise image/vision embedding support. This prevents
        # image indexing from accidentally hitting ordinary text-embedding
        # models just because the provider family has some multimodal models.
        model = request.model or self.model
        if request.contents and not looks_like_multimodal_embedding_model(model):
            raise ValueError(
                f"OpenAI-compatible embedding model '{model}' does not support "
                "multimodal `contents`."
            )
        input_payload: Any = request.contents if request.contents else request.texts

        payload = {
            "input": input_payload,
            "model": model,
        }
        # `encoding_format` is opt-in: omit it by default (request default is
        # None) because several OpenAI-compatible gateways (e.g. SiliconFlow)
        # reject the param with HTTP 400. Only forward an explicit choice.
        # Do not add a default here for the gateways that require the param —
        # that trades #934 for #651. The retry below recovers those from the
        # provider's own refusal, leaving every working config untouched.
        if request.encoding_format:
            payload["encoding_format"] = request.encoding_format

        # `dimensions` is opt-in. The user's `send_dimensions` flag wins when set
        # explicitly (True/False); otherwise we fall back to a model-family
        # heuristic since only OpenAI's text-embedding-3* family officially
        # supports the param — other providers (e.g. Qwen text-embedding-v4 via
        # litellm gateway) return HTTP 400 if we send it.
        dim_value = request.dimensions or self.dimensions
        if dim_value and self._should_send_dimensions(model):
            payload[embedding_dimension_field(self.binding)] = dim_value
        return payload

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        """Embed ``request.texts``, halving the batch when a gateway refuses it.

        Some OpenAI-compatible gateways answer 400 for a batch they consider
        too large instead of 413. SiliconFlow's bge-m3, for example, returns
        ``20015 parameter is invalid`` for a batch of ten 1.0-1.7k-character
        documents while the same texts embed fine in smaller groups. Losing an
        hours-long reindex to one such batch costs far more than a few extra
        requests, so retry each half.

        Order is preserved and usage is summed. A single text that still gets
        400 propagates unchanged, so a genuinely invalid request ends after
        ``2n-1`` attempts at worst rather than looping.

        The split recurses through ``_embed_splitting``, not ``self.embed``:
        subclasses such as ``GeminiEmbeddingAdapter`` rewrite ``texts`` in
        their own ``embed`` (prefixing Gemini 2 retrieval instructions), and
        recursing through ``self.embed`` would prefix every half a second time.
        """
        return await self._embed_splitting(request)

    async def _embed_splitting(self, request: EmbeddingRequest) -> EmbeddingResponse:
        texts = list(request.texts or [])
        # ``contents`` replaces ``texts`` in the payload, so halving the text
        # list would not reduce what the provider was asked to embed.
        if len(texts) < 2 or request.contents:
            return await self._embed_batch(request)
        try:
            return await self._embed_batch(request)
        except EmbeddingProviderError as exc:
            if exc.status not in (400, 413):
                raise
            mid = len(texts) // 2
            logger.warning(
                "Embedding gateway rejected a batch of %d (lens=%s); retrying as %d + %d",
                len(texts),
                [len(text) for text in texts],
                mid,
                len(texts) - mid,
            )
            left = await self._embed_splitting(replace(request, texts=texts[:mid]))
            right = await self._embed_splitting(replace(request, texts=texts[mid:]))
            return EmbeddingResponse(
                embeddings=[*left.embeddings, *right.embeddings],
                model=left.model or right.model,
                dimensions=left.dimensions or right.dimensions,
                usage=_merge_usage(left.usage, right.usage),
            )

    async def _embed_batch(self, request: EmbeddingRequest) -> EmbeddingResponse:
        import asyncio

        headers = {"Content-Type": "application/json"}
        api_key = self._auth_api_key()
        self._set_auth_header(headers, api_key)
        headers.update({str(k): str(v) for k, v in self.extra_headers.items()})
        model = request.model or self.model
        payload = self._build_payload(request)

        # URL transparency: hit `base_url` verbatim. Azure's `?api-version=...`
        # is a query param (not a path component) so we still append it.
        url = self.base_url
        if self.api_version and "api-version=" not in url:
            if "?" not in url:
                url += f"?api-version={self.api_version}"
            else:
                url += f"&api-version={self.api_version}"

        logger.debug(f"Sending embedding request to {url} with {len(request.texts)} texts")

        timeout = httpx.Timeout(
            connect=10.0,
            read=max(self.request_timeout, 60),
            write=10.0,
            pool=10.0,
        )
        last_exc: Exception | None = None
        rate_limit_retries = 0
        transport_retries = 0
        # 槽位必须 > 限流重试上限：429 的 continue 也消耗 attempt，若循环
        # 先耗尽而 last_exc 仍为 None，会静默落到循环外的 data 引用上
        # （UnboundLocalError）。限流与网络重试各自计数，槽位按两者之和
        # （_MAX_RATE_LIMIT_RETRIES 轮限流 + _MAX_RETRIES 次网络重试
        # + 1 次 encoding_format 重试）给足。
        for _attempt in range(1 + self._MAX_RETRIES + self._MAX_RATE_LIMIT_RETRIES + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=timeout, verify=not disable_ssl_verify_enabled()
                ) as client:
                    response = await client.post(url, json=payload, headers=headers)

                    # Handle rate limiting (429) with retry
                    if response.status_code == 429:
                        if self._key_pool:
                            self._key_pool.mark_429(api_key)
                        # 滑动窗口 429 是瞬态的：长跑（全库 reindex 数小时）里
                        # 单次 429 不该报废整跑。最多 _MAX_RATE_LIMIT_RETRIES 轮，每轮等窗口滑过
                        # （Retry-After 优先，无头保守 60s）。月度额度耗尽的
                        # 429 会连挂 _MAX_RATE_LIMIT_RETRIES 轮后仍然 raise，不会无限空转。
                        if rate_limit_retries < self._MAX_RATE_LIMIT_RETRIES:
                            rate_limit_retries += 1
                            retry_after = parse_retry_after_seconds(
                                response.headers.get("Retry-After")
                            )
                            await asyncio.sleep(max(retry_after or 0.0, 60))
                            try:
                                api_key = self._auth_api_key()
                            except RuntimeError:
                                # 池内 key 全在冷却（KeyPool 冷却 60s）。
                                # 等冷却期过后再取一次；仍取不到才认输。
                                await asyncio.sleep(65)
                                api_key = self._auth_api_key()
                            self._set_auth_header(headers, api_key)
                            continue
                        retry_after = parse_retry_after_seconds(response.headers.get("Retry-After"))
                        raise EmbeddingProviderError(
                            "Embedding provider remained rate limited after key rotation"
                            + (f" (Retry-After: {retry_after:g}s)" if retry_after else ""),
                            status=429,
                            model=model,
                            url=url,
                            provider=self.PROVIDER_NAME,
                        )

                    if response.status_code >= 400:
                        body_text = response.text
                        if "encoding_format" not in payload and rejects_absent_encoding_format(
                            response.status_code, body_text
                        ):
                            payload["encoding_format"] = "float"
                            logger.info(
                                "Gateway requires an explicit `encoding_format`; "
                                "retrying once with 'float' (%s)",
                                url,
                            )
                            continue
                        logger.error(f"HTTP {response.status_code} from {url}: {body_text[:2000]}")
                        raise EmbeddingProviderError(
                            f"Embedding provider returned HTTP {response.status_code}",
                            status=response.status_code,
                            body=body_text,
                            model=model,
                            url=url,
                            provider=self.PROVIDER_NAME,
                        )

                    # A 2xx response with non-JSON body usually means the
                    # endpoint/model pairing is wrong or a gateway routed us to
                    # an HTML page. Surface that as structured diagnostics.
                    try:
                        data = response.json()
                    except (json.JSONDecodeError, ValueError) as exc:
                        body_text = response.text
                        content_type = response.headers.get("content-type", "")
                        body_preview = body_text.strip()[:200] or "<empty body>"
                        hint = ""
                        if not body_text.strip():
                            hint = (
                                " The response body was empty — the endpoint may "
                                "not support embeddings or the selected model "
                                "may not be an embedding model."
                            )
                        elif (
                            "text/html" in content_type.lower()
                            or body_preview.lstrip().startswith("<")
                        ):
                            hint = (
                                " The response was HTML, not JSON — the URL is "
                                "likely wrong or the gateway does not expose "
                                "`/v1/embeddings`."
                            )
                        raise EmbeddingProviderError(
                            (
                                f"Embedding provider returned non-JSON response "
                                f"(content-type={content_type!r}): {exc}.{hint}"
                            ),
                            status=response.status_code,
                            body=body_text,
                            model=model,
                            url=url,
                            provider=self.PROVIDER_NAME,
                        ) from exc
                break
            except httpx.TransportError as exc:
                # httpx.TransportError covers all transient transport-layer
                # failures: ConnectError, ReadError, WriteError, ConnectTimeout,
                # ReadTimeout, WriteTimeout, PoolTimeout, RemoteProtocolError, etc.
                # Retrying any of these with backoff is safe and obviates the
                # need to keep extending an explicit allow-list.
                last_exc = exc
                if transport_retries < self._MAX_RETRIES:
                    wait = self._RETRY_BACKOFF * (2**transport_retries)
                    transport_retries += 1
                    logger.warning(
                        f"Embedding request transport error ({type(exc).__name__}: {exc}) "
                        f"on attempt {transport_retries}/{1 + self._MAX_RETRIES}, "
                        f"retrying in {wait:.1f}s..."
                    )
                    await asyncio.sleep(wait)
                else:
                    logger.error(
                        f"Embedding request failed after {1 + self._MAX_RETRIES} attempts "
                        f"({type(exc).__name__}: {exc})"
                    )
                    raise
        else:
            if last_exc:
                raise last_exc

        embeddings = self._extract_embeddings_from_response(data)
        if not embeddings:
            raise ValueError("Embedding response parsed successfully but no vectors were found.")

        actual_dims = len(embeddings[0]) if embeddings else 0
        expected_dims = request.dimensions or self.dimensions
        model_name = data.get("model") if isinstance(data, dict) else None
        if not model_name:
            model_name = model

        if expected_dims and actual_dims != expected_dims:
            logger.warning(
                f"Dimension mismatch: expected {expected_dims}, got {actual_dims}. "
                f"Model '{model_name}' may not support custom dimensions."
            )

        logger.info(
            f"Successfully generated {len(embeddings)} embeddings "
            f"(model: {model_name}, dimensions: {actual_dims})"
        )

        return EmbeddingResponse(
            embeddings=embeddings,
            model=model_name,
            dimensions=actual_dims,
            usage=data.get("usage", {}) if isinstance(data, dict) else {},
        )

    def get_model_info(self) -> Dict[str, Any]:
        model_info = self.MODELS_INFO.get(self.model, self.dimensions)

        if isinstance(model_info, dict):
            return {
                "model": self.model,
                "dimensions": model_info.get("default", self.dimensions),
                "supported_dimensions": model_info.get("dimensions", []),
                "supports_variable_dimensions": len(model_info.get("dimensions", [])) > 1,
                "multimodal": looks_like_multimodal_embedding_model(self.model),
                "provider": "openai_compatible",
            }
        else:
            return {
                "model": self.model,
                "dimensions": model_info or self.dimensions,
                "supports_variable_dimensions": False,
                "multimodal": looks_like_multimodal_embedding_model(self.model),
                "provider": "openai_compatible",
            }
