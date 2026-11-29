# Multi-vector embedding (OmniEVIE)

[Handbook](README.md) · [Testing](TESTING.md) · [OmniEVIE server example](examples/omnievie_server/README.md)

A late-interaction model such as [OmniEVIE-4B](https://huggingface.co/tencent/OmniEVIE-4B)
represents a text as a set of vectors and scores a query against it by MaxSim:
each query token takes its best-matching document vector. LlamaIndex's vector
store keeps one vector per chunk, so DeepTutor stores the vectors itself.

## How it works

The `omnievie` embedding provider (**OmniEVIE (multi-vector)** in Settings) is
local and keyless, defaults to `http://localhost:8116/v1/embeddings`, the model
`omnievie-4b` and 64 dimensions, and sends one text per request. Its spec sets
`multi_vector=True` (`EmbeddingProviderSpec` in
`deeptutor/services/config/provider_runtime.py`). For a LlamaIndex knowledge
base built with such a provider
(`deeptutor/services/rag/pipelines/llamaindex/multivector.py`):

- **Indexing.** LlamaIndex embeds the chunks through `/v1/embeddings` as with
  any provider. Before the version is published, DeepTutor asks
  `/v1/multivector` for every searchable node's document vectors and writes
  them to `multivector.npz` beside the docstore. An add reuses the previous
  version's vectors for unchanged text.
- **Retrieval.** The dense leg scores every searchable node by MaxSim against
  the stored vectors instead of asking the vector store for nearest neighbours.
  Hybrid retrieval fuses it with BM25 as before; scoped (selected-document)
  retrieval scores only the nodes in scope; the optional reranker runs after.
- **Fallback.** A version without the file (another provider, or built before
  this feature) uses the stock retrievers, and the file is ignored when the
  active provider is not multi-vector. Changing the embedding profile marks
  knowledge bases for re-indexing as for any model change.

The scan is exact: a node is at most 128 × 64 int8 (8 KiB), so scoring a
knowledge base of thousands of chunks takes a fraction of a second.

## Server API

A multi-vector server implements both endpoints. Errors are a non-200 status
with an OpenAI-style `{"error": {"message": ...}}` body; indexing then fails
and can be retried.

### `POST /v1/embeddings`

OpenAI-compatible: `{"input": [str], "model": str}` →
`{"data": [{"index": int, "embedding": [float]}]}`, one vector of the
profile's dimension per input. The vector store and the connection test use
it. OmniEVIE's example server returns the normalised mean of the document
vectors (Tencent's first-stage vector).

### `POST /v1/multivector`

Request: `{"input": [str], "kind": "document" | "query"}`.

Response: `{"data": [item, ...], "dim": 64, "scale": 127.0}` with one item per
input, in order:

| `kind` | Item | Meaning |
| --- | --- | --- |
| `document` | `{"index", "count", "codes"}` | `codes`: base64 of `count` × 64 int8, row-major; a row ÷ 127 is a unit vector. `count` is 1–128. |
| `query` | `{"index", "count", "vectors", "weights"}` | `vectors`: base64 of `count` × 64 little-endian float32 unit rows; `weights`: base64 of `count` float32 token weights (OmniEVIE's query gate). |

DeepTutor sends the same text to both endpoints for a document, so a server
can cache the vectors it computed for `/v1/embeddings` and answer
`/v1/multivector` without a second forward pass.

### Scoring

For query vectors *q*ᵢ with weights *w*ᵢ and a node's vectors *d*ⱼ, OmniEVIE's
noise-floor MaxSim (Tencent's `ThreeStageIndex`):

```text
bestᵢ  = maxⱼ qᵢ · dⱼ
score  = Σᵢ wᵢ · (bestᵢ + 2.5 · max(bestᵢ − 0.38, 0))
```

Sources report the score divided by its maximum, Σᵢ wᵢ · (1 + 2.5 · 0.62).

## Running OmniEVIE-4B

[`examples/omnievie_server`](examples/omnievie_server/README.md) is a runnable
server: Xylolabs' GGUF through their llama.cpp fork, with Tencent's pooling
and query gate ported to numpy. Its README covers the build, the weights, the
DeepTutor profile and measured speeds.

## Tests

```bash
python -m pytest tests/services/rag/test_llamaindex_multivector.py
```

They use a fake server: the provider gate and its one-text requests, the
HTTP call and its errors, the store (unsearchable nodes skipped, vectors
reused on add), MaxSim against the formula above, ranking, scoping, hybrid
fusion and both fallbacks.
