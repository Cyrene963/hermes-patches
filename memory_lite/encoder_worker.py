"""Private CPU worker. This file runs under a separate, locked Python environment."""

import base64
import hashlib
import json
import os
import select
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

# These three pinned files have the same serialized Unigram model in
# tokenizers 0.22.2, including f64 scores, IDs and all model settings.
# Their *normalizers and special tokens* differ. Never infer compatibility
# from a matching vocabulary size or rounded decimal scores. Update the
# allowlist only after probe_tokenizers verifies both loading orders.
SHARED_UNIGRAM = frozenset(
    (
        "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
        "8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3",
        "48564c5c7d3fa64d85d95e65414a542385f88b0f128fd8d4163fd7a57f2be05c",
    )
)


class TokenizerState(NamedTuple):
    tokenizer: object
    shareable: bool


def tokenizer(path, previous=None):
    """Return a tokenizer and whether its immutable model is safe to reuse."""
    from tokenizers import Tokenizer, __version__

    raw = path.read_bytes()
    known = (
        __version__ == "0.22.2" and hashlib.sha256(raw).hexdigest() in SHARED_UNIGRAM
    )
    if not known or previous is None or not previous.shareable:
        return TokenizerState(Tokenizer.from_buffer(raw), known)

    # The JSON loader expects a model when binding the added tokens. Provide
    # only those IDs, then attach the certified Unigram before the first encode.
    spec = json.loads(raw)
    spec["model"] = {
        "type": "WordLevel",
        "vocab": {t["content"]: t["id"] for t in spec["added_tokens"]},
        "unk_token": "<unk>",
    }
    result = Tokenizer.from_str(json.dumps(spec))
    result.model = previous.tokenizer.model
    return TokenizerState(result, known)


class Model:
    def __init__(self, assets, prefix, shared=None):
        import numpy as np
        import onnxruntime as ort

        self.np = np
        self.state = tokenizer(assets / (prefix + "tokenizer.json"), shared)
        self.tk = self.state.tokenizer
        self.tk.enable_padding(pad_id=1, pad_token="<pad>")
        self.tk.enable_truncation(512)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        opts.log_severity_level = 4
        self.net = ort.InferenceSession(
            str(assets / (prefix + "model_quantized.onnx")),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )

    def run(self, rows):
        return self.forward(self.tk.encode_batch(rows))

    def forward(self, tokens):
        np = self.np
        data = {
            key: np.asarray([getattr(t, attr) for t in tokens], np.int64)
            for key, attr in [
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            ]
        }
        inputs = {item.name: data[item.name] for item in self.net.get_inputs()}
        return self.net.run(None, inputs)[0], data["attention_mask"]

    def vectors(self, rows):
        return self.pool(*self.run(rows))

    def pool(self, hidden, mask):
        weights = mask[:, :, None].astype(self.np.float32)
        pooled = (hidden * weights).sum(axis=1) / weights.sum(axis=1)
        unit = pooled / self.np.linalg.norm(pooled, axis=1, keepdims=True)
        return self.pack(unit)

    @staticmethod
    def pack(rows):
        return [
            base64.b64encode(v.astype("<f4").tobytes()).decode("ascii") for v in rows
        ]

    def aligned(self, text, *, passage):
        prefix = "passage: " if passage else "query: "
        full = prefix + text
        edges = []
        indices = []
        # Match the original character offsets. Special tokens and a token
        # representing just a space must not become a person's name.
        tokens = self.tk.encode_batch([full])
        for i, (a, b) in enumerate(tokens[0].offsets):
            if b > len(prefix) and full[a:b].strip():
                indices.append(i)
                edges.append((max(a - len(prefix), 0), b - len(prefix)))
        return tokens, indices, edges

    def units(self, hidden, indices):
        np = self.np
        h = hidden[0, indices].astype(np.float64)
        h /= np.linalg.norm(h, axis=1, keepdims=True)
        return h.astype(np.float32).astype(np.float64)

    def token_vectors(self, text, *, passage):
        """Aligned E5 token features for the local veto and its calibration."""
        tokens, indices, edges = self.aligned(text, passage=passage)
        if not indices:
            return None, []
        hidden, _ = self.forward(tokens)
        return self.units(hidden, indices), edges

    def screen(self, docs):
        """Compute retrieval and nomination features in one pass per input."""
        np = self.np
        tokens, indices, _ = self.aligned(docs[0], passage=False)
        hidden, mask = self.forward(tokens)
        pooled = self.pool(hidden, mask)
        pooled.extend(self.vectors(["query: " + s])[0] for s in docs[1:])
        if indices:
            units = self.units(hidden, indices)
            # Keep order at the two boundaries and pool strong interior cues.
            features = np.stack((units[0], units[-1], units.max(axis=0)))
            features /= np.linalg.norm(features, axis=1, keepdims=True)
            pooled.extend(self.pack(features))
        return pooled

    def attribution(self, query, weights, typical, docs):
        """Return scores only. A token is never a verified person identifier."""
        np = self.np
        w, offset = np.asarray(weights), np.asarray(typical)
        if w.shape != (384,) or offset.shape != (384,):
            raise ValueError()

        def best(text, passage):
            h, _ = self.token_vectors(text, passage=passage)
            if h is None:
                return None
            centered = h - offset
            scores = centered @ w
            i = scores.argmax()
            return float(scores[i]), centered[i] / np.linalg.norm(centered[i])

        a = best(query, False)
        results = []
        for doc in docs:
            b = best(doc, True) if a is not None else None
            if a is None or b is None:
                results.append(None)
            else:
                results.append([a[0], b[0], float(a[1] @ b[1])])
        return results

    def score(self, pair):
        return float(self.run([pair])[0][0, 0])


def follows(previous, spec):
    """A single append under the identical path, model and speaker."""
    if not previous or spec[0] != previous[0] or spec[2:] != previous[2:]:
        return False
    parent, _, current = spec[1].partition(":")
    return len(current) == len(parent) == 32 and previous[1][-32:] == parent


class Matrix:
    """Read one owner's numeric index. Never fetch original text or query history."""

    def __init__(self):
        self._reset()

    def _reset(self):
        self.key = self.ids = self.values = self._space = None

    def _reserve(self, np, prior, count):
        """Only the verified prefix is visible. Keep at most 1.51 MiB spare."""
        needed = prior + count
        if needed > 100_000:
            raise ValueError()
        if self._space is not None and len(self._space[0]) >= needed:
            return self._space
        # Copy the old prefix only on a growth boundary. The worker serializes
        # reads. A speaker change or a non-append revision drops the whole buffer.
        capacity = min(100_000, needed + min(1024, max(16, needed // 8)))
        ids = np.empty(capacity, dtype=np.int64)
        values = np.empty((capacity, 384), dtype="<f4")
        if prior:
            ids[:prior] = self.ids
            values[:prior] = self.values
        return ids, values

    def _read(self, np, path, stamp, engine, speaker, *, extend=False):
        if (
            path.parts[-3:] != ("plugin-data", "memory_lite", "private.sqlite3")
            or not path.is_absolute()
            or path.resolve() != path
            or speaker not in ("owner", "other", "unknown")
        ):
            raise ValueError()
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)
        ) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if db.execute("SELECT stamp FROM archive_state WHERE id=1").fetchone() != (
                stamp,
            ):
                return False
            # Allocate an upper bound from the covering role index. Read numeric
            # rows in key order without paging through the original text.
            last = int(self.ids[-1]) if extend and len(self.ids) else 0
            n = db.execute(
                "SELECT count(*) FROM documents WHERE speaker=? AND id>?",
                (speaker, last),
            ).fetchone()[0]
            prior = len(self.ids) if extend else 0
            space = self._reserve(np, prior, n)
            ids, values = (a[prior : prior + n] for a in space)
            rows = db.execute(
                """SELECT d.id,v.vector,v.checksum,d.fingerprint
                   FROM documents d INDEXED BY document_access
                   CROSS JOIN archive_vectors v ON v.id=d.id
                   WHERE d.speaker=? AND d.id>? AND v.engine=? ORDER BY d.id""",
                (speaker, last, engine),
            )
            used = 0
            for key, blob, checksum, fingerprint in rows:
                if (
                    type(key) is not int
                    or key < 1
                    or not isinstance(blob, bytes)
                    or len(blob) != 1536
                    or not isinstance(fingerprint, bytes)
                    or hashlib.sha256(
                        key.to_bytes(8, "little") + fingerprint + blob
                    ).digest()
                    != checksum
                ):
                    continue
                values[used] = np.frombuffer(blob, dtype="<f4")
                ids[used] = key
                used += 1
        values = values[:used]
        norm = np.einsum("ij,ij->i", values, values)
        keep = (norm > 0.999) & (norm < 1.001)
        ids = ids[:used]
        if not keep.all():
            used = int(keep.sum())
            ids[:used], values[:used] = ids[keep], values[keep]
        self._space = space
        self.ids, self.values = (a[: prior + used] for a in space)
        return True

    def nearest(self, model, query, spec):
        np = model.np
        exclusions = []
        if spec[3] in ("automatic", "automatic-current"):
            exclusions.append("SELECT id FROM archive_manual")
        if spec[3] in ("current", "automatic-current"):
            exclusions.append("SELECT id FROM archive_superseded")
        if exclusions:
            # Visibility can change without rebuilding or copying the owner matrix.
            spec = (*spec[:3], "owner")
        if self.key != spec:
            extend = follows(self.key, spec)
            if not extend:
                self._reset()
            if not self._read(np, Path(spec[0]), *spec[1:], extend=extend):
                return []
            self.key = spec
        if not len(self.ids):
            return []
        if isinstance(query, list):
            # The parent has already checked the vector. Check again at the
            # process boundary and restore the original float32 precision.
            vec = np.asarray(query, dtype="<f4")
            if vec.shape != (384,) or not 0.999 < vec @ vec < 1.001:
                raise ValueError()
        else:
            raw = base64.b64decode(model.vectors(["query: " + query])[0])
            vec = np.frombuffer(raw, dtype="<f4")
        scores = self.values @ vec
        order = np.argsort(-scores, kind="stable")
        if exclusions:
            # Omit restricted IDs before the top-32 cutoff, even when more
            # than 32 near-duplicates outrank the first eligible observation.
            # The parent independently checks the generation and IDs in SQL.
            with closing(
                sqlite3.connect(
                    Path(spec[0]).as_uri() + "?mode=ro", uri=True, timeout=0.25
                )
            ) as db:
                cursor = db.execute(" UNION ALL ".join(exclusions))
                excluded = np.fromiter((r[0] for r in cursor), dtype=np.int64)
            order = order[np.isin(self.ids[order], excluded, invert=True)]
        best = order[:32]
        return [[int(self.ids[i]), float(scores[i])] for i in best]


def _serve(assets, multilingual, workers):
    embed, ranker = None, None
    matrix = Matrix()
    while select.select([sys.stdin], [], [], 120)[0]:
        line = sys.stdin.buffer.readline(65536)
        if not line:
            return
        op, query, docs = json.loads(line)
        if not 1 <= len(docs) <= 16:
            raise ValueError()
        if embed is None and op in (
            "query",
            "passage",
            "nearest",
            "attribution",
            "screen",
        ):
            embed = Model(assets, "", ranker.state if ranker else None)
        if op == "rank":
            if ranker is None:
                prefix = "multi-" if multilingual else "rank-"
                ranker = Model(assets, prefix, embed.state if embed else None)
            # Preserve the one-pair quantization scale. Both tokenizers are read-only.
            pairs = zip([query] * len(docs), docs)
            if multilingual and len(docs) > 1:
                out = list(workers.map(ranker.score, pairs))
            else:
                out = list(map(ranker.score, pairs))
            del pairs
        elif op == "screen" and multilingual:
            out = embed.screen(docs)
        elif op == "attribution" and multilingual:
            out = embed.attribution(*query, docs)
        elif op == "nearest":
            out = matrix.nearest(embed, query, tuple(docs))
        elif op in ("query", "passage"):
            # Dynamic int8 quantization derives scales from the input batch.
            # No other note may affect a document's vector or a pair's logit.
            out = [embed.vectors([op + ": " + d])[0] for d in docs]
        else:
            raise ValueError()
        # Do not retain the previous batch during idle time.
        sys.stdout.write(json.dumps(out, allow_nan=False) + "\n")
        sys.stdout.flush()
        del docs, query, line, out


def serve(assets, multilingual=False):
    with ThreadPoolExecutor(
        max_workers=min(2, len(os.sched_getaffinity(0)))
    ) as workers:
        _serve(assets, multilingual, workers)


if __name__ == "__main__":
    try:
        serve(Path(sys.argv[1]), sys.argv[2] == "multilingual")
    except Exception:  # noqa: BLE001 - Third-party tokenizer errors can echo private text.
        # Exceptions from the tokenizer can include user content.
        sys.exit(1)
