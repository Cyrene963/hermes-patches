"""Paired audience controls for the complete read-only archive path.

Keep the choice task fixed as the beneficiary or the speaker changes.
Use one original preference per language. No model scores the answers.
"""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

from memory_lite import archive, reflection
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression.probe_behavior import outgoing
from regression.probe_scale import Trace, add_batch, size_check


def cases():
    rows = json.loads(
        Path(__file__).with_name("audience_transfer.json").read_text(encoding="utf-8")
    )
    assert len(rows) == len({r["source"] for r in rows}) == 24
    assert len({r[k] for r in rows for k in ("own", "reported")}) == 48
    for i, row in enumerate(rows):
        assert row["source"] != row["target"]
        # The same seven distractors, in the same order, in both notebooks.
        others = [rows[(i + 5 * j) % len(rows)]["own"] for j in range(1, 8)]
        pos = (i * 5 + 3) % 8
        yield row, others, pos


def examine(store, query, target, other):
    enc = store.encoder
    enc.clear()
    wire = outgoing(TurnRoutes(store), 0, query)
    assert wire.startswith(query)
    extra = wire.removeprefix(query).removeprefix("\n\n")
    n = len(extra.encode())
    assert n <= 640 and enc.scored and enc.dense
    attached = target in extra
    provisional = extra.startswith(reflection.POSSIBLE)
    if attached:
        assert target in enc.scored
    return Counter(
        questions=1,
        target_reranked=int(target in enc.scored),
        direct=int(attached and not provisional),
        provisional=int(attached and provisional),
        target=int(attached),
        distractor=int(any(d in extra for d in other)),
        empty=int(not extra),
        bytes=n,
    )


def one(folder, enc, row, others, pos):
    results = {}
    for which in ("own", "reported"):
        store = Store(folder / which, encoder=enc)
        note = row[which]
        _, keys = add_batch(store, "Notebook", others[:pos] + [note] + others[pos:])
        size_check(store, 8)
        results[which + "_same"] = examine(store, row["local_request"], note, others)
        results[which + "_cross"] = examine(store, row["personal"], note, others)
        if which == "own":
            results["for_someone_else"] = examine(
                store, row["third_party"], note, others
            )
            with store.connect(write=True) as db:
                archive.withdraw(db, "d", keys[pos])
            size_check(store, 7)
            for kind, q in [
                ("absent_same", "local_request"),
                ("absent_cross", "personal"),
            ]:
                lost = examine(store, row[q], note, others)
                assert lost["target"] == lost["target_reranked"] == 0
                results[kind] = lost
    return results


def run(root, enc):
    counts = {}
    both = correct = 0
    for i, (row, others, pos) in enumerate(cases()):
        results = one(root / str(i), enc, row, others, pos)
        for key, val in results.items():
            counts.setdefault(key, Counter()).update(val)
        found = all(results[k]["target"] for k in ("own_same", "own_cross"))
        both += int(found)
        correct += int(
            found
            and not any(
                x["target"] for k, x in results.items() if not k.startswith("own_")
            )
            and not any(x["distractor"] for x in results.values())
        )
    return {"groups": i + 1, "both": both, "all_controls": correct, "results": counts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    args = parser.parse_args()
    encoder = Trace(args.encoder)
    if not __debug__ or not encoder.multilingual:
        parser.error("Use assertions and the multilingual reranker.")
    try:
        with tempfile.TemporaryDirectory() as folder:
            print(json.dumps(run(Path(folder), encoder), indent=2))
    finally:
        encoder.close()
