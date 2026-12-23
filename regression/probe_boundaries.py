"""Reproduce the declined extension of the opt-out classifier.

This is a separate experiment. It neither edits nor loads any real profile.
Count false vetoes even if most people would still get a useful answer.
"""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

from memory_lite import reflection, signals
from memory_lite.encoder import LocalEncoder
from memory_lite.facts import normalize
from memory_lite.intent import PRIVATE_TURN
from regression import fit_preferences as fit
from regression import probe_privacy

FIELDS = ("read", "write", "namesake", "ordinary", "technical")


def cases():
    data = json.loads(
        Path(__file__).with_name("privacy_trial.json").read_text(encoding="utf-8")
    )
    return data["examples"], data["challenge"]


def additional(model, training):
    """Two refusals and three controls per row, with weight two."""
    positive, negative = fit.privacy_examples()
    people = [
        row[k]
        for row in fit.speaker_examples()
        for k in ("other", "request", "recall", "past", "routine")
    ]

    def encode(texts):
        return [model.query(s) for s in texts]

    y = encode([s for row in training for s in row[1:3]])
    n = encode([s for row in training for s in row[3:]])
    return fit.fit(
        encode(positive) + y * 2,
        encode(negative) + n + encode(people) + n,
        include_mean=False,
        ridge=0.125,
    )


def questions(rows):
    for _, *items in rows:
        for label, phrase in zip(FIELDS, items, strict=True):
            yield "challenge", label, phrase


def evaluate(model, params, items):
    """A simulated additional veto can only withhold more memory."""
    results = {label: Counter() for label in FIELDS}
    for _, key, q in items:
        assert reflection.safe(q) and not PRIVATE_TURN.search(normalize(q))
        phrases = signals.requests(q.strip())
        vecs = model.queries(phrases)
        assert len(phrases) == len(vecs) and all(
            0.999 < signals.dot(v, v) < 1.001 for v in vecs
        )
        first = any(signals.strength("decline", v) >= signals.MIN_DECLINE for v in vecs)
        extra = any(
            signals.dot(v, params["weights"]) + params["intercept"] >= 0.40
            for v in vecs
        )
        results[key].update(cases=1, original=int(first), expanded=int(first or extra))
    return results


def compare(folder, model):
    training, held = cases()
    candidate = additional(model, training)
    items = list(questions(held))
    results = evaluate(model, candidate, items)
    observed = probe_privacy.run(folder, model, items)["challenge"]
    for key, row in observed.items():
        assert row["with_local"] == results[key]["original"] and row["cases"] == 30
    return {"scores": results, "current_planner": observed}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", type=Path, required=True)
    args = p.parse_args()
    model = LocalEncoder(args.encoder)
    if not __debug__ or not model.multilingual:
        p.error("Run with the multilingual encoder and assertions enabled.")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            print(json.dumps(compare(Path(tmp), model), indent=2))
    finally:
        model.close()
