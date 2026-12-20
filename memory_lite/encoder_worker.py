"""Private CPU worker. This file runs under a separate, locked Python environment."""

import base64
import json
import select
import sys
import unicodedata
from pathlib import Path


class Model:
    def __init__(self, assets, prefix, shared=None):
        import numpy as np
        import onnxruntime as ort

        self.np = np
        self.tokenizer_path = assets / (prefix + "tokenizer.json")
        self.tk = shared or self.tokenizer()
        self.shared = shared is not None
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        opts.log_severity_level = 4
        self.net = ort.InferenceSession(
            str(assets / (prefix + "model_quantized.onnx")),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )

    def tokenizer(self):
        from tokenizers import Tokenizer

        tk = Tokenizer.from_file(str(self.tokenizer_path))
        tk.enable_padding(pad_id=1, pad_token="<pad>")
        tk.enable_truncation(512)
        return tk

    def run(self, rows):
        np = self.np
        # The pinned multilingual tokenizers agree on all 250002 IDs.
        # Only BGE strips leading space and normalizes the special mask token.
        if self.shared and any(
            "<mask>" in unicodedata.normalize("NFKC", s) for pair in rows for s in pair
        ):
            self.tk = self.tokenizer()
            self.shared = False
        tokens = self.tk.encode_batch(rows)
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
        hidden, mask = self.run(rows)
        weights = mask[:, :, None].astype(self.np.float32)
        pooled = (hidden * weights).sum(axis=1) / weights.sum(axis=1)
        unit = pooled / self.np.linalg.norm(pooled, axis=1, keepdims=True)
        return [
            base64.b64encode(v.astype("<f4").tobytes()).decode("ascii") for v in unit
        ]


def serve(assets):
    embed, ranker = None, None
    while select.select([sys.stdin], [], [], 120)[0]:
        line = sys.stdin.buffer.readline(65536)
        if not line:
            return
        op, query, docs = json.loads(line)
        if not 1 <= len(docs) <= 16:
            raise ValueError()
        if op == "rank":
            if ranker is None:
                ranker = Model(assets, "rank-", embed.tk if embed else None)
            out = [float(ranker.run([(query, d)])[0][0, 0]) for d in docs]
        elif op in ("query", "passage"):
            if embed is None:
                embed = Model(assets, "")
            # Dynamic int8 quantization derives scales from the input batch.
            # No other note may affect a document's vector or a pair's logit.
            out = [embed.vectors([op + ": " + d])[0] for d in docs]
        else:
            raise ValueError()
        # Do not retain the previous batch during idle time.
        sys.stdout.write(json.dumps(out, allow_nan=False) + "\n")
        sys.stdout.flush()
        del docs, query, line, out


if __name__ == "__main__":
    try:
        serve(Path(sys.argv[1]))
    except Exception:  # noqa: BLE001 - Third-party tokenizer errors can echo private text.
        # Exceptions from the tokenizer can include user content.
        sys.exit(1)
