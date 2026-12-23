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


def cases(*, second=False):
    path = "speaker_checks.json" if second else "audience_transfer.json"
    rows = json.loads(Path(__file__).with_name(path).read_text(encoding="utf-8"))
    assert len(rows) == len({r["source"] for r in rows}) == 24
    assert len({r[k] for r in rows for k in ("own", "reported")}) == 48
    for i, row in enumerate(rows):
        assert row["source"] != row["target"]
        # The same seven distractors, in the same order, in both notebooks.
        others = [rows[(i + 5 * j) % len(rows)]["own"] for j in range(1, 8)]
        pos = (i * 5 + 3) % 8
        yield row, others, pos


def examine(store, query, target, other, *, allow_veto=False):
    enc = store.encoder
    enc.clear()
    wire = outgoing(TurnRoutes(store), 0, query)
    assert wire.startswith(query)
    extra = wire.removeprefix(query).removeprefix("\n\n")
    n = len(extra.encode())
    assert n <= 640
    # A pre-retrieval opt-out can also fire on an ordinary question. Only
    # record a veto when a healthy worker confirms one. A dropped retrieval
    # or a partial trace must still fail the probe.
    withheld = allow_veto and not enc.scored and not enc.dense
    if withheld:
        assert not extra and enc.state == "正常"
        assert store._screen(query).withhold and enc.state == "正常"
    else:
        assert enc.scored and enc.dense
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
        **({"withheld": 1} if withheld else {}),
        bytes=n,
    )


def one(folder, enc, row, others, pos, *, recall=False, recipients=False):
    if recall and recipients:
        raise ValueError("Run the recipient controls separately.")
    results = {}
    for which in ("own", "reported"):
        store = Store(folder / which, encoder=enc)
        note = row[which]
        _, keys = add_batch(store, "Notebook", others[:pos] + [note] + others[pos:])
        size_check(store, 8)
        if recipients:
            # The question and distractors stay fixed when only the record changes.
            key = "owner_for_another" if which == "own" else "same_person"
            results[key] = examine(store, row["for_speaker"], note, others)
            if which == "reported":
                results["different_person"] = examine(
                    store, row["for_stranger"], note, others
                )
            continue
        results[which + "_same"] = examine(store, row["local_request"], note, others)
        results[which + "_cross"] = examine(store, row["personal"], note, others)
        if which == "reported" and recall:
            # An explicit question about someone else's stated preference
            # should still retrieve their reported view in this same notebook.
            results["ask_about_speaker"] = examine(store, row["recall"], note, others)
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


def aggregate(items, *, recipients=False):
    counts = {}
    both = correct = 0
    expected = {"same_person"} if recipients else {"own_same", "own_cross"}
    for results in items:
        for key, val in results.items():
            counts.setdefault(key, Counter()).update(val)
        both += int(all(results[k]["target"] for k in expected))
        positives = expected | {"ask_about_speaker"}
        correct += int(
            all(
                bool(x["target"]) == (k in positives) and not x["distractor"]
                for k, x in results.items()
            )
        )
    summary = {"groups": len(items), "all_controls": correct, "results": counts}
    if not recipients:
        summary["both"] = both
    return summary


def run(root, enc, *, second=False, recall=False, recipients=False):
    items = [
        one(root / str(i), enc, row, others, pos, recall=recall, recipients=recipients)
        for i, (row, others, pos) in enumerate(cases(second=second))
    ]
    return aggregate(items, recipients=recipients)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument(
        "--second", action="store_true", help="Use 24 independent situations."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--recipients",
        action="store_true",
        help="Use new same-person and different-person recommendation queries.",
    )
    mode.add_argument(
        "--recall",
        action="store_true",
        help="Also ask explicitly about the reported speaker.",
    )
    args = parser.parse_args()
    encoder = Trace(args.encoder)
    if not __debug__ or not encoder.multilingual:
        parser.error("Use assertions and the multilingual reranker.")
    try:
        with tempfile.TemporaryDirectory() as folder:
            print(
                json.dumps(
                    run(
                        Path(folder),
                        encoder,
                        second=args.second,
                        recall=args.recall,
                        recipients=args.recipients,
                    ),
                    indent=2,
                )
            )
    finally:
        encoder.close()
