"""Paired local reading of dated reports. Synthetic text only.

24 owners each describe two outings and report someone else's related
experience. Each independent book also has six unrelated records. A
follow-up control retains the reported experience and removes both of
the owner's reports. No answer model is called.
"""

import argparse
import json
import random
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from memory_lite import archive, decisions
from memory_lite.commands import manage_notes
from memory_lite.store import Store
from regression.probe_behavior import deliver
from regression.probe_scale import BACKGROUND, Trace

PRIMARY = ("total", "sequence", "cross")


def rows():
    path = Path(__file__).with_name("timeline_cases.json")
    return json.loads(path.read_text(encoding="utf-8"))


def populate(store, row, i):
    rng = random.Random(62091 + i)
    # One report on each day. Insertion order must not reveal the chronology.
    notes = [
        ("one", "2026-03-01", row["one"]),
        ("two", "2026-03-07", row["two"]),
        ("reported", "2026-03-04", row["reported"]),
    ]
    notes.extend(
        (f"other{j}", "2026-03-05", s) for j, s in enumerate(rng.sample(BACKGROUND, 6))
    )
    rng.shuffle(notes)
    keys, quotes = {}, {}
    with store.connect(write=True) as db:
        archive.prepare(db)
        src = archive.collection(db, "Visits", "samples")
        for locator, date, text in notes:
            doc = archive.Document(locator, "owner", date, text, text).validate()
            key = archive.append(db, src, doc)
            assert key
            keys[locator] = key
            quotes[key] = text
        archive.invalidate(db)
    assert archive.index(store) == len(notes)
    return keys, quotes


def observe(store, mode, question, quotes, target, reported):
    assert not set(target).intersection({reported})
    manage_notes(store, "deep " + mode)
    with store.connect() as db:
        assert decisions.controls(db).archive_mode == mode
    store.encoder.clear()
    ids, size, text = deliver(
        store, question, quotes, max_bytes=1536 if mode == "timeline" else 640
    )
    assert store.encoder.state == "正常"
    assert all(quotes[k] in store.encoder.scored for k in ids)
    # The question with a missing detail is about these same objects. Its
    # related sources are not sufficient to infer the requested value.
    selected = set(ids)
    return (
        Counter(
            questions=1,
            hits=len(selected & target),
            both=int(target <= selected),
            any_owner=int(bool(selected & target)),
            other_person=int(reported in selected),
            unrelated=int(bool(selected - target - {reported})),
            any_quote=int(bool(ids)),
            no_search=int(not store.encoder.dense),
            bytes=size,
            over_640=int(size > 640),
        ),
        ids,
        text,
    )


def check(root, row, i, encoder):
    store = Store(root, encoder=encoder, language="en")
    keys, quotes = populate(store, row, i)
    target = {keys[k] for k in ("one", "two")}
    results = {}
    for name in (*PRIMARY, "missing", "withdrawn"):
        if name == "withdrawn":
            with store.connect(write=True) as db:
                for k in sorted(target):
                    archive.withdraw(db, "d", k)
                    del quotes[k]
        question = row["total"] if name == "withdrawn" else row[name]
        answers = {}
        for mode in ("read", "timeline"):
            counts, ids, text = observe(
                store, mode, question, quotes, target, keys["reported"]
            )
            if name == "withdrawn":
                assert not counts["any_owner"] and target.isdisjoint(encoder.dense)
            results[mode + "/" + name] = counts
            answers[mode] = ids, text
        before, after = answers["read"], answers["timeline"]
        results["changes/" + name] = Counter(
            changed=int(before[1] != after[1]),
            added=int(bool(set(after[0]) - set(before[0]))),
            lost=int(bool(set(before[0]) - set(after[0]))),
            more_reports=int(
                len(target.intersection(after[0])) > len(target.intersection(before[0]))
            ),
        )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    args = parser.parse_args()
    encoder = Trace(args.encoder)
    if not encoder.multilingual or not __debug__:
        parser.error("Use the multilingual runtime with assertions enabled.")
    sums = defaultdict(Counter)
    try:
        for i, row in enumerate(rows()):
            with tempfile.TemporaryDirectory() as folder:
                for name, metrics in check(Path(folder), row, i, encoder).items():
                    sums[name].update(metrics)
    finally:
        encoder.close()
    print(json.dumps(sums, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
