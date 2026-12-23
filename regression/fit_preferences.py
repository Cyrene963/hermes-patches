"""Refit nine small linear classifiers from original fictional examples.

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


def speaker_examples():
    """Contrast a preference with the same opinion attributed to another person."""
    path = Path(__file__).with_name("speaker_pairs.json")
    return json.loads(path.read_text(encoding="utf-8"))


def fit(positive, negative, *, include_mean=True, events=(), ridge=0.25):
    """Center on the class means and fit a ridge classifier in sample space."""
    import numpy as np

    p = np.asarray(positive, dtype=np.float64)
    n = np.asarray(negative, dtype=np.float64)
    assert p.shape == (len(positive), 384) and n.shape == (len(negative), 384)
    typical = p.mean(axis=0)
    offset = (typical + n.mean(axis=0)) / 2
    dx = np.concatenate((p, n)) - offset
    labels = np.repeat([1.0, -1.0], [len(p), len(n)])
    if len(events):
        # A thematically similar event with no reported preference is a
        # weak reason to keep a source, not evidence of a personal taste.
        dx = np.concatenate((dx, np.asarray(events, dtype=np.float64) - offset))
        labels = np.concatenate((labels, np.full(len(events), 0.25)))
    weights = dx.T @ np.linalg.solve(dx @ dx.T + ridge * np.eye(len(dx)), labels)
    return {
        **({"typical": typical.round(7).tolist()} if include_mean else {}),
        "weights": weights.round(7).tolist(),
        "intercept": round(float(-offset @ weights), 7),
    }


def mentions():
    """Character intervals of people in speaker_pairs. Ends are exclusive."""
    path = Path(__file__).with_name("reference_spans.json")
    return json.loads(path.read_text(encoding="utf-8"))


def fit_mentions(assets):
    """Fit a balanced token classifier. No identity dictionaries or names."""
    import numpy as np

    from memory_lite.encoder_worker import Model

    model = Model(assets, "")
    examples = []
    labels = []
    for row, spans in zip(speaker_examples(), mentions(), strict=True):
        for k in ("other", "recall", "reported", "own", "request", "event", "routine"):
            features, offsets = model.token_vectors(
                row[k], passage=k in {"reported", "own", "event"}
            )
            if k in spans:
                a, b = spans[k]
                mask = [i < b and j > a for i, j in offsets]
                if not any(mask):
                    raise ValueError(f"Missing {k} mention in {row['lang']}")
            else:
                mask = [False] * len(offsets)
            examples.extend(features)
            labels.extend(mask)

    x, y = np.asarray(examples), np.asarray(labels)
    positive, negative = x[y], x[~y]
    typical = (positive.mean(axis=0) + negative.mean(axis=0)) / 2
    x -= typical
    weighted = x.T * np.where(y, len(negative) / len(positive), 1.0)
    weights = np.linalg.solve(weighted @ x + np.eye(384), weighted @ np.where(y, 1, -1))
    return {"weights": weights.round(7).tolist(), "typical": typical.round(7).tolist()}


def suggestion_examples():
    """Short owner preferences vs requests, reports, instructions and opt-outs."""
    positive, negative = [], []
    for item in examples():
        positive.append(item["preference"])
        negative.extend(item[k] for k in ("request", "contrast", "control"))
    for item in speaker_examples():
        positive.append(item["own"])
        negative.extend(
            item[k]
            for k in (
                "request",
                "other",
                "recall",
                "reported",
                "event",
                "past",
                "routine",
            )
        )
    negative.extend(privacy_examples()[0])
    path = Path(__file__).with_name("intake_examples.json")
    for _, own, once, scenario, draft, private in json.loads(
        path.read_text(encoding="utf-8")
    ):
        positive.append(own)
        negative.extend((once, scenario, draft, private))
    return positive, negative


def fit_suggestions(encoder):
    """Balance the classes and reuse three token summaries of the query."""
    import numpy as np

    p, n = (
        np.asarray([encoder.screen_queries([s])[1] for s in rows], dtype=np.float64)
        for rows in suggestion_examples()
    )
    return balanced(p, n)


def balanced(p, n):
    """Fit balanced ridge regression to two equally weighted classes."""
    import numpy as np

    center = (p.mean(0) + n.mean(0)) / 2
    x = np.concatenate((p, n)) - center
    y = np.repeat([1.0, -1.0], [len(p), len(n)])
    scale = np.sqrt(np.repeat([len(n) / len(p), 1.0], [len(p), len(n)]))
    weighted = x * scale[:, None]
    w = weighted.T @ np.linalg.solve(
        weighted @ weighted.T + 0.25 * np.eye(len(x)), scale * y
    )
    return {"weights": w.round(7).tolist(), "intercept": round(float(-center @ w), 7)}


def fit_forecast(encoder):
    """Use first-person forecasts and reflections as positives.

    Each group has two questions about one's past experience, a one-off
    constraint, a fact and a question about another person. Include single
    requests from the suggestion fixtures as additional negatives.
    """
    import numpy as np

    path = Path(__file__).with_name("reflection_pairs.json")
    rows = json.loads(path.read_text(encoding="utf-8"))
    data = np.asarray([[encoder.query(q) for q in row[1:]] for row in rows])
    forecast = data[:, :2].reshape(-1, 384)
    limits = data[:, 2]
    other = data[:, 3:].reshape(-1, 384)
    source = path.with_name("intake_examples.json")
    temporary = np.array(
        [encoder.query(row[2]) for row in json.loads(source.read_bytes())]
    )
    once = np.concatenate((limits, temporary))

    # Reduce shared variation between prompt sets. No language IDs, spelling
    # tests or stored per-language directions are needed at runtime.
    groups = (data - data.mean(0)).mean(1)
    axis = np.linalg.svd(groups, full_matrices=False)[-1][0]
    if axis[np.argmax(abs(axis))] < 0:
        axis = -axis
    return {
        "forecast": balanced(forecast, np.concatenate((other, once))),
        "comparison": {
            "axis": axis.round(7).tolist(),
            "typical": data.mean((0, 1)).round(7).tolist(),
        },
    }


def fit_encoder(encoder):
    def passage(text):
        return unpack(encoder.passages([text])[0])

    records = examples()
    stops, controls = privacy_examples()
    people = speaker_examples()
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
        "personal": fit(
            [encoder.query(r["request"]) for r in people + records],
            [encoder.query(r[k]) for k in ("other", "recall") for r in people]
            + [encoder.query(r["contrast"]) for r in records],
            include_mean=False,
        ),
        "other": fit(
            [encoder.query(r["other"]) for r in people]
            + [encoder.query(r["contrast"]) for r in records if r.get("for_other")],
            [encoder.query(r["recall"]) for r in people]
            + [encoder.query(r["contrast"]) for r in records if not r.get("for_other")]
            + [
                encoder.query(r[k])
                for k in ("past", "routine", "request")
                for r in people
            ]
            + [encoder.query(r["request"]) for r in records],
            include_mean=False,
        ),
        "speaker": fit(
            [passage(r["own"]) for r in people],
            [passage(r["reported"]) for r in people],
            events=[passage(r["event"]) for r in people],
            include_mean=False,
        ),
        "mention": fit_mentions(encoder.root / "assets"),
        "suggest": fit_suggestions(encoder),
        **fit_forecast(encoder),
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
