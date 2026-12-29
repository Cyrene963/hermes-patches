"""Bounded, offline E5 + BGE inference. No changes to the Hermes environment."""

import base64
import hashlib
import itertools
import json
import math
import os
import selectors
import struct
import subprocess
import threading
import time
from pathlib import Path

ENGINE = "e5-small-int8-761b726d-unit-v2"
VECTOR = struct.Struct("<384f")
# Exact upstream snapshots. The installer and the reader use the same manifest.
EMBEDDING = {
    "model_quantized.onnx": (
        "Xenova/multilingual-e5-small",
        "761b726dd34fb83930e26aab4e9ac3899aa1fa78",
        "onnx/model_quantized.onnx",
        "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
    ),
    "tokenizer.json": (
        "Xenova/multilingual-e5-small",
        "761b726dd34fb83930e26aab4e9ac3899aa1fa78",
        "tokenizer.json",
        "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    ),
}
BASE = {
    "rank-model_quantized.onnx": (
        "Xenova/bge-reranker-base",
        "280bcc27a84e0b898c251e06fddb25171bd9b101",
        "onnx/model_quantized.onnx",
        "dd98f3e67837d23210a6b7550c08cced4f61845b940ac45be3565840a10f3244",
    ),
    "rank-tokenizer.json": (
        "Xenova/bge-reranker-base",
        "280bcc27a84e0b898c251e06fddb25171bd9b101",
        "tokenizer.json",
        "48564c5c7d3fa64d85d95e65414a542385f88b0f128fd8d4163fd7a57f2be05c",
    ),
}
ASSETS = EMBEDDING | BASE
MULTILINGUAL = {
    "multi-model_quantized.onnx": (
        "onnx-community/bge-reranker-v2-m3-ONNX",
        "6f5ff65298512715a1e669753bc754d2bc8f367b",
        "onnx/model_quantized.onnx",
        "912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d",
    ),
    "multi-tokenizer.json": (
        "onnx-community/bge-reranker-v2-m3-ONNX",
        "6f5ff65298512715a1e669753bc754d2bc8f367b",
        "tokenizer.json",
        "8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3",
    ),
}


class Unavailable(RuntimeError):
    """Only this fixed type crosses the worker boundary."""


def manifest_for(multilingual):
    return EMBEDDING | MULTILINGUAL if multilingual else ASSETS


def verify_assets(assets, manifest=ASSETS):
    for name, (*_, sha) in manifest.items():
        with (assets / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                raise Unavailable(f"模型文件校验失败 {name}")


def _snapshot(assets, manifest):
    def identity(path):
        info = path.stat()
        return (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )

    return tuple((name, identity(assets / name)) for name in manifest)


def unpack(blob):
    if not isinstance(blob, bytes) or len(blob) != VECTOR.size:
        return None
    values = VECTOR.unpack(blob)
    norm = sum(v * v for v in values)
    return values if 0.999 < norm < 1.001 else None


def _exchange(proc, data, seconds):
    """Deadline covers a blocked writer as well as a stalled reader (POSIX)."""
    stop = time.monotonic() + seconds
    with selectors.DefaultSelector() as poller:
        poller.register(proc.stdin, selectors.EVENT_WRITE)
        while data:
            if not poller.select(stop - time.monotonic()):
                raise TimeoutError()
            n = os.write(proc.stdin.fileno(), data[:4096])
            data = data[n:]
        poller.unregister(proc.stdin)
        poller.register(proc.stdout, selectors.EVENT_READ)
        reply = bytearray()
        while len(reply) <= 65536:
            if not poller.select(stop - time.monotonic()):
                raise TimeoutError()
            chunk = os.read(proc.stdout.fileno(), 16384)
            if not chunk:
                raise EOFError()
            reply.extend(chunk)
            if reply.endswith(b"\n"):
                return json.loads(reply)
        raise ValueError()


class LocalEncoder:
    """One worker, no dialogue history, at most one versioned archive matrix."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self._lock = threading.Lock()
        self._child = None
        self._retry = 0
        self._last = 0
        self._verified = {}
        self.multilingual = any(
            (self.root / "assets" / name).exists() for name in MULTILINGUAL
        )
        self.state = "待首次检索"

    def _stop(self):
        p, self._child = self._child, None
        if p is not None:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=2)
            p.stdin.close()
            p.stdout.close()

    def close(self):
        with self._lock:
            self._stop()

    def _verify(self, op):
        """Check each model before first use. Never trust a persisted cache."""
        rank = op == "rank"
        manifest = (MULTILINGUAL if self.multilingual else BASE) if rank else EMBEDDING
        assets = self.root / "assets"
        identity = _snapshot(assets, manifest)
        if self._verified.get(rank) == identity:
            return
        if rank in self._verified:
            self._stop()
            del self._verified[rank]
        verify_assets(assets, manifest)
        if identity != _snapshot(assets, manifest):
            raise Unavailable("模型文件校验时已变更")
        self._verified[rank] = identity

    def _start(self):
        self._stop()
        assets = self.root / "assets"
        self._child = subprocess.Popen(
            [
                str(self.root / "venv/bin/python"),
                "-I",
                "-B",
                str(Path(__file__).with_name("encoder_worker.py").resolve()),
                str(assets),
                "multilingual" if self.multilingual else "base",
            ],
            env={
                "LANG": "C.UTF-8",
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
                "TOKENIZERS_PARALLELISM": "false",
                "HF_HUB_OFFLINE": "1",
                "MALLOC_ARENA_MAX": "2",
                "MALLOC_TRIM_THRESHOLD_": "262144",
            },
            cwd=self.root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            close_fds=True,
        )

    def _call(self, op, docs, query=""):
        if not 1 <= len(docs) <= 16:
            raise ValueError("无效批次")
        data = json.dumps([op, query, docs], ensure_ascii=False).encode() + b"\n"
        if len(data) >= 65536:
            raise ValueError("批次过长")
        if not self._lock.acquire(timeout=8):
            raise Unavailable("本地检索繁忙")
        try:
            if self._retry > time.monotonic():
                raise Unavailable("暂用关键词和图谱")
            try:
                self._verify(op)
                p = self._child
                if (
                    p is None
                    or p.poll() is not None
                    or time.monotonic() - self._last > 110
                ):
                    self._start()
                out = _exchange(self._child, data, 12)
                if not isinstance(out, list):
                    raise TypeError()
                if op == "nearest":
                    if (
                        len(out) > 32
                        or not all(
                            isinstance(pair, list)
                            and len(pair) == 2
                            and type(pair[0]) is int
                            and 0 < pair[0] < 2**63
                            and type(pair[1]) is float
                            and -1.001 < pair[1] < 1.001
                            for pair in out
                        )
                        or len({i for i, _ in out}) != len(out)
                        or any(a[1] < b[1] for a, b in itertools.pairwise(out))
                    ):
                        raise ValueError()
                elif len(out) != len(docs) and not (
                    op == "screen" and len(out) == len(docs) + 3
                ):
                    raise ValueError()
                elif op == "attribution":
                    for item in out:
                        if item is not None and not (
                            isinstance(item, list)
                            and len(item) == 3
                            and all(type(x) is float and math.isfinite(x) for x in item)
                            and -1.001 < item[2] < 1.001
                        ):
                            raise ValueError()
                elif op == "rank":
                    if not all(type(x) is float and math.isfinite(x) for x in out):
                        raise ValueError()
                else:
                    out = [base64.b64decode(x, validate=True) for x in out]
                    if any(unpack(x) is None for x in out):
                        raise ValueError()
                self._last = time.monotonic()
                self.state = "正常"
                return out
            except (
                OSError,
                EOFError,
                TypeError,
                ValueError,
                RuntimeError,
                subprocess.SubprocessError,
            ):
                self.state = "故障，暂用关键词和图谱"
                self._retry = time.monotonic() + 30
                self._stop()
                raise Unavailable(self.state) from None
        finally:
            self._lock.release()

    def passages(self, docs):
        return self._call("passage", docs)

    def queries(self, texts):
        """One exchange, with per-input quantization and no query cache."""
        return [unpack(blob) for blob in self._call("query", texts)]

    def screen_queries(self, texts):
        """The first input may carry three additional pooled vectors for local review."""
        rows = self._call("screen", texts)
        n = len(texts)
        return [unpack(blob) for blob in rows[:n]], tuple(
            value for blob in rows[n:] for value in unpack(blob)
        )

    def query(self, text):
        return self.queries([text])[0]

    def rank(self, text, docs):
        return self._call("rank", docs, text)

    def attribution(self, text, docs, model):
        return self._call(
            "attribution", docs, [text, model["weights"], model["typical"]]
        )

    def nearest(self, path, stamp, speaker, text):
        """Score with text or the verified query vector from this turn."""
        return self._call(
            "nearest", [str(path.resolve()), stamp, ENGINE, speaker], text
        )
