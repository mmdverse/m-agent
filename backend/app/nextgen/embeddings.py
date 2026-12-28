"""Local, dependency-free embeddings + normalisation for hybrid memory retrieval.

Mission constraint: no paid APIs, must run on Termux/ARM64, must not require a
heavy model. Therefore:

  * `HashEmbedder` (default): hashed character/word n-grams (feature hashing).
    Deterministic, O(len) per text, works for Persian + English mixed text,
    no model download, no RAM cost beyond the vector. It is a *lexical-subword*
    vector space: it catches morphological variants, typos and re-orderings that
    plain bag-of-words misses, but it is not a neural embedding.
  * `LlamaCppEmbedder` (opt-in): used only when the user provides a local
    embedding binary/model. Detected from the environment, tested for real,
    never required.

`cosine` runs in pure Python over the *candidate set* produced by FTS5
(typically < 500 rows), so it stays fast without numpy.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import struct
import subprocess
from array import array
from typing import Any, Iterable

DIM = 384
_MODEL_HASH = "hash-ngram-v1"

# Persian/Arabic normalisation (ZWNJ, Arabic Yeh/Kaf, diacritics, Arabic digits)
_AR_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_DIACRITICS = re.compile("[\u064B-\u0652\u0670\u0640]")
_TOKEN = re.compile(r"[0-9a-zA-Z_]+|[\u0600-\u06FF]+")


def normalize(text: str) -> str:
    s = str(text or "").translate(_AR_DIGITS)
    s = _DIACRITICS.sub("", s)
    s = s.replace("\u064a", "\u06cc").replace("\u0643", "\u06a9")  # ي→ی , ك→ک
    s = s.replace("\u200c", " ").replace("\u200f", " ").replace("\u200e", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(normalize(text))


def _grams(tok: str, n: int = 3) -> Iterable[str]:
    if len(tok) <= n:
        yield tok
        return
    for i in range(len(tok) - n + 1):
        yield tok[i:i + n]


class BaseEmbedder:
    name = "none"
    dim = 0
    available = False

    def embed(self, text: str) -> array | None:
        raise NotImplementedError

    def embed_batch(self, texts: list[str]) -> list[array]:
        return [self.embed(t) or array("f", [0.0] * self.dim) for t in texts]


class NullEmbedder(BaseEmbedder):
    """Used when semantic layer is disabled by config. Retrieval stays on FTS5."""

    def embed(self, text: str) -> array | None:
        return None


class HashEmbedder(BaseEmbedder):
    name = _MODEL_HASH
    dim = DIM
    available = True

    def __init__(self, dim: int = DIM):
        self.dim = dim

    def embed(self, text: str) -> array:
        vec = array("f", [0.0]) * self.dim if False else array("f", [0.0] * self.dim)
        toks = tokens(text)
        if not toks:
            return vec
        def bump(feature: str, weight: float) -> None:
            h = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(h[:4], "little") % self.dim
            sign = 1.0 if h[4] & 1 else -1.0
            vec[idx] += sign * weight
        for t in toks:
            bump("w:" + t, 1.0)
            for g in _grams(t):
                bump("g:" + g, 0.35)
        # coarse character sketch for cross-script robustness
        norm = normalize(text)
        for i in range(0, max(0, len(norm) - 4), 4):
            bump("c:" + norm[i:i + 5], 0.15)
        n2 = math.sqrt(sum(v * v for v in vec))
        if n2 > 0:
            for i in range(self.dim):
                vec[i] = vec[i] / n2
        return vec


class LlamaCppEmbedder(BaseEmbedder):
    """Optional local embedder: llama.cpp `--embedding` over an OpenAI-ish shim.

    Enabled only when M_AGENT_EMBED_BIN points at an executable and
    M_AGENT_EMBED_MODEL at a model file. Verified at construction time by a real
    call; if it fails, `available` is False and the caller keeps HashEmbedder.
    """

    name = "llamacpp"

    def __init__(self) -> None:
        self.bin = os.environ.get("M_AGENT_EMBED_BIN", "").strip()
        self.model = os.environ.get("M_AGENT_EMBED_MODEL", "").strip()
        self.dim = int(os.environ.get("M_AGENT_EMBED_DIM", "384") or 384)
        self.available = False
        self.error = ""
        self.timeout = float(os.environ.get("M_AGENT_EMBED_TIMEOUT", "20") or 20)
        if not (self.bin and self.model):
            self.error = "M_AGENT_EMBED_BIN/MODEL not set"
            return
        if not os.access(self.bin, os.X_OK):
            self.error = f"not executable: {self.bin}"
            return
        if not os.path.exists(self.model):
            self.error = f"model missing: {self.model}"
            return
        probe = self.embed("probe")
        if probe is None:
            self.error = self.error or "probe failed"
            return
        self.dim = len(probe)
        self.available = True

    def embed(self, text: str) -> array | None:
        try:
            r = subprocess.run([self.bin, "-m", self.model, "--embedding", "-p", str(text)[:4000],
                                "--no-warmup", "--log-disable"], capture_output=True, text=True,
                               timeout=self.timeout)
            if r.returncode != 0:
                self.error = (r.stderr or "")[:200]
                return None
            vals: list[float] = []
            for line in (r.stdout or "").splitlines():
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) > 8 and all(_is_float(p) for p in parts[:8]):
                    vals = [float(p) for p in parts]
                    break
            if not vals:
                self.error = "no vector in output"
                return None
            vec = array("f", vals)
            n2 = math.sqrt(sum(v * v for v in vec)) or 1.0
            for i in range(len(vec)):
                vec[i] /= n2
            return vec
        except Exception as e:  # pragma: no cover - environment dependent
            self.error = f"{type(e).__name__}: {e}"
            return None


def _is_float(x: str) -> bool:
    try:
        float(x)
        return True
    except ValueError:
        return False


def to_blob(vec: array) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def from_blob(blob: bytes) -> array:
    n = len(blob) // 4
    return array("f", struct.unpack(f"<{n}f", blob))


def cosine(a: array, b: array) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))  # both are L2-normalised


_active: BaseEmbedder | None = None


def get_embedder() -> BaseEmbedder:
    """Resolve the best available embedder once per process (explicit, not silent)."""
    global _active
    if _active is not None:
        return _active
    mode = (os.environ.get("M_AGENT_EMBED_MODE", "auto") or "auto").strip().lower()
    if mode in ("off", "none", "disabled"):
        _active = NullEmbedder()
        return _active
    if mode in ("auto", "llamacpp"):
        cand = LlamaCppEmbedder()
        if cand.available:
            _active = cand
            return _active
        if mode == "llamacpp":
            # explicit request that failed -> report, but never break retrieval
            _active = HashEmbedder()
            setattr(_active, "error", cand.error)
            return _active
    _active = HashEmbedder()
    return _active


def reset_embedder() -> None:
    global _active
    _active = None


def status() -> dict[str, Any]:
    emb = get_embedder()
    return {"embedder": emb.name, "dim": emb.dim, "available": getattr(emb, "available", False),
            "error": getattr(emb, "error", "")}
