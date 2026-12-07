# OmniEVIE-4B server example

[Handbook](../../README.md) · [Multi-vector embedding](../../MULTI_VECTOR_EMBEDDING.md)

`server.py` serves [tencent/OmniEVIE-4B](https://huggingface.co/tencent/OmniEVIE-4B)
to DeepTutor's `omnievie` embedding provider. It speaks the
[multi-vector API](../../MULTI_VECTOR_EMBEDDING.md#server-api) and runs the model
through [Xylolabs' GGUF](https://huggingface.co/Xylolabs/OmniEVIE-4B-GGUF) and
their llama.cpp fork, on a CPU or any GPU that fork builds for. It is an example
to copy, not part of the DeepTutor package.

## 1. Build the encoder

The GGUF loads only in the fork's `omnievie` branch, at the commit its model
card pins:

```bash
git clone -b omnievie https://github.com/XylolabsInc/llama.cpp omnievie-llama
cd omnievie-llama && git checkout 1f190c83
cmake -B build -DCMAKE_BUILD_TYPE=Release   # -DGGML_CUDA=ON or -DGGML_VULKAN=ON for a GPU
cmake --build build -j --target llama-mtmd-embedding
```

On a CPU, check that the build has your processor's SIMD kernels. A build
without them still works, but it is an order of magnitude slower: measured on
a Ryzen 7 7800X3D with 2 threads, 2.9 prompt tokens/s with the generic C
kernels against 81 with AVX-512. Toolchains that strip `-march=native` (Nix's
compiler wrapper does) need the instruction sets named, for example
`-DGGML_NATIVE=OFF -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_AVX512=ON`.

## 2. Download the weights

```bash
hf download Xylolabs/OmniEVIE-4B-GGUF OmniEVIE-4B-Q8_0.gguf mmproj-OmniEVIE-4B-BF16.gguf --local-dir omnievie-4b
hf download tencent/OmniEVIE-4B query_gate.safetensors --local-dir omnievie-4b
```

Any quant in the GGUF repo works; its card compares their retrieval accuracy
(Q5_K_M is within a fraction of a point of Q8_0 and 1.4 GB smaller). The vision
tower (`mmproj`) is required by the tool even for text.

## 3. Run it

```bash
python -m pip install numpy scipy
OMNIEVIE_ENCODER=omnievie-llama/build/bin/llama-mtmd-embedding \
OMNIEVIE_MODEL=omnievie-4b/OmniEVIE-4B-Q8_0.gguf \
OMNIEVIE_MMPROJ=omnievie-4b/mmproj-OmniEVIE-4B-BF16.gguf \
OMNIEVIE_GATE=omnievie-4b/query_gate.safetensors \
python server.py
```

It listens on `127.0.0.1:8116` (`HOST`, `PORT`) and loads the model on the
first request. Other settings: `OMNIEVIE_CACHE_DIR` (default
`~/.cache/omnievie`) and `OMNIEVIE_CACHE_MB` (1024) for the document-vector
cache, `OMNIEVIE_MAX_TOKENS` (4608) for the longest sequence, and
`OMNIEVIE_ENCODER_LOG=1` to see the encoder's own log, which echoes every
prompt.

```bash
curl -s localhost:8116/health                      # ok
curl -s localhost:8116/v1/multivector -H 'Content-Type: application/json' \
  -d '{"input": ["What is chlorophyll for?"], "kind": "query"}' | head -c 200
```

## 4. Point DeepTutor at it

In **Settings → Embedding models**, add a profile with the provider
**OmniEVIE (multi-vector)**, the endpoint `http://localhost:8116/v1/embeddings`,
the model `omnievie-4b` and dimension `64`. Or with the CLI:

```json
{"embedding": {"provider": "omnievie", "model": "omnievie-4b", "dimension": 64}}
```

```bash
deeptutor config apply setup.json
```

Knowledge bases indexed with another model keep using it until they are
re-indexed.

## What to expect

On the CPU above (Q5_K_M, the encoder held to 2 threads): about 7 s to index
a 512-token chunk, so roughly 30 minutes for a 300-page book, and 0.6 s to
encode a query. The process holds about 3.8 GB of RAM. The tool itself runs
llama.cpp's default of 4 threads and takes no thread option; bound it from
outside (`taskset`, a cgroup) if the machine is shared. A GPU build is much
faster; the server still encodes one text at a time.
