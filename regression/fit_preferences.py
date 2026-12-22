"""Refit three small linear classifiers from original fictional examples.

Run this optional calibration with the same Python and NumPy used by the E5
worker. There are no chat histories, third-party preferences or labels from
a retrieval test here. Only the final coefficients are installed.
"""

import argparse
import json
from pathlib import Path

from memory_lite.encoder import ENGINE, LocalEncoder, unpack


def examples():
    """The request and the statement are independent tasks, not an answer key."""
    path = Path(__file__).with_name("preference_pairs.json")
    return json.loads(path.read_text(encoding="utf-8"))


def privacy_examples():
    """Only fictional sentences. Columns describe a person's intention.

    Each opposites row pairs opt-out with opt-in. The second set adds three
    hard negatives per row. The final set contrasts declining to read or keep
    personal details with two unrelated file or media instructions.
    """
    data = json.loads(
        Path(__file__).with_name("privacy_pairs.json").read_text(encoding="utf-8")
    )
    pairs, hard, domain = (data[k] for k in ("opposites", "language", "domain"))
    positive = [r[0] for r in pairs + hard] + [v for r in domain for v in r[:2]]
    negative = [r[1] for r in pairs] + [r[2] for r in hard]
    negative += [r[i] for r in hard for i in (1, 3)]
    negative += [
        r[k]
        for r in examples()
        for k in ("request", "contrast", "preference", "control")
    ]
    negative += [v for r in domain for v in r[2:]]
    return positive, negative


def fit(positive, negative, *, include_mean=True):
    """Center on the class means and fit a ridge classifier in sample space."""
    import numpy as np

    p = np.asarray(positive, dtype=np.float64)
    n = np.asarray(negative, dtype=np.float64)
    assert p.shape == (len(positive), 384) and n.shape == (len(negative), 384)
    typical = p.mean(axis=0)
    offset = (typical + n.mean(axis=0)) / 2
    dx = np.concatenate((p, n)) - offset
    labels = np.repeat([1.0, -1.0], [len(p), len(n)])
    weights = dx.T @ np.linalg.solve(dx @ dx.T + 0.25 * np.eye(len(dx)), labels)
    return {
        **({"typical": typical.round(7).tolist()} if include_mean else {}),
        "weights": weights.round(7).tolist(),
        "intercept": round(float(-offset @ weights), 7),
    }


def fit_encoder(encoder):
    def passage(text):
        return unpack(encoder.passages([text])[0])

    records = examples()
    stops, controls = privacy_examples()
    return {
        "engine": ENGINE,
        "request": fit(
            [encoder.query(sample["request"]) for sample in records],
            [encoder.query(sample["contrast"]) for sample in records],
        ),
        "record": fit(
            [passage(sample["preference"]) for sample in records],
            [passage(sample["control"]) for sample in records],
        ),
        "decline": fit(
            [encoder.query(s) for s in stops],
            [encoder.query(s) for s in controls],
            include_mean=False,
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    args = parser.parse_args()
    model = LocalEncoder(args.encoder)
    try:
        print(json.dumps(fit_encoder(model), separators=(",", ":"), allow_nan=False))
    finally:
        model.close()
