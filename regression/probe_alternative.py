"""Rerank the exact synthetic shortlists already measured with BGE v2-m3.

Requires the three JSON outputs of probe_languages without --check, and
optionally probe_archive. No new archive, model downloads or live plugins.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from memory_lite.encoder import verify_assets
from regression import archive_fixtures, probe_languages

# https://huggingface.co/hindsight-ai/hs-rerank-1
REVISION = "6bc7caf42bfcd5873ed76309cd0785cb1f550f51"
FILES = {
    "tokenizer.json": (
        "609d8f4c067cd3950f88594c5a802616cea245823836ef5848ee4fc40aab5b6f",
    ),
    "onnx/model.onnx": (
        "c866580692c6bf274b11ca622db4329f4cbfd6f08f96af964badc31d748ef243",
    ),
}


def load(root):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    verify_assets(root, FILES)
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokenizer.enable_truncation(512)
    cfg = ort.SessionOptions()
    cfg.intra_op_num_threads = cfg.inter_op_num_threads = 1
    cfg.enable_cpu_mem_arena = False
    model = ort.InferenceSession(
        str(root / "onnx/model.onnx"), cfg, providers=["CPUExecutionProvider"]
    )

    def score(q, text):
        t = tokenizer.encode(q, text)
        x = {
            "input_ids": np.array([t.ids], np.int64),
            "attention_mask": np.array([t.attention_mask], np.int64),
        }
        result = model.run(None, x)[0]
        assert result.size == 1 and np.isfinite(result).all()
        return float(result[0][0])

    return score


def questions(trials, cases):
    inputs = ((lang, q) for lang, _, *queries in cases for q in queries)
    for (lang, q), trial in zip(inputs, trials, strict=True):
        assert lang == trial["language"]
        yield q, trial["target"], trial["group"], [k for k, _, _ in trial["ranked"]]


def compare(trials, excerpt, score):
    totals = Counter()
    for q, expected, group, ids in trials:
        assert ids and len(ids) == len(set(ids))
        # Resolve a tie by document ID, independent of the previous model's order.
        best = max(sorted(ids), key=lambda k: score(q, excerpt(k)))
        totals["pairs"] += len(ids)
        if expected is None:
            totals["without_answer"] += 1
            continue
        totals[group] += 1
        totals[group + "_baseline"] += int(ids[0] == expected)
        totals[group + "_alternative"] += int(best == expected)
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs=3, type=Path)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions.")
    score = load(args.assets)
    result = {}
    for name, path in zip(
        ("EXAMPLES", "ADDITIONAL", "TRANSFER"), args.reports, strict=True
    ):
        cases = getattr(probe_languages, name)
        probes = json.loads(path.read_bytes())["probes"]
        excerpts = {i: r[1] for i, r in enumerate(cases, 1)}
        result[name] = compare(questions(probes, cases), excerpts.__getitem__, score)
    if args.archive:
        rows = json.loads(args.archive.read_bytes())["trials"]
        items = ((r["question"], r["gold"], "known", r["candidates"]) for r in rows)
        result["archive"] = compare(
            items, lambda k: archive_fixtures.item(k)[-1], score
        )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
