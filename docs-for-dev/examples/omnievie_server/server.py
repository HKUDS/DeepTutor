"""An OmniEVIE-4B server for DeepTutor's ``omnievie`` embedding provider.

Speaks the API in docs-for-dev/MULTI_VECTOR_EMBEDDING.md on top of Xylolabs'
GGUF of tencent/OmniEVIE-4B, run by their llama.cpp fork's
``llama-mtmd-embedding --serve`` (README.md here has the setup). Around the
model it does what Tencent's own code does (github.com/Tencent/OmniEVIE,
omnievie/{prompts,pooling,gate,index}.py):

  - text in, text + ten <|endoftext|> out to the model, no chat template
  - the 2048-d rows cut to the 64-d prefix head Tencent ships as its default
    (prefix MRL: the first 64 dims, renormalised)
  - a document's tokens Ward-clustered to at most 128 vectors, a weak position
    code guiding the clusters, each the mean of its tokens; sent as int8 (x127)
  - a query's tokens kept whole, weighted by Tencent's query gate
    (query_gate.safetensors: ten features and a 16-unit MLP)

The pooling and the gate match Tencent's torch code to float rounding.

  GET  /health          -> "ok"
  POST /v1/embeddings   OpenAI-shaped, one 64-d vector an input: the mean of
                        its document vectors (Tencent's first-stage vector)
  POST /v1/multivector  {"input": [...], "kind": "document" | "query"}

A document's vectors go to a disk cache keyed by its text: DeepTutor asks for
the same text twice, through /v1/embeddings while LlamaIndex embeds its chunks
and through /v1/multivector to store them, and the second costs nothing.

One encoder process, one request at a time. Needs numpy and scipy.
"""

import base64
import hashlib
import http.server
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8116"))
ENCODER = os.environ.get("OMNIEVIE_ENCODER", "llama-mtmd-embedding")
MODEL = os.environ["OMNIEVIE_MODEL"]
MMPROJ = os.environ["OMNIEVIE_MMPROJ"]
GATE = os.environ["OMNIEVIE_GATE"]
CACHE_DIR = os.environ.get("OMNIEVIE_CACHE_DIR") or os.path.expanduser("~/.cache/omnievie")
CACHE_MAX = int(os.environ.get("OMNIEVIE_CACHE_MB", "1024")) << 20
MAX_TOKENS = int(os.environ.get("OMNIEVIE_MAX_TOKENS", "4608"))
MODEL_NAME = "omnievie-4b"

DIM = 64  # the head Tencent defaults to (OmniEVIE.from_pretrained head_dim=64)
BUDGET = 128  # pooling.BUDGET: a document's vectors at most
POSITION_WEIGHT = 0.10  # pooling.TEXT_POSITION_WEIGHT
AUG = "<|endoftext|>" * 10  # prompts.AUG_TOKEN * prompts.AUG_COUNT
AUG_COUNT = 10
MAX_QUERY_CHARS = 512  # prompts.MAX_QUERY_CHARS
SCALE = 127.0  # index.SCALE


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


# ── the model ──────────────────────────────────────────────────────────────


def _escape(s):
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def _neutral(text):
    """Text that cannot reach the tokenizer as markup: the encoder parses special
    tokens (<|...|>) and mtmd's media marker in its prompt."""
    text = text.replace("<__media__>", "<media>")
    return re.sub(r"<\|([A-Za-z0-9_]+)\|>", r"<\1>", text)


class Encoder:
    """llama-mtmd-embedding --serve: a request a line, one normalised float32 row
    of 2048 a token back in a file."""

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()
        self.dir = tempfile.mkdtemp(prefix="omnievie-")
        self.width = 2048

    def _start(self):
        t = time.time()
        self.proc = subprocess.Popen(
            [ENCODER, MODEL, MMPROJ, "--serve", str(MAX_TOKENS)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
            # mtmd echoes every prompt ("add_text: ...") to stderr: a document's text in the journal
            stderr=None if os.environ.get("OMNIEVIE_ENCODER_LOG") == "1" else subprocess.DEVNULL,
        )
        line = self.proc.stdout.readline().split()
        if not line or line[0] != "READY":
            self.proc.kill()
            self.proc = None
            raise RuntimeError("the encoder did not start")
        self.width = int(line[1])
        log(f"encoder ready in {time.time() - t:.1f} s ({self.width}-d rows)")

    def rows(self, prompt):
        """[tokens, 64] unit vectors of one prompt."""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            out = os.path.join(self.dir, "rows.f32")
            self.proc.stdin.write(f"-\t{_escape(prompt)}\t{out}\n")
            self.proc.stdin.flush()
            reply = self.proc.stdout.readline().strip()
            if not reply:
                self.proc = None
                raise RuntimeError("the encoder exited")
            if not reply.startswith("OK "):
                raise ValueError(reply[4:] if reply.startswith("ERR ") else reply)
            v = np.fromfile(out, np.float32).reshape(-1, self.width)
            os.unlink(out)
        return unit(v[:, :DIM])

    def text(self, text):
        """A text's rows; a text over the encoder's window is cut until it fits."""
        body = _neutral(text) if text and text.strip() else " "
        for _ in range(6):
            try:
                return self.rows(body + AUG)
            except ValueError as e:
                m = re.search(r"sequence has (\d+) tokens", str(e))
                if not m:
                    raise
                keep = len(body) * (MAX_TOKENS - 64) / int(m.group(1))
                body = body[: max(1, int(keep))]
        raise ValueError("text does not fit the encoder")


ENCODER_ = Encoder()


# ── documents: pooling.text_window ────────────────────────────────────────


def _time_code(t, dim):
    """pooling.sinusoidal_1d_monotonic"""
    half = max(1, dim // 2)
    freqs = np.linspace(0.25 * math.pi, math.pi, half, dtype=np.float32)
    angles = t[:, None].astype(np.float32) * freqs[None, :]
    enc = np.concatenate((np.sin(angles), np.cos(angles)), axis=1)
    if enc.shape[1] < dim:
        enc = np.pad(enc, ((0, 0), (0, dim - enc.shape[1])))
    return unit(enc[:, :dim])


def pool(values):
    """At most BUDGET unit vectors: Ward clusters of the tokens, guided by the
    tokens' directions and a weak position code, each the mean of its tokens."""
    if values.shape[0] <= BUDGET:
        return unit(values)
    n = values.shape[0]
    t = np.arange(n, dtype=np.float32) / max(1, n - 1)
    guide = unit(
        (1.0 - POSITION_WEIGHT) * unit(values) + POSITION_WEIGHT * _time_code(t, values.shape[1])
    )
    labels = (
        fcluster(linkage(guide.astype(np.float64), method="ward"), t=BUDGET, criterion="maxclust")
        - 1
    )
    k = int(labels.max()) + 1
    sums = np.zeros((k, values.shape[1]), np.float64)
    np.add.at(sums, labels, values)
    counts = np.bincount(labels, minlength=k).clip(min=1)[:, None]
    return unit((sums / counts).astype(np.float32))


def _cache_path(text):
    return os.path.join(CACHE_DIR, hashlib.sha256(text.encode()).hexdigest() + ".npy")


_writes = 0


def _cache_prune():
    files = []
    for name in os.listdir(CACHE_DIR):
        p = os.path.join(CACHE_DIR, name)
        try:
            st = os.stat(p)
        except FileNotFoundError:
            continue
        files.append((st.st_mtime, st.st_size, p))
    total = sum(f[1] for f in files)
    for _, size, p in sorted(files):
        if total <= CACHE_MAX:
            break
        os.unlink(p)
        total -= size


def document(text):
    """int8 codes [count, 64] of one document, from the cache when it has them."""
    global _writes
    path = _cache_path(text)
    try:
        codes = np.load(path)
        os.utime(path)
        return codes
    except (FileNotFoundError, ValueError, OSError):
        pass
    codes = np.round(pool(ENCODER_.text(text)) * SCALE).clip(-127, 127).astype(np.int8)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as f:
        np.save(f, codes)
    os.replace(tmp, path)
    _writes += 1
    if _writes % 256 == 0:
        _cache_prune()
    return codes


def mean_vector(codes):
    """index.ThreeStageIndex.add: the normalised mean of a document's vectors."""
    return unit(codes.astype(np.float32).mean(axis=0) / SCALE)


# ── queries: gate.QueryGate ───────────────────────────────────────────────


def _load_safetensors(path):
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(n))
        data = f.read()
    meta = header.pop("__metadata__", {})
    out = {}
    for name, info in header.items():
        if info["dtype"] != "F32":
            raise ValueError(f"{path}: {name} is {info['dtype']}, not F32")
        a, b = info["data_offsets"]
        out[name] = np.frombuffer(data[a:b], np.float32).reshape(info["shape"])
    return out, meta


class Gate:
    NEIGHBOURS = (-8, -4, -2, 2, 4, 8)

    def __init__(self, path):
        t, meta = _load_safetensors(path)
        if meta.get("kind") != "salience_v1":
            raise ValueError(f"unsupported gate kind in {path}: {meta.get('kind')!r}")
        self.w1, self.b1, self.w2, self.b2, self.dir_w = (
            t[k] for k in ("mlp_w1", "mlp_b1", "mlp_w2", "mlp_b2", "dir_w")
        )
        self.tau = float(meta["tau"])

    @staticmethod
    def _z(x):
        if x.size <= 1:
            return np.zeros_like(x)
        std = x.std()
        if std < 1e-6:
            return np.zeros_like(x)
        return ((x - x.mean()) / (std + 1e-5)).clip(-3.0, 3.0)

    def weights(self, u, aug):
        """Weights [L] summing to L for a text query's unit vectors u [L, 64]
        (gate.query_features with no image: both vision features 0)."""
        n = u.shape[0]
        z_norm = self._z(
            np.linalg.norm(u, axis=-1)
        )  # unit rows: 0, as for Tencent's unit model output
        mean_dir = unit(u.mean(axis=0, keepdims=True))
        cos_dev = (1.0 - (u * mean_dir).sum(-1)).clip(0.0, 2.0)
        if n > 1:
            step = (1.0 - (u[1:] * u[:-1]).sum(-1)).clip(0.0, 2.0)
            jump = np.zeros(n, np.float32)
            jump[:-1] += step
            jump[1:] += step
            jump[1:-1] *= 0.5
            z_jump = self._z(jump)
            idx = np.arange(n)
            sim = np.zeros(n, np.float32)
            for off in self.NEIGHBOURS:
                sim += (u * u[(idx + off).clip(0, n - 1)]).sum(-1)
            local_unique = (1.0 - sim / len(self.NEIGHBOURS)).clip(0.0, 2.0)
        else:
            z_jump = np.zeros(n, np.float32)
            local_unique = np.zeros(n, np.float32)
        zeros = np.zeros(n, np.float32)
        rel_pos = np.linspace(0.0, 1.0, n, dtype=np.float32) if n > 1 else zeros
        log_len = np.full(n, max(-1.5, min(2.0, math.log(max(n, 1) / 32.0) / 3.0)), np.float32)
        feats = np.stack(
            [
                z_norm,
                cos_dev,
                self._z(cos_dev),
                z_jump,
                local_unique,
                zeros,
                zeros,
                aug.astype(np.float32),
                rel_pos,
                log_len,
            ],
            axis=-1,
        )
        h = feats @ self.w1.T + self.b1
        h = h / (1.0 + np.exp(-h))  # SiLU
        logit = (h @ self.w2.T + self.b2)[:, 0] + (u @ self.dir_w.T)[:, 0]
        mult = np.exp(self.tau * np.tanh(logit)).clip(min=0.05)
        return (mult * (n / max(float(mult.sum()), 1e-6))).astype(np.float32)


GATE_ = Gate(GATE)


def query(text):
    """A text query's vectors [L, 64] and gate weights [L] (OmniEVIE.encode_query)."""
    body = (text or "")[:MAX_QUERY_CHARS].strip()
    u = ENCODER_.text(body)
    aug = np.zeros(u.shape[0], bool)
    aug[-AUG_COUNT:] = True
    return u, GATE_.weights(u, aug)


# ── HTTP ──────────────────────────────────────────────────────────────────


def b64(a):
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def reply(self, status, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.split("?")[0] in ("/health", "/v1/health"):
            return self.reply(200, "ok", "text/plain")
        if self.path.split("?")[0] == "/v1/models":
            return self.reply(
                200, {"object": "list", "data": [{"id": MODEL_NAME, "object": "model"}]}
            )
        self.reply(404, {"error": {"message": "not found"}})

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n) or b"{}")
            texts = req.get("input")
            if isinstance(texts, str):
                texts = [texts]
            if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
                return self.reply(
                    400, {"error": {"message": "input must be a string or a list of strings"}}
                )
            t0 = time.time()
            if path in ("/v1/embeddings", "/embeddings"):
                data = []
                for i, text in enumerate(texts):
                    v = mean_vector(document(text))
                    emb = (
                        b64(v.astype(np.float32))
                        if req.get("encoding_format") == "base64"
                        else v.tolist()
                    )
                    data.append({"object": "embedding", "index": i, "embedding": emb})
                body = {
                    "object": "list",
                    "data": data,
                    "model": MODEL_NAME,
                    "usage": {"prompt_tokens": 0, "total_tokens": 0},
                }
            elif path == "/v1/multivector":
                kind = req.get("kind", "document")
                data = []
                for i, text in enumerate(texts):
                    if kind == "query":
                        u, w = query(text)
                        data.append(
                            {
                                "index": i,
                                "count": int(u.shape[0]),
                                "vectors": b64(u.astype(np.float32)),
                                "weights": b64(w),
                            }
                        )
                    elif kind == "document":
                        codes = document(text)
                        data.append({"index": i, "count": int(codes.shape[0]), "codes": b64(codes)})
                    else:
                        return self.reply(
                            400, {"error": {"message": "kind must be document or query"}}
                        )
                body = {
                    "object": "list",
                    "data": data,
                    "model": MODEL_NAME,
                    "dim": DIM,
                    "scale": SCALE,
                }
            else:
                return self.reply(404, {"error": {"message": "not found"}})
            log(f"{path} {req.get('kind', '')} {len(texts)} input(s) in {time.time() - t0:.1f} s")
            self.reply(200, body)
        except (ValueError, RuntimeError) as e:
            log(f"{path} failed: {e}")
            self.reply(500, {"error": {"message": str(e)}})


if __name__ == "__main__":
    os.makedirs(CACHE_DIR, exist_ok=True)
    server = http.server.ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    log(f"omnievie-embed on {HOST}:{PORT}")
    server.serve_forever()
