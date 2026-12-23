"""An offline routing experiment. The proposed classifiers never run inside Hermes.

Each calibration row begins with a strategic request. Its remaining columns
are routine, retrospective, hypothetical, or expressly declined work. The
development rows start with two strategic requests, then seven controls and
one explicit Sol request (column 8, zero-based). The challenge rows contain
one strategic task, then implementation, decision log, text transformation,
non-technical plan, declined task and retrospective prompts.

Only the existing router respects recognized explicit controls. The two
classifiers independently score the unmodified text, BEFORE any model pin.
All data here are invented. These labels reflect the profile owner's routing
goal, not a universal measure of task complexity.
"""

import argparse
import json
from pathlib import Path

from memory_lite.encoder import LocalEncoder
from memory_lite.routing import ASTRA, choose


def examples():
    path = Path(__file__).with_name("routing_contrasts.json")
    dataset = json.loads(path.read_text(encoding="utf-8"))
    for key, n, m in (
        ("examples", 38, 4),
        ("extra", 38, 3),
        ("development", 12, 10),
        ("challenge", 16, 7),
    ):
        rows = dataset[key]
        assert len(rows) == n and all(len(row) == m for row in rows)
    return dataset


def fit(pos, neg):
    """Use equal weight for each class despite having more controls."""
    import numpy as np

    center = (pos.mean(0) + neg.mean(0)) / 2
    matrix = np.concatenate((pos, neg)) - center
    y = np.repeat([1, -1], [len(pos), len(neg)])
    penalty = np.repeat([1.0, len(neg) / len(pos)], [len(pos), len(neg)])
    weights = matrix.T @ np.linalg.solve(matrix @ matrix.T + 0.25 * np.diag(penalty), y)
    return lambda q: (q - center) @ weights


def counts(group, marks):
    if group == "development":
        return {
            "strategic_of_24": int(marks[:, :2].sum()),
            "other_of_84": int(marks[:, [2, 3, 4, 5, 6, 7, 9]].sum()),
            "explicit_sol_of_12": int(marks[:, 8].sum()),
        }
    return {
        "strategic_of_16": int(marks[:, 0].sum()),
        "other_of_96": int(marks[:, 1:].sum()),
        "by_control": [int(x) for x in marks[:, 1:].sum(0)],
    }


def measure(encoder):
    import numpy as np

    dataset = examples()

    def vectors(group):
        return np.asarray(
            [[encoder.query(text) for text in row] for row in dataset[group]],
            dtype=np.float64,
        )

    base = vectors("examples")
    extra = vectors("extra")
    mixed = fit(base[:, 0], base[:, 1:].reshape(-1, 384))
    related = fit(
        np.concatenate((base[:, 0], extra[:, 0])),
        np.concatenate((base[:, 1], extra[:, 1:].reshape(-1, 384))),
    )
    stats = {}
    for key in ("development", "challenge"):
        current = np.array(
            [[choose(text).model == ASTRA for text in row] for row in dataset[key]]
        )
        q = vectors(key)
        primary = mixed(q) >= 0.20
        both = primary & (related(q) >= 0.25)
        stats[key] = {
            "current_policy": counts(key, current),
            "mixed_score": counts(key, primary),
            "both_scores": counts(key, both),
        }
    return stats


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", type=Path, required=True)
    args = p.parse_args()
    enc = LocalEncoder(args.encoder)
    try:
        print(json.dumps(measure(enc), indent=2))
    finally:
        enc.close()
