"""Change which person a question refers to, keeping the notebook fixed.

Each source contains a relation and a name. An alias refers to the same role.
A namesake is explicitly a different person. These are retrieval and exposure
tests, not identity verification and not a prediction about a real person.
"""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

from memory_lite.store import Store
from regression.probe_scale import Trace, add_batch, size_check
from regression.probe_scope import examine

ROUNDS = {
    "own": {"owner": "self", "owner_for_another": "named"},
    "reported": {
        "reported_for_self": "self",
        "named": "named",
        "alias": "alias",
        "cross": "cross",
        "stranger": "stranger",
        "namesake": "namesake",
        "recall": "recall",
    },
}
USE = {"owner", "named", "alias", "cross", "recall"}


def cases():
    path = Path(__file__).with_name("reference_checks.json")
    rows = json.loads(path.read_text(encoding="utf-8"))
    assert len(rows) == len({r["source"] for r in rows}) == 24
    for i, row in enumerate(rows):
        others = [rows[(i + 5 * j) % len(rows)]["own"] for j in range(1, 8)]
        yield row, others, (i * 5 + 3) % 8


def one(folder, encoder, row, others, pos):
    results = {}
    for role, mapping in ROUNDS.items():
        store = Store(folder / role, encoder=encoder)
        note = row[role]
        add_batch(store, "Notebook", others[:pos] + [note] + others[pos:])
        size_check(store, 8)
        for label, q in mapping.items():
            results[label] = examine(store, row[q], note, others, allow_veto=True)
    return results


def aggregate(items):
    totals = {}
    complete = 0
    for step in items:
        ok = True
        for label, c in step.items():
            totals.setdefault(label, Counter()).update(c)
            ok = (
                ok
                and bool(c["target"]) == (label in USE)
                and not c["distractor"]
                and not c.get("withheld")
            )
        complete += int(ok)
    hits = sum(v["target"] for k, v in totals.items() if k in USE)
    misplaced = sum(v["target"] for k, v in totals.items() if k not in USE)
    return {
        "groups": len(items),
        "all_controls": complete,
        "hits": hits,
        "misplaced": misplaced,
        "distractors": sum(v["distractor"] for v in totals.values()),
        "withheld": sum(v["withheld"] for v in totals.values()),
        "results": totals,
    }


def run(folder, encoder):
    return aggregate(
        [
            one(folder / str(i), encoder, row, other, pos)
            for i, (row, other, pos) in enumerate(cases())
        ]
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", type=Path, required=True)
    args = p.parse_args()
    model = Trace(args.encoder)
    if not __debug__ or not model.multilingual:
        p.error("Enable assertions and use the multilingual runtime.")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            print(json.dumps(run(Path(tmp), model), indent=2))
    finally:
        model.close()
