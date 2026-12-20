"""Bounded, offline E5 + BGE inference. No changes to the Hermes environment."""

import base64
import hashlib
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
ASSETS = {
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


class Unavailable(RuntimeError):
    """Only this fixed type crosses the worker boundary."""


def verify_assets(assets):
    for name, (*_, sha) in ASSETS.items():
        with (assets / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                raise Unavailable(f"模型文件校验失败 {name}")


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
    """One stateless worker per Hermes process. No history or user vector cache."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self._lock = threading.Lock()
        self._child = None
        self._retry = 0
        self._last = 0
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

    def _start(self):
        self._stop()
        assets = self.root / "assets"
        verify_assets(assets)
        self._child = subprocess.Popen(
            [
                str(self.root / "venv/bin/python"),
                "-I",
                "-B",
                str(Path(__file__).with_name("encoder_worker.py").resolve()),
                str(assets),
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
                p = self._child
                if (
                    p is None
                    or p.poll() is not None
                    or time.monotonic() - self._last > 110
                ):
                    self._start()
                out = _exchange(self._child, data, 12)
                if not isinstance(out, list) or len(out) != len(docs):
                    raise ValueError()
                if op == "rank":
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

    def query(self, text):
        return unpack(self._call("query", [text])[0])

    def rank(self, text, docs):
        return self._call("rank", docs, text)
